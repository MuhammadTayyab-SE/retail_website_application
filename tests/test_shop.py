from decimal import Decimal

from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from catalog.models import Brand, Category, Product, ProductVariant
from tests.catalog_fixtures import create_product, create_products, new_product


class ShopCardTemplateTests(SimpleTestCase):
    def test_shop_card_keeps_sale_badge_and_detail_links_without_category_or_quick_view(self):
        product = {
            "pk": 11,
            "name": "Sale juice",
            "homepage_category": {"pk": 3, "name": "Drinks"},
            "display_variant": {
                "pk": 12,
                "is_on_sale": True,
                "regular_price": Decimal("50000.00"),
                "selling_price": Decimal("40000.00"),
                "discount_percentage": 20,
                "available_stock": 3,
            },
        }
        html = render_to_string("catalog/shop/product.html", {"product": product})
        heading, prices = html.split("retail-price-line--wrap", 1)
        self.assertIn("retail-discount-ticket--corner", heading)
        self.assertIn("-20%", heading)
        self.assertNotIn("product-cat", html)
        self.assertNotIn("rtsb-quick-view-btn", html)
        actions = render_to_string("catalog/home02/dynamic/card-actions.html", {"product": product})
        self.assertIn(actions.strip(), html)
        self.assertNotIn("retail-discount-ticket", prices)
        self.assertLess(prices.index("PKR 40000.00"), prices.index("PKR 50000.00"))
        self.assertEqual(html.count('href="/shop/product/11/"'), 2)

        similar = render_to_string(
            "catalog/product/similar_cards.html",
            {"cards": [(product, "/shop/product/11/?variant=12")]},
        )
        self.assertIn("retail-discount-ticket--corner", similar)
        self.assertNotIn("product-cat", similar)
        self.assertNotIn("rtsb-quick-view-btn", similar)
        self.assertNotIn("rtsb-wishlist-btn", similar)
        self.assertIn(actions.strip(), similar)
        self.assertEqual(similar.count('href="/shop/product/11/?variant=12"'), 2)


@override_settings(ALLOWED_HOSTS=["testserver"])
class ShopTests(TestCase):
    def test_header_brand_directory_and_search_use_catalog_brands(self):
        brand = Brand.objects.create(name="Orchard")
        inactive = Brand.objects.create(name="Hidden brand", is_active=False)
        Product.objects.filter(pk=self.sale.pk).update(brand=brand)
        Product.objects.filter(pk=self.regular.pk).update(brand=inactive)

        directory = self.client.get(reverse("storefront-brands"))
        self.assertContains(directory, f"{reverse('shop')}?brand={brand.pk}")
        self.assertNotContains(directory, inactive.name)
        search = self.client.get(reverse("shop"), {"q": brand.name})
        self.assertEqual(list(search.context["page_obj"]), [self.sale])

    def test_mobile_filter_indicator_reflects_applied_filters(self):
        shop = reverse("shop")
        for filters in ({"category": self.parent.pk}, {"min_price": "0"}, {"sale": "sale"}):
            with self.subTest(filters=filters):
                self.assertContains(self.client.get(shop, filters), 'aria-label="Filters, active"')
        response = self.client.get(shop, {"q": "apple", "sort": "price"})
        self.assertContains(response, 'aria-label="Filters"')
        self.assertNotContains(response, "data-filters-active")

    def test_category_name_filters_matching_products_and_subcategories(self):
        response = self.client.get(reverse("shop"), {"category": "fresh"})
        self.assertEqual(list(response.context["page_obj"]), [self.sale])
        self.assertEqual(response.context["selected_categories"], [str(self.parent.pk)])
        child = self.client.get(reverse("shop"), {"category": "Fruit"})
        self.assertEqual(list(child.context["page_obj"]), [self.sale])
        self.assertContains(child, f'type="hidden" name="category" value="{self.child.pk}"')
        self.assertNotContains(child, 'aria-label="Remove Fresh / Fruit filter"')
        missing = self.client.get(reverse("shop"), {"category": "Missing department"})
        self.assertEqual(list(missing.context["page_obj"]), [])
        self.assertTrue(missing.context["filter_form"].errors)

    def setUp(self):
        self.parent = Category.objects.create(name="Fresh", is_parent_category=True)
        self.child = Category.objects.create(name="Fruit", parent=self.parent)
        self.other = Category.objects.create(name="Pantry")
        self.sale = create_product(
            name="Sale apple",
            category=self.child,
            unit="kg",
            regular_price="10.01",
            stock=3,
            is_on_sale=True,
            sale_price="5.01",
        )
        self.regular = create_product(
            name="Regular pear",
            category=self.other,
            unit="each",
            regular_price="7.00",
            stock=0,
        )

    def test_combined_filters_use_current_discounted_price(self):
        response = self.client.get(
            reverse("shop"),
            {
                "category": self.parent.pk,
                "unit": "kg",
                "sale": "sale",
                "stock": "in",
                "min_price": "5.01",
                "max_price": "5.01",
                "q": "apple",
            },
        )
        self.assertEqual(list(response.context["page_obj"]), [self.sale])
        self.assertContains(response, "PKR 5.01")
        self.assertNotContains(response, "Regular pear")

    def test_banner_targets_are_or_within_type_and_and_across_types(self):
        brand = Brand.objects.create(name="Orchard")
        alternate = Brand.objects.create(name="Pantry Co")
        Product.objects.filter(pk=self.sale.pk).update(brand=brand)
        Product.objects.filter(pk=self.regular.pk).update(brand=alternate)
        response = self.client.get(
            reverse("shop"),
            {
                "category": [self.parent.pk, self.other.pk],
                "subcategory": self.child.pk,
                "brand": [brand.pk, alternate.pk],
                "product": [self.sale.pk, self.regular.pk],
                "min_price": "5.00",
                "sale": "sale",
            },
        )
        self.assertEqual(list(response.context["page_obj"]), [self.sale])
        applied = dict(response.context["applied_filters"])
        self.assertIn("Orchard", applied)
        self.assertNotIn(f"brand={brand.pk}", applied["Orchard"])
        self.assertIn(f"brand={alternate.pk}", applied["Orchard"])
        self.assertIn(f"subcategory={self.child.pk}", applied["Orchard"])
        self.assertContains(response, 'aria-label="Remove Orchard filter"')
        self.assertContains(response, f'type="hidden" name="subcategory" value="{self.child.pk}"')
        self.assertNotContains(response, '<h3 class="widget-title">Subcategories</h3>')
        self.assertNotContains(response, 'aria-label="Remove Fresh / Fruit filter"')

    def test_missing_exact_target_cannot_broaden_results(self):
        for data in (
            {"product": [self.sale.pk, 999999]},
            {"brand": 999999},
            {"subcategory": self.parent.pk},
            {"category": self.other.pk, "subcategory": self.child.pk},
        ):
            with self.subTest(data=data):
                response = self.client.get(reverse("shop"), data)
                self.assertEqual(list(response.context["page_obj"]), [])

    def test_hidden_exact_selection_does_not_disclose_name_or_hide_visible_or_match(self):
        Product.objects.filter(pk=self.regular.pk).update(is_active=False)
        response = self.client.get(reverse("shop"), {"product": [self.sale.pk, self.regular.pk]})
        self.assertEqual(list(response.context["page_obj"]), [self.sale])
        self.assertNotContains(response, self.regular.name)

    def test_database_price_annotation_matches_existing_business_logic(self):
        for product in Product.objects.with_selling_price():
            self.assertEqual(product.selling_price, product.display_variant.selling_price)
        self.assertEqual(
            Product.objects.with_selling_price().get(pk=self.sale.pk).selling_price, Decimal("5.01")
        )
        variant = self.sale.default_variant
        variant.sale_price = Decimal("0.00")
        variant.save()
        self.assertEqual(Product.objects.with_selling_price().get(pk=self.sale.pk).selling_price, 0)

    def test_shop_uses_first_active_variant_when_default_is_inactive(self):
        default = self.sale.default_variant
        default.is_active = False
        default.save()
        alternative = ProductVariant.objects.create(
            product=self.sale, sku="ALT-SHOP", regular_price="8.10", sale_price="6.01"
        )
        response = self.client.get(
            reverse("shop"), {"min_price": "8.10", "max_price": "8.10", "sale": "regular"}
        )
        product = response.context["page_obj"][0]
        self.assertEqual(product.pk, self.sale.pk)
        self.assertEqual(product.display_variant.pk, alternative.pk)
        self.assertEqual(product.selling_price, alternative.regular_price)
        self.assertContains(response, "8.10")

    def test_price_sort_and_multi_category_selection(self):
        response = self.client.get(
            reverse("shop"),
            {
                "category": [self.parent.pk, self.other.pk],
                "sort": "price",
            },
        )
        self.assertEqual(list(response.context["page_obj"]), [self.sale, self.regular])
        response = self.client.get(reverse("shop"), {"sort": "price-desc"})
        self.assertEqual(list(response.context["page_obj"]), [self.regular, self.sale])

    def test_invalid_filters_fail_safely_and_hidden_products_are_excluded(self):
        for values in [
            {"category": "999999"},
            {"unit": "invalid"},
            {"min_price": "NaN"},
            {"min_price": "8", "max_price": "2"},
            {"stock": "bogus"},
            {"sort": "invalid"},
        ]:
            with self.subTest(values=values):
                response = self.client.get(reverse("shop"), values)
                self.assertTrue(response.context["filter_form"].errors)
                self.assertEqual(response.context["page_obj"].paginator.count, 0)
        Category.objects.filter(pk=self.parent.pk).update(is_active=False)
        response = self.client.get(reverse("shop"))
        self.assertEqual(list(response.context["page_obj"]), [self.regular])
        self.assertNotContains(response, "Sale apple")

    def test_pagination_preserves_filters_and_empty_results(self):
        create_products(
            [
                new_product(
                    name=f"Item {i:02}", category=self.other, unit="each", regular_price="1.00"
                )
                for i in range(30)
            ]
        )
        response = self.client.get(
            reverse("shop"),
            {
                "category": self.other.pk,
                "unit": "each",
                "q": "Item",
                "page": "bad",
            },
        )
        self.assertEqual(len(response.context["page_obj"]), 25)
        self.assertContains(response, f"category={self.other.pk}")
        self.assertContains(response, "page=2")
        self.assertContains(response, 'aria-controls="shop-mobile-filters"')
        # The header search is the only one; the filters carry its text along.
        self.assertNotContains(response, 'id="shop-mobile-query"')
        self.assertContains(response, '<input type="hidden" name="q" value="Item">', html=True)
        self.assertIn(
            ("Search: Item", f"category={self.other.pk}&unit=each"),
            response.context["applied_filters"],
        )
        second_page = self.client.get(
            reverse("shop"),
            {"category": self.other.pk, "unit": "each", "q": "Item", "page": "2"},
        )
        self.assertEqual(len(second_page.context["page_obj"]), 5)
        self.assertFalse(
            {product.pk for product in response.context["page_obj"]}
            & {product.pk for product in second_page.context["page_obj"]}
        )
        response = self.client.get(reverse("shop"), {"q": "missing"})
        self.assertEqual(response.context["page_obj"].paginator.count, 0)
        self.assertContains(response, "No matching products")

    def test_homepage_shop_links_and_safe_methods(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'href="/shop/" data-live-shop')
        self.assertEqual(self.client.post(reverse("shop")).status_code, 405)
        self.assertEqual(self.client.head(reverse("shop")).status_code, 200)
