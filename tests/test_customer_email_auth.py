from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email import message_from_bytes
from io import StringIO
from pathlib import Path
from smtplib import SMTPException
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.management import call_command
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.customer_auth import verification_token
from access.models import (
    AuditEvent,
    CustomerAuthSettings,
    CustomerAuthThrottle,
    CustomerEmailRequest,
    CustomerProfile,
)
from tests.customer_phone_fixtures import phone_admin_fields


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    EMAIL_HOST="smtp.example.test",
    DEFAULT_FROM_EMAIL="security@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class CustomerEmailAuthenticationTests(TestCase):
    password = "Correct-Bundle!58"
    replacement = "Another-Strong!176"

    def setUp(self):
        CustomerAuthSettings.objects.filter(pk=1).update(registration_enabled=True)

    def signup(self, email="Shopper@Example.test", **overrides):
        return self.client.post(
            reverse("customer:signup"),
            {
                "name": "Example Shopper",
                "email": email,
                "password": self.password,
                "password_confirmation": self.password,
                **overrides,
            },
            secure=True,
        )

    def sign_in(self, email="shopper@example.test", *, password=None, client=None, **overrides):
        return (client or self.client).post(
            reverse("customer:login"),
            {"email": email, "password": password or self.password, **overrides},
            secure=True,
        )

    def deliver_queued_mail(self):
        call_command("send_customer_account_email", stdout=StringIO())

    def last_email_path(self):
        self.deliver_queued_mail()
        return urlsplit(mail.outbox[-1].body.splitlines()[-1]).path

    def verified_profile(self):
        user = get_user_model().objects.create_user(
            "test-customer", email="shopper@example.test", password=self.password
        )
        return CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )

    def test_registration_requires_verified_email_and_does_not_enumerate_duplicates(self):
        response = self.signup()
        self.assertRedirects(
            response, reverse("customer:check-email"), fetch_redirect_response=False
        )
        guidance = self.client.get(response.url, secure=True)
        self.assertContains(guidance, "Check your email")
        self.assertContains(guidance, reverse("customer:resend"))
        self.assertNotContains(guidance, "shopper@example.test")
        profile = CustomerProfile.objects.select_related("user").get()
        self.assertEqual(profile.email, "shopper@example.test")
        self.assertIsNone(profile.email_verified_at)
        self.assertFalse(profile.user.is_staff)
        self.assertTrue(profile.user.check_password(self.password))
        self.assertEqual(len(mail.outbox), 0)
        verify_path = self.last_email_path()
        self.assertEqual(mail.outbox[0].to, ["shopper@example.test"])
        duplicate = self.signup("SHOPPER@example.test")
        self.assertEqual(duplicate.url, response.url)
        self.assertEqual(CustomerProfile.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.sign_in().status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

        landing = self.client.get(verify_path, secure=True)
        self.assertContains(landing, "data-live-shop>Verify email</button>")
        self.assertEqual(landing.headers["Referrer-Policy"], "strict-origin")
        self.assertIn("no-store", landing.headers["Cache-Control"])
        profile.refresh_from_db()
        self.assertIsNone(profile.email_verified_at)
        self.assertEqual(self.client.post(verify_path, secure=True).status_code, 302)
        profile.refresh_from_db()
        self.assertIsNotNone(profile.email_verified_at)
        replay = self.client.post(verify_path, secure=True)
        self.assertContains(replay, "invalid or expired")
        signed_in = self.sign_in(next="//external.example/elsewhere")
        self.assertEqual(signed_in.url, reverse("customer:home"))
        self.assertContains(self.client.get(reverse("customer:home"), secure=True), profile.email)
        self.assertEqual(self.client.get(reverse("customer:logout"), secure=True).status_code, 405)
        self.assertEqual(self.client.post(reverse("customer:logout"), secure=True).status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(AuditEvent.objects.filter(details__icontains=profile.email).exists())

    def test_registration_stores_a_valid_phone_without_verifying_ownership(self):
        invalid = self.signup(phone="letters", phone_region="PK")
        self.assertContains(invalid, "Enter a valid Pakistani mobile number")
        self.assertFalse(CustomerProfile.objects.exists())

        response = self.signup(phone="0323-1234567", phone_region="PK")
        self.assertEqual(response.url, reverse("customer:check-email"))
        profile = CustomerProfile.objects.get()
        self.assertEqual(profile.phone, "+923231234567")
        self.assertIsNone(profile.phone_verified_at)
        self.assertIsNone(profile.email_verified_at)

    def test_registration_rejects_invalid_password_and_requires_csrf(self):
        response = self.signup(password_confirmation="Mismatch")
        self.assertContains(response, "Passwords must match.")
        self.assertFalse(CustomerProfile.objects.exists())
        protected = Client(enforce_csrf_checks=True)
        self.assertEqual(
            protected.post(
                reverse("customer:signup"), {"email": "test@example.test"}, secure=True
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse("customer:login")).status_code, 400)

    @override_settings(
        DEBUG=True,
        CUSTOMER_ACCOUNT_ORIGIN="http://127.0.0.1:8001",
        CUSTOMER_DEV_EMAIL_OUTBOX=True,
        EMAIL_HOST="",
        EMAIL_BACKEND="django.core.mail.backends.filebased.EmailBackend",
    )
    def test_local_outbox_allows_verified_signup_without_smtp(self):
        with TemporaryDirectory() as outbox, self.settings(EMAIL_FILE_PATH=outbox):
            login_url = reverse("customer:login")
            self.assertContains(self.client.get(login_url), reverse("customer:signup"))
            guidance = self.client.get(self.signup().url)
            self.assertContains(guidance, "check the email outbox")
            self.deliver_queued_mail()
            message_file = next(Path(outbox).glob("*.log"))
            message = message_from_bytes(message_file.read_bytes())
            self.assertEqual(message["To"], "shopper@example.test")
            body = message.get_payload(decode=True).decode("utf-8")
            verify_link = next(line for line in body.splitlines() if line.startswith("http://"))
            verify_path = urlsplit(verify_link).path
            self.assertEqual(self.client.post(verify_path).url, login_url)
            self.assertEqual(self.sign_in().url, reverse("customer:home"))

    def test_invalid_and_expired_verification_links_and_resend_limit(self):
        self.signup()
        profile = CustomerProfile.objects.get()
        expired = verification_token(profile)
        with patch("access.customer_auth.EMAIL_VERIFICATION_SECONDS", -1):
            response = self.client.post(
                reverse("customer:verify", args=[profile.pk, expired]), secure=True
            )
        self.assertContains(response, "invalid or expired")
        self.assertContains(
            self.client.post(reverse("customer:verify", args=[profile.pk, "invalid"]), secure=True),
            "invalid or expired",
        )
        for _ in range(6):
            self.client.post(reverse("customer:resend"), {"email": profile.email}, secure=True)
        self.deliver_queued_mail()
        self.assertEqual(len(mail.outbox), 5)
        self.assertRedirects(
            self.client.post(
                reverse("customer:resend"), {"email": "unknown@example.test"}, secure=True
            ),
            reverse("customer:check-email"),
            fetch_redirect_response=False,
        )
        self.client.post(self.last_email_path(), secure=True)
        profile.refresh_from_db()
        self.assertIsNotNone(profile.email_verified_at)

    def test_login_throttle_and_disabled_customer(self):
        profile = self.verified_profile()
        for _ in range(8):
            self.sign_in(password="Incorrect")
        self.assertContains(self.sign_in(), "Unable to sign in")
        CustomerAuthThrottle.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.sign_in().status_code, 302)
        profile.user.is_active = False
        profile.user.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(reverse("customer:home"), secure=True).status_code, 302)
        self.assertContains(self.sign_in(), "Unable to sign in")

    def test_password_reset_is_single_use_and_revokes_existing_session(self):
        profile = self.verified_profile()
        other_browser = Client()
        self.assertEqual(self.sign_in(client=other_browser).status_code, 302)
        reset = reverse("customer:reset-request")
        self.client.post(reset, {"email": "missing@example.test"}, secure=True)
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(reset, {"email": profile.email}, secure=True)
        reset_path = self.last_email_path()
        response = self.client.get(reset_path, secure=True)
        self.assertContains(response, 'name="new_password1"')
        profile.user.refresh_from_db()
        self.assertTrue(profile.user.check_password(self.password))
        payload = {"new_password1": self.replacement, "new_password2": self.replacement}
        self.assertEqual(self.client.post(reset_path, payload, secure=True).status_code, 302)
        self.assertEqual(other_browser.get(reverse("customer:home"), secure=True).status_code, 302)
        self.assertContains(
            self.client.post(reset_path, payload, secure=True), "invalid or expired"
        )
        self.assertEqual(self.sign_in(password=self.replacement).status_code, 302)

    def test_old_reset_token_and_staff_email_are_excluded(self):
        profile = self.verified_profile()
        with patch.object(
            default_token_generator, "_now", return_value=datetime.now() - timedelta(hours=2)
        ):
            token = default_token_generator.make_token(profile.user)
        expired = self.client.get(
            reverse("customer:reset-confirm", args=[profile.pk, token]), secure=True
        )
        self.assertContains(expired, "invalid or expired")
        staff = get_user_model().objects.create_superuser(
            "staff", email="staff@example.test", password=self.password
        )
        self.assertContains(self.sign_in(email=staff.email), "Unable to sign in")
        self.client.post(reverse("customer:reset-request"), {"email": staff.email}, secure=True)
        self.assertEqual(len(mail.outbox), 0)

    def test_password_change_preserves_current_session_and_revokes_others(self):
        self.verified_profile()
        self.sign_in()
        other_browser = Client()
        self.sign_in(client=other_browser)
        response = self.client.post(
            reverse("customer:password-change"),
            {
                "old_password": self.password,
                "new_password1": self.replacement,
                "new_password2": self.replacement,
            },
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(reverse("customer:home"), secure=True).status_code, 200)
        self.assertEqual(other_browser.get(reverse("customer:home"), secure=True).status_code, 302)

    def test_transport_failure_can_be_retried_without_duplicate_account(self):
        response = self.signup()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(CustomerProfile.objects.count(), 1)
        with patch("access.customer_auth.send_mail", side_effect=SMTPException("synthetic outage")):
            self.deliver_queued_mail()
        self.assertTrue(AuditEvent.objects.filter(action="customer_email_failed").exists())
        job = CustomerEmailRequest.objects.get()
        self.assertEqual(job.attempts, 1)
        self.assertGreater(job.available_at, timezone.now())
        CustomerEmailRequest.objects.update(available_at=timezone.now() - timedelta(seconds=1))
        self.deliver_queued_mail()
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(CustomerEmailRequest.objects.exists())

    def test_queued_email_is_discarded_if_contact_or_eligibility_changes(self):
        self.signup()
        CustomerProfile.objects.update(email="different@example.test")
        self.deliver_queued_mail()
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(CustomerEmailRequest.objects.exists())

    def test_admin_controls_registration_and_rejects_unconfigured_email(self):
        url = reverse("admin:access_customerauthsettings_change", args=[1])
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)
        self.client.force_login(get_user_model().objects.create_superuser("owner"))
        self.assertContains(
            self.client.get(reverse("admin:settings"), secure=True), "Customer authentication"
        )
        self.assertContains(self.client.get(url, secure=True), "Configured")
        disabled = self.client.post(url, {**phone_admin_fields(), "_save": "Save"}, secure=True)
        self.assertEqual(disabled.status_code, 302)
        self.assertFalse(CustomerAuthSettings.registration_is_enabled())
        self.assertTrue(
            AuditEvent.objects.filter(action="customer_registration_setting_changed").exists()
        )
        with override_settings(EMAIL_HOST=""):
            invalid = self.client.post(
                url,
                {**phone_admin_fields(), "registration_enabled": "on", "_save": "Save"},
                secure=True,
            )
            self.assertContains(invalid, "Configure the email transport")
            self.assertContains(self.signup(), "Registration is currently closed")
        self.assertFalse(CustomerAuthSettings.registration_is_enabled())


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class CustomerEmailConcurrencyTests(TransactionTestCase):
    def test_verification_link_is_consumed_only_once_across_requests(self):
        user = get_user_model().objects.create_user("concurrent-customer")
        profile = CustomerProfile.objects.create(user=user, email="concurrent@example.test")
        url = reverse("customer:verify", args=[profile.pk, verification_token(profile)])
        start = Barrier(2)

        def confirm():
            close_old_connections()
            try:
                start.wait(timeout=5)
                return Client().post(url, secure=True).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            requests = [executor.submit(confirm) for _ in range(2)]
            self.assertCountEqual([request.result(timeout=10) for request in requests], [200, 302])
        self.assertEqual(AuditEvent.objects.filter(action="customer_email_verified").count(), 1)
