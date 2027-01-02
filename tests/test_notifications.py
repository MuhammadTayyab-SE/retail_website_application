import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerProfile, Role, WorkerProfile
from catalog.inventory import record_stock_movement
from catalog.models import Deal, DealItem, DealSettings, StockMovement
from checkout.models import Coupon, Order
from checkout.services import (
    CheckoutError,
    place_order,
    policy_totals,
    priced_items,
    quote_snapshot,
)
from notifications.models import (
    Campaign,
    Notification,
    NotificationPreference,
    OutgoingMessage,
    PushSubscription,
)
from notifications.push import (
    FAILED,
    GONE,
    SENT,
    decode,
    encode,
    encrypt,
    public_bytes,
    send_push,
    valid_subscription,
)
from notifications.services import deliver_messages, start_campaigns, unsubscribe_url
from tests.catalog_fixtures import create_product
from tests.test_checkout import details, fixture

# The published example of RFC 8291, so this is not a real key.
RECEIVER = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
RECEIVER_AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SENDER_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
ENDPOINT = "https://fcm.googleapis.com/fcm/send/synthetic"

with_push = override_settings(
    ALLOWED_HOSTS=["testserver"],
    PUSH_PRIVATE_KEY=SENDER_PRIVATE,
    CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
    DEFAULT_FROM_EMAIL="store@example.test",
    EMAIL_HOST="mail.example.test",
)


def subscription_body(endpoint=ENDPOINT):
    return json.dumps({"endpoint": endpoint, "keys": {"p256dh": RECEIVER, "auth": RECEIVER_AUTH}})


def add_device(user, name="synthetic"):
    return PushSubscription.objects.create(
        user=user,
        endpoint=f"https://fcm.googleapis.com/fcm/send/{name}",
        p256dh=RECEIVER,
        auth=RECEIVER_AUTH,
    )


def add_customer(name="shopper", **preferences):
    user = get_user_model().objects.create_user(name, email=f"{name}@example.test")
    CustomerProfile.objects.create(user=user, email=user.email, email_verified_at=timezone.now())
    if preferences:
        NotificationPreference.objects.create(user=user, **preferences)
    return user


def add_worker(name, *codenames):
    user = get_user_model().objects.create_user(name, is_staff=True)
    role = Role.objects.create(name=f"{name} role")
    role.permissions.set(Permission.objects.filter(codename__in=codenames))
    WorkerProfile.objects.create(user=user, role=role)
    return user


class PushTests(SimpleTestCase):
    def test_encryption_matches_the_published_example(self):
        sender = ec.derive_private_key(
            int.from_bytes(decode(SENDER_PRIVATE), "big"), ec.SECP256R1()
        )
        sealed = encrypt(
            b"When I grow up, I want to be a watermelon",
            RECEIVER,
            RECEIVER_AUTH,
            sender=sender,
            salt=decode("DGv6ra1nlYgDCS1FRnbzlw"),
        )
        self.assertEqual(
            encode(sealed),
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocIn"
            "mYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNW"
            "QexSgSxsj_Qulcy4a-fN",
        )

    def test_only_real_push_services_are_contacted(self):
        for endpoint in (ENDPOINT, "https://web.push.apple.com/a", "https://x.notify.windows.com/"):
            self.assertTrue(valid_subscription(endpoint, RECEIVER, RECEIVER_AUTH), endpoint)
        for endpoint in (
            "http://fcm.googleapis.com/a",
            "https://127.0.0.1/a",
            "https://fcm.googleapis.com.example.test/a",
            "https://evilpush.apple.com/a",
            "https://fcm.googleapis.com:8000/a",
            "https://user@fcm.googleapis.com/a",
            "https://fcm.googleapis.com:bad/a",
        ):
            self.assertFalse(valid_subscription(endpoint, RECEIVER, RECEIVER_AUTH), endpoint)
        self.assertFalse(valid_subscription(ENDPOINT, "AAAA", RECEIVER_AUTH))
        self.assertFalse(valid_subscription(ENDPOINT, RECEIVER, "AAAA"))

    @with_push
    def test_answers_of_the_push_service(self):
        device = SimpleNamespace(endpoint=ENDPOINT, p256dh=RECEIVER, auth=RECEIVER_AUTH)
        for status, expected in ((201, SENT), (410, GONE), (404, GONE), (429, FAILED)):
            answer = SimpleNamespace(status_code=status, ok=status < 400, is_redirect=False)
            with patch("notifications.push.requests.post", return_value=answer) as post:
                self.assertEqual(send_push(device, {"title": "Secret words"}), expected)
            self.assertNotIn(b"Secret words", post.call_args.kwargs["data"])
            self.assertFalse(post.call_args.kwargs["allow_redirects"])

    def test_a_new_key_is_a_valid_point(self):
        key = ec.generate_private_key(ec.SECP256R1())
        self.assertEqual(len(public_bytes(key.public_key())), 65)


@with_push
class DeviceTests(TestCase):
    def setUp(self):
        self.user = add_customer()

    def post(self, name, body="{}", client=None):
        return (client or self.client).post(
            reverse(name), body, content_type="application/json", secure=True
        )

    def test_a_signed_in_person_turns_a_device_on_and_off(self):
        self.assertEqual(self.post("push-subscribe", subscription_body()).status_code, 403)
        self.client.force_login(self.user)
        self.assertEqual(self.post("push-subscribe", "nonsense").status_code, 400)
        self.assertEqual(
            self.post("push-subscribe", subscription_body("https://10.0.0.1/a")).status_code, 400
        )
        self.assertEqual(self.post("push-subscribe", subscription_body()).status_code, 200)
        self.assertEqual(self.user.push_subscriptions.count(), 1)
        self.assertEqual(self.post("push-unsubscribe").status_code, 200)
        self.assertEqual(self.user.push_subscriptions.count(), 0)

    def test_signing_out_stops_notifications_on_that_device(self):
        add_device(self.user, "other-phone")
        self.client.force_login(self.user)
        self.post("push-subscribe", subscription_body())
        self.client.logout()
        self.assertEqual(
            [device.endpoint[-11:] for device in self.user.push_subscriptions.all()],
            ["other-phone"],
        )

    def test_a_device_belongs_to_the_last_person_who_used_it(self):
        self.client.force_login(self.user)
        self.post("push-subscribe", subscription_body())
        other = add_customer("other")
        second = Client()
        second.force_login(other)
        self.post("push-subscribe", subscription_body(), second)
        self.assertEqual(PushSubscription.objects.get().user, other)
        # The first person can no longer switch off a device that is not theirs.
        self.post("push-unsubscribe")
        self.assertEqual(other.push_subscriptions.count(), 1)

    def test_only_workers_send_a_test_to_themselves(self):
        self.client.force_login(self.user)
        self.assertEqual(self.post("push-test").status_code, 403)
        worker = add_worker("tester")
        add_device(worker)
        add_device(self.user, "customer")
        self.client.force_login(worker)
        self.assertEqual(self.post("push-test").status_code, 200)
        self.assertEqual(OutgoingMessage.objects.get().user, worker)

    def test_the_account_page_works_without_any_notification(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("customer:notifications"), secure=True)
        self.assertContains(response, "data-push-toggle")
        self.assertContains(response, "Updates about your orders will appear here.")

    def test_service_worker_and_manifests(self):
        response = self.client.get("/service-worker.js", secure=True)
        self.assertEqual(response["Content-Type"], "text/javascript")
        self.assertContains(response, "showNotification")
        self.assertEqual(self.client.get("/site.webmanifest", secure=True).json()["scope"], "/")
        self.assertEqual(
            self.client.get("/admin/site.webmanifest", secure=True).json()["scope"], "/admin/"
        )

    def test_a_notification_opens_only_for_its_owner(self):
        item = Notification.objects.create(user=self.user, kind="order", title="Hi", url="/shop/")
        url = reverse("read-notification", args=[item.pk])
        self.assertEqual(self.client.get(url, secure=True).status_code, 404)
        self.client.force_login(add_customer("other"))
        self.assertEqual(self.client.get(url, secure=True).status_code, 404)
        self.client.force_login(self.user)
        self.assertRedirects(
            self.client.get(url, secure=True), "/shop/", fetch_redirect_response=False
        )
        item.refresh_from_db()
        self.assertIsNotNone(item.read_at)


@with_push
class OrderNewsTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser("owner", password="Synthetic-only")
        self.user = add_customer()
        self.product, self.policy = fixture(stock=3)
        self.variant = self.product.default_variant
        balance = self.variant.inventory_balance
        balance.low_stock_threshold = 1
        balance.save(update_fields=("low_stock_threshold",))

    def order(self, user=None, quantity=1, **changes):
        items = [{"id": f"live-{self.product.pk}:{self.variant.pk}", "quantity": quantity}]
        lines = priced_items(items)
        quote = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        return place_order(items, {**details(), **changes}, user or self.user, uuid4(), quote)

    def titles(self, user):
        return list(user.notifications.values_list("title", flat=True))

    def test_a_new_order_tells_the_owner_and_the_customer(self):
        add_device(self.owner, "owner")
        add_device(self.user, "customer")
        order = self.order()
        self.assertEqual(self.titles(self.owner), [f"New order {order.number}"])
        self.assertEqual(self.titles(self.user), ["We received your order"])
        with patch("notifications.services.send_push", return_value=SENT) as push:
            deliver_messages()
        self.assertEqual(push.call_count, 2)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["checkout@example.test"])
        self.assertIn(order.number, message.subject)
        self.assertIn("Checkout milk", message.body)
        self.assertNotIn("List-Unsubscribe", message.extra_headers)
        self.assertFalse(OutgoingMessage.objects.exists())

    def test_alerts_follow_the_role_and_the_workers_own_choice(self):
        cashier = add_worker("cashier", "view_order")
        muted = add_worker("muted", "view_order")
        stock_keeper = add_worker("keeper", "view_inventorybalance")
        retired = add_worker("retired", "view_order")
        get_user_model().objects.filter(pk=retired.pk).update(is_active=False)
        NotificationPreference.objects.create(user=muted, muted=["new_order"])
        self.order()
        self.assertEqual(
            [user.notifications.count() for user in (cashier, muted, stock_keeper, retired)],
            [1, 0, 0, 0],
        )

    def test_stock_alerts_come_once_when_a_limit_is_crossed(self):
        self.order(quantity=2)
        self.assertIn("Running low", self.titles(self.owner))
        self.order()
        self.assertEqual(self.titles(self.owner).count("Out of stock"), 1)
        self.assertEqual(self.titles(self.owner).count("Running low"), 1)
        record_stock_movement(
            self.variant,
            kind=StockMovement.Kind.RESTOCK,
            amount=5,
            operation_key="restock:test",
            reason="Restock",
        )
        self.assertEqual(self.titles(self.owner).count("Out of stock"), 1)

    def test_status_changes_and_cancellation_reach_the_right_people(self):
        order = self.order()
        Notification.objects.all().delete()
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("admin:order-status", args=[order.public_id]),
            {"status": "confirmed", "expected_status": "placed", "distance_verified": "on"},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")
        self.assertEqual(self.titles(self.user), ["Your order is confirmed"])
        self.assertEqual(self.titles(self.owner), [])

        second = self.order()
        Notification.objects.all().delete()
        self.client.force_login(self.user)
        self.client.post(
            reverse("customer:order-cancel", args=[second.public_id]),
            {"reason": "changed_mind"},
            secure=True,
        )
        second.refresh_from_db()
        self.assertEqual(second.status, "cancelled")
        self.assertEqual(self.titles(self.owner), [f"Order {second.number} was cancelled"])
        self.assertEqual(self.titles(self.user), ["Your order was cancelled"])

    def test_old_news_is_dropped_and_failures_are_tried_again(self):
        add_device(self.owner)
        self.order()
        OutgoingMessage.objects.filter(channel="email").delete()
        with patch("notifications.services.send_push", return_value=FAILED):
            deliver_messages()
        waiting = OutgoingMessage.objects.get()
        self.assertEqual(waiting.attempts, 1)
        self.assertGreater(waiting.available_at, timezone.now())
        OutgoingMessage.objects.update(
            available_at=timezone.now(), created_at=timezone.now() - timedelta(days=2)
        )
        with patch("notifications.services.send_push") as push:
            deliver_messages()
        push.assert_not_called()
        self.assertFalse(OutgoingMessage.objects.exists())

    def test_a_browser_that_unsubscribed_is_forgotten(self):
        add_device(self.owner)
        self.order()
        with patch("notifications.services.send_push", return_value=GONE):
            deliver_messages()
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_failed_email_warns_the_owner_once_an_hour(self):
        self.order()
        self.order()
        with patch("notifications.services.EmailMultiAlternatives.send", side_effect=OSError):
            with self.assertLogs("notifications.services", "WARNING"):
                deliver_messages()
        self.assertEqual(self.titles(self.owner).count("An email could not be sent"), 1)

    def test_pages_show_notifications_and_save_choices(self):
        self.order()
        self.client.force_login(self.owner)
        page = reverse("admin:notifications")
        self.assertContains(self.client.get(page, secure=True), "New order SHR-", count=1)
        self.client.post(page, {"alerts": ["new_order"]}, secure=True)
        self.assertNotIn("new_order", self.owner.notification_preference.muted)
        self.assertIn("out_of_stock", self.owner.notification_preference.muted)
        self.client.post(page, {"action": "read"}, secure=True)
        self.assertFalse(self.owner.notifications.filter(read_at=None).exists())

        self.client.force_login(self.user)
        page = reverse("customer:notifications")
        self.assertContains(self.client.get(page, secure=True), "We received your order")
        self.client.post(page, {"marketing_email": "on"}, secure=True)
        choice = self.user.notification_preference
        self.assertEqual((choice.marketing_email, choice.marketing_push), (True, False))


@with_push
class ScheduleTests(TestCase):
    """Ended and not yet started offers are refused by the server, not only hidden."""

    def setUp(self):
        self.product, self.policy = fixture()
        self.now = timezone.now()
        self.items = [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}
        ]

    def post(self, name, data):
        return self.client.post(
            reverse(name), json.dumps(data), content_type="application/json", secure=True
        )

    def quote(self, items=None):
        return self.post(
            "checkout-quote",
            {
                "items": items or self.items,
                "city": "Lahore",
                "delivery_method": "delivery",
                "coupon_code": "TIMED" if items is None else "",
            },
        )

    def test_a_coupon_works_only_between_its_times(self):
        coupon = Coupon.objects.create(
            code="TIMED",
            title="Timed",
            discount_percent=10,
            starts_at=self.now + timedelta(hours=1),
        )
        self.assertEqual(coupon.schedule_state, "Scheduled")
        self.assertIn("not valid", self.quote().content.decode())
        Coupon.objects.update(starts_at=None, ends_at=self.now + timedelta(hours=1))
        self.assertEqual(self.quote().json()["coupon"]["code"], "TIMED")
        Coupon.objects.update(ends_at=self.now - timedelta(seconds=1))
        self.assertIn("This coupon has ended.", self.quote().content.decode())

    def test_a_coupon_that_ends_during_checkout_is_refused_when_ordering(self):
        Coupon.objects.create(
            code="TIMED", title="Timed", discount_percent=10, ends_at=self.now + timedelta(hours=1)
        )
        token = self.quote().json()["quote_token"]
        review = self.post(
            "checkout-review",
            {
                "items": self.items,
                "details": {**details(), "coupon_code": "TIMED"},
                "quote_token": token,
            },
        )
        self.assertEqual(review.status_code, 200)
        Coupon.objects.update(ends_at=self.now - timedelta(seconds=1))
        response = self.post("checkout-place", {"accept_terms": True, "accept_returns": True})
        self.assertGreaterEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def deal(self, **fields):
        other = create_product(
            name="Bread", category=self.product.category, regular_price="100.00", stock=5
        )
        deal = Deal.objects.create(
            name="Breakfast",
            slug="breakfast",
            is_active=True,
            show_on_homepage=True,
            discount_type=Deal.DiscountType.FIXED,
            fixed_price="150.00",
            **fields,
        )
        for product in (self.product, other):
            DealItem.objects.create(deal=deal, variant=product.default_variant, quantity=1)
        return deal

    def test_a_deal_in_the_cart_cannot_be_bought_after_it_ends(self):
        deal = self.deal(ends_at=self.now + timedelta(hours=1))
        page = reverse("deal-detail", args=[deal.slug])
        self.assertContains(self.client.get(page, secure=True), 'class="offer-countdown"')
        self.assertContains(self.client.get(reverse("home"), secure=True), "Breakfast")
        items = [{"id": f"deal-{deal.pk}", "quantity": 1}]
        lines = priced_items(items)
        quote = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        Deal.objects.update(ends_at=self.now - timedelta(seconds=1))
        user = add_customer()
        with self.assertRaisesMessage(CheckoutError, "Breakfast has ended"):
            place_order(items, details(), user, uuid4(), quote)
        self.assertEqual(self.client.get(page, secure=True).status_code, 404)
        self.assertNotContains(self.client.get(reverse("home"), secure=True), "Breakfast")

    def test_a_scheduled_deal_is_hidden_until_it_starts(self):
        deal = self.deal(starts_at=self.now + timedelta(hours=1))
        page = reverse("deal-detail", args=[deal.slug])
        self.assertEqual(self.client.get(page, secure=True).status_code, 404)
        Deal.objects.update(starts_at=self.now)
        response = self.client.get(page, secure=True)
        self.assertNotContains(response, 'class="offer-countdown"')

    def test_the_end_must_come_after_the_start_and_uses_pakistan_time(self):
        self.client.force_login(get_user_model().objects.create_superuser("owner"))
        data = {
            "code": "EID",
            "title": "Eid",
            "discount_percent": "10",
            "is_active": "on",
            "starts_at": "2030-01-02T10:00",
            "ends_at": "2030-01-01T10:00",
        }
        url = reverse("admin:checkout_coupon_add")
        response = self.client.post(url, data, secure=True)
        self.assertContains(response, "The end time must be after the start time.")
        self.client.post(url, {**data, "ends_at": "2030-01-03T10:00"}, secure=True)
        self.assertEqual(Coupon.objects.get().starts_at.isoformat(), "2030-01-02T05:00:00+00:00")


@with_push
class CampaignTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.coupon = Coupon.objects.create(code="SAVE10", title="Ten", discount_percent=10)

    def campaign(self, **fields):
        return Campaign.objects.create(
            **{"title": "Weekend sale", "message": "Ten percent off.", **fields}
        )

    def popup(self, seen="", client=None):
        response = (client or self.client).get(
            reverse("campaign-popup"), {"seen": seen}, secure=True
        )
        return response.json()["campaign"]

    def test_popup_shows_the_code_and_the_earliest_end(self):
        Coupon.objects.update(ends_at=self.now + timedelta(hours=1))
        campaign = self.campaign(coupon=self.coupon, ends_at=self.now + timedelta(days=1))
        shown = self.popup()
        self.assertEqual((shown["code"], shown["discount"]), ("SAVE10", "10% off"))
        self.assertEqual(shown["ends_at"], (self.now + timedelta(hours=1)).isoformat())
        self.assertIsNone(self.popup(seen=f"{campaign.pk},junk,99999999999999999999999"))

    def test_popup_stops_with_the_campaign_its_coupon_or_its_deal(self):
        deal = Deal.objects.create(
            name="Bundle", slug="bundle", is_active=True, discount_type="fixed", fixed_price=1
        )
        campaign = self.campaign(coupon=self.coupon, deal=deal)
        self.assertEqual(self.popup()["url"], "/deals/bundle/")
        past, future = self.now - timedelta(seconds=1), self.now + timedelta(hours=1)
        for item in (campaign, self.coupon, deal):
            for change in ({"ends_at": past}, {"starts_at": future}, {"is_active": False}):
                before = {name: getattr(item, name) for name in change}
                type(item).objects.filter(pk=item.pk).update(**change)
                with self.subTest(item=item, change=change):
                    self.assertIsNone(self.popup())
                type(item).objects.filter(pk=item.pk).update(**before)
        settings = DealSettings.get_settings()
        settings.enabled = False
        settings.save()
        self.assertIsNone(self.popup())

    def test_popup_audience_and_used_up_coupon(self):
        self.campaign(audience=Campaign.Audience.SIGNED_IN)
        self.assertIsNone(self.popup())
        user = add_customer()
        self.client.force_login(user)
        self.assertIsNotNone(self.popup())
        Campaign.objects.update(audience=Campaign.Audience.GUESTS)
        self.assertIsNone(self.popup())
        Campaign.objects.update(audience=Campaign.Audience.EVERYONE, coupon=self.coupon)
        Coupon.objects.update(customer_limit=1)
        self.assertIsNotNone(self.popup())
        Order.objects.create(
            user=user,
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            contact={},
            address={},
            payment_method="cod",
            status="placed",
            coupon_snapshot={"code": "SAVE10"},
        )
        self.assertIsNone(self.popup())

    def test_views_and_clicks_are_counted(self):
        campaign = self.campaign()
        for name in ("campaign-seen", "campaign-opened", "campaign-opened"):
            url = reverse(name, args=[campaign.pk])
            self.assertEqual(self.client.post(url, secure=True).status_code, 204)
        campaign.refresh_from_db()
        self.assertEqual((campaign.popup_views, campaign.popup_clicks), (1, 2))

    def test_only_customers_who_agreed_are_told_and_only_once(self):
        both = add_customer("both", marketing_email=True, marketing_push=True)
        add_customer("neither", marketing_email=False)
        add_customer("unknown")
        for user in get_user_model().objects.all():
            add_device(user, user.username)
        blocked = add_customer("blocked", marketing_email=True)
        get_user_model().objects.filter(pk=blocked.pk).update(is_active=False)
        campaign = self.campaign(
            coupon=self.coupon,
            send_email=True,
            send_push=True,
            starts_at=self.now + timedelta(hours=1),
        )
        with patch("notifications.services.send_push", return_value=SENT) as push:
            deliver_messages()
            self.assertEqual((len(mail.outbox), push.call_count), (0, 0))
            Campaign.objects.update(starts_at=self.now)
            deliver_messages()
            deliver_messages()
        self.assertEqual([message.to for message in mail.outbox], [["both@example.test"]])
        self.assertEqual(push.call_count, 1)
        self.assertEqual(push.call_args.args[0].user, both)
        self.assertIn("SAVE10", mail.outbox[0].body)
        self.assertIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        campaign.refresh_from_db()
        self.assertEqual((campaign.emails_sent, campaign.pushes_sent), (1, 1))

    def test_waiting_messages_stop_when_the_offer_ends_or_the_customer_says_no(self):
        user = add_customer(marketing_email=True)
        campaign = self.campaign(send_email=True)
        start_campaigns()
        self.assertEqual(OutgoingMessage.objects.count(), 1)
        Campaign.objects.update(ends_at=self.now - timedelta(seconds=1))
        deliver_messages()
        self.assertEqual((len(mail.outbox), OutgoingMessage.objects.count()), (0, 0))
        Campaign.objects.filter(pk=campaign.pk).update(ends_at=None, sent_at=None)
        start_campaigns()
        NotificationPreference.objects.filter(user=user).update(marketing_email=False)
        deliver_messages()
        self.assertEqual(len(mail.outbox), 0)

    def test_unsubscribe_link_needs_a_click_but_no_sign_in(self):
        user = add_customer(marketing_email=True, marketing_push=True)
        url = unsubscribe_url(user.pk)
        self.assertContains(self.client.get(url, secure=True), "Stop offer emails")
        choice = NotificationPreference.objects.get()
        self.assertTrue(choice.marketing_email)
        client = Client(enforce_csrf_checks=True)
        self.assertContains(client.post(url, secure=True), "not get any more offers")
        choice.refresh_from_db()
        self.assertEqual((choice.marketing_email, choice.marketing_push), (False, True))
        self.assertEqual(self.client.get(url[:-3] + "x/", secure=True).status_code, 404)

    def test_admin_creates_a_campaign_and_refuses_an_ended_offer(self):
        self.client.force_login(get_user_model().objects.create_superuser("owner"))
        data = {
            "title": "Sale",
            "message": "Now on.",
            "coupon": self.coupon.pk,
            "button_label": "Shop now",
            "link": "/shop/",
            "show_popup": "on",
            "audience": "everyone",
            "is_active": "on",
        }
        add = reverse("admin:notifications_campaign_add")
        for change, error in (
            ({"link": "https://example.test/"}, "Enter a page of this website"),
            ({"link": "//example.test/"}, "Enter a page of this website"),
            ({"link": "/no-such-page/at/all/"}, "This website has no such page."),
            ({"show_popup": ""}, "Switch on a pop-up"),
        ):
            with self.subTest(error):
                self.assertContains(self.client.post(add, {**data, **change}, secure=True), error)
        Coupon.objects.update(ends_at=self.now - timedelta(seconds=1))
        self.assertContains(self.client.post(add, data, secure=True), "This coupon is ended.")
        Coupon.objects.update(ends_at=None)
        self.client.post(add, data, secure=True)
        campaign = Campaign.objects.get()
        listing = reverse("admin:notifications_campaign_changelist")
        self.assertContains(self.client.get(listing, secure=True), "SAVE10")
        change = reverse("admin:notifications_campaign_change", args=[campaign.pk])
        self.assertContains(self.client.get(change, secure=True), "Pop-up shown")
        self.assertEqual(
            self.client.post(
                reverse("admin:notifications_campaign_delete", args=[campaign.pk]),
                {"post": "yes"},
                secure=True,
            ).status_code,
            302,
        )
        self.assertFalse(Campaign.objects.exists())

    def test_a_worker_needs_the_campaign_permission(self):
        campaign = self.campaign()
        change = reverse("admin:notifications_campaign_change", args=[campaign.pk])
        self.client.force_login(add_worker("cashier", "view_order"))
        self.assertEqual(self.client.get(change, secure=True).status_code, 403)
        self.client.force_login(add_worker("viewer", "view_campaign"))
        response = self.client.get(change, secure=True)
        self.assertContains(response, "Weekend sale")
        self.assertNotContains(response, 'name="_save"')
