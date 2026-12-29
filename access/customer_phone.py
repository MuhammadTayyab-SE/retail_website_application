import logging
import re
from datetime import timedelta
from pathlib import Path
from secrets import randbelow
from tempfile import NamedTemporaryFile
from uuid import uuid4

import phonenumbers
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.module_loading import import_string
from django.views.decorators.debug import sensitive_variables

from access.customer_auth import allowed_attempt
from access.models import CheckoutPhoneChallenge, CustomerAuthSettings

logger = logging.getLogger(__name__)
UNAVAILABLE = "Phone verification is unavailable. Try another option or try again later."


class PhoneVerificationError(ValueError):
    pass


def normalize_phone(value):
    if isinstance(value, str) and 0 < len(value) <= 30:
        try:
            number = phonenumbers.parse(value, settings.CUSTOMER_PHONE_REGION or None)
        except phonenumbers.NumberParseException:
            number = None
        if number and not number.extension and phonenumbers.is_valid_number(number):
            return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
    raise ValidationError("Enter a valid phone number, including its country code.")


class LocalPhoneOutbox:
    def ready(self, channel):
        return (
            settings.DEBUG
            and settings.CUSTOMER_DEV_PHONE_OUTBOX
            and not settings.CUSTOMER_PHONE_BACKEND
            and channel in CustomerAuthSettings.PhoneChannel.values
        )

    @sensitive_variables("phone", "code")
    def send(self, *, channel, phone, code):
        if not self.ready(channel):
            return False
        directory = Path(settings.CUSTOMER_PHONE_FILE_PATH)
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, suffix=".txt", delete=False
        ) as message:
            message.write(f"Channel: {channel}\nPhone: {phone}\nVerification code: {code}\n")
        return True


def phone_backend():
    if settings.CUSTOMER_PHONE_BACKEND:
        try:
            return import_string(settings.CUSTOMER_PHONE_BACKEND)()
        except ImportError:
            logger.warning("Customer phone verification backend could not be loaded.")
            return None
    if settings.DEBUG and settings.CUSTOMER_DEV_PHONE_OUTBOX:
        return LocalPhoneOutbox()
    return None


def phone_channels(configuration, backend):
    if not configuration or not backend:
        return []
    choices = CustomerAuthSettings.PhoneChannel
    enabled = {
        choices.SMS: configuration.sms_enabled,
        choices.WHATSAPP: configuration.whatsapp_enabled,
    }
    channels = [channel for channel in choices if enabled[channel] and backend.ready(channel)]
    channels.sort(key=lambda channel: channel != configuration.preferred_phone_channel)
    return channels


def digest(purpose, value):
    return salted_hmac(f"checkout-phone-{purpose}", value, algorithm="sha256").hexdigest()


def scope_key(browser_owner, user):
    return digest("scope", f"{browser_owner}:{user.pk if user.is_authenticated else 'guest'}")


@sensitive_variables()
def send_code(request, browser_owner, phone, channel):
    configuration = CustomerAuthSettings.objects.filter(pk=1).first()
    backend = phone_backend()
    if channel not in phone_channels(configuration, backend):
        raise PhoneVerificationError(UNAVAILABLE)
    scope = scope_key(browser_owner, request.user)
    phone_key = digest("number", phone)
    for action, subject in (("checkout-code-send", phone_key), ("checkout-code-session", scope)):
        if not allowed_attempt(
            request,
            action,
            subject,
            subject_limit=configuration.phone_hourly_limit,
            ip_limit=40,
            minutes=60,
        ):
            raise PhoneVerificationError("Too many code requests. Try again later.")
    now = timezone.now()
    generation = uuid4()
    code = f"{randbelow(1_000_000):06d}"
    with transaction.atomic():
        challenge, created = CheckoutPhoneChallenge.objects.select_for_update().get_or_create(
            scope_key=scope,
            defaults={"expires_at": now, "resend_at": now, "generation": generation},
        )
        if not created and challenge.resend_at > now:
            raise PhoneVerificationError("Wait before requesting another verification code.")
        challenge.generation = generation
        challenge.phone_key = phone_key
        challenge.verifier = digest("code", f"{generation}:{code}")
        challenge.expires_at = now + timedelta(seconds=configuration.phone_code_expiry)
        challenge.resend_at = now + timedelta(seconds=configuration.phone_resend_delay)
        challenge.attempts = 0
        challenge.verified_at = None
        challenge.delivered = False
        challenge.save()
    try:
        delivered = backend.send(channel=channel, phone=phone, code=code)
    except (OSError, ValueError):
        delivered = False
    if not delivered:
        CheckoutPhoneChallenge.objects.filter(scope_key=scope, generation=generation).delete()
        logger.warning("Customer phone verification delivery failed.")
        raise PhoneVerificationError(UNAVAILABLE)
    CheckoutPhoneChallenge.objects.filter(scope_key=scope, generation=generation).update(
        delivered=True
    )
    return (
        "Code written to the local phone outbox."
        if isinstance(backend, LocalPhoneOutbox)
        else "Verification code sent."
    )


@sensitive_variables()
def verify_code(request, browser_owner, phone, code):
    configuration = CustomerAuthSettings.objects.filter(pk=1).first()
    phone_key = digest("number", phone)
    if (
        not configuration
        or not isinstance(code, str)
        or not re.fullmatch(r"[0-9]{6}", code)
        or not allowed_attempt(
            request, "checkout-code-verify", phone_key, subject_limit=18, ip_limit=90, minutes=60
        )
    ):
        return False
    with transaction.atomic():
        challenge = (
            CheckoutPhoneChallenge.objects.select_for_update()
            .filter(scope_key=scope_key(browser_owner, request.user), phone_key=phone_key)
            .first()
        )
        if (
            not challenge
            or not challenge.delivered
            or challenge.verified_at
            or challenge.expires_at <= timezone.now()
            or challenge.attempts >= configuration.phone_max_attempts
        ):
            return False
        candidate = digest("code", f"{challenge.generation}:{code}")
        if not constant_time_compare(challenge.verifier, candidate):
            challenge.attempts += 1
            challenge.save(update_fields=("attempts",))
            return False
        challenge.verified_at = timezone.now()
        challenge.expires_at = challenge.verified_at + timedelta(minutes=15)
        challenge.verifier = ""
        challenge.save(update_fields=("verified_at", "expires_at", "verifier"))
    return True


def consume_checkout_phone(browser_owner, user, phone):
    deleted, _ = CheckoutPhoneChallenge.objects.filter(
        scope_key=scope_key(browser_owner, user),
        phone_key=digest("number", phone),
        verified_at__isnull=False,
        expires_at__gt=timezone.now(),
    ).delete()
    return bool(deleted)
