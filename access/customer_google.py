import logging
from uuid import uuid4

from authlib.integrations.base_client import OAuthError
from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from joserfc.errors import JoseError
from requests.exceptions import RequestException

from access.audit import record
from access.customer_auth import (
    allowed_attempt,
    customers,
    email_ready,
    google_available,
    queue_account_email,
)
from access.customer_forms import CurrentPasswordForm
from access.customer_views import (
    SIGNUP_DETAILS,
    VERIFICATION_EMAIL,
    account_form,
    account_page,
    customer_required,
    safe_next,
)
from access.models import CustomerAuthSettings, CustomerGoogleIdentity, CustomerProfile

logger = logging.getLogger(__name__)
GOOGLE_FLOW = "customer_google_flow"
GOOGLE_ISSUER = "https://accounts.google.com"
FAILED = "Google sign-in could not be completed. Try again or sign in with email."
CONFLICT = "To connect Google to an existing account, sign in first and link it from My account."


def google_client():
    oauth = OAuth()
    return oauth.register(
        "google",
        client_id=settings.CUSTOMER_GOOGLE_CLIENT_ID,
        client_secret=settings.CUSTOMER_GOOGLE_CLIENT_SECRET,
        authorize_url=f"{GOOGLE_ISSUER}/o/oauth2/v2/auth",
        access_token_url="https://oauth2.googleapis.com/token",
        jwks_uri="https://www.googleapis.com/oauth2/v3/certs",
        issuer=GOOGLE_ISSUER,
        client_kwargs={
            "scope": "openid email profile",
            "code_challenge_method": "S256",
            "default_timeout": 10,
        },
    )


def begin(request, *, profile=None):
    redirect_uri = settings.CUSTOMER_ACCOUNT_ORIGIN + reverse("customer:google-callback")
    authorization = google_client().create_authorization_url(redirect_uri, prompt="select_account")
    request.session[GOOGLE_FLOW] = {
        "state": authorization["state"],
        "nonce": authorization["nonce"],
        "code_verifier": authorization["code_verifier"],
        "redirect_uri": redirect_uri,
        "expires": timezone.now().timestamp() + 300,
        "customer": profile.pk if profile else None,
        "auth_hash": request.user.get_session_auth_hash() if profile else "",
        "next": safe_next(request.POST.get("next", "")),
    }
    return redirect(authorization["url"])


@account_page
@require_POST
def start_sign_in(request):
    if request.user.is_authenticated:
        return redirect("customer:home")
    if google_available() and allowed_attempt(
        request, "google-start", "sign-in", subject_limit=1000, ip_limit=45
    ):
        return begin(request)
    messages.error(request, FAILED)
    return redirect("customer:login")


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def start_link(request, profile):
    if not google_available() or hasattr(profile, "google_identity"):
        return redirect("customer:home")
    form = CurrentPasswordForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if allowed_attempt(
            request, "google-link", profile.pk, subject_limit=8, ip_limit=100
        ) and request.user.check_password(form.cleaned_data["password"]):
            return begin(request, profile=profile)
        form.add_error("password", "Could not confirm your password. Try again later.")
    return account_form(request, "Link Google account", "Continue with Google", form)


def google_claims(code, flow):
    client = google_client()
    try:
        token = client.fetch_access_token(
            redirect_uri=flow["redirect_uri"],
            code=code,
            code_verifier=flow["code_verifier"],
            timeout=10,
        )
        if not token.get("id_token"):
            return None
        claims = client.parse_id_token(token, nonce=flow["nonce"], leeway=30)
        if not claims or claims.get("email_verified") is not True:
            return None
        subject = claims.get("sub")
        email = claims.get("email")
        if (
            not isinstance(subject, str)
            or not 0 < len(subject) <= 255
            or not subject.isascii()
            or not isinstance(email, str)
            or len(email) > 254
        ):
            return None
        validate_email(email)
    except (OAuthError, JoseError, RequestException, ValidationError, ValueError, TypeError):
        logger.warning("Google account verification failed.")
        return None
    return claims


@account_page
@require_GET
def callback(request):
    flow = request.session.pop(GOOGLE_FLOW, None)
    state = request.GET.get("state", "")
    code = request.GET.get("code", "")
    if (
        not flow
        or flow["expires"] <= timezone.now().timestamp()
        or not constant_time_compare(flow["state"], state)
        or request.GET.get("error")
        or not code
        or not google_available()
        or bool(flow["customer"]) != request.user.is_authenticated
    ):
        messages.error(request, FAILED)
        return redirect("customer:login")
    claims = google_claims(code, flow)
    if claims is None:
        messages.error(request, FAILED)
        return redirect("customer:login")
    try:
        with transaction.atomic():
            account_settings = CustomerAuthSettings.objects.select_for_update().get(pk=1)
            if account_settings.google_enabled:
                return complete_sign_in(request, flow, claims, account_settings)
    except IntegrityError:
        # Password registration can claim the same email while Google registration is in flight.
        if not CustomerProfile.objects.filter(email=claims["email"].lower()).exists():
            raise
    messages.error(request, FAILED)
    return redirect("customer:login")


def complete_sign_in(request, flow, claims, account_settings):
    subject = claims["sub"]
    email = claims["email"].lower()
    query = customers().select_for_update(of=("self", "user"))
    if flow["customer"]:
        profile = query.filter(
            pk=flow["customer"], user=request.user, email_verified_at__isnull=False
        ).first()
        if (
            profile
            and profile.email == email
            and constant_time_compare(flow["auth_hash"], profile.user.get_session_auth_hash())
            and not hasattr(profile, "google_identity")
            and not CustomerGoogleIdentity.objects.filter(subject=subject).exists()
        ):
            CustomerGoogleIdentity.objects.create(customer=profile, subject=subject)
            record("customer_google_linked", "access.customerprofile", profile.pk, request=request)
            messages.success(request, "Google is linked to your account.")
        else:
            messages.error(request, "Could not link this Google account.")
        return redirect("customer:home")

    identity = CustomerGoogleIdentity.objects.filter(subject=subject).first()
    if identity:
        profile = query.filter(pk=identity.customer_id, email_verified_at__isnull=False).first()
        if profile:
            login(request, profile.user)
            return redirect(flow["next"] or "customer:home")
        messages.error(request, FAILED)
    elif CustomerProfile.objects.filter(email=email).exists():
        messages.info(request, CONFLICT)
    elif account_settings.registration_enabled and email_ready():
        name = claims.get("name")
        user = get_user_model().objects.create_user(
            username=f"customer-{uuid4().hex}",
            email=email,
            first_name=name.strip()[:150] if isinstance(name, str) else "",
        )
        authoritative = email.endswith("@gmail.com") or bool(claims.get("hd"))
        profile = CustomerProfile.objects.create(
            user=user, email=email, email_verified_at=timezone.now() if authoritative else None
        )
        CustomerGoogleIdentity.objects.create(customer=profile, subject=subject)
        record("customer_google_registered", "access.customerprofile", profile.pk, request=request)
        if authoritative:
            login(request, user)
            return redirect(flow["next"] or "customer:home")
        queue_account_email(profile, verify=True)
        request.session[VERIFICATION_EMAIL] = email
        request.session[SIGNUP_DETAILS] = {"email": email, "google": subject}
        messages.info(request, "Verify your email address, then sign in with Google.")
        return redirect("customer:check-email")
    else:
        messages.info(request, "Registration is currently closed.")
    return redirect("customer:login")
