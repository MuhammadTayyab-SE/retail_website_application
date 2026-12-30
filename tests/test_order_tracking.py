from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import AuditEvent, CustomerProfile
from checkout.customer_orders import tracking_steps
from checkout.models import Order


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class SignedInOrderTrackingTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("shopper", email="shopper@example.test")
        self.profile = CustomerProfile.objects.create(
            user=user, email="shopper@example.test", email_verified_at=timezone.now()
        )
        other = get_user_model().objects.create_user("other", email="other@example.test")
        self.other_profile = CustomerProfile.objects.create(
            user=other, email="other@example.test", email_verified_at=timezone.now()
        )
        self.active = self._order(user, "shipped", Decimal("500.00"))
        self.past = self._order(user, "delivered", Decimal("300.00"))
        self.foreign = self._order(other, "shipped", Decimal("900.00"))
        AuditEvent.objects.create(
            module="checkout.order",
            target_id=str(self.active.pk),
            action="status_change",
            actor_id=user.pk,
            details={"from": "processing", "to": "shipped"},
        )
        self.client.force_login(user)
        self.url = reverse("track-order")

    def _order(self, user, status, total):
        return Order.objects.create(
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            request_fingerprint="synthetic",
            user=user,
            contact={"email": "shopper@example.test"},
            address={},
            payment_method="cod",
            payment_status="unpaid",
            status=status,
            total=total,
        )

    def test_signed_in_opens_own_latest_active_without_lookup_form(self):
        response = self.client.get(self.url, secure=True)
        self.assertContains(response, self.active.number)
        self.assertContains(response, "Out for Delivery")
        self.assertContains(response, "View order details")
        self.assertContains(response, 'href="/account/orders/"')
        self.assertContains(response, '<select id="tracking-order-select" name="order"')
        self.assertContains(response, self.past.number)
        self.assertNotContains(response, 'name="reference"')
        self.assertNotContains(response, self.foreign.number)

    def test_dashboard_track_order_link_opens_tracking_page(self):
        dashboard = self.client.get(reverse("customer:home"), secure=True)
        self.assertContains(
            dashboard,
            f'href="/track-order/?filter=all&amp;order={self.active.public_id}"',
        )
        self.assertNotContains(dashboard, "#order-timeline")

    def test_foreign_order_id_is_never_selected(self):
        response = self.client.get(
            self.url, {"filter": "all", "order": str(self.foreign.public_id)}, secure=True
        )
        self.assertContains(response, self.active.number)
        self.assertNotContains(response, self.foreign.number)

    def test_past_filter_and_search(self):
        past = self.client.get(self.url, {"filter": "past"}, secure=True)
        self.assertContains(past, self.past.number)
        self.assertContains(past, "Delivered")
        reference = self.past.number.removeprefix("SHR-")[:4]
        found = self.client.get(
            self.url,
            {"filter": "all", "q": reference, "order": str(self.past.public_id)},
            secure=True,
        )
        self.assertContains(found, self.past.number)
        none = self.client.get(self.url, {"filter": "all", "q": "ZZZZZZ"}, secure=True)
        self.assertContains(none, "No orders found")
        self.assertNotContains(none, self.active.number)

    def test_empty_state_offers_continue_shopping(self):
        user = get_user_model().objects.create_user("new", email="new@example.test")
        CustomerProfile.objects.create(
            user=user, email="new@example.test", email_verified_at=timezone.now()
        )
        self.client.force_login(user)
        response = self.client.get(self.url, secure=True)
        self.assertContains(response, "No orders yet")
        self.assertContains(response, "Continue shopping")

    def test_steps_show_only_actual_milestones(self):
        steps = {step["status"]: step for step in tracking_steps(self.active)}
        self.assertEqual(steps["placed"]["state"], "completed")
        self.assertEqual(steps["shipped"]["state"], "current")
        self.assertIsNotNone(steps["shipped"]["time"])
        self.assertEqual(steps["confirmed"]["state"], "pending")
        self.assertIsNone(steps["confirmed"]["time"])
        self.assertEqual(steps["delivered"]["state"], "pending")

    def test_exception_order_keeps_prior_history(self):
        self.active.status = "failed"
        self.active.save(update_fields=("status",))
        steps = {step["status"]: step for step in tracking_steps(self.active)}
        self.assertNotIn("delivered", steps)
        self.assertEqual(steps["shipped"]["state"], "completed")
        self.assertEqual(steps["failed"]["state"], "exception")

    def test_pickup_path_uses_pickup_milestones(self):
        pickup = self._order(self.profile.user, "ready_for_pickup", Decimal("10.00"))
        pickup.delivery_method = "pickup"
        pickup.save(update_fields=("delivery_method",))
        statuses = [step["status"] for step in tracking_steps(pickup)]
        self.assertEqual(statuses[-2:], ["ready_for_pickup", "collected"])
        self.assertNotIn("shipped", statuses)
