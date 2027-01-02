import hashlib
import json
import re
from collections import Counter
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.urls import reverse

from access.audit import record
from catalog.inventory import quantity_text, record_stock_movement
from catalog.models import (
    Deal,
    DealItem,
    DealSettings,
    InventoryBalance,
    Product,
    ProductVariant,
    StockMovement,
)
from catalog.pricing import rounded_money
from checkout.models import Coupon, CustomerCart, DeliveryPolicy, Order, OrderItem
from notifications.services import order_placed

MAX_CART_QUANTITY = Decimal("2147483647")
MAX_ORDER_TOTAL = Decimal("99999999999999.99")


class CheckoutError(ValueError):
    pass


class CouponError(CheckoutError):
    pass


class UnknownCouponError(CouponError):
    """No usable coupon has this code, so the shopper may be guessing."""


class QuoteChangedError(CheckoutError):
    pass


def cart_payload_and_fingerprint(items, details):
    quantities, fractional, deal_quantities = cart_quantities(items)
    variant_lines = sorted(
        [
            product_id,
            variant_id,
            quantity_text(quantity),
            (product_id, variant_id) in fractional,
        ]
        for (product_id, variant_id), quantity in quantities.items()
    )
    payment_method = details["payment_method"]
    transaction_id = (
        str(details.get("payment_transaction_id", "")).strip()
        if payment_method == "bank_transfer"
        else ""
    )
    details_payload = {
        key: value
        for key, value in details.items()
        if key not in {"idempotency_key", "payment_transaction_id"}
    }
    if payment_method == "bank_transfer":
        details_payload["payment_transaction_id"] = transaction_id
    payload = {
        "items": [["variant", *line] for line in variant_lines]
        + sorted(
            ["deal", deal_id, quantity_text(quantity)]
            for deal_id, quantity in deal_quantities.items()
        ),
        "details": details_payload,
    }
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return (quantities, fractional, deal_quantities), transaction_id, fingerprint


def cart_quantities(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise CheckoutError("Your cart is empty or too large. Please review it before checkout.")
    quantities = Counter()
    deal_quantities = Counter()
    fractional = set()
    for item in items:
        if not isinstance(item, dict):
            raise CheckoutError("The cart contains an invalid item.")
        item_id = str(item.get("id", ""))
        raw_quantity = item.get("quantity")
        if item_id.startswith("deal-"):
            match = re.fullmatch(r"deal-([1-9][0-9]{0,17})", item_id)
            if not match or set(item) - {"id", "quantity"}:
                raise CheckoutError("Choose complete bundles without modifying components.")
            if type(raw_quantity) not in (int, str) or not re.fullmatch(
                r"[0-9]{1,10}(?:\.0{1,2})?", str(raw_quantity)
            ):
                raise CheckoutError("Enter a whole number of bundle deals.")
            quantity = Decimal(raw_quantity)
            if quantity <= 0:
                raise CheckoutError("Enter a whole number of bundle deals.")
            deal_id = int(match[1])
            deal_quantities[deal_id] += quantity
            if deal_quantities[deal_id] > MAX_CART_QUANTITY:
                raise CheckoutError("The requested bundle quantity is too large.")
            continue

        match = re.fullmatch(r"live-([1-9][0-9]{0,17}):([1-9][0-9]{0,17})", item_id)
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
    return quantities, fractional, deal_quantities


def priced_items(items):
    return _price_cart(*cart_quantities(items))


def priced_item_id(line):
    if deal := line.get("deal"):
        return f"deal-{deal.pk}"
    return f"live-{line['product'].pk}:{line['variant'].pk}"


def normalized_cart_items(items):
    quantities, _, deal_quantities = cart_quantities(items)
    return [
        {"id": f"live-{product_id}:{variant_id}", "quantity": quantity_text(quantity)}
        for (product_id, variant_id), quantity in sorted(quantities.items())
    ] + [
        {"id": f"deal-{deal_id}", "quantity": quantity_text(quantity)}
        for deal_id, quantity in sorted(deal_quantities.items())
    ]


def _price_cart(quantities, fractional, deal_quantities, *, lock=False):
    if lock and deal_quantities:
        DealSettings.get_settings()
        enabled = DealSettings.objects.select_for_update().get(pk=1).enabled
    else:
        enabled = not deal_quantities or DealSettings.is_enabled()
    if not enabled:
        raise CheckoutError("Deal of the Week purchases are currently disabled.")
    deal_query = Deal.live().filter(pk__in=sorted(deal_quantities)).order_by("pk")
    if lock:
        deal_query = deal_query.select_for_update()
    entries = DealItem.objects.select_related("variant")
    if lock:
        entries = entries.select_for_update(of=("self",))
    deals = {
        deal.pk: deal
        for deal in deal_query.prefetch_related(Prefetch("items", queryset=entries), "photos")
    }
    if set(deal_quantities) != set(deals):
        missing = Deal.objects.filter(pk__in=set(deal_quantities) - set(deals)).order_by("pk")
        if ended := next((deal for deal in missing if deal.is_active and deal.has_ended), None):
            raise CheckoutError(f"{ended.name} has ended. Remove it from your cart to continue.")
        raise CheckoutError("A bundle deal is no longer available.")
    deal_items = {deal_id: list(deal.items.all()) for deal_id, deal in deals.items()}
    variant_ids = {key[1] for key in quantities if key[1]}
    product_ids = {key[0] for key in quantities}
    for entries in deal_items.values():
        for item in entries:
            variant_ids.add(item.variant_id)
            product_ids.add(item.variant.product_id)
    if lock:
        list(
            Product.objects.select_for_update()
            .filter(pk__in=product_ids)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    variants_query = (
        ProductVariant.objects.filter(pk__in=variant_ids, is_active=True)
        .order_by("pk")
        .select_related("product", "inventory_balance", "weight_purchase_rule")
        .prefetch_related("photos")
    )
    if lock:
        variants_query = variants_query.select_for_update(of=("self",))
    variants = {v.pk: v for v in variants_query}
    if lock:
        list(
            InventoryBalance.objects.select_for_update()
            .filter(variant_key__in=variant_ids)
            .order_by("variant_key")
            .values_list("pk", flat=True)
        )
    visible_product_ids = set(
        Product.objects.visible().filter(pk__in=product_ids).values_list("pk", flat=True)
    )
    lines = []
    inventory_demand = Counter()
    for (product_id, variant_id), quantity in quantities.items():
        if product_id not in visible_product_ids:
            raise CheckoutError("A cart product is no longer available. Please review your cart.")
        variant = variants.get(variant_id)
        if not variant or variant.product_id != product_id:
            raise CheckoutError("A cart option is no longer available.")
        if (
            variant.inventory_unit == ProductVariant.Unit.EACH
            and (product_id, variant_id) in fractional
        ):
            raise CheckoutError(
                f"Enter a whole number of units for {variant.product.name} ({variant.label})."
            )
        stock = variant.available_stock
        required_stock = (
            quantity * Decimal("1000")
            if variant.product.inventory_type == Product.InventoryType.WEIGHT
            else quantity
        )
        inventory_demand[variant_id] += required_stock
        price = variant.selling_price
        regular = variant.regular_price
        line_total = rounded_money(price * quantity)
        if line_total > MAX_ORDER_TOTAL:
            raise CheckoutError("An item total is too large. Please reduce the quantity.")
        photo = variant.primary_photo
        lines.append(
            {
                "product": variant.product,
                "variant": variant,
                "quantity": quantity,
                "stock_demand": required_stock,
                "inventory_unit": variant.inventory_unit,
                "name": (
                    variant.product.name
                    if variant.is_default and variant.label == "Standard"
                    else f"{variant.product.name} ({variant.label})"
                ),
                "sku": variant.sku,
                "description": (variant.description or variant.product.description),
                "regular_price": regular,
                "unit_price": price,
                "stock": (
                    stock / Decimal("1000")
                    if variant.product.inventory_type == Product.InventoryType.WEIGHT
                    else stock
                ),
                "line_total": line_total,
                "image": reverse("public-product-photo", args=[photo.pk]) if photo else "",
            }
        )
    for deal_id, quantity in deal_quantities.items():
        deal = deals.get(deal_id)
        entries = deal_items[deal_id]
        if len(entries) < 2:
            raise CheckoutError(f"{deal.name} is not configured with enough items.")
        available = []
        components = []
        original = Decimal("0.00")
        for item in entries:
            variant = variants.get(item.variant_id)
            if not variant or variant.product_id != item.variant.product_id:
                raise CheckoutError(f"An item in {deal.name} is no longer available.")
            if variant.product_id not in visible_product_ids:
                raise CheckoutError(f"An item in {deal.name} is unavailable.")
            item.variant = variant
            try:
                item.clean()
            except ValidationError as exc:
                raise CheckoutError(f"{deal.name}: {exc.messages[0]}") from exc
            required = item.required_stock_quantity
            if required <= 0:
                raise CheckoutError(f"{deal.name} has an invalid item quantity.")
            can_make = int(variant.available_stock // required)
            available.append(can_make)
            inventory_demand[item.variant_id] += required * quantity
            original_line_total = item.original_line_total
            original += original_line_total
            components.append(
                {
                    "product_id": variant.product_id,
                    "variant_id": item.variant_id,
                    "label": variant.label,
                    "regular_price": str(variant.regular_price),
                    "original": str(original_line_total),
                    "total_quantity": quantity_text(item.quantity * quantity),
                    "sku": variant.sku,
                    "name": variant.product.name,
                    "quantity": str(item.quantity),
                    "unit": item.unit,
                    "inventory_unit": variant.inventory_unit,
                    "canonical_quantity": str(item.canonical_quantity),
                    "required_stock_quantity": str(required),
                }
            )
        available_bundles = min(available, default=0)
        if quantity > available_bundles:
            raise CheckoutError(
                f"Only {quantity_text(available_bundles)} bundles of {deal.name} are available."
            )
        if deal.price_error(original):
            raise CheckoutError(f"The price for {deal.name} is no longer valid.")
        price = deal.price_for(original)
        line_total = rounded_money(price * quantity)
        # Allocate cents by largest remainder so the sum always equals the paid line.
        cents = int(line_total * 100)
        weights = [int(Decimal(c["original"]) * 100) for c in components]
        denominator = sum(weights) or 1
        shares = [divmod(cents * weight, denominator) for weight in weights]
        remaining = cents - sum(base for base, _ in shares)
        ranking = sorted(range(len(shares)), key=lambda i: -shares[i][1])
        extras = set(ranking[:remaining])
        for index, component in enumerate(components):
            component["allocated_total"] = str(
                Decimal(shares[index][0] + (index in extras)).scaleb(-2)
            )
        photo = deal.primary_photo
        lines.append(
            {
                "deal": deal,
                "product": None,
                "variant": None,
                "quantity": quantity,
                "inventory_unit": "each",
                "name": deal.name,
                "sku": "",
                "description": deal.description,
                "regular_price": original,
                "unit_price": price,
                "stock": Decimal(available_bundles),
                "line_total": line_total,
                "image": reverse("deal-photo", args=[photo.pk]) if photo else "",
                "deal_snapshot": {
                    "deal_id": deal.pk,
                    "name": deal.name,
                    "slug": deal.slug,
                    "discount_type": deal.discount_type,
                    "discount_amount": str(original - price),
                    "additional_discounts_allowed": deal.allow_additional_discounts,
                    "original_price": str(original),
                    "final_price": str(price),
                    "quantity": quantity_text(quantity),
                    "components": components,
                },
            }
        )
    for variant_id, required in inventory_demand.items():
        variant = variants[variant_id]
        if required > variant.available_stock:
            label = variant.product.name
            unit = variant.stock_unit
            available_quantity = variant.available_stock
            required_quantity = required
            if unit == "g":
                available_quantity = (available_quantity / Decimal("1000")).normalize()
                required_quantity = (required_quantity / Decimal("1000")).normalize()
                unit = "kg"
            raise CheckoutError(
                f"Your cart requires {quantity_text(required_quantity)} {unit} of "
                f"{label}, but only {quantity_text(available_quantity)} {unit} is available."
            )
    return lines


def coupon_eligible_total(lines):
    """Bundle deals only take a coupon when the admin allows additional discounts on them."""
    return sum(
        (
            line["line_total"]
            for line in lines
            if not line.get("deal") or line["deal"].allow_additional_discounts
        ),
        Decimal("0.00"),
    )


def redeemable_coupon(code, lines, *, user=None, email="", phone="", lock=False):
    """Find a coupon this shopper can use now.

    Placing an order passes lock=True, so orders using the same coupon are counted one at a time.
    """
    code = str(code or "").strip().upper()
    if not code:
        return None
    coupon = None
    if re.fullmatch(r"[A-Z0-9_-]{1,40}", code):
        coupons = Coupon.objects.select_for_update() if lock else Coupon.objects
        coupon = coupons.filter(code=code, is_active=True).first()
    if coupon and coupon.has_ended:
        raise CouponError("This coupon has ended.")
    if not coupon or not coupon.is_live:
        raise UnknownCouponError("This coupon code is not valid or is no longer available.")
    if not coupon_eligible_total(lines):
        raise CouponError("Coupons cannot be used on the deals in your cart.")
    uses = Order.objects.coupon_uses().filter(coupon_snapshot__code=code)
    if coupon.usage_limit and uses.count() >= coupon.usage_limit:
        raise CouponError("This coupon has reached its usage limit.")
    if coupon.customer_limit:
        # Guests have no account, so the same email or phone number means the same customer.
        customer = Q()
        if user and user.is_authenticated:
            customer |= Q(user=user)
        if email:
            customer |= Q(contact__email__iexact=email)
        if phone:
            customer |= Q(contact__phone=phone)
        if customer and uses.filter(customer).count() >= coupon.customer_limit:
            raise CouponError(
                "You have already used this coupon."
                if coupon.customer_limit == 1
                else f"You have already used this coupon {coupon.customer_limit} times, "
                "which is the most allowed."
            )
    return coupon


def policy_totals(
    lines, policy, city="", delivery_method="delivery", *, enforce_rules=True, coupon=None
):
    if not policy or not policy.enabled:
        raise CheckoutError("Checkout is not available right now. Please contact the store.")
    if delivery_method not in ("delivery", "pickup"):
        raise CheckoutError("This delivery option is not available.")
    pickup = delivery_method == "pickup"
    if not pickup and not policy.delivery_enabled:
        raise CheckoutError("Home delivery is not currently available.")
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
    # Minimum order and free delivery use the subtotal before the coupon, so using
    # one never blocks an order or adds a delivery fee.
    coupon_discount = (
        rounded_money(coupon_eligible_total(lines) * coupon.discount_percent / 100)
        if coupon
        else Decimal("0.00")
    )
    discounted = subtotal - coupon_discount
    tax = rounded_money(discounted * policy.tax_rate / 100)
    total = discounted + delivery + tax
    if total > MAX_ORDER_TOTAL:
        raise CheckoutError("The order total is too large. Please reduce the quantities.")
    return {
        "can_place_order": not bool(eligibility_error),
        "error": eligibility_error,
        "subtotal": subtotal,
        "coupon": {
            "code": coupon.code,
            "title": coupon.title,
            "description": coupon.description,
            "percent": quantity_text(coupon.discount_percent),
        }
        if coupon
        else None,
        "coupon_discount": coupon_discount,
        "delivery_fee": delivery,
        "tax": tax,
        "total": total,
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


@transaction.atomic
def restore_cancelled_order_inventory(order, *, actor=None):
    _restore_order_inventory(order, outcome="cancel", actor=actor)


@transaction.atomic
def restore_rejected_order_inventory(order, *, actor=None):
    _restore_order_inventory(order, outcome="reject", actor=actor)


@transaction.atomic
def restore_returned_order_inventory(order, *, actor=None):
    _restore_order_inventory(order, outcome="return", actor=actor)


def _restore_order_inventory(order, *, outcome, actor=None):
    demands = Counter()
    variants = {}
    for item in order.items.select_related("variant__product").all():
        snapshot_components = item.deal_snapshot.get("components", [])
        if snapshot_components:
            for component in snapshot_components:
                variant_id = int(component["variant_id"])
                variant = (
                    ProductVariant.objects.filter(pk=variant_id).select_related("product").first()
                )
                if variant is None:
                    raise CheckoutError(
                        f"Cannot restock {component.get('sku', 'a bundle SKU')} "
                        "because its SKU was removed."
                    )
                required = Decimal(component.get("required_stock_quantity") or "0")
                if required <= 0:
                    required = Decimal(component.get("canonical_quantity", "0"))
                    if variant.product.inventory_type == Product.InventoryType.WEIGHT:
                        required *= Decimal("1000")
                demands[variant_id] += required * item.quantity
                variants[variant_id] = variant
        elif item.variant_id:
            variant = item.variant
            required = item.quantity
            if variant.product.inventory_type == Product.InventoryType.WEIGHT:
                required *= Decimal("1000")
            demands[variant.pk] += required
            variants[variant.pk] = variant
        else:
            raise CheckoutError(
                f"Cannot restock {item.sku or item.name}; its SKU is no longer available."
            )
    # Match checkout's lock order across all products before changing any balances.
    list(
        Product.objects.select_for_update()
        .filter(pk__in={variant.product_id for variant in variants.values()})
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    reason = {"cancel": "Cancellation", "reject": "Rejection", "return": "Returned order"}[outcome]
    for variant_id in sorted(demands):
        record_stock_movement(
            variants[variant_id],
            kind=StockMovement.Kind.RESTOCK,
            amount=demands[variant_id],
            operation_key=f"order:{order.public_id}:{outcome}:{variant_id}",
            reason=f"{reason} restock for {order.number}",
            actor=actor,
        )


def quote_snapshot(lines, totals):
    snapshot = {
        "items": sorted(
            [
                (
                    [
                        "deal",
                        line["deal"].pk,
                        quantity_text(line["quantity"]),
                        str(line["regular_price"]),
                        str(line["unit_price"]),
                        line["deal_snapshot"],
                    ]
                    if line.get("deal")
                    else [
                        "variant",
                        line["product"].pk,
                        line["variant"].pk,
                        quantity_text(line["quantity"]),
                        str(line["unit_price"]),
                    ]
                )
                for line in lines
            ]
        ),
        "totals": {key: str(totals[key]) for key in ("subtotal", "delivery_fee", "tax", "total")},
        "policy_revision": totals["policy_revision"],
        "delivery_method": totals["delivery_method"],
    }
    if coupon := totals["coupon"]:
        snapshot["coupon"] = [coupon["code"], coupon["percent"], str(totals["coupon_discount"])]
    return snapshot


def _validate_payment_policy(policy, payment_method, transaction_id):
    if not policy or (
        (payment_method == "cod" and not policy.cash_on_delivery)
        or (payment_method == "bank_transfer" and not policy.bank_transfer_available)
        or payment_method not in {"cod", "bank_transfer"}
    ):
        raise CheckoutError("The selected payment method is not available.")
    if payment_method == "bank_transfer" and not transaction_id:
        raise CheckoutError("Enter the bank transfer transaction ID before placing your order.")


def _quote_changed_message(lines):
    return (
        "Bundle contents, prices or delivery charges changed. "
        if any(line.get("deal") for line in lines)
        else "Prices or delivery charges changed. "
    ) + "Review the refreshed total before placing your order again."


def order_quote(items, details, accepted_quote=None, *, user=None):
    """Validate current payment rules, stock and pricing without reserving stock."""
    policy = DeliveryPolicy.objects.filter(pk=1, enabled=True).first()
    _validate_payment_policy(
        policy,
        details["payment_method"],
        details.get("payment_transaction_id", ""),
    )
    lines = priced_items(items)
    totals = policy_totals(
        lines,
        policy,
        details["city"],
        details["delivery_method"],
        coupon=redeemable_coupon(
            details.get("coupon_code"),
            lines,
            user=user,
            email=details["email"],
            phone=details["phone"],
        ),
    )
    if accepted_quote is not None and quote_snapshot(lines, totals) != accepted_quote:
        raise QuoteChangedError(_quote_changed_message(lines))
    return policy, lines, totals


@transaction.atomic
def place_order(items, details, user, browser_owner, accepted_quote):
    (quantities, fractional, deal_quantities), transaction_id, fingerprint = (
        cart_payload_and_fingerprint(items, details)
    )
    payment_method = details["payment_method"]
    order, created = Order.objects.get_or_create(
        idempotency_key=details["idempotency_key"],
        defaults={
            "user": user if user.is_authenticated else None,
            "browser_owner": browser_owner,
            "contact": {key: details[key] for key in ("email", "phone", "first_name", "last_name")},
            "address": {
                key: details[key] for key in ("address", "landmark", "city", "postal_code", "notes")
            },
            "billing_address": {
                key: details.get(key, "")
                for key in (
                    "billing_first_name",
                    "billing_last_name",
                    "billing_address",
                    "billing_landmark",
                    "billing_city",
                    "billing_postal_code",
                )
            },
            "payment_method": payment_method,
            "payment_transaction_id": transaction_id,
            "delivery_method": details["delivery_method"],
            "request_fingerprint": fingerprint,
        },
    )
    if not owned_order(order, user, browser_owner):
        raise CheckoutError("This checkout request is unavailable. Please start a new checkout.")
    if not created:
        if order.request_fingerprint == fingerprint:
            return order
        if not deal_quantities:
            # Orders placed before bundles used untagged variant lines.
            quantities_legacy, fractional_legacy, _ = cart_quantities(items)
            variant_lines = sorted(
                [
                    product_id,
                    variant_id,
                    quantity_text(quantity),
                    (product_id, variant_id) in fractional_legacy,
                ]
                for (product_id, variant_id), quantity in quantities_legacy.items()
            )
            details_payload = {
                key: value
                for key, value in details.items()
                if key not in {"idempotency_key", "payment_transaction_id"}
            }
            if payment_method == "bank_transfer":
                details_payload["payment_transaction_id"] = transaction_id
            legacy_fingerprint = hashlib.sha256(
                json.dumps(
                    {"items": variant_lines, "details": details_payload},
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            if order.request_fingerprint == legacy_fingerprint:
                return order
        raise CheckoutError(
            "This checkout was already submitted with different details. Start a new checkout."
        )
    policy = DeliveryPolicy.objects.filter(pk=1, enabled=True).first()
    _validate_payment_policy(policy, payment_method, transaction_id)
    lines = _price_cart(quantities, fractional, deal_quantities, lock=True)
    totals = policy_totals(
        lines,
        policy,
        details["city"],
        details["delivery_method"],
        coupon=redeemable_coupon(
            details.get("coupon_code"),
            lines,
            user=user,
            email=details["email"],
            phone=details["phone"],
            lock=True,
        ),
    )
    if quote_snapshot(lines, totals) != accepted_quote:
        raise QuoteChangedError(_quote_changed_message(lines))
    order.subtotal, order.delivery_fee = totals["subtotal"], totals["delivery_fee"]
    order.tax, order.total = totals["tax"], totals["total"]
    order.coupon_discount = totals["coupon_discount"]
    order.coupon_snapshot = totals["coupon"] or {}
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
        update_fields=[
            "subtotal",
            "coupon_discount",
            "coupon_snapshot",
            "delivery_fee",
            "tax",
            "total",
            "policy_snapshot",
            "status",
        ]
    )
    for line in sorted(
        (line for line in lines if line["variant"] is not None),
        key=lambda line: line["variant"].pk,
    ):
        variant = line["variant"]
        record_stock_movement(
            variant,
            kind=StockMovement.Kind.ORDER,
            amount=-line["stock_demand"],
            operation_key=f"order:{order.public_id}:{variant.pk}",
            reason=f"Order {order.public_id}",
            actor=user if user.is_authenticated else None,
        )
    for line in (line for line in lines if line.get("deal") is not None):
        deal = line["deal"]
        bundles = line["quantity"]
        for item in deal.items.all():
            amount = -(item.required_stock_quantity * bundles)
            record_stock_movement(
                item.variant,
                kind=StockMovement.Kind.ORDER,
                amount=amount,
                operation_key=f"order:{order.public_id}:deal:{deal.pk}:{item.variant.pk}",
                reason=f"Deal order {deal.name} for {order.public_id}",
                actor=user if user.is_authenticated else None,
            )
    OrderItem.objects.bulk_create(
        [
            OrderItem(
                order=order,
                deal_snapshot=line.get("deal_snapshot", {}),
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
    if user.is_authenticated:
        cart = CustomerCart.objects.select_for_update().filter(customer__user=user).first()
        if cart:
            purchased = {priced_item_id(line): line["quantity"] for line in lines}
            remaining = []
            for item in cart.items:
                quantity = Decimal(item["quantity"]) - purchased.get(item["id"], 0)
                if quantity > 0:
                    remaining.append({"id": item["id"], "quantity": quantity_text(quantity)})
            if remaining != cart.items:
                cart.items = remaining
                cart.version += 1
                cart.save(update_fields=("items", "version"))
    record("order_placed", "checkout.order", order.pk, details={"from": "", "to": "placed"})
    order_placed(order)
    return order
