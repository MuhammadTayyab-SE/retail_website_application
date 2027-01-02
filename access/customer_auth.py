import logging
import secrets
from datetime import timedelta
from ipaddress import ip_address, ip_network
from smtplib import SMTPException
from threading import Thread
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.mail import send_mail
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from access.audit import record
from access.models import (
    CustomerAuthSettings,
    CustomerAuthThrottle,
    CustomerEmailCode,
    CustomerEmailRequest,
    CustomerGoogleIdentity,
    CustomerProfile,
)

logger = logging.getLogger(__name__)

EMAIL_CODE_MINUTES = 10
EMAIL_CODE_MAX_ATTEMPTS = 5
ACCOUNT_EMAILS_PER_DAY = 20
EMAIL_CHANGE_SALT = "customer-email-change"
EMAIL_CHANGE_SECONDS = 3600


def normalize_email(value):
    return value.strip().lower()


def customers():
    return CustomerProfile.objects.select_related("user").filter(
        user__is_active=True,
        user__is_staff=False,
        user__is_superuser=False,
        user__workerprofile__isnull=True,
    )


def email_ready():
    return bool(
        settings.CUSTOMER_ACCOUNT_ORIGIN
        and settings.DEFAULT_FROM_EMAIL
        and (settings.EMAIL_HOST or (settings.DEBUG and settings.CUSTOMER_DEV_EMAIL_OUTBOX))
    )


def google_ready():
    return bool(
        settings.CUSTOMER_ACCOUNT_ORIGIN.startswith("https://")
        and settings.CUSTOMER_GOOGLE_CLIENT_ID
        and settings.CUSTOMER_GOOGLE_CLIENT_SECRET
    )


def google_available():
    return (
        google_ready() and CustomerAuthSettings.objects.filter(pk=1, google_enabled=True).exists()
    )


def visitor_address(request):
    if settings.BEHIND_HTTPS_PROXY:
        # Only the last entry comes from our proxy. Visitors can invent the earlier ones.
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").rsplit(",", 1)[-1].strip()
        if forwarded:
            return shared_address(forwarded)
    return shared_address(request.META.get("REMOTE_ADDR", ""))


def shared_address(value):
    """One IPv6 visitor controls a whole /64 network, so count that network as one visitor."""
    try:
        address = ip_address(value)
    except ValueError:
        return value
    if address.version == 4:
        return value
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ip_network((address, 64), strict=False))


def throttle_key(action, scope, identity):
    return salted_hmac(
        "customer-auth-throttle", f"{action}:{scope}:{identity}", algorithm="sha256"
    ).hexdigest()


def allowed_attempt(request, action, subject, *, subject_limit, ip_limit, minutes=15):
    now = timezone.now()
    for scope, identity, ceiling in (
        ("ip", visitor_address(request), ip_limit),
        ("subject", subject, subject_limit),
    ):
        if not count_attempt(throttle_key(action, scope, identity), ceiling, minutes, now):
            return False
    return True


def count_attempt(key, ceiling, minutes, now):
    with transaction.atomic():
        bucket, _ = CustomerAuthThrottle.objects.select_for_update().get_or_create(
            key=key, defaults={"expires_at": now + timedelta(minutes=minutes)}
        )
        if bucket.expires_at <= now:
            bucket.attempts = 0
            bucket.expires_at = now + timedelta(minutes=minutes)
        if bucket.attempts >= ceiling:
            return False
        bucket.attempts += 1
        bucket.save(update_fields=("attempts", "expires_at"))
    return True


def count_visitor_attempt(request, action, limit, minutes=15):
    key = throttle_key(action, "ip", visitor_address(request))
    return count_attempt(key, limit, minutes, timezone.now())


def too_many_attempts(request, action, limit):
    """Whether this visitor already used up an action's attempts, without counting one."""
    return CustomerAuthThrottle.objects.filter(
        key=throttle_key(action, "ip", visitor_address(request)),
        expires_at__gt=timezone.now(),
        attempts__gte=limit,
    ).exists()


def sign_in_allowed(request, action, account):
    """Stop one visitor guessing, without letting a stranger easily lock the owner out."""
    return allowed_attempt(
        request,
        action,
        f"{visitor_address(request)}:{account}",
        subject_limit=8,
        ip_limit=100,
    ) and allowed_attempt(request, f"{action}-account", account, subject_limit=100, ip_limit=100)


def clear_sign_in_attempts(request, action, account):
    """Forget wrong guesses after a correct password, so ordinary sign-ins never add up."""
    CustomerAuthThrottle.objects.filter(
        key__in=(
            throttle_key(action, "subject", f"{visitor_address(request)}:{account}"),
            throttle_key(f"{action}-account", "subject", account),
        )
    ).delete()


def register_customer(name, email, password):
    """Return the password hash, which this browser brings back when it confirms the email."""
    user = get_user_model()(username=f"customer-{uuid4().hex}", email=email, first_name=name)
    # Password hashing takes the same work for new and existing addresses.
    user.set_password(password)
    existing = CustomerProfile.objects.filter(email=email).first()
    if existing:
        if not existing.email_verified_at:
            queue_account_email(existing, verify=True)
        return user.password
    try:
        with transaction.atomic():
            user.save(force_insert=True)
            profile = CustomerProfile.objects.create(user=user, email=email)
            queue_account_email(profile, verify=True)
            record("customer_registered", "access.customerprofile", profile.pk)
    except IntegrityError:
        if not CustomerProfile.objects.filter(email=email).exists():
            raise
    return user.password


def email_code_verifier(profile, code):
    return salted_hmac(
        "customer-email-code", f"{profile.pk}:{profile.email}:{code}", algorithm="sha256"
    ).hexdigest()


def verify_email_code(email, code, signup=None):
    """Confirm the address and keep only the details chosen by whoever received the code.

    signup holds what this browser entered: a name and password hash, or its Google account.
    Anything else stored before this moment may have come from a stranger, so it is dropped.
    """
    with transaction.atomic():
        # Locking the customer makes concurrent guesses count one at a time.
        profile = (
            customers()
            .select_for_update(of=("self", "user"))
            .filter(email=email, email_verified_at__isnull=True)
            .first()
        )
        current = CustomerEmailCode.objects.filter(customer=profile).first() if profile else None
        if (
            not current
            or current.expires_at <= timezone.now()
            or current.attempts >= EMAIL_CODE_MAX_ATTEMPTS
        ):
            return None
        if not constant_time_compare(current.verifier, email_code_verifier(profile, code)):
            current.attempts += 1
            current.save(update_fields=("attempts",))
            return None
        user = profile.user
        signup = signup or {}
        if "password" in signup:
            user.first_name, user.password = signup["name"], signup["password"]
        else:
            user.set_unusable_password()
        CustomerGoogleIdentity.objects.filter(customer=profile).exclude(
            subject=signup.get("google", "")
        ).delete()
        user.save(update_fields=("first_name", "password"))
        profile.email_verified_at = timezone.now()
        profile.save(update_fields=("email_verified_at",))
        current.delete()
        record("customer_email_verified", "access.customerprofile", profile.pk)
    return profile


def email_key(email):
    return salted_hmac("customer-email-delivery", email, algorithm="sha256").hexdigest()


def queue_account_email(profile, *, verify):
    # Whoever asks, and from wherever, one mailbox gets a limited number of these a day.
    key = throttle_key("account-email", "subject", email_key(profile.email))
    if not count_attempt(key, ACCOUNT_EMAILS_PER_DAY, 24 * 60, timezone.now()):
        return
    job = CustomerEmailRequest.objects.create(
        customer=profile, email_key=email_key(profile.email), verify=verify
    )
    deliver_soon(deliver_account_email, job.pk)


def deliver_soon(deliver, request_id):
    # Customers wait for these emails, but sending them in the request would reveal by its
    # duration which addresses have accounts. The scheduled command retries failures.
    transaction.on_commit(
        lambda: Thread(
            target=deliver_in_background, args=(deliver, request_id), daemon=True
        ).start()
    )


def deliver_in_background(deliver, request_id):
    try:
        deliver(request_id)
    finally:
        connection.close()


def queue_email_change(profile, *, previous_email=""):
    purpose = CustomerEmailRequest.Purpose
    job = CustomerEmailRequest.objects.create(
        customer=profile,
        email_key=email_key(profile.email),
        verify=False,
        purpose=purpose.EMAIL_CHANGED if previous_email else purpose.EMAIL_CHANGE,
        recipient=previous_email,
        change_id=profile.email_change_id,
    )
    deliver_soon(deliver_account_email, job.pk)


def email_change_proof(profile):
    return [profile.pk, str(profile.email_change_id), email_key(profile.pending_email)]


def email_change_matches(profile, token):
    if not profile.pending_email or not profile.email_change_id:
        return False
    try:
        proof = signing.loads(token, salt=EMAIL_CHANGE_SALT, max_age=EMAIL_CHANGE_SECONDS)
    except signing.BadSignature:
        return False
    return proof == email_change_proof(profile)


def send_verification_code(profile):
    code = f"{secrets.randbelow(10**6):06d}"
    sent = send_customer_email(
        profile,
        profile.email,
        "Verify your customer email",
        message=f"Your verification code is {code}\n\n"
        f"It expires in {EMAIL_CODE_MINUTES} minutes and can be used once. "
        "If you did not request it, ignore this email and do not share the code.",
    )
    if sent:
        CustomerEmailCode.objects.update_or_create(
            customer=profile,
            defaults={
                "verifier": email_code_verifier(profile, code),
                "expires_at": timezone.now() + timedelta(minutes=EMAIL_CODE_MINUTES),
                "attempts": 0,
            },
        )
    return sent


def send_password_reset(profile):
    token = default_token_generator.make_token(profile.user)
    path = reverse("customer:reset-confirm", args=[profile.pk, token])
    return send_customer_email(profile, profile.email, "Reset your customer password", path=path)


def send_customer_email(profile, email, subject, *, path="", message="", link_window="one hour"):
    if path:
        message = (
            f"Open this link within {link_window} to continue:\n\n"
            f"{settings.CUSTOMER_ACCOUNT_ORIGIN}{path}"
        )
    try:
        delivered = send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [email])
    except (OSError, SMTPException):
        delivered = 0
    if not delivered:
        from notifications.services import email_failed

        logger.warning("Customer account email delivery failed.")
        email_failed()
        if profile:
            record("customer_email_failed", "access.customerprofile", profile.pk, outcome="failed")
    return bool(delivered)


def account_email_delivery(job, profile):
    purpose = CustomerEmailRequest.Purpose
    if job.purpose == purpose.EMAIL_CHANGED:
        return send_customer_email(
            profile,
            job.recipient,
            "Your customer account email changed",
            message="The sign-in email for your customer account changed. "
            "Please contact the store if you did not request this change.",
        )
    if email_key(profile.email) != job.email_key:
        return True
    if job.purpose == purpose.EMAIL_CHANGE:
        if profile.email_change_id != job.change_id or not profile.pending_email:
            return True
        token = signing.dumps(email_change_proof(profile), salt=EMAIL_CHANGE_SALT)
        path = reverse("customer:email-change-confirm", args=[token])
        return send_customer_email(
            profile, profile.pending_email, "Confirm your new email", path=path
        )
    if bool(profile.email_verified_at) == job.verify:
        return True
    return send_verification_code(profile) if job.verify else send_password_reset(profile)


def deliver_account_email(job_id=None):
    jobs = CustomerEmailRequest.objects.filter(available_at__lte=timezone.now())
    if job_id is not None:
        jobs = jobs.filter(pk=job_id)
    with transaction.atomic():
        job = jobs.select_for_update(skip_locked=True).first()
        if job is None:
            return False
        profile = customers().filter(pk=job.customer_id).first()
        if not profile or job.created_at < timezone.now() - timedelta(hours=1):
            job.delete()
        elif account_email_delivery(job, profile) or job.attempts >= 4:
            job.delete()
        else:
            job.attempts += 1
            job.available_at = timezone.now() + timedelta(minutes=2**job.attempts)
            job.save(update_fields=("attempts", "available_at"))
    return True
