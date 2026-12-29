import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import close_old_connections
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.customer_phone import send_code, verify_code
from access.models import CheckoutPhoneChallenge, CustomerAuthSettings, CustomerProfile
from checkout.models import Order
from tests.customer_phone_fixtures import TestPhoneBackend, phone_admin_fields
from tests.test_checkout import details, fixture

PHONE = "+923001234567"
TEST_BACKEND = "tests.customer_phone_fixtures.TestPhoneBackend"


@override_settings(
    ALLOWED_HOSTS=["testserver"], CUSTOMER_PHONE_BACKEND=TEST_BACKEND, CUSTOMER_PHONE_REGION="PK"
)
class CustomerPhoneVerificationTests(TestCase):
    def setUp(self):
        self.product, _ = fixture()
        TestPhoneBackend.outbox.clear()
        TestPhoneBackend.unavailable.clear()
        self.addCleanup(TestPhoneBackend.unavailable.clear)
        CustomerAuthSettings.objects.filter(pk=1).update(sms_enabled=True, whatsapp_enabled=True)

    def phone(self, action, client=None, **values):
        return (client or self.client).post(
            reverse("checkout-phone"),
            {"action": action, "phone": PHONE, **values},
            content_type="application/json",
            secure=True,
        )

    def payload(self, client=None):
        client = client or self.client
        self.assertNotContains(client.get(reverse("checkout")), "checkout-phone-verification")
        items = [{"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}]
        quote = client.post(
            reverse("checkout-quote"),
            {"items": items, "city": "Lahore", "delivery_method": "delivery"},
            content_type="application/json",
        )
        return {"items": items, "details": details(), "quote_token": quote.json()["quote_token"]}

    def submit(self, payload, client=None):
        return (client or self.client).post(
            reverse("checkout-place"), json.dumps(payload), content_type="application/json"
        )

    @override_settings(CUSTOMER_PHONE_BACKEND="", CUSTOMER_DEV_PHONE_OUTBOX=False)
    def test_guest_can_place_order_without_phone_proof_but_needs_a_valid_contact_number(self):
        payload = self.payload()
        payload["details"]["phone"] = "invalid number"
        response = self.submit(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("phone", response.json()["fields"])
        self.assertFalse(Order.objects.exists())

        payload["details"]["phone"] = "0300 1234567"
        confirmation = self.submit(payload)
        self.assertEqual(confirmation.status_code, 200)
        order = Order.objects.get()
        self.assertIsNone(order.user)
        self.assertEqual(order.contact["phone"], PHONE)
        self.assertFalse(CheckoutPhoneChallenge.objects.exists())
        self.assertEqual(self.submit(payload).json(), confirmation.json())

    def test_local_outbox_can_still_verify_a_phone(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            override_settings(
                DEBUG=True,
                CUSTOMER_PHONE_BACKEND="",
                CUSTOMER_DEV_PHONE_OUTBOX=True,
                CUSTOMER_PHONE_FILE_PATH=folder,
            ),
        ):
            sent = self.phone("send", channel="sms")
            self.assertContains(sent, "Code written to the local phone outbox.")
            outbox = list(Path(folder).glob("*.txt"))
            self.assertEqual(len(outbox), 1)
            code = outbox[0].read_text(encoding="utf-8").splitlines()[-1].split(": ", 1)[1]
            self.assertEqual(self.phone("verify", code=code).status_code, 200)

    def test_session_account_and_delivery_fallback(self):
        TestPhoneBackend.unavailable.add("sms")
        self.assertEqual(self.phone("send", channel="sms").status_code, 400)
        self.assertFalse(CheckoutPhoneChallenge.objects.exists())
        self.assertEqual(self.phone("send", channel="whatsapp").status_code, 200)
        self.assertEqual(self.phone("send", channel="whatsapp").status_code, 400)
        channel, _, code = TestPhoneBackend.outbox[-1]
        self.assertEqual(channel, "whatsapp")
        self.assertEqual(self.phone("verify", client=Client(), code=code).status_code, 400)
        self.assertEqual(self.phone("verify", code=code).status_code, 200)
        user = get_user_model().objects.create_user("customer")
        self.client.force_login(user)
        self.assertEqual(self.phone("verify", code=code).status_code, 400)

    @override_settings(CUSTOMER_PHONE_BACKEND="", CUSTOMER_DEV_PHONE_OUTBOX=False)
    def test_signed_in_customer_can_place_order_without_phone_proof(self):
        user = get_user_model().objects.create_user("customer", email="customer@example.test")
        profile = CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )
        self.client.force_login(user)
        self.assertEqual(self.submit(self.payload()).status_code, 200)
        self.assertEqual(Order.objects.get().user_id, user.pk)
        self.assertFalse(CheckoutPhoneChallenge.objects.exists())
        self.assertIsNone(profile.phone_verified_at)

    def test_attempt_limits_expiry_and_new_codes(self):
        self.phone("send", channel="sms")
        old_code = TestPhoneBackend.outbox[-1][2]
        wrong_code = "000000" if old_code != "000000" else "000001"
        for _ in range(5):
            self.assertEqual(self.phone("verify", code=wrong_code).status_code, 400)
        self.assertEqual(CheckoutPhoneChallenge.objects.get().attempts, 5)
        self.assertEqual(self.phone("verify", code=old_code).status_code, 400)
        relative = timezone.now() - timedelta(seconds=1)
        CheckoutPhoneChallenge.objects.update(resend_at=relative)
        self.phone("send", channel="whatsapp")
        code = TestPhoneBackend.outbox[-1][2]
        CheckoutPhoneChallenge.objects.update(expires_at=relative)
        self.assertEqual(self.phone("verify", code=code).status_code, 400)

    def test_admin_checks_readiness_and_configuration_bounds(self):
        self.client.force_login(get_user_model().objects.create_superuser("owner"))
        route = reverse("admin:access_customerauthsettings_change", args=[1])
        fields = {**phone_admin_fields(), "sms_enabled": "on", "phone_code_expiry": 900}
        with override_settings(CUSTOMER_PHONE_BACKEND=""):
            invalid = self.client.post(route, fields)
        self.assertContains(invalid, "Configure this delivery channel")
        self.assertContains(invalid, "less than or equal to 600")
        fields["phone_code_expiry"] = 180
        self.assertEqual(self.client.post(route, fields).status_code, 302)
        self.assertEqual(CustomerAuthSettings.objects.get().phone_code_expiry, 180)

    @override_settings(DEBUG=False)
    def test_public_phone_endpoint_requires_https_in_production(self):
        response = self.client.post(
            reverse("checkout-phone"),
            {"action": "send", "phone": PHONE, "channel": "sms"},
            content_type="application/json",
        )
        self.assertContains(response, "Phone verification requires HTTPS.", status_code=400)
        self.assertFalse(CheckoutPhoneChallenge.objects.exists())
        self.assertFalse(TestPhoneBackend.outbox)


@override_settings(CUSTOMER_PHONE_BACKEND=TEST_BACKEND)
class CustomerPhoneConcurrencyTests(TransactionTestCase):
    def test_only_one_concurrent_confirmation_can_consume_the_code(self):
        CustomerAuthSettings.objects.update_or_create(pk=1, defaults={"sms_enabled": True})
        owner = "synthetic-checkout"
        request = RequestFactory().post("/checkout/phone/")
        request.user = AnonymousUser()
        send_code(request, owner, PHONE, "sms")
        code = TestPhoneBackend.outbox[-1][2]
        barrier = Barrier(2)

        def confirm():
            close_old_connections()
            try:
                thread_request = RequestFactory().post("/checkout/phone/")
                thread_request.user = AnonymousUser()
                barrier.wait(timeout=5)
                return verify_code(thread_request, owner, PHONE, code)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: confirm(), range(2)))
        self.assertEqual(sorted(results), [False, True])
