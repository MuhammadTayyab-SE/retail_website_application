from uuid import uuid4

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from access.audit import record
from access.customer_auth import (
    allowed_attempt,
    customers,
    email_change_matches,
    email_ready,
    google_available,
    queue_email_change,
)
from access.customer_forms import (
    CustomerAddressForm,
    CustomerNameForm,
    CustomerPhoneForm,
    CustomerSignInForm,
)
from access.customer_phone import (
    PhoneVerificationError,
    consume_checkout_phone,
    phone_backend,
    phone_channels,
    send_code,
    verify_code,
)
from access.customer_views import account_form, account_page, customer_required
from access.models import CustomerAuthSettings, CustomerProfile


def workspace(request, title, **context):
    return render(
        request,
        "catalog/storefront/account_workspace.html",
        {
            "page_title": title,
            "account_navigation": True,
            **context,
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def profile_details(request, profile):
    form = CustomerNameForm(
        request.POST if request.method == "POST" else None, instance=profile.user
    )
    if request.method == "POST" and form.is_valid():
        profile.user.first_name = form.cleaned_data["first_name"]
        profile.user.last_name = form.cleaned_data["last_name"]
        profile.user.save(update_fields=("first_name", "last_name"))
        messages.success(request, "Your personal information was saved.")
        return redirect("customer:profile")
    return workspace(
        request, "Personal information", profile=profile, form=form, action="Save name"
    )


@account_page
@require_GET
@customer_required
def security(request, profile):
    return workspace(
        request,
        "Security",
        security_profile=profile,
        google_linked=hasattr(profile, "google_identity"),
        google_available=google_available(),
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
@sensitive_variables()
def phone_change(request, profile):
    configuration = CustomerAuthSettings.objects.filter(pk=1).first()
    channels = phone_channels(configuration, phone_backend())
    form = CustomerPhoneForm(
        request.POST if request.method == "POST" else None,
        initial={"phone": profile.phone},
    )
    form.fields["channel"].choices = [(channel, channel.label) for channel in channels]
    if request.method == "POST" and form.is_valid():
        phone = form.cleaned_data["phone"]
        owner = f"profile:{request.session.session_key}"
        if request.POST.get("action") == "send":
            try:
                send_code(request, owner, phone, form.cleaned_data["channel"])
                messages.info(request, "Verification code sent.")
            except PhoneVerificationError as problem:
                form.add_error(None, str(problem))
        else:
            with transaction.atomic():
                if verify_code(request, owner, phone, form.cleaned_data["code"]):
                    consume_checkout_phone(owner, request.user, phone)
                    CustomerProfile.objects.filter(pk=profile.pk).update(
                        phone=phone, phone_verified_at=timezone.now()
                    )
                    messages.success(request, "Your phone number was verified and saved.")
                    return redirect("customer:profile")
            form.add_error("code", "The verification code is invalid or expired.")
    return workspace(request, "Change phone number", phone_form=form, phone_channels=channels)


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def email_change(request, profile):
    title = "Change email address"
    if not email_ready():
        return account_form(
            request,
            title,
            notice="Email verification is temporarily unavailable.",
            account_navigation=True,
        )
    if not profile.user.has_usable_password():
        return account_form(
            request,
            title,
            notice="Set a password through email recovery first.",
            account_navigation=True,
            show_reset=True,
        )
    form = CustomerSignInForm(request.POST if request.method == "POST" else None)
    form.fields["email"].label = "New email address"
    form.fields["password"].label = "Current password"
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if not allowed_attempt(request, "email-change", profile.pk, subject_limit=5, ip_limit=50):
            form.add_error(None, "Too many requests. Try again later.")
        else:
            with transaction.atomic():
                current = customers().select_for_update(of=("self", "user")).get(pk=profile.pk)
                if not current.user.check_password(form.cleaned_data["password"]):
                    form.add_error("password", "Could not confirm your password.")
                else:
                    if not CustomerProfile.objects.filter(email=email).exists():
                        current.pending_email = email
                        current.email_change_id = uuid4()
                        current.save(update_fields=("pending_email", "email_change_id"))
                        queue_email_change(current)
                    messages.info(
                        request,
                        "If the new address is eligible, we will email a confirmation link.",
                    )
                    return redirect("customer:profile")
    return account_form(request, title, "Send confirmation", form, account_navigation=True)


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def email_change_confirm(request, profile, token):
    title = "Confirm new email address"
    if request.method == "POST":
        try:
            with transaction.atomic():
                current = customers().select_for_update(of=("self", "user")).get(pk=profile.pk)
                if email_change_matches(current, token):
                    previous = current.email
                    current.email = current.pending_email
                    current.pending_email = ""
                    current.email_change_id = None
                    current.email_verified_at = timezone.now()
                    current.save(
                        update_fields=(
                            "email",
                            "pending_email",
                            "email_change_id",
                            "email_verified_at",
                        )
                    )
                    current.user.email = current.email
                    current.user.save(update_fields=("email",))
                    queue_email_change(current, previous_email=previous)
                    record("customer_email_changed", "access.customerprofile", current.pk)
                    messages.success(request, "Your sign-in email address was updated.")
                    return redirect("customer:profile")
        except IntegrityError:
            if not CustomerProfile.objects.filter(
                email=current.pending_email or current.email
            ).exists():
                raise
    elif email_change_matches(profile, token):
        return account_form(
            request, title, "Confirm email address", confirm=True, account_navigation=True
        )
    return account_form(
        request,
        title,
        notice="This confirmation link is invalid or expired.",
        account_navigation=True,
    )


@account_page
@require_GET
@customer_required
def addresses(request, profile):
    page = Paginator(profile.addresses.all(), 12).get_page(request.GET.get("page"))
    return workspace(request, "My addresses", addresses=page, address_list=True)


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def address_form(request, profile, pk=None):
    address = get_object_or_404(profile.addresses, pk=pk) if pk else None
    title = "Edit address" if address else "Add address"
    form = CustomerAddressForm(request.POST if request.method == "POST" else None, instance=address)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            CustomerProfile.objects.select_for_update().get(pk=profile.pk)
            saved = form.save(commit=False)
            if address and not profile.addresses.filter(pk=pk).exists():
                messages.error(request, "This address is no longer saved.")
                return redirect("customer:addresses")
            saved.customer = profile
            existing = profile.addresses.exclude(pk=pk)
            saved.is_default = saved.is_default or not existing.filter(is_default=True).exists()
            if saved.is_default:
                existing.filter(is_default=True).update(is_default=False)
            if address:
                saved.save(force_update=True)
            else:
                saved.save(force_insert=True)
        messages.success(request, "Your address was saved.")
        return redirect("customer:addresses")
    return account_form(request, title, "Save address", form, account_navigation=True)


@account_page
@require_POST
@customer_required
def address_default(request, profile, pk):
    with transaction.atomic():
        CustomerProfile.objects.select_for_update().get(pk=profile.pk)
        address = get_object_or_404(profile.addresses, pk=pk)
        profile.addresses.filter(is_default=True).exclude(pk=pk).update(is_default=False)
        profile.addresses.filter(pk=address.pk).update(is_default=True)
    messages.success(request, "Your default address was updated.")
    return redirect("customer:addresses")


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def address_delete(request, profile, pk):
    if request.method == "POST":
        with transaction.atomic():
            CustomerProfile.objects.select_for_update().get(pk=profile.pk)
            address = get_object_or_404(profile.addresses, pk=pk)
            address.delete()
            if address.is_default:
                replacement = profile.addresses.first()
                if replacement:
                    profile.addresses.filter(pk=replacement.pk).update(is_default=True)
        messages.success(request, "Your address was removed.")
        return redirect("customer:addresses")
    address = get_object_or_404(profile.addresses, pk=pk)
    return account_form(
        request,
        "Remove address",
        "Remove address",
        confirm=True,
        notice=f"Remove {address.label} from your saved addresses?",
        account_navigation=True,
    )
