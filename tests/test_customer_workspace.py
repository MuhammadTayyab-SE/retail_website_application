from io import StringIO
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerAuthSettings, CustomerEmailRequest, CustomerProfile
from tests.customer_phone_fixtures import TestPhoneBackend


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    EMAIL_HOST="smtp.example.test",
    DEFAULT_FROM_EMAIL="help@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CUSTOMER_PHONE_BACKEND="tests.customer_phone_fixtures.TestPhoneBackend",
)
class CustomerWorkspaceTests(TestCase):
    password = "Original-Passphrase!58"

    def customer(self, name):
        user = get_user_model().objects.create_user(
            username=name, email=f"{name}@example.test", password=self.password, first_name=name
        )
        return CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )

    def setUp(self):
        self.profile = self.customer("shopper")
        self.client.force_login(self.profile.user)

    def address_data(self, label, **changes):
        return {
            "label": label,
            "first_name": "Retail",
            "last_name": "Shopper",
            "address": "119 West Road",
            "city": "Lahore",
            **changes,
        }

    def add_address(self, label, **changes):
        response = self.client.post(
            reverse("customer:address-add"),
            self.address_data(label, **changes),
            secure=True,
        )
        self.assertRedirects(response, reverse("customer:addresses"), fetch_redirect_response=False)
        return self.profile.addresses.get(label=label)

    def test_address_default_owner_scope_and_checkout_prefill(self):
        home = self.add_address("Home")
        self.assertTrue(home.is_default)
        office = self.add_address("Office", address="10 North Road", is_default="on")
        self.assertTrue(office.is_default)
        home.refresh_from_db()
        self.assertFalse(home.is_default)
        other_client = Client()
        other_client.force_login(self.customer("other").user)
        for route in ("address-edit", "address-delete", "address-default"):
            self.assertEqual(
                other_client.post(
                    reverse(f"customer:{route}", args=[office.pk]), secure=True
                ).status_code,
                404,
            )
        wrong = other_client.get(reverse("checkout"), {"address": office.pk}, secure=True)
        self.assertNotContains(wrong, "10 North Road")
        initial = self.client.get(reverse("checkout"), secure=True).context["form"].initial
        self.assertEqual(initial["address"], "10 North Road")
        explicit = self.client.get(reverse("checkout"), {"address": home.pk}, secure=True)
        self.assertEqual(explicit.context["form"].initial["address"], "119 West Road")
        self.client.post(reverse("customer:address-delete", args=[office.pk]), secure=True)
        self.assertTrue(self.profile.addresses.get(pk=home.pk).is_default)

    def test_guest_checkout_draft_survives_sign_in_without_overwriting_explicit_values(self):
        default = self.add_address("Home")
        guest = Client()
        checkout = reverse("checkout")
        guest.get(checkout, secure=True)
        response = guest.post(
            reverse("checkout-draft"),
            {
                "first_name": "Guest recipient",
                "landmark": "",
                "phone": "+923001234567",
                "code": "123456",
            },
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        sign_in = guest.post(
            reverse("customer:login"),
            {"email": self.profile.email, "password": self.password, "next": checkout},
            secure=True,
        )
        self.assertRedirects(sign_in, checkout, fetch_redirect_response=False)
        form = guest.get(checkout, secure=True).context["form"]
        self.assertEqual(form.initial["first_name"], "Guest recipient")
        self.assertEqual(form.initial["landmark"], "")
        self.assertEqual(form.initial["phone"], "+923001234567")
        self.assertEqual(form.initial["email"], self.profile.email)
        self.assertEqual(form.initial["address"], default.address)
        self.assertNotIn("code", guest.session["checkout_draft"])
        self.assertNotIn("first_name", Client().get(checkout, secure=True).context["form"].initial)

    def test_email_change_is_password_protected_verified_once_and_notifies_old_contact(self):
        url = reverse("customer:email-change")
        response = self.client.post(
            url, {"email": "new@example.test", "password": "incorrect"}, secure=True
        )
        self.assertContains(response, "Could not confirm your password")
        self.assertFalse(CustomerEmailRequest.objects.exists())
        self.client.post(url, {"email": "NEW@example.test", "password": self.password}, secure=True)
        call_command("send_customer_account_email", stdout=StringIO())
        self.assertEqual(mail.outbox[-1].to, ["new@example.test"])
        confirm = urlsplit(mail.outbox[-1].body.splitlines()[-1]).path
        self.assertContains(self.client.get(confirm, secure=True), "Confirm email address")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.email, "shopper@example.test")
        other = Client()
        other.force_login(self.customer("other").user)
        self.assertContains(other.post(confirm, secure=True), "invalid or expired")
        self.client.post(confirm, secure=True)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.email, "new@example.test")
        self.assertEqual(self.profile.user.email, "new@example.test")
        self.assertContains(self.client.post(confirm, secure=True), "invalid or expired")
        call_command("send_customer_account_email", stdout=StringIO())
        self.assertEqual(mail.outbox[-1].to, ["shopper@example.test"])
        self.assertIn("email changed", mail.outbox[-1].subject)

    def test_profile_phone_uses_separate_challenge_and_is_only_saved_on_verification(self):
        CustomerAuthSettings.objects.filter(pk=1).update(sms_enabled=True)
        route = reverse("customer:phone-change")
        phone = "+923001234567"
        self.client.post(route, {"action": "send", "phone": phone, "channel": "sms"}, secure=True)
        code = TestPhoneBackend.outbox[-1][2]
        not_checkout_code = self.client.post(
            reverse("checkout-phone"),
            {"action": "verify", "phone": phone, "code": code},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(not_checkout_code.status_code, 400)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.phone)
        self.client.post(route, {"action": "verify", "phone": phone, "code": code}, secure=True)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone, phone)
        self.assertIsNotNone(self.profile.phone_verified_at)

    def test_account_navigation_requires_verified_identity(self):
        guest = Client()
        url = reverse("customer:addresses")
        self.assertRedirects(
            guest.get(url, secure=True),
            f"{reverse('customer:login')}?next={url}",
            fetch_redirect_response=False,
        )
        self.profile.email_verified_at = None
        self.profile.save(update_fields=("email_verified_at",))
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)
