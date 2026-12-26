from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from django.utils import timezone

from access.customer_phone import digest, normalize_phone, scope_key
from access.models import CheckoutPhoneChallenge, CustomerAuthSettings


class TestPhoneBackend:
    outbox = []
    unavailable = set()

    def ready(self, channel):
        return channel in CustomerAuthSettings.PhoneChannel.values

    def send(self, *, channel, phone, code):
        if channel in self.unavailable:
            return False
        self.outbox.append((channel, phone, code))
        return True


def phone_admin_fields():
    settings = CustomerAuthSettings.objects.get(pk=1)
    return {
        field: getattr(settings, field)
        for field in (
            "preferred_phone_channel",
            "phone_code_expiry",
            "phone_resend_delay",
            "phone_max_attempts",
            "phone_hourly_limit",
        )
    }


def verified_checkout_phone(client, value):
    session = client.session
    if "checkout_owner" not in session:
        client.get(reverse("checkout"))
        session = client.session
    user_id = session.get("_auth_user_id")
    user = get_user_model().objects.get(pk=user_id) if user_id else AnonymousUser()
    CheckoutPhoneChallenge.objects.update_or_create(
        scope_key=scope_key(session["checkout_owner"], user),
        defaults={
            "phone_key": digest("number", normalize_phone(value)),
            "generation": uuid4(),
            "expires_at": timezone.now() + timedelta(minutes=10),
            "resend_at": timezone.now(),
            "verified_at": timezone.now(),
            "delivered": True,
        },
    )
