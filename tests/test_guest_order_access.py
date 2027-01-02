from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier, Thread
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail, signing
from django.core.management import call_command
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.customer_auth import email_key
from access.models import AuditEvent, CustomerProfile
from checkout.models import Order, OrderAccessChallenge
from checkout.order_access import ORDER_ACCESS_SALT

EMAIL = "shopper@example.test"
PHONE = "+923001234567"


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    EMAIL_HOST="smtp.example.test",
    DEFAULT_FROM_EMAIL="help@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class GuestOrderAccessTests(TestCase):
    def setUp(self):
        self.order = Order.objects.create(
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            request_fingerprint="synthetic",
            contact={"email": EMAIL, "phone": PHONE},
            address={"address": "Private address"},
            payment_method="cod",
            status="confirmed",
        )

    def track(self, email=EMAIL):
        return self.client.post(
            reverse("track-order"),
            {"reference": self.order.number, "email": email},
            secure=True,
        )

    def email_link(self):
        call_command("send_customer_account_email", stdout=StringIO())
        return urlsplit(mail.outbox[-1].body.splitlines()[-1]).path

    def customer(self, name, email, phone=""):
        user = get_user_model().objects.create_user(name, email=email)
        return CustomerProfile.objects.create(
            user=user,
            email=email,
            email_verified_at=timezone.now(),
            phone=phone,
            phone_verified_at=timezone.now() if phone else None,
        )

    def test_guest_tracking_shows_status_only_for_matching_reference_and_email(self):
        from decimal import Decimal

        self.order.total = Decimal("1234.00")
        self.order.save(update_fields=("total",))
        mismatch = self.track("wrong@example.test")
        self.assertEqual(mismatch.status_code, 200)
        self.assertContains(mismatch, "could not find an order matching")
        # Submitted values stay in the form; no tracking result is shown.
        self.assertNotContains(mismatch, "Current order status")
        self.assertFalse(OrderAccessChallenge.objects.exists())
        found = self.track()
        self.assertEqual(found.status_code, 200)
        self.assertContains(found, self.order.number)
        self.assertContains(found, "Order Confirmed")
        self.assertContains(found, "Track another order")
        self.assertNotContains(found, "Private address")
        self.assertNotContains(found, PHONE)
        self.assertNotContains(found, "1,234.00")
        self.assertNotContains(found, "1234.00")
        self.assertNotContains(found, "<dt>Payment method</dt>")

    def test_guest_tracking_also_matches_signed_in_orders_by_reference_and_email(self):
        user = get_user_model().objects.create_user("owner", email=EMAIL)
        owned = Order.objects.create(
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            request_fingerprint="synthetic",
            user=user,
            contact={"email": EMAIL, "phone": PHONE},
            address={"address": "Private address"},
            payment_method="cod",
            status="shipped",
        )
        found = self.client.post(
            reverse("track-order"),
            {"reference": owned.number, "email": EMAIL},
            secure=True,
        )
        self.assertContains(found, owned.number)
        self.assertContains(found, "Out for Delivery")
        self.assertNotContains(found, "Private address")
        self.assertNotContains(found, PHONE)

    def test_guest_tracking_rejects_missing_and_invalid_fields(self):
        url = reverse("track-order")
        missing = self.client.post(url, {"reference": "", "email": ""}, secure=True)
        self.assertContains(missing, "This field is required")
        self.assertNotContains(missing, self.order.number)
        invalid = self.client.post(
            url, {"reference": self.order.number, "email": "not-an-email"}, secure=True
        )
        # The submitted reference is preserved in the form; no result is shown.
        self.assertNotContains(invalid, "Current order status")
        self.assertFalse(OrderAccessChallenge.objects.exists())

    def test_expired_and_changed_contact_links_fail(self):
        profile = self.customer("shopper", EMAIL)
        self.client.force_login(profile.user)
        route = reverse("customer:claim-order")
        self.client.post(route, {"reference": self.order.number}, secure=True)
        link = self.email_link()
        self.order.contact = {"email": "changed@example.test", "phone": PHONE}
        self.order.save(update_fields=("contact",))
        self.assertContains(self.client.post(link, secure=True), "invalid or expired")
        self.order.contact = {"email": EMAIL, "phone": PHONE}
        self.order.save(update_fields=("contact",))
        self.client.post(route, {"reference": self.order.number}, secure=True)
        new_link = self.email_link()
        OrderAccessChallenge.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.client.post(new_link, secure=True), "invalid or expired")

    def test_verified_guest_progress_advances_when_admin_confirms_order(self):
        self.order.status = "placed"
        self.order.save(update_fields=["status"])
        session = self.client.session
        session["verified_guest_order"] = {
            "order": str(self.order.public_id),
            "contact": email_key(EMAIL),
            "expires": (timezone.now() + timedelta(minutes=10)).timestamp(),
        }
        session.save()
        url = reverse("track-order")
        response = self.client.get(url, secure=True)
        self.assertContains(response, "Awaiting confirmation")
        self.assertNotContains(response, "Private address")
        steps = {step["status"]: step["state"] for step in response.context["order_progress"]}
        self.assertEqual(steps["placed"], "completed")
        self.assertEqual(steps["confirmed"], "current")

        admin = Client()
        admin.force_login(get_user_model().objects.create_superuser("confirm-guest-order"))
        response = admin.post(
            reverse("admin:order-status", args=[self.order.public_id]),
            {"status": "confirmed", "expected_status": "placed"},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.get(url, secure=True)
        steps = {step["status"]: step["state"] for step in response.context["order_progress"]}
        self.assertEqual(steps["confirmed"], "completed")
        self.assertEqual(steps["processing"], "current")
        self.assertNotContains(response, "Private address")

    def test_claim_uses_verified_email_without_phone_and_preserves_snapshots(self):
        profile = self.customer("shopper", EMAIL)
        route = reverse("customer:claim-order")
        self.client.force_login(profile.user)
        self.client.post(route, {"reference": self.order.number}, secure=True)
        link = self.email_link()
        other = Client()
        other.force_login(self.customer("other", "other@example.test", PHONE).user)
        self.assertContains(other.get(link, secure=True), "invalid or expired")
        self.assertContains(other.post(link, secure=True), "invalid or expired")
        confirmation = self.client.get(link, secure=True)
        self.assertContains(confirmation, "Add order to My Orders")
        self.assertNotContains(confirmation, self.order.number)
        self.assertNotContains(confirmation, "Private address")
        self.assertNotContains(
            self.client.get(reverse("customer:orders"), secure=True), self.order.number
        )
        original_contact, original_address = self.order.contact, self.order.address
        detail = reverse("customer:order-detail", args=[self.order.public_id])
        self.assertRedirects(
            self.client.post(link, secure=True), detail, fetch_redirect_response=False
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.user_id, profile.user_id)
        self.assertEqual(self.order.contact, original_contact)
        self.assertEqual(self.order.address, original_address)
        self.assertContains(
            self.client.get(reverse("customer:orders"), secure=True), self.order.number
        )
        self.assertRedirects(
            self.client.post(link, secure=True), detail, fetch_redirect_response=False
        )
        event = AuditEvent.objects.get(action="customer_claimed_order")
        self.assertEqual(event.actor_id, profile.user_id)
        self.assertContains(other.post(link, secure=True), "invalid or expired")

    def test_confirmation_rechecks_verified_email_and_ownership_before_assignment(self):
        profile = self.customer("shopper", EMAIL, PHONE)
        self.client.force_login(profile.user)
        route = reverse("customer:claim-order")
        self.client.post(route, {"reference": self.order.number}, secure=True)
        link = self.email_link()

        profile.email_verified_at = None
        profile.save(update_fields=["email_verified_at"])
        self.assertContains(self.client.get(link, secure=True), "invalid or expired")
        self.assertContains(self.client.post(link, secure=True), "invalid or expired")
        self.assertFalse(OrderAccessChallenge.objects.get().consumed_at)

        profile.email_verified_at = timezone.now()
        profile.save(update_fields=["email_verified_at"])
        other = self.customer("other", "other@example.test", PHONE)
        self.order.user = other.user
        self.order.save(update_fields=["user"])
        self.assertContains(self.client.post(link, secure=True), "invalid or expired")
        self.order.refresh_from_db()
        self.assertEqual(self.order.user_id, other.user_id)
        self.assertFalse(AuditEvent.objects.filter(action="customer_claimed_order").exists())


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class GuestOrderClaimConcurrencyTests(TransactionTestCase):
    @override_settings(
        EMAIL_HOST="smtp.example.test",
        DEFAULT_FROM_EMAIL="help@example.test",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_claim_link_is_sent_without_waiting_for_the_scheduled_command(self):
        user = get_user_model().objects.create_user("claimant", email=EMAIL)
        CustomerProfile.objects.create(user=user, email=EMAIL, email_verified_at=timezone.now())
        order = Order.objects.create(
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            request_fingerprint="test",
            contact={"email": EMAIL},
            address={},
            payment_method="cod",
        )
        started = []

        def start(**kwargs):
            started.append(Thread(**kwargs))
            return started[-1]

        client = Client()
        client.force_login(user)
        with patch("access.customer_auth.Thread", side_effect=start):
            client.post(reverse("customer:claim-order"), {"reference": order.number}, secure=True)
            for thread in started:
                thread.join(timeout=10)
        self.assertEqual(len(started), 1)
        self.assertEqual([message.to for message in mail.outbox], [[EMAIL]])
        self.assertIsNotNone(OrderAccessChallenge.objects.get().sent_at)
        path = urlsplit(mail.outbox[0].body.splitlines()[-1]).path
        client.post(path, secure=True)
        order.refresh_from_db()
        self.assertEqual(order.user_id, user.pk)

    def test_two_confirmations_only_record_one_claim(self):
        user = get_user_model().objects.create_user("claimant", email=EMAIL)
        profile = CustomerProfile.objects.create(
            user=user, email=EMAIL, email_verified_at=timezone.now()
        )
        order = Order.objects.create(
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            request_fingerprint="test",
            contact={"email": EMAIL},
            address={},
            payment_method="cod",
        )
        challenge = OrderAccessChallenge.objects.create(
            order=order,
            claimant=profile,
            contact_key=email_key(EMAIL),
            expires_at=timezone.now() + timedelta(minutes=5),
            sent_at=timezone.now(),
        )
        token = signing.dumps(str(challenge.pk), salt=ORDER_ACCESS_SALT)
        path = reverse("confirm-order-access", args=[token])
        barrier = Barrier(2)

        def confirm():
            close_old_connections()
            try:
                client = Client()
                client.force_login(user)
                barrier.wait(timeout=5)
                return client.post(path, secure=True).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: confirm(), range(2)))
        self.assertEqual(results, [302, 302])
        self.assertEqual(AuditEvent.objects.filter(action="customer_claimed_order").count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.user_id, user.pk)
