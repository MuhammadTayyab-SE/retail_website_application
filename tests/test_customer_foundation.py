from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerProfile, Role, WorkerProfile


class CustomerFoundationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.customer = user_model.objects.create_user("shopper", first_name="Example Customer")
        cls.owner = user_model.objects.create_superuser("owner")
        cls.worker = user_model.objects.create_user("worker", is_staff=True)
        cls.role = Role.objects.create(name="Store worker")
        WorkerProfile.objects.create(user=cls.worker, role=cls.role)
        cls.profile = CustomerProfile(user=cls.customer, email="Shopper@Example.test")
        cls.profile.full_clean()
        cls.profile.save()

    def test_profile_uses_canonical_email_and_starts_unverified(self):
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.email, "shopper@example.test")
        self.assertIsNone(self.profile.email_verified_at)
        other = get_user_model().objects.create_user("other")
        with self.assertRaises(ValidationError):
            CustomerProfile(user=other, email="SHOPPER@example.test").full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomerProfile.objects.create(user=other, email="shopper@example.test")
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomerProfile.objects.create(user=other, email="Other@Example.test")

    def test_worker_and_super_admin_cannot_validate_as_customers(self):
        for user in (self.worker, self.owner):
            with (
                self.subTest(user=user.username),
                self.assertRaisesMessage(
                    ValidationError, "Select a customer user without staff access."
                ),
            ):
                CustomerProfile(user=user, email="staff@example.test").full_clean()

    def test_worker_directory_excludes_customers_and_direct_worker_edit_redirects(self):
        self.client.force_login(self.owner)
        listing = self.client.get(reverse("admin:auth_user_changelist"))
        self.assertContains(listing, "worker")
        self.assertNotContains(listing, "shopper")
        change = reverse("admin:auth_user_change", args=[self.customer.pk])
        self.assertRedirects(self.client.get(change), reverse("admin:index"))

    def test_directory_is_staff_permission_scoped_and_read_only(self):
        listing = reverse("admin:access_customerprofile_changelist")
        detail = reverse("admin:access_customerprofile_change", args=[self.profile.pk])
        self.client.force_login(self.customer)
        self.assertRedirects(
            self.client.get(listing),
            reverse("admin:login") + f"?next={listing}",
        )
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(listing).status_code, 403)
        self.assertEqual(self.client.get(detail).status_code, 403)
        self.role.permissions.add(
            Permission.objects.get(
                content_type__app_label="access", codename="view_customerprofile"
            )
        )
        page = self.client.get(listing, {"q": "shopper"})
        self.assertContains(page, "Example Customer")
        self.assertContains(page, "s***@example.test")
        self.assertNotContains(page, "shopper@example.test")
        self.assertContains(self.client.get(detail), "shopper@example.test")
        self.assertEqual(
            self.client.post(detail, {"email": "changed@example.test"}).status_code, 403
        )
        self.client.force_login(self.owner)
        role_editor = self.client.get(reverse("admin:access_role_change", args=[self.role.pk]))
        self.assertContains(role_editor, 'aria-label="Customer list"')
        self.assertEqual(
            self.client.post(detail, {"email": "changed@example.test"}).status_code, 403
        )
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.email, "shopper@example.test")

    def test_directory_filters_customers_by_email_verification_and_status(self):
        verified_user = get_user_model().objects.create_user(
            "verified", first_name="Verified", last_name="Shopper", is_active=False
        )
        CustomerProfile.objects.create(
            user=verified_user, email="verified@example.test", email_verified_at=timezone.now()
        )
        self.client.force_login(self.owner)
        listing = reverse("admin:access_customerprofile_changelist")
        blank = {"q": "", "email_verified_at__isempty": "", "user__is_active__exact": ""}
        for filters, shown, hidden in (
            ({"email_verified_at__isempty": "0"}, "Verified Shopper", "Example Customer"),
            ({"email_verified_at__isempty": "1"}, "Example Customer", "Verified Shopper"),
            ({"user__is_active__exact": "0"}, "Verified Shopper", "Example Customer"),
        ):
            with self.subTest(filters=filters):
                page = self.client.get(listing, {**blank, **filters})
                self.assertContains(page, shown)
                self.assertNotContains(page, hidden)

    def test_only_super_admin_can_edit_customer_contact_phone(self):
        url = reverse("admin:access_customerprofile_contact_phone", args=[self.profile.pk])
        self.role.permissions.add(Permission.objects.get(codename="view_customerprofile"))
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.post(url, {"phone": "03231234567", "phone_region": "PK"}).status_code, 403
        )
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(url), 'name="phone_region"')
        result = self.client.post(url, {"phone": "0323-1234567", "phone_region": "PK"})
        self.assertEqual(result.status_code, 302)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone, "+923231234567")
        self.assertIsNone(self.profile.phone_verified_at)
