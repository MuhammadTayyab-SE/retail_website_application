import re
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.customer_auth import queue_account_email, visitor_address
from access.models import CustomerAuthSettings, CustomerEmailRequest, CustomerProfile
from catalog.models import Category
from checkout.models import Coupon, DeliveryPolicy
from config.checks import database_account, live_settings
from tests.catalog_fixtures import create_product
from tests.customer_email_fixtures import emailed_code

PASSWORD = "Synthetic-password-129!"
OTHER_PASSWORD = "Another-password-448!"


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    DEFAULT_FROM_EMAIL="accounts@example.test",
    EMAIL_HOST="smtp.example.test",
)
class AccountProtectionTests(TestCase):
    email = "shopper@example.test"

    @classmethod
    def setUpTestData(cls):
        CustomerAuthSettings.objects.update_or_create(pk=1, defaults={"registration_enabled": True})

    def signup(self, client, password, **extra):
        return client.post(
            reverse("customer:signup"),
            {
                "name": "Shopper",
                "email": self.email,
                "password": password,
                "password_confirmation": password,
                **extra,
            },
            secure=True,
        )

    def enter_code(self, client):
        call_command("send_customer_account_email", stdout=StringIO())
        response = client.post(
            reverse("customer:check-email"), {"code": emailed_code()}, secure=True
        )
        return client.get(response.url, secure=True)

    def sign_in(self, password):
        self.client.logout()
        self.client.post(
            reverse("customer:login"), {"email": self.email, "password": password}, secure=True
        )
        return "_auth_user_id" in self.client.session

    def test_password_chosen_by_a_stranger_never_works(self):
        stranger, owner = self.client_class(), self.client_class()
        self.signup(stranger, OTHER_PASSWORD)
        self.signup(owner, PASSWORD)
        self.signup(stranger, OTHER_PASSWORD)
        self.enter_code(owner)
        self.assertFalse(self.sign_in(OTHER_PASSWORD))
        self.assertTrue(self.sign_in(PASSWORD))

    def test_confirming_in_another_browser_asks_for_a_new_password(self):
        self.signup(self.client_class(), OTHER_PASSWORD)
        owner = self.client_class()
        owner.post(reverse("customer:resend"), {"email": self.email}, secure=True)
        page = self.enter_code(owner)
        self.assertContains(page, "Choose your password.")
        self.assertFalse(self.sign_in(OTHER_PASSWORD))
        owner.post(
            page.request["PATH_INFO"],
            {"new_password1": PASSWORD, "new_password2": PASSWORD},
            secure=True,
        )
        self.assertTrue(self.sign_in(PASSWORD))

    def test_automated_signup_looks_accepted_but_creates_nothing(self):
        response = self.signup(self.client, PASSWORD, leave_blank="https://spam.example")
        self.assertEqual(response.url, reverse("customer:check-email"))
        self.assertFalse(CustomerProfile.objects.exists())

    def test_one_mailbox_gets_a_limited_number_of_emails_a_day(self):
        self.signup(self.client, PASSWORD)
        profile = CustomerProfile.objects.get()
        for _ in range(30):
            queue_account_email(profile, verify=True)
        self.assertEqual(CustomerEmailRequest.objects.count(), 20)

    def test_clean_up_removes_only_old_unconfirmed_signups(self):
        users = get_user_model().objects
        old = timezone.now() - timedelta(days=8)
        for name, joined, verified in (
            ("old", old, None),
            ("new", timezone.now(), None),
            ("confirmed", old, old),
        ):
            user = users.create_user(name, email=f"{name}@example.test", date_joined=joined)
            CustomerProfile.objects.create(user=user, email=user.email, email_verified_at=verified)
        users.create_user("worker", is_staff=True, date_joined=old)
        call_command("clean_up", stdout=StringIO())
        self.assertCountEqual(
            users.values_list("username", flat=True), ["new", "confirmed", "worker"]
        )


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    ADMIN_SIGN_IN_CODES=True,
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    DEFAULT_FROM_EMAIL="accounts@example.test",
    EMAIL_HOST="smtp.example.test",
)
class AdminSignInCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser(
            "owner", email="owner@example.test", password=PASSWORD
        )

    def enter_password(self, password=PASSWORD):
        return self.client.post(
            reverse("admin:login") + "?next=/admin/orders/",
            {"username": "owner", "password": password},
        )

    def enter_code(self, code):
        return self.client.post(reverse("admin:login-code"), {"code": code})

    def test_password_alone_does_not_sign_in(self):
        self.assertRedirects(self.enter_password(), reverse("admin:login-code"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(mail.outbox[0].to, ["owner@example.test"])
        code = emailed_code()
        self.assertContains(self.enter_code(f"{(int(code) + 1) % 10**6:06d}"), "incorrect")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(self.enter_code(code).url, "/admin/orders/")
        self.assertIn("_auth_user_id", self.client.session)
        self.assertLessEqual(self.client.session.get_expiry_age(), 12 * 60 * 60)

    def test_wrong_password_sends_no_code(self):
        self.assertContains(self.enter_password("Incorrect"), "Please enter the correct")
        self.assertEqual(mail.outbox, [])
        self.assertRedirects(self.client.get(reverse("admin:login-code")), reverse("admin:login"))

    def test_code_guesses_are_limited_and_password_change_cancels_the_code(self):
        self.enter_password()
        code = emailed_code()
        self.owner.set_password(OTHER_PASSWORD)
        self.owner.save()
        self.assertContains(self.enter_code(code), "incorrect")
        for _ in range(9):
            self.enter_code("000000")
        self.assertContains(self.enter_code(code), "Too many attempts")

    def test_account_without_email_is_told_what_to_do(self):
        get_user_model().objects.update(email="")
        self.assertContains(self.enter_password(), "has no email address")


@override_settings(ALLOWED_HOSTS=["testserver"])
class CheckoutProtectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        category = Category.objects.create(name="Pantry")
        cls.product = create_product(
            name="Milk",
            category=category,
            sku="MILK-1",
            unit="each",
            stock=5,
            regular_price=Decimal("100"),
        )
        DeliveryPolicy.objects.update_or_create(pk=1, defaults={"enabled": True})
        Coupon.objects.create(code="SAVE10", title="Save", discount_percent=Decimal("10"))

    def quote(self, code, address="10.0.0.1"):
        variant = self.product.variants.get()
        return self.client.post(
            reverse("checkout-quote"),
            {
                "items": [{"id": f"live-{self.product.pk}:{variant.pk}", "quantity": 1}],
                "coupon_code": code,
            },
            content_type="application/json",
            REMOTE_ADDR=address,
        ).json()

    def test_guessing_coupon_codes_stops_after_twenty_tries(self):
        for number in range(20):
            self.assertIn("not valid", self.quote(f"GUESS{number}")["coupon_error"])
        self.assertIn("Too many coupon codes", self.quote("SAVE10")["coupon_error"])
        self.assertEqual(self.quote("")["coupon_error"], "")
        self.assertEqual(self.quote("SAVE10", address="10.0.0.2")["coupon_error"], "")


class VisitorAddressTests(SimpleTestCase):
    def test_ipv6_network_counts_as_one_visitor(self):
        def visitor(address):
            return visitor_address(RequestFactory().get("/", REMOTE_ADDR=address))

        self.assertEqual(visitor("2001:db8:1:2::1"), visitor("2001:db8:1:2:ffff::9"))
        self.assertNotEqual(visitor("2001:db8:1:2::1"), visitor("2001:db8:1:3::1"))
        self.assertEqual(visitor("::ffff:203.0.113.9"), visitor("203.0.113.9"))


@override_settings(ALLOWED_HOSTS=["testserver"])
class LiveSiteTests(TestCase):
    def test_every_inline_script_is_allowed_by_the_content_policy(self):
        owner = get_user_model().objects.create_superuser("owner", password=PASSWORD)
        for name in ("home", "shop", "admin:login", "admin:index", "admin:catalog_product_add"):
            if name == "admin:index":
                self.client.force_login(owner)
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                policy = response.headers["Content-Security-Policy"]
                nonce = re.search(r"'nonce-([^']+)'", policy)[1]
                self.assertNotIn("script-src 'self' 'unsafe-inline'", policy)
                for tag in re.findall(r"<script\b[^>]*>", response.content.decode()):
                    if " src=" not in tag and "json" not in tag:
                        self.assertIn(f'nonce="{nonce}"', tag)

    @override_settings(
        BEHIND_HTTPS_PROXY=False, CUSTOMER_ACCOUNT_ORIGIN="", ADMIN_SIGN_IN_CODES=False
    )
    def test_going_live_checks_name_what_is_missing(self):
        self.assertEqual(
            [problem.id for problem in live_settings(None)],
            ["store.E001", "store.E002", "store.E003", "store.W001"],
        )
        # Tests need an account that can create databases, which the live site must not have.
        self.assertEqual([problem.id for problem in database_account(None)], ["store.E005"])

    def test_live_settings_are_validated(self):
        from config.environment import configuration

        env = {
            "DJANGO_SECRET_KEY": "x" * 64,
            "DJANGO_DEBUG": "false",
            "DJANGO_ALLOWED_HOSTS": "testserver",
            "DB_NAME": "retail_live",
            "DB_TEST_NAME": "test_retail_live",
            "DB_USER": "retail_app",
            "DB_PASSWORD": "synthetic",
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "5432",
        }
        self.assertEqual(configuration(env)["HSTS_SECONDS"], 3600)
        for name in ("DB_SSLMODE", "DJANGO_HSTS_SECONDS", "ADMIN_SIGN_IN_CODES"):
            with self.subTest(name=name), self.assertRaisesMessage(ImproperlyConfigured, name):
                configuration({**env, name: "sometimes"})

    def test_email_failure_does_not_sign_in(self):
        get_user_model().objects.create_superuser("owner", "owner@example.test", PASSWORD)
        with (
            override_settings(
                ADMIN_SIGN_IN_CODES=True,
                CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
                DEFAULT_FROM_EMAIL="accounts@example.test",
                EMAIL_HOST="smtp.example.test",
            ),
            patch("config.admin_sign_in.send_mail", side_effect=OSError),
        ):
            response = self.client.post(
                reverse("admin:login"), {"username": "owner", "password": PASSWORD}
            )
        self.assertContains(response, "could not be sent")
        self.assertNotIn("_auth_user_id", self.client.session)
