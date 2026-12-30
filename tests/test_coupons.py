import json
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from pypdf import PdfReader

from access.models import AuditEvent, Role, WorkerProfile
from catalog.models import Deal, DealItem, DealSettings
from checkout.models import Coupon, Order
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
        for text in ("SHERA", "Welcome", "For new shoppers", "10% off"):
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
