from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email import message_from_bytes
from io import StringIO
from pathlib import Path
from smtplib import SMTPException
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.management import call_command
from django.db import close_old_connections, connection, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.customer_auth import (
    deliver_account_email,
    queue_account_email,
    queue_email_change,
    register_customer,
    verify_email_code,
)
from access.models import (
    AuditEvent,
    CustomerAuthSettings,
    CustomerAuthThrottle,
    CustomerEmailCode,
    CustomerEmailRequest,
    CustomerProfile,
)
from tests.customer_email_fixtures import emailed_code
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

    def last_code(self):
        self.deliver_queued_mail()
        return emailed_code()

    def enter_code(self, code, *, client=None):
        return (client or self.client).post(
            reverse("customer:check-email"), {"code": code}, secure=True
        )

    def resend(self, email=None, *, client=None):
        data = {} if email is None else {"email": email}
        return (client or self.client).post(reverse("customer:resend"), data, secure=True)

    def expire_throttles(self):
        CustomerAuthThrottle.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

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
        code = self.last_code()
        self.assertNotIn("http", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ["shopper@example.test"])
        duplicate = self.signup("SHOPPER@example.test")
        self.assertEqual(duplicate.url, response.url)
        self.assertEqual(CustomerProfile.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.sign_in().status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

        self.assertContains(guidance, 'autocomplete="one-time-code"')
        self.assertEqual(guidance.headers["Referrer-Policy"], "strict-origin")
        self.assertIn("no-store", guidance.headers["Cache-Control"])
        self.assertNotIn(code, CustomerEmailCode.objects.get().verifier)
        self.assertRedirects(
            self.enter_code(f"{code[:3]} {code[3:]}"),
            reverse("customer:login"),
            fetch_redirect_response=False,
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        profile.refresh_from_db()
        self.assertIsNotNone(profile.email_verified_at)
        self.assertFalse(CustomerEmailCode.objects.exists())
        self.assertFalse(verify_email_code(profile.email, code))
        signed_in = self.sign_in(next="//external.example/elsewhere")
        self.assertEqual(signed_in.url, reverse("customer:home"))
        self.assertContains(self.client.get(reverse("customer:home"), secure=True), profile.email)
        self.assertEqual(self.client.get(reverse("customer:logout"), secure=True).status_code, 405)
        self.assertEqual(self.client.post(reverse("customer:logout"), secure=True).status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(AuditEvent.objects.filter(details__icontains=profile.email).exists())

    def test_signup_omits_phone_and_ignores_it_if_submitted(self):
        page = self.client.get(reverse("customer:signup"), secure=True)
        self.assertContains(page, 'name="email"')
        self.assertNotContains(page, 'name="phone"')
        self.assertNotContains(page, "Verify your email address before signing in.")

        response = self.signup(phone="0323-1234567", phone_region="PK")
        self.assertEqual(response.url, reverse("customer:check-email"))
        profile = CustomerProfile.objects.get()
        self.assertEqual(profile.phone, "")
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
            verified = self.client.post(
                reverse("customer:check-email"), {"code": emailed_code(body)}
            )
            self.assertEqual(verified.url, login_url)
            self.assertEqual(self.sign_in().url, reverse("customer:home"))

    def test_code_expires_and_is_bound_to_the_address(self):
        self.signup()
        code = self.last_code()
        CustomerEmailCode.objects.update(expires_at=timezone.now())
        self.assertContains(self.enter_code(code), "incorrect or expired")
        CustomerEmailCode.objects.update(expires_at=timezone.now() + timedelta(minutes=1))
        CustomerProfile.objects.update(email="different@example.test")
        self.assertFalse(verify_email_code("different@example.test", code))
        CustomerProfile.objects.update(email="shopper@example.test")
        self.assertTrue(verify_email_code("shopper@example.test", code))

    def test_code_stops_working_after_five_wrong_tries(self):
        self.signup()
        code = self.last_code()
        wrong = f"{(int(code) + 1) % 10**6:06d}"
        for malformed in ("", "12345", "abcdef", "١٢٣٤٥٦"):
            self.assertContains(self.enter_code(malformed), "Enter the 6-digit code.")
        self.assertEqual(CustomerEmailCode.objects.get().attempts, 0)
        for _ in range(5):
            self.assertContains(self.enter_code(wrong), "incorrect or expired")
        self.assertContains(self.enter_code(code), "incorrect or expired")
        self.assertIsNone(CustomerProfile.objects.get().email_verified_at)
        self.expire_throttles()
        self.resend()
        self.assertEqual(self.enter_code(self.last_code()).status_code, 302)

    def test_new_code_replaces_the_previous_one(self):
        self.signup()
        with patch("access.customer_auth.secrets.randbelow", side_effect=[7, 8]):
            self.assertEqual(self.last_code(), "000007")
            self.expire_throttles()
            self.resend()
            self.assertEqual(self.last_code(), "000008")
        self.assertContains(self.enter_code("000007"), "incorrect or expired")
        self.assertEqual(self.enter_code("000008").status_code, 302)

    def test_resend_waits_a_minute_and_is_limited_each_hour(self):
        self.signup()
        response = self.client.get(self.resend().url, secure=True)
        self.assertContains(response, "wait a minute")
        self.assertEqual(CustomerEmailRequest.objects.count(), 1)
        waits = CustomerAuthThrottle.objects.filter(
            expires_at__lte=timezone.now() + timedelta(minutes=2)
        )
        for _ in range(6):
            waits.update(expires_at=timezone.now() - timedelta(seconds=1))
            response = self.client.get(self.resend().url, secure=True)
        self.assertContains(response, "Too many codes requested")
        self.assertEqual(CustomerEmailRequest.objects.count(), 6)

    def test_code_page_does_not_reveal_whether_an_account_exists(self):
        profile = self.verified_profile()
        CustomerProfile.objects.create(
            user=get_user_model().objects.create_user("pending"), email="pending@example.test"
        )
        pages = []
        for email in (profile.email, "pending@example.test", "unknown@example.test"):
            shopper = Client()
            self.assertRedirects(
                self.resend(email, client=shopper),
                reverse("customer:check-email"),
                fetch_redirect_response=False,
            )
            shopper.get(reverse("customer:check-email"), secure=True)
            page = self.enter_code("123456", client=shopper)
            self.assertNotContains(page, email)
            pages.append((page.context["notice"], page.context["form"].errors))
        self.assertEqual(pages[0], pages[1])
        self.assertEqual(pages[1], pages[2])
        self.assertEqual(CustomerEmailRequest.objects.count(), 1)

    def test_code_can_be_entered_in_another_browser(self):
        self.signup()
        other = Client()
        self.assertRedirects(
            other.get(reverse("customer:check-email"), secure=True),
            reverse("customer:resend"),
            fetch_redirect_response=False,
        )
        self.expire_throttles()
        self.resend("shopper@example.test", client=other)
        self.assertEqual(self.enter_code(self.last_code(), client=other).status_code, 302)
        self.assertIsNotNone(CustomerProfile.objects.get().email_verified_at)

    def test_login_throttle_and_disabled_customer(self):
        profile = self.verified_profile()
        for _ in range(8):
            self.sign_in(password="Incorrect")
        self.assertContains(self.sign_in(), "Too many sign-in attempts")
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


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    EMAIL_HOST="smtp.example.test",
    DEFAULT_FROM_EMAIL="security@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class CustomerEmailConcurrencyTests(TransactionTestCase):
    def run_and_wait(self, action):
        """Run an action that queues an email and wait for the background send."""
        started = []

        def start(**kwargs):
            started.append(Thread(**kwargs))
            return started[-1]

        with patch("access.customer_auth.Thread", side_effect=start):
            action()
            for thread in started:
                thread.join(timeout=10)
        self.assertEqual(len(started), 1)

    def register(self):
        self.run_and_wait(
            lambda: register_customer("Concurrent", "concurrent@example.test", "Correct-Bundle!58")
        )

    def guess_together(self, codes):
        start = Barrier(len(codes))

        def guess(code):
            close_old_connections()
            try:
                start.wait(timeout=5)
                return bool(verify_email_code("concurrent@example.test", code))
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(codes)) as executor:
            return [
                result.result(timeout=10)
                for result in [executor.submit(guess, code) for code in codes]
            ]

    def test_code_is_sent_without_waiting_for_the_scheduled_command(self):
        self.register()
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(CustomerEmailRequest.objects.exists())
        self.assertTrue(verify_email_code("concurrent@example.test", emailed_code()))

    def test_links_are_sent_without_waiting_for_the_scheduled_command(self):
        user = get_user_model().objects.create_user(
            "verified", email="verified@example.test", password="Correct-Bundle!58"
        )
        profile = CustomerProfile.objects.create(
            user=user,
            email=user.email,
            email_verified_at=timezone.now(),
            pending_email="next@example.test",
            email_change_id=uuid4(),
        )
        for queue, recipient, text in (
            (lambda: queue_account_email(profile, verify=False), user.email, "/password/reset/"),
            (lambda: queue_email_change(profile), "next@example.test", "/security/email/confirm/"),
            (
                lambda: queue_email_change(profile, previous_email="old@example.test"),
                "old@example.test",
                "sign-in email for your customer account changed",
            ),
        ):
            with self.subTest(text=text):
                mail.outbox.clear()
                self.run_and_wait(queue)
                self.assertEqual([message.to for message in mail.outbox], [[recipient]])
                self.assertIn(text, mail.outbox[0].body)
        self.assertFalse(CustomerEmailRequest.objects.exists())

    def test_failed_immediate_send_is_left_for_the_scheduled_command(self):
        with patch("access.customer_auth.send_mail", side_effect=SMTPException("synthetic outage")):
            self.register()
        self.assertFalse(CustomerEmailCode.objects.exists())
        self.assertEqual(CustomerEmailRequest.objects.get().attempts, 1)
        CustomerEmailRequest.objects.update(available_at=timezone.now())
        self.assertTrue(deliver_account_email())
        self.assertTrue(verify_email_code("concurrent@example.test", emailed_code()))

    def test_code_is_consumed_only_once_across_requests(self):
        self.register()
        self.assertCountEqual(self.guess_together([emailed_code()] * 2), [True, False])
        self.assertEqual(AuditEvent.objects.filter(action="customer_email_verified").count(), 1)

    def test_simultaneous_wrong_codes_are_all_counted(self):
        self.register()
        wrong = f"{(int(emailed_code()) + 1) % 10**6:06d}"
        self.assertEqual(self.guess_together([wrong] * 4), [False] * 4)
        self.assertEqual(CustomerEmailCode.objects.get().attempts, 4)

    def test_rolled_back_request_sends_nothing(self):
        user = get_user_model().objects.create_user("rolled-back")
        profile = CustomerProfile.objects.create(user=user, email="concurrent@example.test")
        with patch("access.customer_auth.Thread") as thread, transaction.atomic():
            queue_account_email(profile, verify=True)
            transaction.set_rollback(True)
        thread.assert_not_called()
