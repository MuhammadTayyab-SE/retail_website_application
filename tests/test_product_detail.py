from decimal import Decimal

from django.core.exceptions import ValidationError
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from catalog.models import Category, ProductVariant
from tests.catalog_fixtures import create_photo, create_product, set_variant_stock


class ProductQuantityTemplateTests(SimpleTestCase):
    def test_quantity_controls_start_at_one_with_the_existing_selling_increment(self):
        for unit, step in (("each", "1"), ("kg", "0.01")):
            with self.subTest(unit=unit):
                html = render_to_string(
                    "catalog/product/quantity.html",
                    {
                        "option": {
                            "unit": unit,
                            "step": step,
                            "stock": "3",
                            "in_stock": True,
                            "initial_quantity": "1",
                        },
                        "quantity_id": "product-quantity",
                    },
                )
                self.assertIn(f'min="{step}" step="{step}" max="3" value="1"', html)
                self.assertEqual(
                    'data-quantity-step="-1" aria-label="Decrease quantity" disabled' in html,
                    unit == "each",
                )
                self.assertIn('data-quantity-step="1" aria-label="Increase quantity"', html)


@override_settings(ALLOWED_HOSTS=["testserver"])
class ProductDetailTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Fruit")
        self.product = create_product(
            name="Apples",
            sku="APPLES",
            category=self.category,
            unit="kg",
            regular_price=Decimal("100.01"),
            stock=5,
            description="Fresh apples",
            is_on_sale=True,
            sale_price="50.01",
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku="APPLE-RED",
            attributes={"colour": "Red", "size": "Large"},
            regular_price=Decimal("150.01"),
            sale_price="75.01",
            is_on_sale=True,
            cost="133.37",
            description="Large red apples",
        )
        self.url = reverse("product-detail", args=[self.product.pk])

    def test_selected_variant_uses_authoritative_price_description_and_photos(self):
        photo = create_photo(product=self.product, variant=self.variant, image="red.jpg")
        response = self.client.get(self.url, {"variant": self.variant.pk})
        selected = response.context["selected_option"]
        self.assertEqual(selected["price"], "75.01")
        self.assertEqual(selected["regular_price"], "150.01")
        self.assertNotContains(response, "133.37")
        self.assertNotIn("cost", selected)
        self.assertEqual(selected["description"], "Large red apples")
        self.assertEqual(selected["sku"], "APPLE-RED")
        self.assertEqual(
            response.context["selected_photos"][0]["src"],
            reverse("public-product-photo", args=[photo.pk]),
        )
        self.assertContains(response, 'type="checkbox"')
        self.assertContains(response, "Colour: Red / Size: Large")

    def test_recommendation_section_loads_separately_after_product_details(self):
        recommendation = create_product(name="In-stock pears", category=self.category, stock=1)
        response = self.client.get(self.url)
        endpoint = reverse("similar-products", args=[self.product.pk])
        self.assertContains(response, f'data-similar-products-url="{endpoint}" hidden')
        self.assertNotContains(response, recommendation.name)
        self.assertLess(
            response.content.index(b'id="product-description"'),
            response.content.index(b"data-similar-products-url="),
        )

    def test_inactive_variant_and_its_photos_are_not_in_payload(self):
        hidden = ProductVariant.objects.create(product=self.product, sku="HIDDEN", is_active=False)
        photo = create_photo(product=self.product, variant=hidden, image="hidden.jpg")
        response = self.client.get(self.url, {"variant": hidden.pk})
        data = response.context["product_data"]
        self.assertEqual(
            [option["id"] for option in data["options"]],
            [str(self.product.default_variant.pk), str(self.variant.pk)],
        )
        self.assertNotIn(
            reverse("public-product-photo", args=[photo.pk]),
            [item["src"] for item in data["photos"]],
        )
        self.assertEqual(data["selected"], str(self.product.default_variant.pk))

    def test_variant_defaults_and_zero_price(self):
        self.variant.regular_price = Decimal("0.00")
        self.variant.is_on_sale = False
        self.variant.description = ""
        self.variant.save()
        response = self.client.get(self.url, {"variant": self.variant.pk})
        self.assertEqual(response.context["selected_option"]["price"], "0.00")
        self.assertEqual(response.context["selected_option"]["description"], "Fresh apples")
        self.assertFalse(response.context["selected_option"]["is_on_sale"])

    def test_weight_quantity_starts_at_one_or_available_stock_for_single_product(self):
        self.variant.delete()
        for stock, expected in (("5", "1"), ("0.53", "0.53"), ("0.01", "0.01")):
            with self.subTest(stock=stock):
                set_variant_stock(self.product.default_variant, Decimal(stock))
                response = self.client.get(self.url)
                self.assertContains(
                    response, f'min="0.01" step="0.01" max="{stock}" value="{expected}"'
                )
                self.assertEqual(response.context["selected_option"]["initial_quantity"], expected)
                self.assertContains(response, 'id="product-selection-weight" hidden')

    def test_simple_out_of_stock_product_and_inactive_category(self):
        self.variant.delete()
        set_variant_stock(self.product.default_variant, 0)
        response = self.client.get(self.url)
        self.assertFalse(response.context["has_variants"])
        self.assertEqual(response.context["selected_option"]["price"], "50.01")
        self.assertContains(response, 'id="product-add" disabled')
        self.category.is_active = False
        self.category.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_photo_cannot_reference_another_products_variant(self):
        other = create_product(name="Pears", category=self.category, unit="kg")
        photo = create_photo(variant=self.variant, image="invalid.jpg")
        photo.variant = other.default_variant
        with self.assertRaises(ValidationError):
            photo.full_clean()

    def test_card_links_open_product_page(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, f'href="{self.url}"')
        response = self.client.get(reverse("shop"))
        self.assertContains(response, f'href="{self.url}"')
