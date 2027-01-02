import json
import uuid
from contextlib import contextmanager
from decimal import Decimal

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from access.customer_auth import (
    allowed_attempt,
    count_visitor_attempt,
    customers,
    too_many_attempts,
)
from access.models import CustomerProfile
from access.phone_fields import PhoneNumberField
from catalog.inventory import quantity_text
from catalog.pricing import rounded_money
from catalog.views import storefront_categories
from checkout.forms import CheckoutForm
from checkout.models import DeliveryPolicy, Order
from checkout.receipts import receipt_details, receipt_pdf
from checkout.services import (
    CheckoutError,
    CouponError,
    QuoteChangedError,
    UnknownCouponError,
    cart_payload_and_fingerprint,
    normalized_cart_items,
    order_quote,
    owned_order,
    place_order,
    policy_totals,
    priced_item_id,
    priced_items,
    quote_snapshot,
    redeemable_coupon,
)

ADDRESS_FIELDS = ("address", "landmark", "city", "postal_code", "notes")
ADDRESS_RECORD_FIELDS = ("first_name", "last_name", "phone", *ADDRESS_FIELDS)
CHECKOUT_DRAFT_FIELDS = (
    "email",
    "first_name",
    "last_name",
    "phone",
    "phone_region",
    *ADDRESS_FIELDS,
    "delivery_method",
    "payment_method",
    "address_label",
    "save_address",
    "coupon_code",
)


def checkout_profile(request):
    if request.user.is_authenticated:
        return customers().filter(user=request.user, email_verified_at__isnull=False).first()
    return None


def order_details(values):
    """Leave out the address-book choices, which are not part of the order itself."""
    details = {
        key: value for key, value in values.items() if key not in {"save_address", "address_label"}
    }
    # Orders without a coupon keep the fingerprint they had before coupons existed.
    if not details.get("coupon_code"):
        details.pop("coupon_code", None)
    return details


def browser_owner(request):
    if "checkout_owner" not in request.session:
        request.session["checkout_owner"] = str(uuid.uuid4())
    return request.session["checkout_owner"]


def request_json(request):
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeError):
        raise CheckoutError("The checkout request is not valid JSON.") from None
    if not isinstance(data, dict):
        raise CheckoutError("The checkout request is invalid.")
    return data


@never_cache
@require_GET
def checkout_page(request):
    browser_owner(request)
    review = request.session.get("checkout_review")
    if isinstance(review, dict) and review.get("placed_order_id"):
        # Order already placed: clear stale draft so back-navigation cannot reuse it.
        request.session.pop("checkout_review", None)
        review = None
    attempt = str(uuid.uuid4())
    policy = DeliveryPolicy.objects.filter(pk=1).first()
    initial_payment = (
        "bank_transfer"
        if policy and not policy.cash_on_delivery and policy.bank_transfer_available
        else "cod"
    )
    initial = {
        "idempotency_key": attempt,
        "delivery_method": "pickup" if policy and not policy.delivery_enabled else "delivery",
        "payment_method": initial_payment,
        "email": request.user.email if request.user.is_authenticated else "",
    }
    profile = checkout_profile(request)
    saved_addresses = []
    selected_address = ""
    draft = request.session.get("checkout_draft", {})
    if profile:
        initial.update(
            email=profile.email,
            phone=profile.phone,
            first_name=profile.user.first_name,
            last_name=profile.user.last_name,
        )
        saved_addresses = [
            {
                "id": str(address.pk),
                "label": address.label,
                "is_default": address.is_default,
                **{field: getattr(address, field) for field in ADDRESS_RECORD_FIELDS},
            }
            for address in profile.addresses.all()
        ]
        requested_address = request.GET.get("address")
        if requested_address is None:
            requested_address = draft.get("selected_address")
        address = next(
            (address for address in saved_addresses if address["id"] == requested_address),
            None,
        )
        if not address and requested_address != "":
            address = next((address for address in saved_addresses if address["is_default"]), None)
        if address:
            selected_address = address["id"]
            initial.update({field: address[field] for field in ADDRESS_FIELDS})
            if not initial["phone"] and address["phone"]:
                initial["phone"] = address["phone"]
    if isinstance(review, dict):
        # Returning from the review step restores everything that was submitted for review.
        # Edits saved after that review are newer, so the autosaved draft still wins.
        initial.update(
            {
                key: value
                for key, value in (review.get("details") or {}).items()
                if key in CheckoutForm.base_fields
            }
        )
    initial.update({field: draft[field] for field in CHECKOUT_DRAFT_FIELDS if field in draft})
    explicitly_chosen = next(
        (address for address in saved_addresses if address["id"] == request.GET.get("address")),
        None,
    )
    if explicitly_chosen:
        selected_fields = {field: explicitly_chosen[field] for field in ADDRESS_FIELDS}
        initial.update(selected_fields)
        draft = {**draft, **selected_fields, "selected_address": selected_address}
        request.session["checkout_draft"] = draft
    if policy and (
        (initial["delivery_method"] == "delivery" and not policy.delivery_enabled)
        or (initial["delivery_method"] == "pickup" and not policy.pickup_enabled)
    ):
        initial["delivery_method"] = "delivery" if policy.delivery_enabled else "pickup"
    if policy and not (
        policy.bank_transfer_available
        if initial.get("payment_method") == "bank_transfer"
        else policy.cash_on_delivery
    ):
        initial["payment_method"] = initial_payment
    form_initial = initial.copy()
    if initial.get("phone_region"):
        form_initial["phone"] = (initial.get("phone"), initial["phone_region"])
    form = CheckoutForm(policy=policy, initial=form_initial)
    return render(
        request,
        "catalog/checkout/page.html",
        {
            "form": form,
            "checkout_customer": profile,
            "saved_addresses": saved_addresses,
            "selected_address": selected_address,
            "draft_fields": {
                field: initial[field]
                for field in CHECKOUT_DRAFT_FIELDS
                if field in draft and field in initial
            },
            "checkout_enabled": bool(
                policy
                and policy.enabled
                and (policy.cash_on_delivery or policy.bank_transfer_available)
                and (policy.delivery_enabled or policy.pickup_enabled)
            ),
            "delivery_radius_km": policy.delivery_radius_km if policy else None,
            "standard_fee": policy.delivery_fee if policy else None,
            "pickup_fee": policy.pickup_fee if policy else None,
            "bank_details": {
                "bank_name": policy.bank_name,
                "account_title": policy.bank_account_title,
                "account_number": policy.bank_account_number,
                "iban": policy.bank_iban,
                "instructions": policy.bank_instructions,
            }
            if policy and policy.bank_transfer_available
            else None,
            "homepage_categories": [
                entry for entry in storefront_categories() if entry["category"].parent_id is None
            ],
        },
    )


@never_cache
@require_POST
def checkout_draft(request):
    try:
        data = request_json(request)
    except CheckoutError as error:
        return JsonResponse({"error": str(error)}, status=400)
    fields = CheckoutForm.base_fields
    draft = {}
    for name in CHECKOUT_DRAFT_FIELDS:
        value = data.get(name)
        if name == "save_address" and isinstance(value, bool):
            draft[name] = value
        elif isinstance(value, str) and len(value) <= (
            getattr(fields.get(name), "max_length", None) or 16
        ):
            draft[name] = value
    if draft.get("delivery_method") not in ("delivery", "pickup"):
        draft.pop("delivery_method", None)
    if draft.get("payment_method") not in ("cod", "bank_transfer"):
        draft.pop("payment_method", None)
    selected_address = data.get("selected_address")
    if isinstance(selected_address, str) and len(selected_address) <= 19:
        draft["selected_address"] = selected_address
    request.session["checkout_draft"] = draft
    return JsonResponse({"saved": True})


@contextmanager
def limited_coupon_guesses(request, code):
    """Let one visitor try 20 unknown coupon codes in 15 minutes."""
    if code and too_many_attempts(request, "coupon-guess", 20):
        raise CouponError("Too many coupon codes tried. Wait 15 minutes, then try again.")
    try:
        yield
    except UnknownCouponError:
        count_visitor_attempt(request, "coupon-guess", 20)
        raise


def quoted_phone(data):
    """The phone number as orders store it, or blank while the shopper is still typing it."""
    try:
        return PhoneNumberField().clean((str(data.get("phone") or ""), data.get("phone_region")))
    except (ValidationError, TypeError):
        return ""


@never_cache
@require_POST
def checkout_quote(request):
    if not count_visitor_attempt(request, "checkout-quote", 600):
        return JsonResponse({"error": "Too many requests. Try again in 15 minutes."}, status=429)
    try:
        data = request_json(request)
        lines = priced_items(data.get("items"))
        policy = DeliveryPolicy.objects.filter(pk=1).first()
        method = str(data.get("delivery_method", "delivery"))
        coupon, coupon_error = None, ""
        try:
            with limited_coupon_guesses(request, data.get("coupon_code")):
                coupon = redeemable_coupon(
                    data.get("coupon_code"),
                    lines,
                    user=request.user,
                    email=str(data.get("email") or "").strip(),
                    phone=quoted_phone(data),
                )
        except CouponError as error:
            # The rest of the order is still valid, so quote it without the coupon.
            coupon_error = str(error)
        totals = policy_totals(
            lines,
            policy,
            str(data.get("city", "")),
            method,
            enforce_rules=False,
            coupon=coupon,
        )
    except CheckoutError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse(
        {
            "items": [
                {
                    "id": priced_item_id(line),
                    "components": line["deal"].contents if line.get("deal") else "",
                    "stock": quantity_text(line["stock"]),
                    "quantity": quantity_text(line["quantity"]),
                    "unit": line["inventory_unit"],
                    **{
                        key: line[key]
                        for key in (
                            "name",
                            "regular_price",
                            "unit_price",
                            "line_total",
                            "image",
                        )
                    },
                }
                for line in lines
            ],
            **totals,
            "coupon_error": coupon_error,
            "tax_rate": policy.tax_rate,
            "quote_token": signing.dumps(quote_snapshot(lines, totals), salt="checkout-quote"),
        }
    )


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_variables()
def checkout_review(request):
    if request.method == "POST":
        return prepare_review(request)
    return render_review(request)


@sensitive_variables()
def prepare_review(request):
    try:
        data = request_json(request)
        details = data.get("details")
        if not isinstance(details, dict):
            raise CheckoutError("Enter your contact and delivery details.")
        policy = DeliveryPolicy.objects.filter(pk=1).first()
        profile = checkout_profile(request) if details.get("save_address") else None
        form = CheckoutForm(details, policy=policy, customer=profile)
        if not form.is_valid():
            return JsonResponse(
                {
                    "error": "Please correct the highlighted fields.",
                    "fields": form.errors.get_json_data(),
                },
                status=400,
            )
        try:
            accepted_quote = signing.loads(
                data.get("quote_token", ""), salt="checkout-quote", max_age=900
            )
        except (signing.BadSignature, TypeError):
            raise CheckoutError(
                "Your price quote has expired. Refresh the order summary and try again."
            ) from None
        items = data.get("items")
        try:
            with limited_coupon_guesses(request, form.cleaned_data["coupon_code"]):
                _, lines, totals = order_quote(
                    items, form.cleaned_data, accepted_quote, user=request.user
                )
        except CheckoutError:
            # Preserve idempotent replay when the original order already exists.
            _, _, fingerprint = cart_payload_and_fingerprint(
                items, order_details(form.cleaned_data)
            )
            existing = Order.objects.filter(
                idempotency_key=form.cleaned_data["idempotency_key"],
                request_fingerprint=fingerprint,
            ).first()
            if existing and owned_order(existing, request.user, browser_owner(request)):
                request.session["checkout_review"] = {"placed_order_id": str(existing.public_id)}
                return JsonResponse({"review_url": reverse("checkout-review")})
            raise
    except CheckoutError as error:
        return JsonResponse({"error": str(error)}, status=409)
    request.session["checkout_review"] = {
        "items": normalized_cart_items(items),
        "details": {
            key: str(value) if key == "idempotency_key" else value
            for key, value in form.cleaned_data.items()
        },
        "quote": quote_snapshot(lines, totals),
    }
    return JsonResponse({"review_url": reverse("checkout-review")})


@sensitive_variables()
def render_review(request):
    draft = request.session.get("checkout_review")
    if isinstance(draft, dict) and draft.get("placed_order_id"):
        try:
            placed_id = uuid.UUID(str(draft["placed_order_id"]))
        except (ValueError, TypeError, AttributeError):
            request.session.pop("checkout_review", None)
            return redirect("checkout")
        return redirect("checkout-confirmation", public_id=placed_id)
    if not isinstance(draft, dict) or not {"items", "details", "quote"} <= set(draft):
        return redirect("checkout")
    browser_owner(request)
    policy = DeliveryPolicy.objects.filter(pk=1).first()
    form = CheckoutForm(draft["details"], policy=policy)
    context = {"review_error": ""}
    try:
        if not form.is_valid():
            first_error = next(iter(form.errors.values()))[0]
            raise CheckoutError(str(first_error))
        _, lines, totals = order_quote(draft["items"], form.cleaned_data, user=request.user)
    except CheckoutError as error:
        context["review_error"] = str(error)
        return render(request, "catalog/checkout/review.html", context)
    snapshot = quote_snapshot(lines, totals)
    quote_updated = snapshot != draft.get("quote")
    if quote_updated:
        draft["quote"] = snapshot
        request.session["checkout_review"] = draft
    gross_total = Decimal("0.00")
    for line in lines:
        line.setdefault("deal", None)
        line.setdefault("deal_snapshot", {})
        line["quantity_label"] = (
            f"{quantity_text(line['quantity'])} kg"
            if line["inventory_unit"] == "kg"
            else f"{quantity_text(line['quantity'])} each"
        )
        line["line_gross"] = rounded_money(line["regular_price"] * line["quantity"])
        gross_total += line["line_gross"]
        line["line_discount"] = line["line_gross"] - line["line_total"]
    item_discount = gross_total - totals["subtotal"]
    delivery_method = form.cleaned_data["delivery_method"]
    payment_method = form.cleaned_data["payment_method"]
    is_pickup = delivery_method == "pickup"
    payment_label = (
        "Bank Transfer"
        if payment_method == "bank_transfer"
        else "Cash on Pickup (COD)"
        if is_pickup
        else "Cash on Delivery (COD)"
    )
    item_count = sum(
        1 if line["inventory_unit"] == "kg" else int(line["quantity"]) for line in lines
    )
    context.update(
        {
            "details": form.cleaned_data,
            "review_lines": lines,
            "totals": totals,
            "gross_total": gross_total,
            "item_discount": item_discount,
            "item_count": item_count,
            "delivery_label": "Store Pickup" if is_pickup else "Standard Home Delivery",
            "payment_label": payment_label,
            "transaction_id": form.cleaned_data.get("payment_transaction_id", ""),
            "is_pickup": is_pickup,
            "quote_updated": quote_updated,
            "review_items": draft["items"],
            "review_items_json": json.dumps(draft["items"]),
        }
    )
    return render(request, "catalog/checkout/review.html", context)


@never_cache
@require_POST
@sensitive_variables()
def checkout_place(request):
    try:
        data = request_json(request)
        missing_agreements = [
            name for name in ("accept_terms", "accept_returns") if data.get(name) is not True
        ]
        if missing_agreements:
            fields = {
                "accept_terms": [
                    {
                        "message": "Agree to the Terms & Conditions before placing your order.",
                        "code": "required",
                    }
                ]
                if "accept_terms" in missing_agreements
                else [],
                "accept_returns": [
                    {
                        "message": "Agree to the Return Policy before placing your order.",
                        "code": "required",
                    }
                ]
                if "accept_returns" in missing_agreements
                else [],
            }
            return JsonResponse(
                {
                    "error": (
                        "Please agree to the Terms & Conditions and Return Policy "
                        "before placing your order."
                    ),
                    "fields": {key: value for key, value in fields.items() if value},
                },
                status=400,
            )
        draft = request.session.get("checkout_review")
        if isinstance(draft, dict) and draft.get("placed_order_id"):
            try:
                placed_id = uuid.UUID(str(draft["placed_order_id"]))
            except (ValueError, TypeError, AttributeError):
                raise CheckoutError(
                    "Complete checkout and review your order before placing it."
                ) from None
            return JsonResponse(
                {"confirmation_url": reverse("checkout-confirmation", args=[placed_id])}
            )
        if not isinstance(draft, dict) or not {"items", "details", "quote"} <= set(draft):
            raise CheckoutError("Complete checkout and review your order before placing it.")
        policy = DeliveryPolicy.objects.filter(pk=1).first()
        profile = checkout_profile(request) if draft["details"].get("save_address") else None
        form = CheckoutForm(draft["details"], policy=policy, customer=profile)
        if not form.is_valid():
            return JsonResponse(
                {
                    "error": "Please correct the highlighted fields.",
                    "fields": form.errors.get_json_data(),
                },
                status=400,
            )
        values = form.cleaned_data
        if not allowed_attempt(
            request, "place-order", values["phone"], subject_limit=10, ip_limit=60
        ):
            return JsonResponse(
                {"error": "Too many orders in a short time. Try again in 15 minutes."}, status=429
            )
        with transaction.atomic():
            order = place_order(
                draft["items"],
                order_details(values),
                request.user,
                browser_owner(request),
                draft["quote"],
            )
            if profile and values["save_address"] and order.delivery_method == "delivery":
                profile = CustomerProfile.objects.select_for_update().get(pk=profile.pk)
                address = {
                    "label": values["address_label"],
                    **{field: values[field] for field in ADDRESS_RECORD_FIELDS},
                }
                if not profile.addresses.filter(**address).exists():
                    profile.addresses.create(**address, is_default=not profile.addresses.exists())
    except QuoteChangedError as error:
        # Loading the review again prices the cart afresh and shows the new total.
        return JsonResponse(
            {"error": str(error), "review_url": reverse("checkout-review")}, status=409
        )
    except CheckoutError as error:
        return JsonResponse({"error": str(error)}, status=409)
    confirmation_url = reverse("checkout-confirmation", args=[order.public_id])
    request.session["checkout_review"] = {"placed_order_id": str(order.public_id)}
    request.session.pop("checkout_draft", None)
    return JsonResponse({"confirmation_url": confirmation_url})


def owned_order_or_404(request, public_id):
    order = get_object_or_404(Order.objects.prefetch_related("items"), public_id=public_id)
    if not owned_order(order, request.user, request.session.get("checkout_owner")):
        raise Http404
    return order


@never_cache
@require_GET
def confirmation(request, public_id):
    order = owned_order_or_404(request, public_id)
    return render(
        request,
        "catalog/checkout/confirmation.html",
        {"order": order, "receipt": receipt_details(order)},
    )


@never_cache
@require_GET
def download_receipt(request, public_id):
    order = owned_order_or_404(request, public_id)
    return FileResponse(
        receipt_pdf(order),
        as_attachment=True,
        filename=f"{order.number}-receipt.pdf",
        content_type="application/pdf",
    )
