import hashlib
import json
import re
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.urls import reverse

from catalog.inventory import quantity_text, record_stock_movement
from catalog.models import Product, ProductVariant, StockMovement
from checkout.models import DeliveryPolicy, Order, OrderItem

MAX_CART_QUANTITY = Decimal("2147483647")
MAX_ORDER_TOTAL = Decimal("99999999999999.99")


class CheckoutError(ValueError):
    pass


def cart_quantities(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise CheckoutError("Your cart is empty or too large. Please review it before checkout.")
    quantities = Counter()
    fractional = set()
    for item in items:
        if not isinstance(item, dict):
            raise CheckoutError("The cart contains an invalid item.")
        match = re.fullmatch(r"live-([1-9][0-9]{0,17}):([1-9][0-9]{0,17})", str(item.get("id", "")))
        raw_quantity = item.get("quantity")
        if not match:
            raise CheckoutError(
                "An item in your cart is outdated. Remove it and add it again from Shop."
            )
        if type(raw_quantity) not in (int, str) or not re.fullmatch(
            r"[0-9]{1,10}(?:\.[0-9]{1,2})?", str(raw_quantity)
        ):
            raise CheckoutError("Enter a positive quantity in 0.01 kg increments or whole units.")
        quantity = Decimal(raw_quantity)
        if quantity <= 0:
            raise CheckoutError("Enter a positive quantity.")
        key = (int(match[1]), int(match[2]))
        if quantity != quantity.to_integral_value():
            fractional.add(key)
        quantities[key] += quantity
        if quantities[key] > MAX_CART_QUANTITY:
            raise CheckoutError("The requested quantity is too large.")
    return quantities, fractional


def rounded_money(amount):
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def priced_items(items, *, lock=False):
    quantities, fractional = cart_quantities(items)
    product_ids = sorted({key[0] for key in quantities})
    if lock:
        list(
            Product.objects.select_for_update()
            .filter(pk__in=product_ids)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    products = {p.pk: p for p in Product.objects.visible().filter(pk__in=product_ids)}
    variant_ids = sorted({key[1] for key in quantities if key[1]})
    variants_query = (
        ProductVariant.objects.filter(pk__in=variant_ids, is_active=True)
        .order_by("pk")
        .select_related("inventory_balance")
        .prefetch_related("photos")
    )
    if lock:
        variants_query = variants_query.select_for_update(of=("self",))
    variants = {v.pk: v for v in variants_query}
    lines = []
    for (product_id, variant_id), quantity in quantities.items():
        product = products.get(product_id)
        if not product:
            raise CheckoutError("A cart product is no longer available. Please review your cart.")
        variant = variants.get(variant_id)
        if not variant or variant.product_id != product_id:
            raise CheckoutError(f"An option for {product.name} is no longer available.")
        if (
            variant.inventory_unit == ProductVariant.Unit.EACH
            and (product_id, variant_id) in fractional
        ):
            raise CheckoutError(
                f"Enter a whole number of units for {product.name} ({variant.label})."
            )
        stock = variant.available_stock
        if quantity > stock:
            raise CheckoutError(
                f"Only {quantity_text(stock)} {variant.inventory_unit} of "
                f"{product.name} ({variant.label}) are available."
            )
        variant.product = product
        price = variant.selling_price
        regular = variant.regular_price
        line_total = rounded_money(price * quantity)
        if line_total > MAX_ORDER_TOTAL:
            raise CheckoutError("An item total is too large. Please reduce the quantity.")
        photo = variant.primary_photo
        lines.append(
            {
                "product": product,
                "variant": variant,
                "quantity": quantity,
                "inventory_unit": variant.inventory_unit,
                "name": product.name if variant.is_default else f"{product.name} ({variant.label})",
                "sku": variant.sku,
                "description": (variant.description or product.description),
                "regular_price": regular,
                "unit_price": price,
                "stock": stock,
                "line_total": line_total,
                "image": reverse("public-product-photo", args=[photo.pk]) if photo else "",
            }
        )
    return lines


def policy_totals(lines, policy, city="", delivery_method="delivery", *, enforce_rules=True):
    if not policy or not policy.enabled:
        raise CheckoutError("Checkout is not available until delivery rules are configured.")
    if delivery_method not in ("delivery", "pickup"):
        raise CheckoutError("This delivery option is not available.")
    pickup = delivery_method == "pickup"
    if pickup and not policy.pickup_enabled:
        raise CheckoutError("Store pickup is not currently available.")
    if (
        not pickup
        and policy.delivery_radius_km is not None
        and (
            policy.distance_verification != "manual"
            or policy.origin_latitude is None
            or policy.origin_longitude is None
        )
    ):
        raise CheckoutError("Delivery distance cannot be verified with the current configuration.")
    eligibility_error = ""
    if (
        not pickup
        and city
        and policy.allowed_cities
        and city.strip().casefold()
        not in {str(value).strip().casefold() for value in policy.allowed_cities}
    ):
        eligibility_error = "Delivery is not available in this city."
    subtotal = sum((line["line_total"] for line in lines), Decimal("0.00"))
    minimum = policy.pickup_minimum_order if pickup else policy.minimum_order
    if not eligibility_error and subtotal < minimum:
        eligibility_error = f"The minimum order is PKR {minimum:.2f}."
    if enforce_rules and eligibility_error:
        raise CheckoutError(eligibility_error)
    threshold = None if pickup else policy.free_delivery_threshold
    delivery = (
        policy.pickup_fee
        if pickup
        else Decimal("0.00")
        if threshold is not None and subtotal >= threshold
        else policy.delivery_fee
    )
    tax = (subtotal * policy.tax_rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if subtotal + delivery + tax > MAX_ORDER_TOTAL:
        raise CheckoutError("The order total is too large. Please reduce the quantities.")
    return {
        "can_place_order": not bool(eligibility_error),
        "error": eligibility_error,
        "subtotal": subtotal,
        "delivery_fee": delivery,
        "tax": tax,
        "total": subtotal + delivery + tax,
        "policy_revision": policy.updated_at.isoformat(),
        "delivery_method": delivery_method,
        "free_delivery_remaining": max(Decimal("0"), threshold - subtotal)
        if threshold is not None
        else None,
        "free_delivery_threshold": threshold,
    }


def owned_order(order, user, browser_owner):
    if order.user_id is not None:
        return user.is_authenticated and order.user_id == user.pk
    return str(order.browser_owner) == str(browser_owner)


def quote_snapshot(lines, totals):
    return {
        "items": sorted(
            [
                [
                    line["product"].pk,
                    line["variant"].pk if line["variant"] else 0,
                    quantity_text(line["quantity"]),
                    str(line["regular_price"]),
                    str(line["unit_price"]),
                ]
                for line in lines
            ]
        ),
        "totals": {key: str(totals[key]) for key in ("subtotal", "delivery_fee", "tax", "total")},
        "policy_revision": totals["policy_revision"],
        "delivery_method": totals["delivery_method"],
    }


@transaction.atomic
def place_order(items, details, user, browser_owner, accepted_quote):
    quantities, fractional = cart_quantities(items)
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "items": sorted(
                    [
                        product_id,
                        variant_id,
                        quantity_text(quantity),
                        (product_id, variant_id) in fractional,
                    ]
                    for (product_id, variant_id), quantity in quantities.items()
                ),
                "details": {
                    key: value for key, value in details.items() if key != "idempotency_key"
                },
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    order, created = Order.objects.get_or_create(
        idempotency_key=details["idempotency_key"],
        defaults={
            "user": user if user.is_authenticated else None,
            "browser_owner": browser_owner,
            "contact": {key: details[key] for key in ("email", "phone", "first_name", "last_name")},
            "address": {
                key: details[key] for key in ("address", "landmark", "city", "postal_code", "notes")
            },
            "payment_method": details["payment_method"],
            "delivery_method": details["delivery_method"],
            "request_fingerprint": fingerprint,
        },
    )
    if not owned_order(order, user, browser_owner):
        raise CheckoutError("This checkout request is unavailable. Please start a new checkout.")
    if not created:
        if order.request_fingerprint != fingerprint:
            raise CheckoutError(
                "This checkout was already submitted with different details. Start a new checkout."
            )
        return order
    policy = DeliveryPolicy.objects.filter(pk=1, enabled=True).first()
    if details["payment_method"] != "cod" or not policy or not policy.cash_on_delivery:
        raise CheckoutError("The selected payment method is not available.")
    lines = priced_items(items, lock=True)
    totals = policy_totals(lines, policy, details["city"], details["delivery_method"])
    if quote_snapshot(lines, totals) != accepted_quote:
        raise CheckoutError(
            "Prices or delivery charges changed. "
            "Review the refreshed total before placing your order again."
        )
    order.subtotal, order.delivery_fee = totals["subtotal"], totals["delivery_fee"]
    order.tax, order.total = totals["tax"], totals["total"]
    if (
        details["delivery_method"] == "delivery"
        and policy.delivery_radius_km is not None
        and policy.distance_verification == "manual"
    ):
        order.status = "delivery_review"
    order.policy_snapshot = {
        "tax_rate": str(policy.tax_rate),
        "minimum_order": str(policy.minimum_order),
        "delivery_fee": str(policy.delivery_fee),
        "free_delivery_threshold": str(policy.free_delivery_threshold)
        if policy.free_delivery_threshold is not None
        else None,
        "allowed_cities": policy.allowed_cities,
        "pickup_fee": str(policy.pickup_fee),
        "pickup_minimum_order": str(policy.pickup_minimum_order),
        "origin_latitude": str(policy.origin_latitude)
        if policy.origin_latitude is not None
        else None,
        "origin_longitude": str(policy.origin_longitude)
        if policy.origin_longitude is not None
        else None,
        "delivery_radius_km": str(policy.delivery_radius_km)
        if policy.delivery_radius_km is not None
        else None,
        "distance_verification": policy.distance_verification,
    }
    order.save(
        update_fields=["subtotal", "delivery_fee", "tax", "total", "policy_snapshot", "status"]
    )
    for line in sorted(lines, key=lambda line: line["variant"].pk):
        variant = line["variant"]
        record_stock_movement(
            variant,
            kind=StockMovement.Kind.ORDER,
            amount=-line["quantity"],
            operation_key=f"order:{order.public_id}:{variant.pk}",
            reason=f"Order {order.public_id}",
            actor=user if user.is_authenticated else None,
        )
    OrderItem.objects.bulk_create(
        [
            OrderItem(
                order=order,
                **{
                    key: line[key]
                    for key in (
                        "product",
                        "variant",
                        "name",
                        "sku",
                        "description",
                        "quantity",
                        "inventory_unit",
                        "regular_price",
                        "unit_price",
                        "line_total",
                    )
                },
            )
            for line in lines
        ]
    )
    return order
