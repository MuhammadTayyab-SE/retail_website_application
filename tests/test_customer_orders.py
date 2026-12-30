from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.audit import record
from access.models import CustomerProfile
from catalog.models import StockMovement
from checkout.fulfilment import ORDER_STATUSES
from checkout.models import Order
from checkout.services import place_order, policy_totals, priced_items, quote_snapshot
from config.dashboard import STORE_TIMEZONE
from tests.test_checkout import details, fixture


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
)
class CustomerOrderHistoryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("shopper", email="shopper@example.test")
        CustomerProfile.objects.create(
            user=self.user, email=self.user.email, email_verified_at=timezone.now()
        )
        self.client.force_login(self.user)
        self.product, self.delivery_policy = fixture()
        self.variant = self.product.default_variant
        items = [{"id": f"live-{self.product.pk}:{self.variant.pk}", "quantity": 1}]
        lines = priced_items(items)
        quote = quote_snapshot(lines, policy_totals(lines, self.delivery_policy, "Lahore"))
        self.order = place_order(items, details(), self.user, uuid4(), quote)

    def detail_url(self):
        return reverse("customer:order-detail", args=[self.order.public_id])

    def cancel_url(self):
        return reverse("customer:order-cancel", args=[self.order.public_id])

    def test_only_owner_can_access_history_detail_cancel_or_download(self):
        other = get_user_model().objects.create_user("other", email="other@example.test")
        CustomerProfile.objects.create(
            user=other, email=other.email, email_verified_at=timezone.now()
        )
        client = Client()
        client.force_login(other)
        self.assertNotContains(
            client.get(reverse("customer:orders"), secure=True), self.order.number
        )
        self.assertEqual(client.get(self.detail_url(), secure=True).status_code, 404)
        self.assertEqual(
            client.post(self.cancel_url(), {"reason": "wrong"}, secure=True).status_code, 404
        )
        pdf = reverse("checkout-receipt", args=[self.order.public_id])
        self.assertEqual(client.get(pdf, secure=True).status_code, 404)
        self.assertEqual(self.client.get(pdf, secure=True)["Content-Type"], "application/pdf")

    def test_order_history_filters_and_paginates_own_snapshots(self):
        snapshot = self.order.items.get()
        for index in range(13):
            delivered = Order.objects.create(
                user=self.user,
                idempotency_key=uuid4(),
                browser_owner=uuid4(),
                request_fingerprint=str(index),
                contact={},
                address={},
                payment_method="cod",
                status="delivered",
            )
            snapshot.pk = None
            snapshot.order = delivered
            snapshot.save(force_insert=True)
        url = reverse("customer:orders")
        newest = list(Order.objects.filter(user=self.user).order_by("-created_at", "-pk"))
        for route in (url, reverse("customer:buy-again-history")):
            response = self.client.get(route, secure=True)
            self.assertEqual(list(response.context["orders"]), newest[:10])
            self.assertContains(response, "Page 1 of 2")
        response = self.client.get(url, {"page": 2}, secure=True)
        self.assertEqual(list(response.context["orders"]), newest[10:])
        self.assertContains(response, self.order.number)
        start = timezone.localtime(self.order.created_at, STORE_TIMEZONE).date().isoformat()
        self.assertContains(
            self.client.get(url, {"start": start}, secure=True),
            f'href="?start={start}&amp;page=2"',
        )
        self.assertContains(
            self.client.get(url, {"status": "placed"}, secure=True), self.order.number
        )
        self.assertNotContains(
            self.client.get(url, {"status": "delivered"}, secure=True), self.order.number
        )

        combined = {"status": "completed", "q": self.variant.sku, "start": start, "end": start}
        response = self.client.get(url, combined, secure=True)
        self.assertEqual(response.context["orders"].paginator.count, 13)
        next_query = response.context["query"].replace("&", "&amp;")
        self.assertContains(response, f'href="?{next_query}&amp;page=2"')
        response = self.client.get(url, {**combined, "page": 2}, secure=True)
        self.assertEqual([order.status for order in response.context["orders"]], ["delivered"] * 3)

    def test_my_orders_groups_every_status_and_combines_with_search_and_dates(self):
        groups = {
            "in_progress": (
                "In progress",
                {
                    "placed",
                    "delivery_review",
                    "confirmed",
                    "processing",
                    "ready_for_dispatch",
                    "ready_for_pickup",
                    "failed",
                    "pickup_failed",
                },
            ),
            "on_the_way": ("On the way", {"shipped"}),
            "completed": ("Completed", {"delivered", "collected", "complete"}),
            "cancelled": ("Cancelled", {"cancelled", "rejected"}),
            "returned": ("Returned", {"returned"}),
        }
        self.assertCountEqual(
            [status for _, statuses in groups.values() for status in statuses], ORDER_STATUSES
        )
        orders = {"placed": self.order}
        for status in ORDER_STATUSES.keys() - orders.keys():
            orders[status] = Order.objects.create(
                user=self.user,
                status=status,
                idempotency_key=uuid4(),
                browser_owner=uuid4(),
                request_fingerprint=status,
                contact={},
                address={},
                payment_method="cod",
            )
        url = reverse("customer:orders")
        response = self.client.get(url, secure=True)
        self.assertEqual(response.context["orders"].paginator.count, len(ORDER_STATUSES))
        self.assertEqual(
            list(response.context["filters"].fields["status"].choices),
            [("", "All orders"), *((key, label) for key, (label, _) in groups.items())],
        )
        for group, (_, statuses) in groups.items():
            with self.subTest(group=group):
                response = self.client.get(url, {"status": group}, secure=True)
                self.assertCountEqual(
                    [(order.status, order.customer_status) for order in response.context["orders"]],
                    [(status, ORDER_STATUSES[status]) for status in statuses],
                )
                order = orders[min(statuses)]
                day = timezone.localtime(order.created_at, STORE_TIMEZONE).date()
                combined = {
                    "status": group,
                    "q": order.number,
                    "start": day.isoformat(),
                    "end": day.isoformat(),
                }
                response = self.client.get(url, combined, secure=True)
                self.assertEqual(list(response.context["orders"]), [order])
                other_day = (day + timedelta(days=1)).isoformat()
                response = self.client.get(
                    url, {**combined, "start": other_day, "end": other_day}, secure=True
                )
                self.assertEqual(list(response.context["orders"]), [])

        failed = orders["failed"]
        failed.status = "shipped"
        failed.save(update_fields=["status"])
        for group, count in (("in_progress", 0), ("on_the_way", 1)):
            response = self.client.get(url, {"status": group, "q": failed.number}, secure=True)
            self.assertEqual(response.context["orders"].paginator.count, count)

    def test_history_search_and_buy_again_page_use_owned_order_snapshots(self):
        history = reverse("customer:orders")
        for query in (self.order.number, self.variant.sku, self.product.name):
            self.assertContains(
                self.client.get(history, {"q": query}, secure=True), self.order.number
            )
        repeat = reverse("customer:buy-again-history")
        self.assertNotContains(self.client.get(repeat, secure=True), self.order.number)
        self.order.status = "delivered"
        self.order.save(update_fields=["status"])
        self.assertContains(self.client.get(repeat, secure=True), self.order.number)
        self.assertContains(self.client.get(repeat, secure=True), "Buy order again")
        page = self.client.get(repeat, secure=True)
        self.assertContains(page, 'data-order-status="delivered"')
        self.assertNotContains(page, '<option value="placed">')
        self.assertContains(page, '<option value="delivered">')

    def test_history_date_filters_keep_values_and_report_an_invalid_range(self):
        url = reverse("customer:orders")
        same_day = timezone.localtime(self.order.created_at, STORE_TIMEZONE).date()
        next_day = same_day + timedelta(days=1)
        query = {"q": self.order.number, "start": same_day.isoformat(), "end": same_day.isoformat()}
        response = self.client.get(url, query, secure=True)
        self.assertContains(response, self.order.number)
        self.assertContains(response, f'value="{same_day.isoformat()}"', count=2)
        self.assertEqual(response.context["orders"].paginator.count, 1)

        response = self.client.get(url, {**query, "start": next_day.isoformat()}, secure=True)
        self.assertContains(response, "Choose an end date on or after the start date.")
        self.assertEqual(response.context["orders"].paginator.count, 0)
        self.assertContains(response, "Clear filters")

        response = self.client.get(
            url, {"q": "", "status": "", "start": "", "end": ""}, secure=True
        )
        self.assertNotContains(response, "Clear filters")

    def test_order_times_and_date_filters_use_the_store_timezone(self):
        placed = datetime(2026, 12, 30, 19, 23, tzinfo=UTC)
        Order.objects.filter(pk=self.order.pk).update(created_at=placed)
        history = reverse("customer:orders")
        detail = self.client.get(self.detail_url(), secure=True)
        self.assertContains(detail, "31 Dec 2026, 12:23 AM PKT")
        # Once in Order progress and once in Order activity.
        self.assertContains(detail, ">31 Dec 2026, 00:23</time>", count=2)
        for url in (history, reverse("customer:home")):
            self.assertContains(self.client.get(url, secure=True), "31 Dec 2026")
        for day, count in (("2026-12-31", 1), ("2026-12-30", 0)):
            response = self.client.get(history, {"start": day, "end": day}, secure=True)
            self.assertEqual(response.context["orders"].paginator.count, count)

    def test_timeline_uses_recorded_events_and_item_snapshots(self):
        original_item = self.order.items.get()
        self.order.status = "shipped"
        self.order.save(update_fields=("status",))
        record("status_change", "checkout.order", self.order.pk, details={"to": "shipped"})
        record("internal_note", "checkout.order", self.order.pk, details={"note": "Internal only"})
        self.order.items.update(product=None, variant=None)
        response = self.client.get(self.detail_url(), secure=True)
        self.assertContains(response, "Order placed")
        self.assertContains(response, "Out for Delivery")
        self.assertContains(response, original_item.name)
        self.assertContains(response, original_item.sku)
        self.assertNotIn("processing", {entry["status"] for entry in response.context["timeline"]})
        progress = {step["status"]: step for step in response.context["order_progress"]}
        self.assertIsNone(progress["processing"]["time"])
        self.assertNotContains(response, "Internal only")
        self.assertNotContains(response, "Cancel order")

    def test_admin_confirmation_completes_confirmed_milestone_and_highlights_preparation(self):
        dashboard_url = reverse("customer:home")
        status_url = reverse("admin:order-status", args=[self.order.public_id])
        admin_detail_url = reverse("admin:order-detail", args=[self.order.public_id])
        admin = Client()
        admin.force_login(get_user_model().objects.create_superuser("order-progress-owner"))

        for status, completed, current in (
            ("placed", ["placed"], "confirmed"),
            ("confirmed", ["placed", "confirmed"], "processing"),
            ("processing", ["placed", "confirmed"], "processing"),
        ):
            for url, key in (
                (self.detail_url(), "order_progress"),
                (dashboard_url, "order_activity"),
                (admin_detail_url, "progress"),
            ):
                with self.subTest(status=status, page=key):
                    client = admin if key == "progress" else self.client
                    response = client.get(url, secure=True)
                    steps = response.context[key]
                    self.assertEqual(
                        [step["status"] for step in steps if step["state"] == "completed"],
                        completed,
                    )
                    self.assertEqual(
                        [step["status"] for step in steps if step["state"] == "current"], [current]
                    )
                    self.assertContains(response, 'aria-current="step"', count=1)
            next_status = {"placed": "confirmed", "confirmed": "processing"}.get(status)
            if next_status:
                response = admin.post(
                    status_url, {"status": next_status, "expected_status": status}, secure=True
                )
                self.assertEqual(response.status_code, 302)
                self.order.refresh_from_db()
                self.assertEqual(self.order.status, next_status)

    def test_successful_fulfillment_completes_every_milestone(self):
        for method, status in (("pickup", "collected"), ("delivery", "delivered")):
            with self.subTest(method=method):
                self.order.delivery_method = method
                self.order.status = status
                self.order.save(update_fields=["delivery_method", "status"])
                response = self.client.get(self.detail_url(), secure=True)
                steps = response.context["order_progress"]
                self.assertEqual(steps[-1]["status"], status)
                self.assertTrue(all(step["state"] == "completed" for step in steps))
                self.assertIsNone(steps[-1]["time"])
                self.assertNotContains(response, 'aria-current="step"')

    def test_cancellation_from_dispatch_ends_with_a_cross_after_completed_steps(self):
        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        record(
            "status_change",
            "checkout.order",
            self.order.pk,
            details={"from": "shipped", "to": "cancelled"},
        )
        response = self.client.get(self.detail_url(), secure=True)
        steps = response.context["order_progress"]
        self.assertEqual(
            [step["status"] for step in steps],
            [
                "placed",
                "confirmed",
                "processing",
                "ready_for_dispatch",
                "shipped",
                "cancelled",
            ],
        )
        self.assertTrue(all(step["state"] == "completed" for step in steps[:-1]))
        self.assertEqual(steps[-1]["state"], "exception")
        self.assertIsNotNone(steps[-1]["time"])
        self.assertContains(response, 'class="customer-account-step-exception"')
        self.assertNotContains(response, 'aria-current="step"')

    def test_cancellation_restores_inventory_once_and_respects_status_and_payment(self):
        self.order.payment_status = "paid"
        self.order.save(update_fields=("payment_status",))
        self.assertContains(
            self.client.post(self.cancel_url(), {"reason": "Changed my mind"}, secure=True),
            "can no longer be cancelled",
        )
        self.assertFalse(StockMovement.objects.filter(kind=StockMovement.Kind.RESTOCK).exists())
        self.order.payment_status = "unpaid"
        self.order.save(update_fields=("payment_status",))
        self.assertContains(self.client.get(self.cancel_url(), secure=True), "Confirm cancellation")
        response = self.client.post(self.cancel_url(), {"reason": "Changed my mind"}, secure=True)
        self.assertRedirects(response, self.detail_url(), fetch_redirect_response=False)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        restore = StockMovement.objects.get(kind=StockMovement.Kind.RESTOCK)
        self.assertEqual(restore.amount, Decimal("1"))
        self.client.post(self.cancel_url(), {"reason": "Duplicate"}, secure=True)
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.RESTOCK).count(), 1)
