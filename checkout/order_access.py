import re
from datetime import timedelta
from uuid import UUID

from django import forms
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from access.audit import record
from access.customer_auth import (
    allowed_attempt,
    customers,
    email_key,
    email_ready,
    normalize_email,
    send_customer_email,
)
from access.customer_forms import CustomerEmailForm
from access.customer_phone import normalize_phone
from access.customer_views import account_form, account_page, customer_required
from checkout.customer_orders import order_status_label, order_timeline
from checkout.models import Order, OrderAccessChallenge

ORDER_ACCESS_SALT = "guest-order-access"
ORDER_ACCESS_SECONDS = 20 * 60
NOTICE = "If the order is eligible, we’ll send a confirmation link to its contact email."
INVALID = "This order confirmation link is invalid or expired. Request a new link to continue."


class OrderReferenceForm(forms.Form):
    reference = forms.CharField(
        label="Order reference",
        max_length=16,
        widget=forms.TextInput(attrs={"placeholder": "SHR-", "autocapitalize": "characters"}),
    )

    def clean_reference(self):
        reference = self.cleaned_data["reference"].upper()
        if not re.fullmatch(r"SHR-[0-9A-F]{12}", reference):
            raise forms.ValidationError("Enter the order reference shown on your receipt.")
        return reference


class TrackOrderForm(OrderReferenceForm, CustomerEmailForm):
    field_order = ("reference", "email")


def order_contact_email(order):
    email = order.contact.get("email")
    return normalize_email(email) if isinstance(email, str) else ""


def eligible_claim(order, profile):
    if not profile or not profile.email_verified_at or order_contact_email(order) != profile.email:
        return False
    phone = order.contact.get("phone")
    if not phone:
        return True
    try:
        return bool(profile.phone_verified_at and profile.phone == normalize_phone(phone))
    except ValidationError:
        return False


def queue_order_access(request, reference, email, *, claimant=None):
    if not allowed_attempt(
        request, "guest-order-access", reference, subject_limit=5, ip_limit=30, minutes=60
    ) or not allowed_attempt(
        request, "guest-order-contact", email, subject_limit=8, ip_limit=30, minutes=60
    ):
        return
    prefix = reference.removeprefix("SHR-")
    matches = Order.objects.filter(
        user__isnull=True,
        public_id__range=(UUID(hex=prefix + "0" * 20), UUID(hex=prefix + "f" * 20)),
    )
    eligible = [
        order
        for order in matches[:5]
        if order_contact_email(order) == email and (not claimant or eligible_claim(order, claimant))
    ]
    if len(eligible) == 1:
        OrderAccessChallenge.objects.create(
            order=eligible[0],
            claimant=claimant,
            contact_key=email_key(email),
            expires_at=timezone.now() + timedelta(seconds=ORDER_ACCESS_SECONDS),
        )


@account_page
@require_http_methods(["GET", "POST"])
def track_order(request):
    tracked = request.session.get("verified_guest_order")
    if (
        request.method == "GET"
        and not request.GET.get("new")
        and tracked
        and tracked["expires"] > timezone.now().timestamp()
    ):
        order = Order.objects.filter(public_id=tracked["order"], user__isnull=True).first()
        if order and email_key(order_contact_email(order)) == tracked["contact"]:
            return render(
                request,
                "catalog/storefront/track_order.html",
                {
                    "page_title": "Track My Order",
                    "tracked_order": order,
                    "order_status": order_status_label(order),
                    "timeline": order_timeline(order),
                },
            )
    form = TrackOrderForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid() and email_ready():
        request.session.pop("verified_guest_order", None)
        queue_order_access(request, form.cleaned_data["reference"], form.cleaned_data["email"])
        messages.info(request, NOTICE)
        return redirect("track-order")
    return render(
        request,
        "catalog/storefront/track_order.html",
        {
            "page_title": "Track My Order",
            "form": form if email_ready() else None,
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def claim_order(request, profile):
    title = "Claim a previous order"
    if not email_ready():
        return account_form(
            request,
            title,
            notice="Order confirmation email is unavailable.",
            account_navigation=True,
        )
    form = OrderReferenceForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        queue_order_access(request, form.cleaned_data["reference"], profile.email, claimant=profile)
        messages.info(request, NOTICE)
        return redirect("customer:claim-order")
    return account_form(
        request,
        title,
        "Send confirmation link",
        form,
        account_navigation=True,
        notice=(
            "Enter the reference on your receipt. The order email must match your verified "
            "account email. If the receipt has a phone number, verify that same number on "
            "your account. The store can help if the details differ."
        ),
    )


def valid_order_challenge(challenge, order):
    return (
        order.user_id is None
        and challenge.sent_at
        and not challenge.consumed_at
        and challenge.expires_at > timezone.now()
        and email_key(order_contact_email(order)) == challenge.contact_key
    )


def order_claimant(request, challenge, *, lock=False):
    profiles = customers().filter(
        pk=challenge.claimant_id, user=request.user, email_verified_at__isnull=False
    )
    return (profiles.select_for_update(of=("self",)) if lock else profiles).first()


@account_page
@require_http_methods(["GET", "POST"])
def confirm_order_access(request, token):
    title = "Confirm order access"
    try:
        pk = UUID(signing.loads(token, salt=ORDER_ACCESS_SALT, max_age=ORDER_ACCESS_SECONDS))
    except (signing.BadSignature, ValueError, TypeError):
        return account_form(request, title, notice=INVALID)
    if request.method == "GET":
        challenge = OrderAccessChallenge.objects.select_related("order").filter(pk=pk).first()
        if not challenge or not valid_order_challenge(challenge, challenge.order):
            return account_form(request, title, notice=INVALID)
        if challenge.claimant_id:
            if not request.user.is_authenticated:
                return redirect_to_login(request.path, reverse("customer:login"))
            if not eligible_claim(challenge.order, order_claimant(request, challenge)):
                return account_form(request, title, notice=INVALID)
            return account_form(
                request,
                "Confirm guest order claim",
                "Add order to My Orders",
                confirm=True,
                account_navigation=True,
            )
        return account_form(request, title, "Confirm order access", confirm=True)

    with transaction.atomic():
        challenge = OrderAccessChallenge.objects.select_for_update().filter(pk=pk).first()
        if not challenge:
            return account_form(request, title, notice=INVALID)
        order = Order.objects.select_for_update().get(pk=challenge.order_id)
        if challenge.claimant_id:
            if not request.user.is_authenticated:
                return redirect_to_login(request.path, reverse("customer:login"))
            profile = order_claimant(request, challenge, lock=True)
            if profile and challenge.consumed_at and order.user_id == profile.user_id:
                return redirect("customer:order-detail", public_id=order.public_id)
            if not profile or not eligible_claim(order, profile):
                return account_form(request, title, notice=INVALID)
        if not valid_order_challenge(challenge, order):
            return account_form(request, title, notice=INVALID)
        challenge.consumed_at = timezone.now()
        challenge.save(update_fields=("consumed_at",))
        if challenge.claimant_id:
            order.user = profile.user
            order.save(update_fields=("user",))
            record(
                "customer_claimed_order",
                "checkout.order",
                order.pk,
                details={"customer": profile.pk, "method": "verified_order_email"},
                request=request,
            )
            messages.success(request, "The guest order is now in My Orders.")
            return redirect("customer:order-detail", public_id=order.public_id)
        request.session.cycle_key()
        request.session["verified_guest_order"] = {
            "order": str(order.public_id),
            "contact": challenge.contact_key,
            "expires": (timezone.now() + timedelta(seconds=ORDER_ACCESS_SECONDS)).timestamp(),
        }
    return redirect("track-order")


def deliver_order_access_email():
    with transaction.atomic():
        now = timezone.now()
        challenge = (
            OrderAccessChallenge.objects.select_for_update(skip_locked=True)
            .filter(sent_at__isnull=True, attempts__lt=5, available_at__lte=now, expires_at__gt=now)
            .order_by("available_at", "pk")
            .first()
        )
        if not challenge:
            return False
        order = challenge.order
        email = order_contact_email(order)
        if order.user_id or not email or email_key(email) != challenge.contact_key:
            challenge.delete()
            return True
        token = signing.dumps(str(challenge.pk), salt=ORDER_ACCESS_SALT)
        if send_customer_email(
            None,
            email,
            "Confirm access to your order",
            path=reverse("confirm-order-access", args=[token]),
            link_window="20 minutes",
        ):
            challenge.sent_at = timezone.now()
            challenge.save(update_fields=("sent_at",))
        else:
            challenge.attempts += 1
            challenge.available_at = now + timedelta(minutes=2**challenge.attempts)
            challenge.save(update_fields=("attempts", "available_at"))
    return True
