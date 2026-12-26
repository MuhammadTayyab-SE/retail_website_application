import logging
from datetime import timedelta
from smtplib import SMTPException
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from access.audit import record
from access.models import (
    CustomerAuthSettings,
    CustomerAuthThrottle,
    CustomerEmailRequest,
    CustomerProfile,
)

logger = logging.getLogger(__name__)

EMAIL_VERIFICATION_SALT = "customer-email-verification"
EMAIL_VERIFICATION_SECONDS = 3600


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
        settings.CUSTOMER_ACCOUNT_ORIGIN and settings.EMAIL_HOST and settings.DEFAULT_FROM_EMAIL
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


def can_reset_password(profile):
    return profile.user.has_usable_password() or hasattr(profile, "google_identity")


def allowed_attempt(request, action, subject, *, subject_limit, ip_limit, minutes=15):
    now = timezone.now()
    for scope, identity, ceiling in (
        ("ip", request.META.get("REMOTE_ADDR", ""), ip_limit),
        ("subject", subject, subject_limit),
    ):
        key = salted_hmac(
            "customer-auth-throttle", f"{action}:{scope}:{identity}", algorithm="sha256"
        ).hexdigest()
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


def register_customer(name, email, password):
    user = get_user_model()(username=f"customer-{uuid4().hex}", email=email, first_name=name)
    # Password hashing takes the same work for new and existing addresses.
    user.set_password(password)
    if CustomerProfile.objects.filter(email=email).exists():
        return
    try:
        with transaction.atomic():
            user.save(force_insert=True)
            profile = CustomerProfile.objects.create(user=user, email=email)
            queue_account_email(profile, verify=True)
            record("customer_registered", "access.customerprofile", profile.pk)
    except IntegrityError:
        if CustomerProfile.objects.filter(email=email).exists():
            return
        raise


def verification_token(profile):
    return signing.dumps([profile.pk, profile.email], salt=EMAIL_VERIFICATION_SALT)


def verification_matches(profile, token):
    if not profile or profile.email_verified_at:
        return False
    try:
        value = signing.loads(
            token, salt=EMAIL_VERIFICATION_SALT, max_age=EMAIL_VERIFICATION_SECONDS
        )
    except signing.BadSignature:
        return False
    return value == [profile.pk, profile.email]


def email_key(email):
    return salted_hmac("customer-email-delivery", email, algorithm="sha256").hexdigest()


def queue_account_email(profile, *, verify):
    CustomerEmailRequest.objects.create(
        customer=profile, email_key=email_key(profile.email), verify=verify
    )


def send_account_email(profile, *, verify):
    if verify:
        path = reverse("customer:verify", args=[profile.pk, verification_token(profile)])
        subject = "Verify your customer email"
    else:
        token = default_token_generator.make_token(profile.user)
        path = reverse("customer:reset-confirm", args=[profile.pk, token])
        subject = "Reset your customer password"
    try:
        delivered = send_mail(
            subject,
            "Open this link within one hour to continue:\n\n"
            f"{settings.CUSTOMER_ACCOUNT_ORIGIN}{path}",
            settings.DEFAULT_FROM_EMAIL,
            [profile.email],
        )
    except (OSError, SMTPException):
        delivered = 0
    if not delivered:
        logger.warning("Customer account email delivery failed.")
        record("customer_email_failed", "access.customerprofile", profile.pk, outcome="failed")
    return bool(delivered)


def deliver_account_email():
    with transaction.atomic():
        job = (
            CustomerEmailRequest.objects.select_for_update(skip_locked=True)
            .filter(available_at__lte=timezone.now())
            .first()
        )
        if job is None:
            return False
        profile = (
            customers().filter(pk=job.customer_id, email_verified_at__isnull=job.verify).first()
        )
        if (
            not profile
            or email_key(profile.email) != job.email_key
            or (not job.verify and not can_reset_password(profile))
            or job.created_at < timezone.now() - timedelta(hours=1)
        ):
            job.delete()
        elif send_account_email(profile, verify=job.verify) or job.attempts >= 4:
            job.delete()
        else:
            job.attempts += 1
            job.available_at = timezone.now() + timedelta(minutes=2**job.attempts)
            job.save(update_fields=("attempts", "available_at"))
    return True
