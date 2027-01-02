from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from access.audit import record
from access.customer_auth import (
    EMAIL_CODE_MINUTES,
    allowed_attempt,
    clear_sign_in_attempts,
    customers,
    email_ready,
    google_available,
    queue_account_email,
    register_customer,
    sign_in_allowed,
    verify_email_code,
)
from access.customer_forms import (
    CustomerCodeForm,
    CustomerEmailForm,
    CustomerSignInForm,
    CustomerSignupForm,
)
from access.models import CustomerAuthSettings
from catalog.inventory import VARIANTS_WITH_STOCK
from catalog.models import Product
from checkout.fulfilment import (
    ACTIVE_ORDER_STATUSES,
    COMPLETED_ORDER_STATUSES,
)
from checkout.models import Order, OrderItem, ShoppingListItem
from config.dashboard import STORE_TIMEZONE

EMAIL_NOTICE = "If the address is eligible, we will send an email with the next step."
DELIVERY_UNAVAILABLE = "Email is temporarily unavailable. Please try again later."
VERIFICATION_EMAIL = "customer_verification_email"
SIGNUP_DETAILS = "customer_signup_details"

CUSTOMER_LIST_PAGE_SIZE = 10


def account_page(view):
    @sensitive_post_parameters()
    @never_cache
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not settings.DEBUG and not request.is_secure():
            response = HttpResponseBadRequest("Customer account pages require HTTPS.")
        elif not settings.DEBUG and not settings.CUSTOMER_ACCOUNT_ORIGIN:
            response = HttpResponse("Customer accounts are temporarily unavailable.", status=503)
        else:
            # Order dates and date filters must follow the store's day, not UTC.
            with timezone.override(STORE_TIMEZONE):
                response = view(request, *args, **kwargs)
        response["Referrer-Policy"] = "strict-origin"
        return response

    return wrapped


def customer_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.user.is_authenticated:
            profile = customers().filter(user=request.user, email_verified_at__isnull=False).first()
            if profile:
                return view(request, profile, *args, **kwargs)
        return redirect_to_login(request.get_full_path(), reverse("customer:login"))

    return wrapped


def account_form(request, title, action="", form=None, **context):
    return render(
        request,
        "catalog/storefront/account_form.html",
        {"page_title": title, "action": action, "form": form, **context},
    )


def safe_next(value):
    if value.startswith("/") and url_has_allowed_host_and_scheme(value, allowed_hosts=set()):
        return value
    return ""


@account_page
@require_http_methods(["GET", "POST"])
def sign_in(request):
    next_url = safe_next(request.POST.get("next", request.GET.get("next", "")))
    form = CustomerSignInForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if not sign_in_allowed(request, "login", email):
            form.add_error(None, "Too many sign-in attempts. Try again in 15 minutes.")
        else:
            profile = customers().filter(email=email).first()
            user = authenticate(
                request,
                username=profile.user.username if profile else "",
                password=form.cleaned_data["password"],
            )
            if user and profile and user.pk == profile.user_id and profile.email_verified_at:
                clear_sign_in_attempts(request, "login", email)
                login(request, user)
                return redirect(next_url or "customer:home")
            form.add_error(None, "Unable to sign in. Check your details or try again later.")
    return account_form(
        request,
        "Sign in",
        "Sign in",
        form,
        next_url=next_url,
        show_sign_in_help=True,
        show_google=request.user.is_anonymous and google_available(),
        registration_available=email_ready() and CustomerAuthSettings.registration_is_enabled(),
    )


@account_page
@require_http_methods(["GET", "POST"])
def signup(request):
    if not email_ready() or not CustomerAuthSettings.registration_is_enabled():
        return account_form(request, "Create account", notice="Registration is currently closed.")
    form = CustomerSignupForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if allowed_attempt(request, "signup", data["email"], subject_limit=4, ip_limit=10):
            code_wait_over(request, data["email"])
            # Automated sign-ups fill every box, including the one people never see.
            if not data["leave_blank"]:
                password = register_customer(data["name"], data["email"], data["password"])
                request.session[SIGNUP_DETAILS] = {
                    "email": data["email"],
                    "name": data["name"],
                    "password": password,
                }
        request.session[VERIFICATION_EMAIL] = data["email"]
        return redirect("customer:check-email")
    return account_form(
        request,
        "Create account",
        "Create account",
        form,
        show_google=request.user.is_anonymous and google_available(),
    )


@account_page
@require_http_methods(["GET", "HEAD", "POST"])
def check_email(request):
    email = request.session.get(VERIFICATION_EMAIL)
    if not email:
        return redirect("customer:resend")
    form = CustomerCodeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if not allowed_attempt(request, "verify", email, subject_limit=30, ip_limit=60):
            form.add_error(None, "Too many attempts. Please try again later.")
        else:
            signup = request.session.get(SIGNUP_DETAILS) or {}
            signup = signup if signup.get("email") == email else {}
            profile = verify_email_code(email, form.cleaned_data["code"], signup)
            if profile:
                del request.session[VERIFICATION_EMAIL]
                request.session.pop(SIGNUP_DETAILS, None)
                if signup:
                    messages.success(request, "Your email is verified. You can sign in.")
                    return redirect("customer:login")
                # This browser did not choose the password, so its owner chooses one now.
                messages.success(request, "Your email is verified. Choose your password.")
                token = default_token_generator.make_token(profile.user)
                return redirect("customer:reset-confirm", pk=profile.pk, token=token)
            form.add_error("code", "This code is incorrect or expired. Try again or resend it.")
    notice = (
        "If the address is eligible, we’ll send a 6-digit code. "
        f"Enter it within {EMAIL_CODE_MINUTES} minutes to verify your email."
    )
    if settings.DEBUG and settings.CUSTOMER_DEV_EMAIL_OUTBOX:
        notice += " For this local site, check the email outbox."
    return account_form(
        request, "Check your email", "Verify email", form, notice=notice, show_resend=True
    )


@account_page
@require_http_methods(["GET", "POST"])
def resend_verification(request):
    title = "Resend verification code"
    if not email_ready():
        return account_form(request, title, notice=DELIVERY_UNAVAILABLE)
    data = None
    if request.method == "POST":
        # The code page resends to the address already being verified.
        data = {"email": request.POST.get("email", request.session.get(VERIFICATION_EMAIL, ""))}
    form = CustomerEmailForm(data)
    if data and form.is_valid():
        email = form.cleaned_data["email"]
        request.session[VERIFICATION_EMAIL] = email
        if not code_wait_over(request, email):
            messages.info(request, "Please wait a minute before requesting another code.")
        elif not allowed_attempt(
            request, "resend", email, subject_limit=5, ip_limit=30, minutes=60
        ):
            messages.info(request, "Too many codes requested. Please try again later.")
        else:
            profile = customers().filter(email=email, email_verified_at__isnull=True).first()
            if profile:
                queue_account_email(profile, verify=True)
            messages.info(request, "If the address is eligible, we’ll send a new code.")
        return redirect("customer:check-email")
    return account_form(request, title, "Send code", form)


def code_wait_over(request, email):
    return allowed_attempt(request, "code-wait", email, subject_limit=1, ip_limit=30, minutes=1)


@account_page
@require_http_methods(["GET", "POST"])
def reset_request(request):
    title = "Reset password"
    if not email_ready():
        return account_form(request, title, notice=DELIVERY_UNAVAILABLE)
    form = CustomerEmailForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if allowed_attempt(request, "reset", email, subject_limit=4, ip_limit=30):
            profile = customers().filter(email=email, email_verified_at__isnull=False).first()
            if profile:
                queue_account_email(profile, verify=False)
        messages.info(request, EMAIL_NOTICE)
        return redirect("customer:login")
    return account_form(request, title, "Send email", form)


def reset_form(request, query, token):
    profile = query.first()
    if not profile or not default_token_generator.check_token(profile.user, token):
        return None
    return SetPasswordForm(profile.user, request.POST if request.method == "POST" else None)


@account_page
@require_http_methods(["GET", "POST"])
def reset_confirm(request, pk, token):
    title = "Set a new password"
    query = customers().filter(pk=pk, email_verified_at__isnull=False)
    if request.method == "POST":
        if not allowed_attempt(request, "reset-confirm", pk, subject_limit=10, ip_limit=60):
            return account_form(request, title, notice="Please try again later.")
        with transaction.atomic():
            form = reset_form(request, query.select_for_update(of=("self", "user")), token)
            if form and form.is_valid():
                form.save()
                record("customer_password_reset", "access.customerprofile", pk)
                messages.success(request, "Your password has been reset. Sign in with it now.")
                return redirect("customer:login")
    else:
        form = reset_form(request, query, token)
    if form is None:
        return account_form(
            request, title, notice="This reset link is invalid or expired.", show_reset=True
        )
    return account_form(request, title, "Reset password", form)


@account_page
@require_http_methods(["GET", "HEAD"])
@customer_required
def account_home(request, profile):
    from checkout.customer_orders import order_status_label, tracking_steps

    owned_orders = Order.objects.filter(user_id=profile.user_id)
    orders = list(
        owned_orders.only(
            "public_id",
            "created_at",
            "status",
            "total",
            "delivery_method",
            "policy_snapshot",
            "coupon_snapshot",
        )[:3]
    )
    active_orders = owned_orders.filter(status__in=ACTIVE_ORDER_STATUSES)
    active_order = active_orders.first()
    order_activity = tracking_steps(active_order) if active_order else []
    for order in orders + ([active_order] if active_order else []):
        order.customer_status = order_status_label(order)
    recent_product_ids = list(
        dict.fromkeys(
            OrderItem.objects.filter(
                order__user_id=profile.user_id,
                order__status__in=COMPLETED_ORDER_STATUSES,
                product_id__isnull=False,
            )
            .order_by("-order__created_at", "-pk")
            .values_list("product_id", flat=True)[:12]
        )
    )
    available = {
        product.pk: product
        for product in Product.objects.visible()
        .filter(pk__in=recent_product_ids)
        .select_related("category")
        .prefetch_related(VARIANTS_WITH_STOCK)
    }
    previous_products = [available[pk] for pk in recent_product_ids if pk in available][:3]
    return render(
        request,
        "catalog/storefront/account_workspace.html",
        {
            "page_title": "My account",
            "account_navigation": True,
            "dashboard": profile,
            "orders": orders,
            "active_order_count": active_orders.count(),
            "active_order": active_order,
            "order_activity": order_activity,
            "wishlist_count": ShoppingListItem.objects.filter(
                shopping_list__customer=profile, shopping_list__is_wishlist=True
            )
            .values("product_id")
            .distinct()
            .count(),
            "previous_products": previous_products,
            "default_address": profile.addresses.filter(is_default=True).first(),
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def password_change(request, profile):
    if not profile.user.has_usable_password():
        return redirect("customer:reset-request")
    title = "Change password"
    if request.method == "POST" and not allowed_attempt(
        request, "password-change", profile.pk, subject_limit=8, ip_limit=100
    ):
        return account_form(
            request, title, notice="Please try again later.", account_navigation=True
        )
    if request.method == "POST":
        with transaction.atomic():
            user = get_user_model().objects.select_for_update().get(pk=profile.user_id)
            if user.get_session_auth_hash() != request.user.get_session_auth_hash():
                return HttpResponseForbidden()
            form = PasswordChangeForm(user, request.POST)
            if form.is_valid():
                form.save()
                update_session_auth_hash(request, user)
                record("customer_password_changed", "access.customerprofile", profile.pk)
                messages.success(request, "Your password was changed.")
                return redirect("customer:home")
    else:
        form = PasswordChangeForm(request.user)
    return account_form(request, title, "Change password", form, account_navigation=True)


@account_page
@require_POST
@customer_required
def sign_out(request, profile):
    logout(request)
    return redirect("home")
