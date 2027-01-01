import json

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.customer_forms import CustomerSignupForm
from access.models import CheckoutPhoneChallenge, CustomerAuthSettings, CustomerProfile
from access.phone_numbers import normalize_phone
from checkout.models import Order
from tests.test_checkout import details, fixture

PHONE = "+923001234567"


@override_settings(ALLOWED_HOSTS=["testserver"])
class CustomerContactPhoneTests(TestCase):
    def setUp(self):
        self.product, _ = fixture()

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
        client = client or self.client
        prepared = client.post(
            reverse("checkout-review"), json.dumps(payload), content_type="application/json"
        )
        if prepared.status_code != 200:
            return prepared
        return client.post(
            reverse("checkout-place"),
            {"accept_terms": True, "accept_returns": True},
            content_type="application/json",
        )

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

    def test_pakistani_input_formats_are_normalized_and_invalid_values_rejected(self):
        for value in (
            "3231234567",
            "03231234567",
            "+923231234567",
            "00923231234567",
            "0323-1234567",
        ):
            with self.subTest(value=value):
                self.assertEqual(normalize_phone(value, "PK"), "+923231234567")
        for value in ("abc03231234567", "323123", "923233231234567", "02134567890"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_phone(value, "PK")

    def test_phone_format_preview_detects_an_international_paste(self):
        response = self.client.post(
            reverse("validate-contact-phone"), {"phone": "00441217949876", "region": "PK"}
        )
        self.assertEqual(response.json(), {"region": "GB", "national": "1217949876"})
        self.assertEqual(normalize_phone("0121 794 9876", "GB"), "+441217949876")

    def test_admin_can_set_the_retailers_default_country(self):
        self.client.force_login(get_user_model().objects.create_superuser("owner"))
        route = reverse("admin:access_customerauthsettings_change", args=[1])
        self.assertContains(self.client.get(route), 'name="default_phone_country"')
        self.assertEqual(self.client.post(route, {"default_phone_country": "GB"}).status_code, 302)
        self.assertEqual(CustomerAuthSettings.objects.get(pk=1).default_phone_country, "GB")
        self.assertContains(self.client.get(reverse("checkout")), 'data-code="+44"')
        self.assertEqual(normalize_phone("0121 794 9876"), "+441217949876")

    def test_registration_phone_is_optional_and_validated(self):
        data = {
            "name": "Customer",
            "email": "customer@example.test",
            "password": "Long-Example-Passphrase!830",
            "password_confirmation": "Long-Example-Passphrase!830",
        }
        for number, expected in (("", ""), ("0323-1234567", "+923231234567")):
            form = CustomerSignupForm({**data, "phone": number, "phone_region": "PK"})
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data["phone"], expected)
        form = CustomerSignupForm({**data, "phone": "invalid", "phone_region": "PK"})
        self.assertIn("phone", form.errors)

    def test_checkout_draft_retains_phone_country_over_saved_profile(self):
        user = get_user_model().objects.create_user("shopper", email="shopper@example.test")
        CustomerProfile.objects.create(
            user=user, email=user.email, phone=PHONE, email_verified_at=timezone.now()
        )
        self.client.force_login(user)
        page = self.client.get(reverse("checkout"))
        self.assertContains(page, 'value="3001234567"')
        response = self.client.post(
            reverse("checkout-draft"),
            {"phone": "01217949876", "phone_region": "GB"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        page = self.client.get(reverse("checkout"))
        self.assertContains(page, 'value="01217949876"')
        self.assertContains(page, 'aria-label="Phone country, GB +44"')
