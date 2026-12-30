import csv
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO, StringIO
from threading import Barrier

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from access.models import AuditEvent, CustomerProfile, Role, WorkerProfile
from catalog.models import Deal, DealItem, DealSettings
from checkout.models import Coupon, Order
from checkout.services import CouponError, order_quote, place_order, quote_snapshot
from tests.catalog_fixtures import create_product
from tests.test_checkout import details, fixture


@override_settings(ALLOWED_HOSTS=["testserver"])
class CouponCheckoutTests(TestCase):
    def setUp(self):
        self.product, self.policy = fixture()
        self.items = [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 2}
        ]
        self.coupon = Coupon.objects.create(
            code="SAVE10", title="Ten off", description="Weekend offer", discount_percent=10
        )

    def post(self, name, data):
        return self.client.post(
            reverse(name), data=json.dumps(data), content_type="application/json"
        )

    def quote(self, code="SAVE10", items=None):
        return self.post(
            "checkout-quote",
            {
                "items": items or self.items,
                "city": "Lahore",
                "delivery_method": "delivery",
                "coupon_code": code,
            },
        ).json()

    def review(self, code="SAVE10", quote=None, key=None):
        return self.post(
            "checkout-review",
            {
                "items": self.items,
                "details": {**details(key), "coupon_code": code},
                "quote_token": (quote or self.quote(code))["quote_token"],
            },
        )

    def place(self):
        return self.post("checkout-place", {"accept_terms": True, "accept_returns": True})

    def test_quote_discounts_items_but_not_delivery_and_taxes_the_discounted_amount(self):
        data = self.quote(" save10 ")
        self.assertEqual(
            data["coupon"],
            {
                "code": "SAVE10",
                "title": "Ten off",
                "description": "Weekend offer",
                "percent": "10",
            },
        )
        self.assertEqual(data["subtotal"], "150.00")
        self.assertEqual(data["coupon_discount"], "15.00")
        self.assertEqual(data["delivery_fee"], "150.00")
        self.assertEqual(data["tax"], "6.75")
        self.assertEqual(data["total"], "291.75")
        self.assertEqual(data["coupon_error"], "")

    def test_unusable_codes_are_explained_and_leave_the_quote_undiscounted(self):
        Coupon.objects.create(code="PAUSED", title="Off", discount_percent=50, is_active=False)
        for code in ("NOPE", "PAUSED", "SAVE10\x00", "x" * 500, {"a": 1}, ["SAVE10"]):
            with self.subTest(code=code):
                data = self.quote(code)
                self.assertIn("not valid", data["coupon_error"])
                self.assertIsNone(data["coupon"])
                self.assertEqual(data["total"], "307.50")
        self.assertEqual(self.quote("")["coupon_error"], "")

    def test_minimum_order_and_free_delivery_use_the_subtotal_before_the_coupon(self):
        self.policy.minimum_order = self.policy.free_delivery_threshold = Decimal("150")
        self.policy.save()
        data = self.quote()
        self.assertTrue(data["can_place_order"])
        self.assertEqual(data["delivery_fee"], "0.00")

    def test_full_discount_leaves_only_delivery(self):
        Coupon.objects.create(code="FREE", title="Free", discount_percent=100)
        data = self.quote("FREE")
        self.assertEqual((data["tax"], data["total"]), ("0.00", "150.00"))

    def test_discount_rounds_to_the_paisa(self):
        Coupon.objects.create(code="ODD", title="Odd", discount_percent=Decimal("33.33"))
        self.assertEqual(self.quote("ODD")["coupon_discount"], "50.00")
        self.assertEqual(self.quote("ODD")["coupon"]["percent"], "33.33")

    def test_bundle_deals_are_discounted_only_when_the_deal_allows_it(self):
        second = create_product(
            name="Butter",
            category=self.product.category,
            unit="each",
            regular_price="100.00",
            stock=5,
        )
        deal = Deal.objects.create(
            name="Bundle",
            slug="bundle",
            is_active=True,
            discount_type=Deal.DiscountType.FIXED,
            fixed_price=Decimal("120.00"),
        )
        for product in (self.product, second):
            DealItem.objects.create(deal=deal, variant=product.default_variant, quantity=1)
        DealSettings.objects.update_or_create(pk=1, defaults={"enabled": True})
        bundle = [{"id": f"deal-{deal.pk}", "quantity": 1}]

        only_deal = self.quote(items=bundle)
        self.assertIn("deals in your cart", only_deal["coupon_error"])
        self.assertEqual(only_deal["coupon_discount"], "0.00")
        mixed = self.quote(items=self.items + bundle)
        self.assertEqual((mixed["subtotal"], mixed["coupon_discount"]), ("270.00", "15.00"))

        deal.allow_additional_discounts = True
        deal.save()
        self.assertEqual(self.quote(items=bundle)["coupon_discount"], "12.00")

    def test_order_keeps_its_coupon_after_the_coupon_is_deleted(self):
        self.assertEqual(self.review().status_code, 200)
        page = self.client.get(reverse("checkout-review"))
        self.assertContains(page, "Coupon SAVE10 (10% off)")
        self.assertContains(page, "-PKR 15.00")
        self.assertContains(page, "PKR 291.75")
        placed = self.place()
        self.assertEqual(placed.status_code, 200, placed.content)
        self.coupon.delete()

        order = Order.objects.get()
        self.assertEqual(order.subtotal, Decimal("150.00"))
        self.assertEqual(order.coupon_discount, Decimal("15.00"))
        self.assertEqual(order.total, Decimal("291.75"))
        self.assertEqual(order.coupon_snapshot["title"], "Ten off")
        self.assertContains(
            self.client.get(placed.json()["confirmation_url"]), "Coupon SAVE10 (10% off)"
        )
        pdf = self.client.get(reverse("checkout-receipt", args=[order.public_id]))
        text = PdfReader(BytesIO(b"".join(pdf.streaming_content))).pages[0].extract_text()
        self.assertIn("Coupon SAVE10 (10% off)", text)
        self.assertIn("- PKR 15.00", text)
        self.assertIn("PKR 291.75", text)

        self.client.force_login(get_user_model().objects.create_superuser("coupon-owner"))
        admin_page = self.client.get(reverse("admin:order-detail", args=[order.public_id]))
        self.assertContains(admin_page, "Coupon SAVE10 (10% off)")
        self.assertContains(admin_page, "- PKR 15.00")

    def test_quote_token_cannot_be_combined_with_a_different_coupon(self):
        self.assertEqual(self.review(quote=self.quote("")).status_code, 409)
        self.assertEqual(self.review(code="", quote=self.quote()).status_code, 409)

    def test_coupon_changed_or_switched_off_before_placement_refuses_the_order(self):
        for change in ({"discount_percent": 5}, {"is_active": False}):
            with self.subTest(change=change):
                Coupon.objects.filter(pk=self.coupon.pk).update(
                    **{"discount_percent": 10, "is_active": True}
                )
                self.assertEqual(self.review().status_code, 200)
                Coupon.objects.filter(pk=self.coupon.pk).update(**change)
                self.assertEqual(self.place().status_code, 409)
                self.assertFalse(Order.objects.exists())
        self.assertContains(self.client.get(reverse("checkout-review")), "no longer available")

    def test_resubmitting_the_same_order_returns_it_even_if_the_coupon_ended(self):
        key = details()["idempotency_key"]
        quote = self.quote()
        self.review(quote=quote, key=key)
        self.place()
        self.coupon.delete()
        self.assertEqual(self.review(quote=quote, key=key).status_code, 200)
        self.assertEqual(self.place().status_code, 200)
        self.assertEqual(Order.objects.count(), 1)

    def test_draft_restores_the_applied_code(self):
        self.post("checkout-draft", {"coupon_code": "SAVE10"})
        page = self.client.get(reverse("checkout"))
        self.assertEqual(page.context["form"]["coupon_code"].value(), "SAVE10")
        self.assertNotContains(page, "Coupons are not available")


@override_settings(ALLOWED_HOSTS=["testserver"])
class CouponAdminTests(TestCase):
    list_url = "/admin/checkout/coupon/"

    def setUp(self):
        self.owner = get_user_model().objects.create_superuser("coupon-admin")
        self.client.force_login(self.owner)

    def data(self, **changes):
        return {
            "code": "shera",
            "title": "Welcome",
            "description": "For new shoppers",
            "discount_percent": "10",
            "is_active": "on",
            **changes,
        }

    def test_admin_adds_edits_and_deletes_coupons(self):
        response = self.client.post(f"{self.list_url}add/", self.data())
        self.assertRedirects(response, self.list_url)
        coupon = Coupon.objects.get()
        self.assertEqual((coupon.code, coupon.created_by), ("SHERA", self.owner))
        page = self.client.get(self.list_url)
        for text in ("SHERA", "Welcome", "10% off"):
            self.assertContains(page, text)

        self.client.post(
            f"{self.list_url}{coupon.pk}/change/", self.data(discount_percent="12.5", is_active="")
        )
        coupon.refresh_from_db()
        self.assertEqual((coupon.percent_label, coupon.is_active), ("12.5%", False))
        event = AuditEvent.objects.get(action="update", module="checkout.coupon")
        self.assertEqual(event.details["changes"]["Percentage Off"]["after"], "12.5")

        self.client.post(f"{self.list_url}{coupon.pk}/delete/", {"post": "yes"})
        self.assertFalse(Coupon.objects.exists())

    def test_invalid_coupons_are_rejected(self):
        Coupon.objects.create(code="SHERA", title="Existing", discount_percent=5)
        for changes, field in (
            ({}, "code"),
            ({"code": "two words"}, "code"),
            ({"code": "NEW", "title": ""}, "title"),
            ({"code": "NEW", "discount_percent": "0"}, "discount_percent"),
            ({"code": "NEW", "discount_percent": "100.01"}, "discount_percent"),
            ({"code": "NEW", "usage_limit": "0"}, "usage_limit"),
            ({"code": "NEW", "customer_limit": "-1"}, "customer_limit"),
        ):
            with self.subTest(changes=changes):
                response = self.client.post(f"{self.list_url}add/", self.data(**changes))
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["adminform"].form.errors)
        self.assertEqual(Coupon.objects.count(), 1)

    def test_database_rejects_values_that_bypass_the_form(self):
        for values in (
            {"code": "lower", "discount_percent": 5},
            {"code": "ZERO", "discount_percent": 0},
            {"code": "OVER", "discount_percent": 101},
            {"code": "NONE", "discount_percent": 5, "usage_limit": 0},
            {"code": "NONE", "discount_percent": 5, "customer_limit": 0},
        ):
            with (
                self.subTest(values=values),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                Coupon.objects.create(title="Bad", **values)

    def test_list_search_and_status_filter(self):
        Coupon.objects.create(code="LIVE", title="Live", discount_percent=5)
        Coupon.objects.create(code="ENDED", title="Ended", discount_percent=5, is_active=False)
        page = self.client.get(self.list_url, {"is_active__exact": "0", "q": ""})
        self.assertContains(page, "ENDED")
        self.assertNotContains(page, "LIVE")
        page = self.client.get(self.list_url, {"is_active__exact": "", "q": "live"}, follow=True)
        self.assertContains(page, "LIVE")
        self.assertNotContains(page, "ENDED")

    def test_form_offers_a_single_save_button(self):
        page = self.client.get(f"{self.list_url}add/")
        self.assertContains(page, 'name="_save"', count=1)
        self.assertContains(page, 'role="switch"', count=1)
        self.assertNotContains(page, "_addanother")
        self.assertNotContains(page, "_continue")

    def test_list_switch_turns_a_coupon_on_and_off(self):
        coupon = Coupon.objects.create(code="LIVE", title="Live", discount_percent=5)
        url = reverse("admin:checkout_coupon_set_active", args=[coupon.pk])
        self.assertContains(self.client.get(self.list_url, {"q": "live"}), f"{url}?q=live")
        # Sending the same state twice, as a double click does, leaves it off.
        for _ in range(2):
            response = self.client.post(f"{url}?q=live", {"active": "0"})
            self.assertRedirects(response, f"{self.list_url}?q=live")
            coupon.refresh_from_db()
            self.assertFalse(coupon.is_active)
        self.assertEqual(coupon.updated_by, self.owner)
        event = AuditEvent.objects.get(action="update", module="checkout.coupon")
        self.assertIn("Active", event.details["changes"])
        self.client.post(url, {"active": "1"})
        coupon.refresh_from_db()
        self.assertTrue(coupon.is_active)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_view_only_workers_cannot_switch_or_edit(self):
        coupon = Coupon.objects.create(code="LIVE", title="Live", discount_percent=5)
        url = reverse("admin:checkout_coupon_set_active", args=[coupon.pk])
        worker = get_user_model().objects.create_user("coupon-viewer", is_staff=True)
        role = Role.objects.create(name="Viewer")
        role.permissions.set(Permission.objects.filter(codename="view_coupon"))
        WorkerProfile.objects.update_or_create(user=worker, defaults={"role": role})
        self.client.force_login(worker)
        self.assertNotContains(self.client.get(self.list_url), url)
        page = self.client.get(f"{self.list_url}{coupon.pk}/change/")
        self.assertContains(page, "Coupon details")
        self.assertNotContains(page, 'name="_save"')
        self.assertEqual(self.client.post(url, {"active": "0"}).status_code, 403)
        coupon.refresh_from_db()
        self.assertTrue(coupon.is_active)

    def test_workers_need_coupon_permissions(self):
        worker = get_user_model().objects.create_user("coupon-worker", is_staff=True)
        role = Role.objects.create(name="Marketing")
        WorkerProfile.objects.update_or_create(user=worker, defaults={"role": role})
        self.client.force_login(worker)
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.assertNotContains(self.client.get("/admin/"), self.list_url)
        permissions = Permission.objects.filter(
            content_type__app_label="checkout", content_type__model="coupon"
        )
        role.permissions.set(permissions.filter(codename="view_coupon"))
        self.assertContains(self.client.get("/admin/"), self.list_url)
        self.assertEqual(self.client.get(f"{self.list_url}add/").status_code, 403)
        role.permissions.set(permissions)
        self.client.post(f"{self.list_url}add/", self.data())
        self.assertTrue(Coupon.objects.filter(code="SHERA").exists())

        self.client.force_login(self.owner)
        role_page = self.client.get(f"/admin/access/role/{role.pk}/change/")
        self.assertContains(role_page, "Can add coupon")


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class CouponPerformanceTests(TestCase):
    url = "/admin/checkout/coupon/performance/"

    def setUp(self):
        self.product, self.policy = fixture()
        self.items = [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}
        ]
        for code, percent in (("SAVE10", 10), ("HALF", 50), ("UNUSED", 5)):
            Coupon.objects.create(code=code, title=f"{code} title", discount_percent=percent)
        Coupon.objects.filter(code="UNUSED").update(is_active=False)
        self.shopper = get_user_model().objects.create_user("shopper", email="shopper@example.test")
        self.save10 = self.order("SAVE10")
        self.half = self.order("HALF")
        self.plain = self.order("")
        self.client.force_login(get_user_model().objects.create_superuser("performance-admin"))

    def order(self, code):
        values = {**details(), "coupon_code": code}
        _, lines, totals = order_quote(self.items, values)
        return place_order(
            self.items, values, self.shopper, uuid.uuid4(), quote_snapshot(lines, totals)
        )

    def rows(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        return response, {row["code"]: row for row in response.context["coupon_page"]}

    def test_totals_and_results_for_each_coupon(self):
        Order.objects.filter(pk=self.half.pk).update(status="cancelled")
        response, rows = self.rows()
        self.assertEqual(
            response.context["stats"],
            {
                "active": 2,
                "coupons": 3,
                "uses": 2,
                "counted": 1,
                "not_sold": 1,
                "discount": Decimal("7.50"),
                "sales": self.save10.total,
            },
        )
        self.assertEqual([rows[code]["uses"] for code in ("SAVE10", "HALF", "UNUSED")], [1, 1, 0])
        self.assertEqual(rows["HALF"]["discount"], 0)
        self.assertContains(response, self.save10.number)
        self.assertContains(response, self.half.number)
        self.assertNotContains(response, self.plain.number)

    def test_selecting_a_coupon_lists_only_its_orders(self):
        response, _ = self.rows(code="SAVE10")
        self.assertContains(response, "Orders that used SAVE10")
        self.assertContains(response, reverse("admin:order-detail", args=[self.save10.public_id]))
        self.assertNotContains(response, self.half.number)
        self.assertEqual(self.client.get(self.url, {"code": "NOPE\x00"}).status_code, 404)

    def test_deleted_coupons_keep_their_history(self):
        Coupon.objects.get(code="HALF").delete()
        response, rows = self.rows(code="HALF")
        self.assertNotIn("coupon", rows["HALF"])
        self.assertContains(response, "Deleted")
        self.assertContains(response, self.half.number)

    def test_uses_are_shown_against_the_limit(self):
        Coupon.objects.filter(code="SAVE10").update(usage_limit=1)
        Coupon.objects.filter(code="HALF").update(usage_limit=4)
        Order.objects.filter(pk=self.half.pk).update(status="cancelled")
        response, rows = self.rows()
        self.assertEqual([rows[code]["counted"] for code in ("SAVE10", "HALF")], [1, 0])
        self.assertContains(response, "<strong>1</strong> of 1")
        self.assertContains(response, "<strong>0</strong> of 4")
        self.assertContains(response, "Limit reached", count=1)

    def test_page_works_before_any_coupon_exists(self):
        Order.objects.all().update(coupon_snapshot={})
        Coupon.objects.all().delete()
        self.assertContains(self.client.get(self.url), "No coupons yet")

    def test_query_count_does_not_grow_with_orders(self):
        self.rows()
        with CaptureQueriesContext(connection) as before:
            self.rows()
        self.order("SAVE10")
        with CaptureQueriesContext(connection) as after:
            self.rows()
        self.assertEqual(len(before), len(after))

    def test_requires_both_coupon_and_order_access(self):
        worker = get_user_model().objects.create_user("limited", is_staff=True)
        role = Role.objects.create(name="Limited")
        WorkerProfile.objects.create(user=worker, role=role)
        self.client.force_login(worker)
        permissions = Permission.objects.filter(content_type__app_label="checkout")
        for codes, status in (
            (["view_coupon"], 403),
            (["view_order"], 403),
            (["view_coupon", "view_order"], 200),
        ):
            with self.subTest(codes=codes):
                role.permissions.set(permissions.filter(codename__in=codes))
                self.assertEqual(self.client.get(self.url).status_code, status)

    def test_admin_order_pages_show_the_coupon(self):
        for url in (reverse("admin:orders"), "/admin/orders/overview/"):
            page = self.client.get(url)
            self.assertContains(page, "Coupon SAVE10 &middot; -PKR 7.50")
            self.assertContains(page, "After PKR 45.00 in coupon discounts")
        found = self.client.get(reverse("admin:orders"), {"q": "save10"})
        self.assertEqual([order.pk for order in found.context["order_page"]], [self.save10.pk])
        detail = self.client.get(reverse("admin:order-detail", args=[self.save10.public_id]))
        self.assertContains(detail, "After coupon SAVE10 (-PKR 7.50)")
        label = self.client.get(reverse("admin:order-label", args=[self.save10.public_id]))
        self.assertContains(label, "Coupon SAVE10 (10% off)")
        dashboard = self.client.get("/admin/")
        self.assertContains(dashboard, "Orders with a coupon: <strong>2</strong>")
        response = self.client.get(reverse("admin:orders-export"))
        exported = list(csv.reader(StringIO(b"".join(response.streaming_content).decode())))
        self.assertEqual(exported[0][-2:], ["Coupon", "Coupon discount (PKR)"])
        self.assertEqual(
            {row[0]: row[-2:] for row in exported[1:]},
            {
                self.save10.number: ["SAVE10", "7.50"],
                self.half.number: ["HALF", "37.50"],
                self.plain.number: ["", "0.00"],
            },
        )

    def test_customer_order_pages_show_the_coupon(self):
        CustomerProfile.objects.create(
            user=self.shopper, email=self.shopper.email, email_verified_at=timezone.now()
        )
        shopper = self.client_class()
        shopper.force_login(self.shopper)
        self.assertContains(shopper.get(reverse("customer:home"), secure=True), "Coupon SAVE10")
        orders = shopper.get(reverse("customer:orders"), secure=True)
        self.assertContains(orders, "Coupon SAVE10 (10% off)")
        self.assertContains(orders, "-PKR 7.50")
        tracking = shopper.get(
            reverse("track-order"), {"filter": "all", "order": self.save10.public_id}, secure=True
        )
        self.assertContains(tracking, "Coupon SAVE10 (10% off)")
        receipt = shopper.get(
            reverse("customer:order-detail", args=[self.save10.public_id]), secure=True
        )
        self.assertContains(receipt, "Your coupon savings")


class CouponLimitCase:
    def setUp(self):
        self.product, _ = fixture(stock=50)
        self.items = [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}
        ]

    def coupon(self, **limits):
        return Coupon.objects.create(code="SAVE10", title="Ten", discount_percent=10, **limits)

    def values(self, number, **changes):
        return {
            **details(),
            "coupon_code": "SAVE10",
            "email": f"guest{number}@example.test",
            "phone": f"+92300123450{number}",
            **changes,
        }

    def place(self, number, user=None, **changes):
        values = self.values(number, **changes)
        user = user or AnonymousUser()
        _, lines, totals = order_quote(self.items, values, user=user)
        return place_order(self.items, values, user, uuid.uuid4(), quote_snapshot(lines, totals))


@override_settings(ALLOWED_HOSTS=["testserver"])
class CouponLimitTests(CouponLimitCase, TestCase):
    def test_total_limit_counts_everyone_and_cancelling_gives_a_use_back(self):
        self.coupon(usage_limit=2)
        first = self.place(1)
        self.place(2)
        with self.assertRaisesMessage(CouponError, "reached its usage limit"):
            self.place(3)
        for status in ("cancelled", "rejected"):
            Order.objects.filter(pk=first.pk).update(status=status)
            order_quote(self.items, self.values(3))
        Order.objects.filter(pk=first.pk).update(status="returned")
        with self.assertRaises(CouponError):
            order_quote(self.items, self.values(3))

    def test_customer_limit_matches_account_email_or_phone(self):
        coupon = self.coupon(customer_limit=1)
        shopper = get_user_model().objects.create_user("shopper")
        self.place(1, user=shopper)
        for number, user, changes in (
            (2, shopper, {}),
            (2, None, {"email": "GUEST1@example.test"}),
            (2, None, {"phone": "+923001234501"}),
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesMessage(CouponError, "You have already used this coupon."),
            ):
                self.place(number, user=user, **changes)
        self.place(2)
        coupon.customer_limit = 2
        coupon.save()
        self.place(1, user=shopper)
        with self.assertRaisesMessage(CouponError, "already used this coupon 2 times"):
            self.place(1, user=shopper)

    def test_blank_limits_allow_repeat_use(self):
        self.coupon()
        for _ in range(3):
            self.assertEqual(self.place(1).coupon_snapshot["code"], "SAVE10")

    def test_limit_reached_after_the_quote_refuses_the_order(self):
        self.coupon(usage_limit=1)
        values = self.values(1)
        _, lines, totals = order_quote(self.items, values)
        self.place(2)
        with self.assertRaises(CouponError):
            place_order(
                self.items, values, AnonymousUser(), uuid.uuid4(), quote_snapshot(lines, totals)
            )
        self.assertEqual(Order.objects.count(), 1)

    def test_resubmitting_the_same_order_is_not_a_second_use(self):
        self.coupon(usage_limit=1, customer_limit=1)
        values, owner = self.values(1), uuid.uuid4()
        _, lines, totals = order_quote(self.items, values)
        orders = {
            place_order(
                self.items, values, AnonymousUser(), owner, quote_snapshot(lines, totals)
            ).pk
            for _ in range(2)
        }
        self.assertEqual(len(orders), 1)

    def test_quote_explains_the_limit_and_prices_without_the_coupon(self):
        self.coupon(customer_limit=1)
        self.place(1)
        body = {"items": self.items, "city": "Lahore", "coupon_code": "SAVE10"}
        for contact, allowed in (
            ({}, True),
            ({"email": "new@example.test", "phone": "0300"}, True),
            ({"email": "Guest1@example.test"}, False),
            ({"phone": "0300 1234501", "phone_region": "PK"}, False),
            ({"phone": ["bad"], "phone_region": {}}, True),
        ):
            with self.subTest(contact=contact):
                data = self.client.post(
                    reverse("checkout-quote"),
                    json.dumps({**body, **contact}),
                    content_type="application/json",
                ).json()
                self.assertEqual(bool(data["coupon"]), allowed)
                self.assertEqual("already used" in data["coupon_error"], not allowed)

    def test_admin_sets_limits_and_sees_uses(self):
        self.client.force_login(get_user_model().objects.create_superuser("limit-admin"))
        coupon = self.coupon()
        url = reverse("admin:checkout_coupon_change", args=[coupon.pk])
        data = {"code": "SAVE10", "title": "Ten", "discount_percent": "10", "is_active": "on"}
        self.client.post(url, {**data, "usage_limit": "1", "customer_limit": "3"})
        coupon.refresh_from_db()
        self.assertEqual((coupon.usage_limit, coupon.customer_limit), (1, 3))
        self.place(1)
        page = self.client.get(reverse("admin:checkout_coupon_changelist"))
        for text in ("1 of 1", "Limit reached", "3 per customer"):
            self.assertContains(page, text)
        self.assertContains(self.client.get(url), "Used on 1 order so far.")
        self.client.post(url, {**data, "usage_limit": "", "customer_limit": ""})
        coupon.refresh_from_db()
        self.assertEqual((coupon.usage_limit, coupon.customer_limit), (None, None))


class CouponLimitRaceTests(CouponLimitCase, TransactionTestCase):
    def race(self, submissions):
        """Quote first, so every order holds a valid price, then place them together.

        Each order buys a different product. Orders for the same product already wait for
        each other's stock lock, which would hide a missing coupon lock.
        """
        quotes = []
        for number, values in enumerate(submissions):
            product = create_product(
                name=f"Race {number}",
                sku=f"RACE-{number}",
                unit="each",
                regular_price=Decimal("100"),
                stock=5,
                category=self.product.category,
            )
            items = [{"id": f"live-{product.pk}:{product.default_variant.pk}", "quantity": 1}]
            _, lines, totals = order_quote(items, values)
            quotes.append((items, values, quote_snapshot(lines, totals)))
        barrier = Barrier(len(quotes))

        def submit(entry):
            items, values, quote = entry
            try:
                barrier.wait(timeout=10)
                place_order(items, values, AnonymousUser(), uuid.uuid4(), quote)
                return "placed"
            except CouponError:
                return "refused"
            finally:
                close_old_connections()
                connection.close()

        with ThreadPoolExecutor(len(quotes)) as pool:
            return sorted(pool.map(submit, quotes))

    def test_simultaneous_orders_cannot_pass_the_total_limit(self):
        self.coupon(usage_limit=2)
        results = self.race([self.values(number) for number in range(1, 6)])
        self.assertEqual(results, ["placed"] * 2 + ["refused"] * 3)
        self.assertEqual(Order.objects.count(), 2)

    def test_one_customer_cannot_pass_their_limit_at_the_same_moment(self):
        self.coupon(customer_limit=1)
        results = self.race([self.values(1) for _ in range(3)])
        self.assertEqual(results, ["placed", "refused", "refused"])
