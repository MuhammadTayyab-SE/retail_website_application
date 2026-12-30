from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from authlib.integrations.django_client.apps import DjangoOAuth2App
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from joserfc import jwt
from joserfc.jwk import RSAKey

from access.customer_google import GOOGLE_FLOW, GOOGLE_ISSUER
from access.models import AuditEvent, CustomerAuthSettings, CustomerGoogleIdentity, CustomerProfile
from tests.customer_email_fixtures import emailed_code
from tests.customer_phone_fixtures import phone_admin_fields


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    CUSTOMER_GOOGLE_CLIENT_ID="test-client-id",
    CUSTOMER_GOOGLE_CLIENT_SECRET="test-client-secret",
    EMAIL_HOST="smtp.example.test",
    DEFAULT_FROM_EMAIL="security@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class CustomerGoogleAuthenticationTests(TestCase):
    password = "Correct-Bundle!58"

    @classmethod
    def setUpTestData(cls):
        cls.key = RSAKey.generate_key(2048, parameters={"kid": "synthetic-key"})

    def setUp(self):
        CustomerAuthSettings.objects.filter(pk=1).update(
            registration_enabled=True, google_enabled=True
        )

    def start(self, *, link=False, **data):
        route = "google-link" if link else "google-start"
        if link:
            data.setdefault("password", self.password)
        response = self.client.post(reverse(f"customer:{route}"), data, secure=True)
        url = urlsplit(response["Location"])
        params = parse_qs(url.query)
        self.assertEqual(url.netloc, "accounts.google.com")
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertNotIn("test-client-secret", response["Location"])
        return params["state"][0]

    def complete(self, state, *, query=None, signing_key=None, **overrides):
        flow = self.client.session.get(GOOGLE_FLOW, {})
        now = int(timezone.now().timestamp())
        claims = {
            "iss": GOOGLE_ISSUER,
            "aud": "test-client-id",
            "nonce": flow.get("nonce"),
            "sub": "google-subject",
            "name": "Example Shopper",
            "email": "shopper@gmail.com",
            "email_verified": True,
            "iat": now,
            "exp": now + 300,
            **overrides,
        }
        token = jwt.encode(
            {"alg": "RS256", "kid": "synthetic-key"}, claims, signing_key or self.key
        )
        keys = {"keys": [self.key.as_dict(private=False)]}
        with (
            patch.object(
                DjangoOAuth2App,
                "fetch_access_token",
                return_value={"id_token": token, "access_token": "synthetic-access-token"},
            ) as exchange,
            patch.object(DjangoOAuth2App, "fetch_jwk_set", return_value=keys),
        ):
            response = self.client.get(
                reverse("customer:google-callback"),
                {"state": state, "code": "synthetic-code", **(query or {})},
                secure=True,
            )
        if exchange.called:
            self.assertEqual(exchange.call_args.kwargs["code_verifier"], flow["code_verifier"])
        return response, exchange.called

    def existing_customer(self):
        user = get_user_model().objects.create_user(
            "customer-1", email="shopper@gmail.com", password=self.password
        )
        return CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )

    def test_registration_and_sign_in_use_stable_subject_and_safe_destination(self):
        response, exchanged = self.complete(self.start(next=reverse("customer:home")))
        self.assertTrue(exchanged)
        self.assertRedirects(response, reverse("customer:home"), fetch_redirect_response=False)
        identity = CustomerGoogleIdentity.objects.select_related("customer__user").get()
        self.assertTrue(identity.customer.email_verified_at)
        self.assertFalse(identity.customer.user.has_usable_password())
        self.client.logout()
        CustomerAuthSettings.objects.filter(pk=1).update(registration_enabled=False)
        response, _ = self.complete(
            self.start(next="https://untrusted.example"), email="new-address@gmail.com"
        )
        self.assertRedirects(response, reverse("customer:home"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), identity.customer.user_id)
        self.assertEqual(CustomerProfile.objects.get().email, "shopper@gmail.com")

    def test_bad_or_unverified_claims_cannot_sign_in(self):
        for bad_claims in (
            {"iss": "https://example.test"},
            {"aud": "some-other-client"},
            {"exp": 1},
            {"nonce": "wrong"},
            {"email_verified": False},
        ):
            with self.subTest(bad_claims=bad_claims):
                self.complete(self.start(), **bad_claims)
                self.assertNotIn("_auth_user_id", self.client.session)
                self.assertFalse(CustomerGoogleIdentity.objects.exists())
        wrong_key = RSAKey.generate_key(2048, parameters={"kid": "synthetic-key"})
        self.complete(self.start(), signing_key=wrong_key)
        self.assertFalse(CustomerGoogleIdentity.objects.exists())

    def test_state_mismatch_denied_consent_and_disablement_prevent_exchange(self):
        state = self.start()
        self.assertFalse(self.complete("unrelated")[1])
        self.assertFalse(self.complete(state)[1])
        denied = self.start()
        self.assertFalse(self.complete(denied, query={"error": "access_denied"})[1])
        state = self.start()
        CustomerAuthSettings.objects.filter(pk=1).update(google_enabled=False)
        self.assertFalse(self.complete(state)[1])
        self.assertFalse(CustomerProfile.objects.exists())

    def test_matching_email_requires_existing_customer_password_before_linking(self):
        customer = self.existing_customer()
        self.complete(self.start())
        self.assertFalse(CustomerGoogleIdentity.objects.exists())
        self.assertNotIn("_auth_user_id", self.client.session)
        self.client.force_login(customer.user)
        response = self.client.post(
            reverse("customer:google-link"), {"password": "wrong"}, secure=True
        )
        self.assertContains(response, "Could not confirm")
        self.complete(self.start(link=True), email="another@gmail.com")
        self.assertFalse(CustomerGoogleIdentity.objects.exists())
        self.complete(self.start(link=True))
        self.assertEqual(CustomerGoogleIdentity.objects.get().customer_id, customer.pk)
        self.assertTrue(AuditEvent.objects.filter(action="customer_google_linked").exists())

    def test_third_party_email_must_be_confirmed_before_google_sign_in(self):
        email = "shopper@example.test"
        self.complete(self.start(), email=email)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIsNone(CustomerProfile.objects.get().email_verified_at)
        self.complete(self.start(), email=email)
        self.assertNotIn("_auth_user_id", self.client.session)
        call_command("send_customer_account_email", stdout=StringIO())
        self.client.post(reverse("customer:check-email"), {"code": emailed_code()}, secure=True)
        self.complete(self.start(), email=email)
        self.assertIn("_auth_user_id", self.client.session)

    def test_google_only_customer_can_recover_with_email_after_disablement(self):
        self.complete(self.start())
        CustomerAuthSettings.objects.filter(pk=1).update(google_enabled=False)
        self.client.logout()
        self.client.post(
            reverse("customer:reset-request"), {"email": "shopper@gmail.com"}, secure=True
        )
        call_command("send_customer_account_email", stdout=StringIO())
        path = urlsplit(mail.outbox[-1].body.splitlines()[-1]).path
        self.client.post(
            path, {"new_password1": self.password, "new_password2": self.password}, secure=True
        )
        self.client.post(
            reverse("customer:login"),
            {"email": "shopper@gmail.com", "password": self.password},
            secure=True,
        )
        self.assertIn("_auth_user_id", self.client.session)

    def test_admin_requires_credentials_and_preserves_recovery(self):
        route = reverse("admin:access_customerauthsettings_change", args=[1])
        admin = get_user_model().objects.create_superuser("admin")
        self.complete(self.start())
        self.client.force_login(admin)
        with override_settings(EMAIL_HOST=""):
            response = self.client.post(route, phone_admin_fields(), secure=True)
            self.assertContains(response, "Configure email recovery")
        self.assertTrue(CustomerAuthSettings.objects.get().google_enabled)
        response = self.client.post(route, phone_admin_fields(), secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(CustomerAuthSettings.objects.get().google_enabled)
        self.assertTrue(
            AuditEvent.objects.filter(action="customer_google_setting_changed").exists()
        )
        with override_settings(CUSTOMER_GOOGLE_CLIENT_SECRET=""):
            response = self.client.post(
                route, {**phone_admin_fields(), "google_enabled": "on"}, secure=True
            )
            self.assertContains(response, "Configure Google and the HTTPS storefront origin first.")
        response = self.client.get(route, secure=True)
        self.assertNotContains(response, "test-client-secret")
