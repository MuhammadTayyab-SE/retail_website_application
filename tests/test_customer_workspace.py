import re
from io import StringIO
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerEmailRequest, CustomerProfile
from catalog.models import StorefrontSettings


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    EMAIL_HOST="smtp.example.test",
    DEFAULT_FROM_EMAIL="help@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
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

    def test_refund_page_follows_buy_again_and_shows_only_saved_store_details(self):
        url = reverse("customer:refund")
        StorefrontSettings.objects.update_or_create(
            pk=1, defaults={"store_phone": "0300 1234567", "store_address": "5 Market Road"}
        )
        page = self.client.get(url, secure=True)
        self.assertContains(page, "contact the store owner directly")
        main = page.content.decode().split('class="customer-account-main"', 1)[1]
        main = main.split("<footer", 1)[0]
        self.assertIn('href="tel:03001234567"', main)
        self.assertIn("5 Market Road", main)
        self.assertNotIn("Open map", main)
        self.assertNotIn("<form", main)
        menu = page.content.decode().split('class="customer-account-sidebar"', 1)[1]
        links = re.findall(r'<a data-live-shop href="([^"]+)"', menu)
        self.assertEqual(links[links.index(reverse("customer:buy-again-history")) + 1], url)
        self.assertIn(f'href="{url}" aria-current="page"', menu)

        StorefrontSettings.objects.update(store_phone="", store_address="")
        page = self.client.get(url, secure=True)
        self.assertContains(page, "contact details are not listed here yet")
        self.assertNotContains(page, "Call the store")

    def test_refund_page_requires_sign_in(self):
        url = reverse("customer:refund")
        response = Client().get(url, secure=True)
        self.assertRedirects(
            response, f"{reverse('customer:login')}?next={url}", fetch_redirect_response=False
        )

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

    def test_profile_phone_saves_a_normalized_number_without_verification(self):
        route = reverse("customer:phone-change")
        self.assertContains(self.client.get(route, secure=True), 'name="phone_region"')
        invalid = self.client.post(route, {"phone": "invalid", "phone_region": "PK"}, secure=True)
        self.assertContains(invalid, "Enter a valid Pakistani mobile number")
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.phone)
        response = self.client.post(
            route, {"phone": "0323-1234567", "phone_region": "PK"}, secure=True
        )
        self.assertEqual(response["Location"], reverse("customer:profile"))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone, "+923231234567")
        self.assertIsNone(self.profile.phone_verified_at)

    def test_navigation_keeps_the_store_and_account_menus_separate(self):
        account = self.client.get(reverse("customer:addresses"), secure=True)
        self.assertContains(account, 'id="storefront-account-drawer"')
        self.assertContains(account, 'id="storefront-mobile-menu"')
        self.assertContains(account, 'class="customer-account-sidebar"')
        self.assertContains(account, "catalog/storefront/account-menu.js")
        self.assertNotContains(account, 'id="rtsb-cart-float-menu"')
        self.assertContains(account, 'aria-controls="homepage-cart-drawer"')
        self.assertContains(account, 'href="/account/addresses/" aria-current="page"', count=3)
        home = self.client.get(reverse("home"), secure=True)
        self.assertContains(home, 'id="storefront-account-drawer"')
        self.assertContains(home, 'id="rtsb-cart-float-menu"')
        guest = Client().get(reverse("home"), secure=True)
        self.assertContains(guest, 'href="/account/sign-in/" aria-label="Customer account"')
        self.assertNotContains(guest, 'id="storefront-account-drawer"')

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
