import json
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from catalog.models import Category, Deal, DealItem, DealSettings
from checkout.models import DeliveryPolicy
from checkout.services import (
    CheckoutError,
    place_order,
    policy_totals,
    priced_items,
    quote_snapshot,
    restore_cancelled_order_inventory,
)
from tests.catalog_fixtures import create_product
from tests.test_checkout import details


@override_settings(ALLOWED_HOSTS=["testserver"])
class DealTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Deal groceries")
        self.counted = create_product(
            name="Deal apples",
            category=self.category,
            unit="each",
            regular_price="100.00",
            stock=5,
        )
        self.weighted = create_product(
            name="Deal rice",
            category=self.category,
            unit="kg",
            regular_price="20.00",
            stock="2.50",
        )
        self.deal = Deal.objects.create(
            name="Kitchen bundle",
            slug="kitchen-bundle",
            description="A mixed grocery bundle.",
            is_active=True,
            show_on_homepage=True,
            discount_type=Deal.DiscountType.FIXED,
            fixed_price=Decimal("150.00"),
        )
        DealItem.objects.create(
            deal=self.deal,
            variant=self.counted.default_variant,
            quantity=Decimal("2"),
        )
        DealItem.objects.create(
            deal=self.deal,
            variant=self.weighted.default_variant,
            quantity=Decimal("500"),
            unit="g",
        )
        self.policy = DeliveryPolicy.objects.create(
            enabled=True,
            delivery_fee=Decimal("0"),
            minimum_order=0,
            tax_rate=0,
            allowed_cities=[],
            cash_on_delivery=True,
        )
        self.policy.refresh_from_db()
        DealSettings.objects.update_or_create(pk=1, defaults={"enabled": True})

    def test_deal_quote_place_and_stock_deduction(self):
        self.deal.slug = "bundle-" + "a" * 210
        self.deal.save(update_fields=["slug"])
        items = [{"id": f"deal-{self.deal.pk}", "quantity": 1}]
        response = self.client.post(
            reverse("checkout-quote"),
            data=json.dumps({"items": items, "city": "", "delivery_method": "delivery"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["subtotal"], "150.00")

        prepare = self.client.post(
            reverse("checkout-review"),
            data=json.dumps(
                {
                    "items": items,
                    "details": details(),
                    "quote_token": data["quote_token"],
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(prepare.status_code, 200)
        response = self.client.post(
            reverse("checkout-place"),
            data=json.dumps({"accept_terms": True, "accept_returns": True}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        from checkout.models import Order

        order = Order.objects.get()
        item = order.items.get()
        self.assertEqual(item.name, "Kitchen bundle")
        self.assertEqual(item.quantity, Decimal("1"))
        self.assertEqual(item.line_total, Decimal("150.00"))
        self.assertEqual(item.deal_snapshot["deal_id"], self.deal.pk)
        self.counted.default_variant.refresh_from_db()
        self.weighted.default_variant.refresh_from_db()
        self.assertEqual(self.counted.default_variant.available_stock, Decimal("3"))
        self.assertEqual(self.weighted.default_variant.available_stock, Decimal("2.00"))
        saved = item.deal_snapshot
        self.assertEqual(saved["slug"], self.deal.slug)
        self.assertEqual(item.sku, "")
        self.assertEqual(
            sum(Decimal(c["allocated_total"]) for c in saved["components"]), item.line_total
        )
        self.deal.delete()
        item.refresh_from_db()
        self.assertEqual(item.deal_snapshot, saved)
        restore_cancelled_order_inventory(order)
        restore_cancelled_order_inventory(order)
        self.counted.default_variant.refresh_from_db()
        self.weighted.default_variant.refresh_from_db()
        self.assertEqual(self.counted.default_variant.available_stock, Decimal("5"))
        self.assertEqual(self.weighted.default_variant.available_stock, Decimal("2.50"))

    def test_global_disable_rejects_bundle_purchase_and_hides_homepage(self):
        DealSettings.objects.filter(pk=1).update(enabled=False)
        items = [{"id": f"deal-{self.deal.pk}", "quantity": 1}]
        response = self.client.post(
            reverse("checkout-quote"),
            data=json.dumps({"items": items, "city": "", "delivery_method": "delivery"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("disabled", response.json()["error"])
        self.assertNotContains(self.client.get(reverse("home")), "Kitchen bundle")

    def test_admin_deal_landing_lists_and_filters(self):
        owner = get_user_model().objects.create_superuser(
            "deal-admin", password="Synthetic-Deal-Admin-1!"
        )
        self.client.force_login(owner)
        url = reverse("admin:catalog_deal_changelist")
        response = self.client.get(url)
        self.assertContains(response, "Add deal")
        self.assertContains(response, 'class="list-count">1</span>')
        self.assertContains(response, "Kitchen bundle")
        self.assertContains(response, "Pricing method")
        self.assertContains(response, "Homepage visible")
        filtered = self.client.get(
            url,
            {"is_active__exact": "1", "show_on_homepage__exact": "", "discount_type__exact": ""},
            follow=True,
        )
        self.assertEqual(filtered.context["cl"].result_count, 1)
        self.assertContains(filtered, "Kitchen bundle")
        self.assertNotContains(response, "Deactivate")

    def test_prices_and_stock(self):
        self.assertEqual(self.deal.original_total, Decimal("210"))
        self.assertFalse(self.deal.allow_additional_discounts)
        self.assertEqual(self.deal.available_bundle_quantity, 2)
        self.deal.discount_type = "percent"
        self.deal.percentage_discount = Decimal("12.35")
        self.assertEqual(self.deal.selling_price, Decimal("184.07"))
        self.deal.discount_type = "amount"
        self.deal.fixed_discount_amount = Decimal("5")
        self.assertEqual(self.deal.selling_price, Decimal("205"))
        variant = self.counted.default_variant
        variant.regular_price = Decimal("80")
        variant.save()
        self.assertEqual(self.deal.selling_price, Decimal("165"))
        self.deal.fixed_discount_amount = Decimal("171")
        self.assertEqual(self.deal.available_bundle_quantity, 0)

    def test_component_validation(self):
        from django.core.exceptions import ValidationError

        item = self.deal.items.get(unit="each")
        for quantity in (None, Decimal("0.5"), Decimal("-1")):
            item.quantity = quantity
            with self.assertRaises(ValidationError):
                item.clean()
        item = self.deal.items.get(unit="g")
        item.unit, item.quantity = "kg", Decimal("0.50")
        self.assertEqual(item.canonical_grams, 500)
        self.assertEqual(item.original_line_total, Decimal("10"))

    def test_weekly_sale_card_shows_discount_and_bundle_controls(self):
        home = self.client.get(reverse("home"))
        self.assertContains(home, 'id="deal-of-the-week-title"')
        self.assertContains(home, 'aria-label="28.57% off"')
        self.assertContains(home, "Save PKR 60.00")
        self.assertContains(home, 'class="storefront-product-card homepage-deal-card')
        self.assertContains(home, '<ins><span class="woocommerce-Price-amount amount">PKR 150.00')
        self.assertContains(home, f'data-cart-id="deal-{self.deal.pk}"', count=1)
        self.assertContains(home, reverse("shop") + "?deals=1")
        self.assertContains(home, 'class="homepage-spotlight-product"')

    def test_weekly_deals_are_not_a_scrolling_region(self):
        for number in range(2):
            Deal.objects.create(
                name=f"Extra {number}", slug=f"extra-{number}", fixed_price=1, display_order=5
            )
        home = self.client.get(reverse("home"))
        self.assertEqual(len(home.context["homepage_deals"]), 3)
        self.assertContains(home, '<div class="homepage-spotlight-layout">')
        self.assertContains(home, '<div class="homepage-spotlight-grid">')

    def test_homepage_limit_featured_and_disabled_navigation(self):
        other = Deal.objects.create(
            name="Featured", slug="featured", fixed_price=1, display_order=5
        )
        settings = DealSettings.objects.filter(pk=1)
        settings.update(
            maximum_displayed_deals=1, featured_deal=other, navigation_label="Weekly picks"
        )
        home = self.client.get(reverse("home"))
        self.assertEqual(home.context["homepage_deals"], [other])
        self.assertContains(home, "Out of stock")
        self.assertContains(home, "Weekly picks")
        settings.update(enabled=False)
        self.assertNotContains(self.client.get(reverse("home")), "Weekly picks")
        settings.update(enabled=True)
        other.is_active = False
        other.save()
        self.assertEqual(self.client.get(reverse("home")).context["homepage_deals"], [self.deal])

    def test_detail_loads_storefront_and_leads_with_primary_photo(self):
        self.deal.photos.create(image="deals/second.png", position=0)
        primary = self.deal.photos.create(image="deals/first.png", position=1, is_primary=True)
        page = self.client.get(reverse("deal-detail", args=[self.deal.slug]))
        self.assertContains(
            page, 'class="deal-main-photo" src="' + reverse("deal-photo", args=[primary.pk]) + '"'
        )
        self.assertContains(page, 'aria-label="Show photo ', count=2)
        self.assertContains(page, "data-bundle-count required")
        self.assertContains(page, 'id="masthead"')
        self.assertContains(page, "bootstrap", status_code=200)

    def test_deal_pagination_and_inactive_detail(self):
        Deal.objects.bulk_create(
            [Deal(name=f"Pack {i:02}", slug=f"pack-{i}", fixed_price=0) for i in range(26)]
        )
        page = self.client.get(reverse("shop"), {"deals": "1", "sort": "name", "page": "2"})
        self.assertEqual(page.context["page_obj"].paginator.count, 27)
        self.assertContains(page, "Pack 25")
        self.assertNotContains(page, "Kitchen bundle")
        self.deal.is_active = False
        self.deal.save()
        self.assertEqual(
            self.client.get(reverse("deal-detail", args=[self.deal.slug])).status_code, 404
        )

    def test_shop_only_deal_and_sold_out_detail(self):
        self.deal.show_on_homepage = False
        self.deal.save()
        response = self.client.get(reverse("shop"), {"deals": "1", "q": "rice", "sort": "price"})
        self.assertContains(response, "Kitchen bundle")
        self.assertContains(response, "Remove Deals filter")
        self.assertContains(response, "Filter by Sales &amp; Deals")
        selected = 'type="radio" name="sale" value="deals" checked'
        self.assertContains(response, selected, count=1)
        self.assertNotContains(response, 'name="sale" value="" checked')
        filtered = self.client.get(reverse("shop"), {"sale": "deals", "q": "rice"})
        self.assertContains(filtered, selected)
        self.assertContains(filtered, "Kitchen bundle")
        self.assertContains(filtered, "Remove Deals filter")
        regular = self.client.get(reverse("shop"), {"sale": "regular"})
        self.assertNotContains(regular, selected)
        self.assertContains(regular, 'name="sale" value="regular" checked')
        self.assertNotContains(response, "#deal-of-the-week")
        self.assertNotContains(
            self.client.get(reverse("shop"), {"deals": "1", "q": "zzzz"}), "Kitchen bundle"
        )
        self.deal.items.filter(unit="each").update(quantity=10)
        response = self.client.get(reverse("deal-detail", args=[self.deal.slug]))
        self.assertContains(response, "Out of stock")
        self.assertContains(response, "500 g")

    def test_shared_demand_and_invalid_edits(self):
        variant = self.counted.default_variant
        regular = {"id": f"live-{self.counted.pk}:{variant.pk}", "quantity": 2}
        bundle = {"id": f"deal-{self.deal.pk}", "quantity": 1}
        self.deal.show_on_homepage = False
        self.deal.save()
        self.assertEqual(len(priced_items([bundle, regular])), 2)
        second = Deal.objects.create(name="Second", slug="second", fixed_price=150)
        for item in self.deal.items.all():
            item.pk = None
            item.deal = second
            item.save()
        for cart in (
            [bundle, regular, {"id": f"deal-{second.pk}", "quantity": 1}],
            [{**bundle, "quantity": "0.5"}],
            [{**bundle, "components": []}],
            [{"id": "deal-invalid", "quantity": 1}],
        ):
            with self.assertRaises(CheckoutError):
                priced_items(cart)
        self.counted.is_active = False
        self.counted.save()
        with self.assertRaises(CheckoutError):
            priced_items([bundle])

    def test_reject_same_price_substitution(self):
        cart = [{"id": f"deal-{self.deal.pk}", "quantity": 1}]
        lines = priced_items(cart)
        totals = policy_totals(lines, self.policy, "Lahore")
        quote = quote_snapshot(lines, totals)
        other = create_product(
            name="Other", category=self.category, regular_price="100.00", stock=5
        )
        self.deal.items.filter(unit="each").update(variant=other.default_variant)
        with self.assertRaisesRegex(CheckoutError, "changed"):
            place_order(cart, details(), AnonymousUser(), uuid.uuid4(), quote)
        self.assertEqual(other.default_variant.available_stock, 5)

    def test_create_and_edit_admin(self):
        user = get_user_model().objects.create_superuser("editor", password="Synthetic-only")
        self.client.force_login(user)
        for url in (
            reverse("admin:catalog_deal_add"),
            reverse("admin:catalog_deal_change", args=[self.deal.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'name="_save"')
                self.assertContains(response, 'name="_addanother"')
                self.assertNotContains(response, 'name="_continue"')
        fields = {
            "name": "Two groceries",
            "slug": "two-groceries",
            "discount_type": "fixed",
            "fixed_price": "999",
            "display_order": 0,
            "is_active": "on",
            "items-TOTAL_FORMS": 2,
            "items-INITIAL_FORMS": 0,
            "photos-TOTAL_FORMS": 0,
            "photos-INITIAL_FORMS": 0,
        }
        for i, item in enumerate(self.deal.items.all()):
            fields.update(
                {
                    f"items-{i}-variant": item.variant_id,
                    f"items-{i}-quantity": item.quantity,
                    f"items-{i}-unit": item.unit,
                    f"items-{i}-position": i,
                }
            )
        url = reverse("admin:catalog_deal_add")
        self.assertContains(self.client.post(url, fields), "between 0 and")
        fields["fixed_price"] = "100"
        response = self.client.post(url, fields)
        self.assertEqual(response.status_code, 302)
        deal = Deal.objects.get(slug="two-groceries")
        self.assertEqual(deal.items.count(), 2)
        fields["items-INITIAL_FORMS"] = 2
        for i, item in enumerate(deal.items.all()):
            fields[f"items-{i}-id"] = item.pk
        fields["name"] = "Edited pack"
        fields.pop("is_active")
        # A deal can be switched off even after one of its products was.
        self.counted.variants.update(is_active=False)
        self.client.post(reverse("admin:catalog_deal_change", args=[deal.pk]), fields)
        deal.refresh_from_db()
        self.assertFalse(deal.is_active)
        self.assertEqual(deal.name, "Edited pack")
        from tests.test_products import photo_file

        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            fields.update(
                {
                    "photos-TOTAL_FORMS": 2,
                    "photos-0-image": photo_file(),
                    "photos-1-image": photo_file(),
                    "photos-0-position": 1,
                    "photos-1-position": 2,
                    "photos-1-is_primary": "on",
                }
            )
            url = reverse("admin:catalog_deal_change", args=[deal.pk])
            self.assertEqual(self.client.post(url, fields).status_code, 302)
            self.assertEqual(deal.primary_photo.position, 2)
            fields["photos-INITIAL_FORMS"] = 2
            for index, photo in enumerate(deal.photos.all()):
                fields.pop(f"photos-{index}-image")
                fields[f"photos-{index}-id"] = photo.pk
            fields["photos-1-DELETE"] = "on"
            fields["photos-0-position"] = 3
            self.assertEqual(self.client.post(url, fields).status_code, 302)
            self.assertEqual(deal.photos.get().position, 3)

    def test_reserved_stock_and_weight_minimum(self):
        from catalog.models import InventoryBalance

        InventoryBalance.objects.filter(variant=self.counted.default_variant).update(reserved=2)
        self.assertEqual(self.deal.available_bundle_quantity, 1)
        self.deal.items.filter(unit="g").update(quantity=1)
        self.assertEqual(self.deal.available_bundle_quantity, 0)
        with self.assertRaises(CheckoutError):
            priced_items([{"id": f"deal-{self.deal.pk}", "quantity": 1}])

    def test_purchase_weight_rules(self):
        from django.core.exceptions import ValidationError

        from catalog.models import Product, WeightPurchaseRule

        product = Product.objects.create(
            name="Loose tea",
            category=self.category,
            inventory_type=Product.InventoryType.WEIGHT,
            is_active=False,
        )
        variant = product.default_variant
        variant.regular_price = Decimal("1.25")
        WeightPurchaseRule.objects.create(
            variant=variant,
            pricing_unit="g",
            minimum_grams=100,
            increment_grams=25,
            allow_custom_weight=True,
        )
        item = DealItem(variant=variant, quantity=Decimal("125"), unit="g")
        item.clean()
        self.assertEqual(item.required_stock_quantity, 125)
        self.assertEqual(item.original_line_total, Decimal("156.25"))
        for quantity in ("75", "130"):
            item.quantity = Decimal(quantity)
            with self.assertRaises(ValidationError):
                item.clean()

    def test_admin_settings_banner_and_labels(self):
        from tests.test_products import photo_file

        user = get_user_model().objects.create_superuser(
            "settings-editor", password="Synthetic-only"
        )
        self.client.force_login(user)
        overview = self.client.get(reverse("admin:settings"))
        self.assertContains(overview, "Choose the featured deal, its homepage title and banner.")
        self.assertContains(overview, "Bundle deals")
        settings_page = self.client.get(reverse("admin:deal-settings"))
        self.assertContains(settings_page, "800 px wide by 1200 px tall")
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            response = self.client.post(
                reverse("admin:deal-settings"),
                {
                    "enabled": "on",
                    "section_heading": "Local packs",
                    "navigation_label": "Packs",
                    "see_more_label": "More packs",
                    "maximum_displayed_deals": 3,
                    "featured_deal": self.deal.pk,
                    "vertical_banner": photo_file(),
                },
            )
            self.assertEqual(response.status_code, 302)
            home = self.client.get(reverse("home"))
            for text in ("Local packs", "More packs", reverse("deal-banner")):
                self.assertContains(home, text)
            banner = self.client.get(reverse("deal-banner"))
            self.assertEqual(banner["Content-Type"], "image/png")
            self.assertTrue(b"".join(banner.streaming_content).startswith(b"\x89PNG"))

    def test_admin_shows_deal_pictures_to_staff_even_when_the_deal_is_off(self):
        from tests.test_products import photo_file

        photo = self.deal.photos.create(image=photo_file(), is_primary=True)
        self.addCleanup(photo.image.delete, save=False)
        Deal.objects.filter(pk=self.deal.pk).update(is_active=False)
        url = reverse("admin:catalog_deal_photo", args=[photo.pk])
        self.assertNotEqual(self.client.get(url).status_code, 200)
        self.client.force_login(
            get_user_model().objects.create_superuser("pictures", password="Synthetic-only")
        )
        for page in (
            reverse("admin:catalog_deal_changelist"),
            reverse("admin:catalog_deal_change", args=[self.deal.pk]),
        ):
            self.assertContains(self.client.get(page), f'src="{url}"')
        image = self.client.get(url)
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertTrue(b"".join(image.streaming_content).startswith(b"\x89PNG"))

    def test_banner_never_links_to_a_deal_that_is_switched_off(self):
        hidden = Deal.objects.create(
            name="Hidden pack", slug="hidden-pack", fixed_price=1, is_active=False
        )
        path = reverse("deal-detail", args=[hidden.slug])
        settings = DealSettings.get_settings()
        settings.vertical_banner = "deals/banner.png"
        all_deals = reverse("shop") + "?deals=1"

        def banner_link(destination):
            settings.banner_destination = destination
            settings.save()
            return self.client.get(reverse("home")).context["deal_banner_link"]

        self.assertEqual(banner_link(path), all_deals)
        self.assertEqual(banner_link(f"http://testserver{path}"), all_deals)
        self.assertEqual(banner_link("/deals/removed-pack/"), all_deals)
        self.assertContains(self.client.get(reverse("home")), f'href="{all_deals}"')
        Deal.objects.filter(pk=hidden.pk).update(is_active=True)
        for destination in (path, "/shop/", "/unknown/page", "https://example.test" + path, ""):
            with self.subTest(destination=destination):
                self.assertEqual(banner_link(destination), destination)


class BundleConcurrencyTests(TransactionTestCase):
    def test_last_bundle_competition(self):
        DealTests.setUp(self)
        items = [{"id": f"deal-{self.deal.pk}", "quantity": 2}]
        lines = priced_items(items)
        accepted = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))

        def buy(key):
            close_old_connections()
            try:
                return place_order(items, details(key), AnonymousUser(), uuid.uuid4(), accepted).pk
            except CheckoutError:
                return None
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(buy, [uuid.uuid4(), uuid.uuid4()]))
        self.assertEqual(sum(pk is not None for pk in results), 1)
        self.assertEqual(self.deal.available_bundle_quantity, 0)
