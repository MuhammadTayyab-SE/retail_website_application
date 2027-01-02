import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerProfile, Role, WorkerProfile
from checkout.models import Order

LISTING = "admin:access_customerprofile_changelist"


@override_settings(ALLOWED_HOSTS=["testserver"])
class AdminCustomerPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_superuser("owner", password="Synthetic-123!")
        cls.shopper = users.create_user("shopper", first_name="Sample", last_name="Shopper")
        cls.customer = CustomerProfile.objects.create(
            user=cls.shopper,
            email="shopper@example.test",
            email_verified_at=timezone.now(),
            phone="+923231234567",
        )
        other = users.create_user("other", first_name="Other", last_name="Person", is_active=False)
        cls.other = CustomerProfile.objects.create(user=other, email="other@example.test")
        cls.detail = reverse("admin:access_customerprofile_change", args=[cls.customer.pk])

    def worker(self, *permissions):
        role = Role.objects.create(name="Support")
        role.permissions.set(
            Permission.objects.filter(
                codename__in=permissions, content_type__app_label__in=["access", "checkout"]
            )
        )
        user = get_user_model().objects.create_user("support", is_staff=True)
        WorkerProfile.objects.create(user=user, role=role)
        return user

    def order(self, customer, total, **values):
        return Order.objects.create(
            idempotency_key=uuid.uuid4(),
            browser_owner=uuid.uuid4(),
            request_fingerprint="x",
            user=customer.user,
            contact={"first_name": "Sample", "last_name": "Shopper", "phone": "+923231234567"},
            address={"address": "1 Sample Street", "city": "Lahore"},
            payment_method="cod",
            total=Decimal(total),
            **values,
        )

    def test_details_show_the_order_figures_of_this_customer_only(self):
        kept = self.order(self.customer, "1000")
        self.order(self.customer, "500", payment_status="paid", status="complete")
        self.order(self.customer, "9000", status="cancelled")
        foreign = self.order(self.other, "70000")
        self.client.force_login(self.owner)
        page = self.client.get(self.detail)
        summary = page.context["order_summary"]
        self.assertEqual(summary["count"], 3)
        self.assertEqual(summary["value"], Decimal("1500"))
        self.assertEqual(summary["unpaid"], Decimal("1000"))
        self.assertContains(page, reverse("admin:order-detail", args=[kept.public_id]))
        self.assertNotContains(page, foreign.number)

    def test_orders_are_split_into_pages_of_ten(self):
        for _ in range(11):
            self.order(self.customer, "100")
        self.client.force_login(self.owner)
        self.assertEqual(len(self.client.get(self.detail).context["orders"]), 10)
        self.assertEqual(len(self.client.get(self.detail, {"page": 2}).context["orders"]), 1)

    def test_orders_and_phone_stay_hidden_from_workers_without_access(self):
        order = self.order(self.customer, "1000")
        self.client.force_login(self.worker("view_customerprofile"))
        page = self.client.get(self.detail)
        self.assertContains(page, "shopper@example.test")
        for hidden in (order.number, "Order value", "323 1234567", "+923231234567", "phone/"):
            self.assertNotContains(page, hidden)
        self.assertNotContains(page, "/admin/access/auditevent/history/")
        listing = self.client.get(reverse(LISTING))
        self.assertNotContains(listing, "column-order_count")
        self.assertNotContains(listing, "shopper@example.test")

    def test_order_workers_see_orders_but_not_the_phone(self):
        order = self.order(self.customer, "1000")
        self.client.force_login(self.worker("view_customerprofile", "view_order"))
        page = self.client.get(self.detail)
        self.assertContains(page, order.number)
        self.assertNotContains(page, "323 1234567")
        self.assertContains(self.client.get(reverse(LISTING)), "column-order_count")

    def test_list_counts_orders_and_links_its_figures_to_filters(self):
        self.order(self.customer, "1000")
        self.order(self.customer, "1000")
        self.client.force_login(self.owner)
        page = self.client.get(reverse(LISTING))
        counts = {row.pk: row.order_count for row in page.context["cl"].result_list}
        self.assertEqual(counts, {self.customer.pk: 2, self.other.pk: 0})
        stats = {item["label"]: item for item in page.context["management_stats"]}
        self.assertEqual([item["value"] for item in stats.values()], [2, 1, 1, 1])
        for label, customer in (
            ("Email verified", self.customer),
            ("Email not verified", self.other),
            ("Inactive accounts", self.other),
        ):
            with self.subTest(label=label):
                rows = self.client.get(stats[label]["url"]).context["cl"].result_list
                self.assertEqual([row.pk for row in rows], [customer.pk])

    def test_names_are_escaped(self):
        self.shopper.first_name = "<script>x</script>"
        self.shopper.save()
        self.client.force_login(self.owner)
        for url in (reverse(LISTING), self.detail):
            self.assertNotContains(self.client.get(url), "<script>x</script>")
