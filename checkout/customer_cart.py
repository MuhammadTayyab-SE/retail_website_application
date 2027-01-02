from decimal import Decimal
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods, require_POST

from access.customer_views import account_page, customer_required
from catalog.inventory import quantity_text
from checkout.models import CartTransfer, CustomerCart, Order
from checkout.services import CheckoutError, cart_quantities, priced_item_id, priced_items
from checkout.views import request_json


def cart_items(lines):
    return [
        {"id": priced_item_id(line), "quantity": quantity_text(line["quantity"])} for line in lines
    ]


def add_quantity(items, item):
    quantity = Decimal(item["quantity"])
    selected = {entry["id"]: entry["quantity"] for entry in items}
    quantity += Decimal(selected.get(item["id"], "0"))
    selected[item["id"]] = quantity_text(quantity)
    return [{"id": item_id, "quantity": amount} for item_id, amount in selected.items()]


def available_lines(items):
    if not items:
        return [], False
    try:
        return priced_items(items), False
    except CheckoutError:
        lines = []
        for item in items:
            try:
                lines = priced_items([*cart_items(lines), item])
            except CheckoutError:
                continue
        return lines, True


def cart_response(cart, *, issues=(), error="", status=200):
    lines, unavailable = available_lines(cart.items)
    items = []
    for line in lines:
        regular = int(line["regular_price"] * 100)
        current = int(line["unit_price"] * 100)
        deal = line.get("deal")
        items.append(
            [
                priced_item_id(line),
                {
                    "name": line["name"],
                    "description": line["description"],
                    "image": line["image"],
                    "components": deal.contents if deal else "",
                    "unit": line["inventory_unit"],
                    "price": regular,
                    "salePrice": current if current < regular else None,
                    "quantity": float(line["quantity"]),
                    "stock": float(line["stock"]),
                },
            ]
        )
    notices = list(issues)
    if unavailable:
        notices.append("Some saved items are no longer available.")
    return JsonResponse(
        {"items": items, "version": cart.version, "issues": notices, "error": error},
        status=status,
    )


def save_cart(cart, items):
    if items != cart.items:
        cart.items = items
        cart.version += 1
        cart.save(update_fields=("items", "version"))


def add_to_cart(cart, additions):
    previous, unavailable = available_lines(cart.items)
    accepted = cart_items(previous)
    additions = list(additions)
    if not additions:
        return [], unavailable
    try:
        candidate = accepted
        for item in additions:
            cart_quantities([item])
            candidate = add_quantity(candidate, item)
        replacement = priced_items(candidate)
    except CheckoutError:
        replacement = None
    if replacement is not None:
        save_cart(cart, cart_items(replacement))
        return [""] * len(additions), unavailable
    results = []
    # A bad line must not prevent other saved items from being added.
    for item in additions:
        try:
            cart_quantities([item])
            candidate = add_quantity(accepted, item)
            lines = priced_items(candidate)
        except CheckoutError as error:
            results.append(str(error))
        else:
            accepted = cart_items(lines)
            results.append("")
    save_cart(cart, accepted)
    return results, unavailable


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def owned_cart(request, profile):
    if request.method == "GET":
        cart = CustomerCart.objects.filter(customer=profile).first() or CustomerCart(
            customer=profile
        )
        return cart_response(cart)
    try:
        data = request_json(request)
        requested = data.get("items")
        if not isinstance(requested, list) or len(requested) > 100:
            raise CheckoutError("Your cart is too large. Remove some items and try again.")
        with transaction.atomic():
            cart, _ = CustomerCart.objects.select_for_update().get_or_create(customer=profile)
            if data.get("transfer"):
                try:
                    token = UUID(data["transfer"])
                except (ValueError, TypeError, AttributeError):
                    raise CheckoutError("The browser cart could not be transferred.") from None
                _, created = CartTransfer.objects.get_or_create(cart=cart, token=token)
                issues = []
                if created:
                    results, unavailable = add_to_cart(cart, requested)
                    issues.extend(message for message in results if message)
                    if unavailable:
                        issues.append("Some saved items are no longer available.")
                return cart_response(cart, issues=dict.fromkeys(issues))
            if type(data.get("version")) is not int or data["version"] != cart.version:
                return cart_response(
                    cart,
                    error="Your cart changed elsewhere. Review the updated items and try again.",
                    status=409,
                )
            try:
                items = cart_items(priced_items(requested)) if requested else []
            except CheckoutError as error:
                return cart_response(cart, error=str(error), status=409)
            save_cart(cart, items)
            return cart_response(cart)
    except CheckoutError as error:
        return JsonResponse({"error": str(error)}, status=400)


@account_page
@require_POST
@customer_required
def buy_again(request, profile, public_id, item_id=None):
    order = get_object_or_404(Order, public_id=public_id, user_id=profile.user_id)
    lines = order.items.select_related("variant")
    if item_id:
        lines = [get_object_or_404(lines, pk=item_id)]
    requested = []
    for item in lines:
        deal_id = item.deal_snapshot.get("deal_id")
        if deal_id:
            item_key = f"deal-{deal_id}"
        elif (
            item.product_id
            and item.variant_id
            and item.variant.sku == item.sku
            and item.variant.inventory_unit == (item.inventory_unit or "each")
        ):
            item_key = f"live-{item.product_id}:{item.variant_id}"
        else:
            messages.warning(
                request, f"{item.name} could not be added. Its original option is unavailable."
            )
            continue
        requested.append((item, {"id": item_key, "quantity": quantity_text(item.quantity)}))
    added = {}
    if requested:
        with transaction.atomic():
            cart, _ = CustomerCart.objects.select_for_update().get_or_create(customer=profile)
            results, unavailable = add_to_cart(cart, (line for _, line in requested))
        if unavailable:
            messages.warning(request, "Some items already in your cart are no longer available.")
        for (item, line), error in zip(requested, results, strict=True):
            if error:
                messages.warning(request, f"{item.name} could not be added. {error}")
            else:
                added[line["id"]] = item
    if not added:
        return redirect("customer:order-detail", public_id=public_id)
    has_other_items = False
    for line in available_lines(cart.items)[0]:
        item = added.get(priced_item_id(line))
        if not item or line["quantity"] != item.quantity:
            has_other_items = True
        if item and line["unit_price"] != item.unit_price:
            messages.info(
                request,
                f"The price of {item.name} has changed from PKR {item.unit_price:.2f} "
                f"to PKR {line['unit_price']:.2f}.",
            )
    if has_other_items:
        messages.info(
            request,
            "Your cart already had items in it. Check the items and quantities before you order.",
        )
    return redirect("checkout")
