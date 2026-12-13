import re
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.models import Category, InventoryBalance, Product, ProductVariant
from tests.catalog_fixtures import create_photo, create_product, set_variant_stock


@override_settings(ALLOWED_HOSTS=["testserver"])
class SimilarProductTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = Category.objects.create(name="Pantry")
        cls.parent = Category.objects.create(name="Baking", parent=cls.root)
        cls.category = Category.objects.create(name="Flour", parent=cls.parent)
        cls.sibling = Category.objects.create(name="Mixes", parent=cls.parent)
        cls.product = create_product(name="Viewed", category=cls.category)

    def endpoint(self, product=None):
        return reverse("similar-products", args=[(product or self.product).pk])

    def cards(self, response):
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        cards = [
            (int(product), int(variant))
            for product, variant in re.findall(r'data-id="live-(\d+):(\d+)"', payload["html"])
        ]
        self.assertEqual(payload["count"], len(cards))
        return cards

    def test_exact_category_first_then_immediate_parent_tree(self):
        exact_z = create_product(name="Z flour", category=self.category, stock=1)
        exact_a = create_product(name="A flour", category=self.category, stock=2)
        fallback = create_product(name="A mix", category=self.sibling, stock=1)
        deep_category = Category.objects.create(name="Cake mix", parent=self.sibling)
        nested = create_product(name="B cake mix", category=deep_category, stock=1)
        cousin_category = Category.objects.create(name="Salt", parent=self.root)
        create_product(name="Cousin", category=cousin_category, stock=5)

        expected = [exact_a, exact_z, fallback, nested]
        self.assertEqual(
            self.cards(self.client.get(self.endpoint())),
            [(product.pk, product.default_variant.pk) for product in expected],
        )

    def test_eight_exact_products_limit_with_name_and_id_ties(self):
        products = [
            create_product(name="Equivalent name", category=self.category, stock=1)
            for _ in range(9)
        ]
        create_product(name="Alphabets first", category=self.sibling, stock=1)
        second_variant = ProductVariant.objects.create(product=products[0])
        set_variant_stock(second_variant, 1)

        with self.assertNumQueries(5):
            response = self.client.get(self.endpoint())
        self.assertEqual(
            self.cards(response),
            [(product.pk, product.default_variant.pk) for product in products[:8]],
        )
        self.assertEqual(self.client.get(self.endpoint()).json(), response.json())

    def test_fallback_fills_only_remaining_slots(self):
        exact = create_product(name="Z flour", category=self.category, stock=1)
        sibling_products = [
            create_product(name=f"Mix {index:02}", category=self.sibling, stock=1)
            for index in reversed(range(9))
        ]
        self.assertEqual(
            [pk for pk, _ in self.cards(self.client.get(self.endpoint()))],
            [exact.pk, *(product.pk for product in list(reversed(sibling_products))[:7])],
        )

    def test_root_assignment_uses_exact_category_only(self):
        standalone = Category.objects.create(name="Drinks")
        source = create_product(name="Juice", category=standalone)
        exact = create_product(name="Soda", category=standalone, stock=1)
        child = Category.objects.create(name="Tea", parent=standalone)
        create_product(name="Black tea", category=child, stock=2)
        self.assertEqual(
            self.cards(self.client.get(self.endpoint(source))),
            [(exact.pk, exact.default_variant.pk)],
        )

    def test_only_public_products_with_sellable_stock_are_returned(self):
        create_product(name="Missing balance", category=self.category)
        zero = create_product(name="Zero", category=self.category, stock=1)
        set_variant_stock(zero.default_variant, 0)
        reserved = create_product(name="Reserved", category=self.category, stock=1)
        InventoryBalance.objects.filter(variant=reserved.default_variant).update(reserved=1)
        create_product(name="Unpublished", category=self.category, is_active=False, stock=5)
        inactive_variant = create_product(name="Inactive variant", category=self.category, stock=2)
        ProductVariant.objects.filter(product=inactive_variant).update(is_active=False)
        hidden = Category.objects.create(name="Hidden", parent=self.parent, is_active=False)
        hidden_product = create_product(name="Hidden product", category=hidden, stock=1)
        Product.objects.filter(pk=hidden_product.pk).update(is_active=True)
        fractional = create_product(
            name="Fractional", category=self.category, unit="kg", stock=Decimal("0.2")
        )
        InventoryBalance.objects.filter(variant=fractional.default_variant).update(
            reserved=Decimal("0.1")
        )

        with self.assertNumQueries(5):
            response = self.client.get(self.endpoint())
        self.assertEqual(self.cards(response), [(fractional.pk, fractional.default_variant.pk)])
        cart_stock = re.search(r'data-cart-stock="([^"]+)"', response.json()["html"])[1]
        self.assertEqual(Decimal(cart_stock), Decimal("0.1"))

    def test_alternative_variant_supplies_all_card_information(self):
        similar = create_product(name="Bag", category=self.category, regular_price=10)
        default_photo = create_photo(product=similar, image="default.png")
        stocked = ProductVariant.objects.create(
            product=similar, regular_price=20, sale_price=15, is_on_sale=True, cost=Decimal("4.26")
        )
        set_variant_stock(stocked, 7)
        photo = create_photo(variant=stocked, image="stocked.png")
        response = self.client.get(self.endpoint())
        html = response.json()["html"]
        self.assertEqual(self.cards(response), [(similar.pk, stocked.pk)])
        self.assertIn(reverse("public-product-photo", args=[photo.pk]), html)
        self.assertNotIn(reverse("public-product-photo", args=[default_photo.pk]), html)
        self.assertIn(
            reverse("product-detail", args=[similar.pk], query={"variant": stocked.pk}), html
        )
        self.assertIn('data-cart-price="20.00"', html)
        self.assertIn('data-cart-sale-price="15.00"', html)
        self.assertIn('data-cart-stock="7"', html)
        self.assertNotIn("4.26", html)

        set_variant_stock(similar.default_variant, 1)
        self.assertEqual(
            self.cards(self.client.get(self.endpoint())),
            [(similar.pk, similar.default_variant.pk)],
        )

    def test_stock_publication_and_category_changes_apply_on_the_next_request(self):
        other = create_product(name="Updated", category=self.category)
        self.assertEqual(self.client.get(self.endpoint()).json(), {"count": 0, "html": ""})
        set_variant_stock(other.default_variant, 1)
        self.assertIn("no-store", self.client.get(self.endpoint())["Cache-Control"])
        self.assertEqual(
            self.cards(self.client.get(self.endpoint())), [(other.pk, other.default_variant.pk)]
        )
        other.is_active = False
        other.save(update_fields=["is_active"])
        self.assertEqual(self.cards(self.client.get(self.endpoint())), [])
        other.is_active = True
        other.category = Category.objects.create(name="Outside group")
        other.save(update_fields=["category", "is_active"])
        self.assertEqual(self.cards(self.client.get(self.endpoint())), [])

    def test_card_escapes_catalog_content(self):
        name = "<img src=x onerror=alert(1)>"
        description = '"><script>alert(2)</script>'
        create_product(name=name, description=description, category=self.category, stock=1)
        html = self.client.get(self.endpoint()).json()["html"]
        self.assertNotIn(name, html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&quot;&gt;&lt;script&gt;alert(2)&lt;/script&gt;", html)

    def test_missing_or_hidden_source_and_safe_http_methods(self):
        endpoint = self.endpoint()
        self.assertEqual(self.client.head(endpoint).status_code, 200)
        self.assertEqual(self.client.post(endpoint).status_code, 405)
        self.assertEqual(self.client.get(reverse("similar-products", args=[0])).status_code, 404)
        self.category.is_active = False
        self.category.save(update_fields=["is_active"])
        response = self.client.get(endpoint)
        self.assertEqual(response.status_code, 404)
        self.assertIn("no-store", response["Cache-Control"])
