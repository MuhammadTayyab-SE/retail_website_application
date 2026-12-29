import json
import uuid

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from access.customer_auth import customers
from access.customer_phone import (
    LocalPhoneOutbox,
    PhoneVerificationError,
    normalize_phone,
    phone_backend,
    phone_channels,
    send_code,
    verify_code,
)
from access.models import CustomerAuthSettings, CustomerProfile
from catalog.inventory import quantity_text
from catalog.views import storefront_categories
from checkout.forms import CheckoutForm
from checkout.models import DeliveryPolicy, Order
from checkout.receipts import receipt_details, receipt_pdf
from checkout.services import (
    CheckoutError,
    owned_order,
    place_order,
    policy_totals,
    priced_item_id,
    priced_items,
    quote_snapshot,
)

ADDRESS_FIELDS = ("address", "landmark", "city", "postal_code", "notes")
ADDRESS_RECORD_FIELDS = ("first_name", "last_name", "phone", *ADDRESS_FIELDS)
CHECKOUT_DRAFT_FIELDS = (
    "email",
    "first_name",
    "last_name",
    "phone",
    *ADDRESS_FIELDS,
    "delivery_method",
    "address_label",
    "save_address",
)


def checkout_profile(request):
    if request.user.is_authenticated:
        return customers().filter(user=request.user, email_verified_at__isnull=False).first()
    return None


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
    attempt = str(uuid.uuid4())
    policy = DeliveryPolicy.objects.filter(pk=1).first()
    backend = phone_backend()
    channels = phone_channels(CustomerAuthSettings.objects.filter(pk=1).first(), backend)
    initial = {
        "idempotency_key": attempt,
        "delivery_method": "pickup" if policy and not policy.delivery_enabled else "delivery",
        "payment_method": "cod",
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
    form = CheckoutForm(
        policy=policy,
        initial=initial,
    )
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
            "phone_channels": channels,
            "local_phone_outbox": isinstance(backend, LocalPhoneOutbox),
            "checkout_enabled": bool(
                policy
                and policy.enabled
                and policy.cash_on_delivery
                and (policy.delivery_enabled or policy.pickup_enabled)
            ),
            "delivery_radius_km": policy.delivery_radius_km if policy else None,
            "standard_fee": policy.delivery_fee if policy else None,
            "pickup_fee": policy.pickup_fee if policy else None,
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
            getattr(fields[name], "max_length", None) or 16
        ):
            draft[name] = value
    if draft.get("delivery_method") not in ("delivery", "pickup"):
        draft.pop("delivery_method", None)
    selected_address = data.get("selected_address")
    if isinstance(selected_address, str) and len(selected_address) <= 19:
        draft["selected_address"] = selected_address
    request.session["checkout_draft"] = draft
    return JsonResponse({"saved": True})


@never_cache
@require_POST
def checkout_quote(request):
    try:
        data = request_json(request)
        lines = priced_items(data.get("items"))
        policy = DeliveryPolicy.objects.filter(pk=1).first()
        method = str(data.get("delivery_method", "delivery"))
        totals = policy_totals(
            lines, policy, str(data.get("city", "")), method, enforce_rules=False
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
            "tax_rate": policy.tax_rate,
            "quote_token": signing.dumps(quote_snapshot(lines, totals), salt="checkout-quote"),
        }
    )


@never_cache
@require_POST
def checkout_place(request):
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
        values = form.cleaned_data
        checkout_details = {
            key: value
            for key, value in values.items()
            if key not in {"save_address", "address_label"}
        }
        with transaction.atomic():
            order = place_order(
                data.get("items"),
                checkout_details,
                request.user,
                browser_owner(request),
                accepted_quote,
                require_verified_phone=True,
            )
            if profile and values["save_address"] and order.delivery_method == "delivery":
                profile = CustomerProfile.objects.select_for_update().get(pk=profile.pk)
                address = {
                    "label": values["address_label"],
                    **{field: values[field] for field in ADDRESS_RECORD_FIELDS},
                }
                if not profile.addresses.filter(**address).exists():
                    profile.addresses.create(**address, is_default=not profile.addresses.exists())
        request.session.pop("checkout_draft", None)
    except CheckoutError as error:
        return JsonResponse({"error": str(error)}, status=409)
    return JsonResponse(
        {"confirmation_url": reverse("checkout-confirmation", args=[order.public_id])}
    )


@never_cache
@require_POST
@sensitive_variables()
def checkout_phone(request):
    if not settings.DEBUG and not request.is_secure():
        return JsonResponse({"error": "Phone verification requires HTTPS."}, status=400)
    try:
        data = request_json(request)
        phone = normalize_phone(data.get("phone"))
        owner = browser_owner(request)
        if data.get("action") == "send":
            message = send_code(request, owner, phone, data.get("channel"))
            return JsonResponse({"message": message})
        if data.get("action") == "verify" and verify_code(request, owner, phone, data.get("code")):
            return JsonResponse({"message": "Phone number verified."})
        raise PhoneVerificationError("The verification code is invalid or expired.")
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    except (CheckoutError, PhoneVerificationError) as error:
        return JsonResponse({"error": str(error)}, status=400)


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
