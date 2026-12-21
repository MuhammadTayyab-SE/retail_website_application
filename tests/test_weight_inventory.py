import json
from decimal import Decimal, localcontext
from io import StringIO
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from catalog.forms import WeightDiscountTierForm
from catalog.models import (
    Category,
    Product,
    ProductVariant,
    StockMovement,
    WeightDiscountTier,
    WeightPurchaseRule,
)
from catalog.pricing import price_weight_line
from catalog.weights import WeightUnit, validate_purchase_weight, weight_in_grams
from tests.catalog_fixtures import create_product


class ExactWeightTests(SimpleTestCase):
    def test_converts_to_grams_without_using_decimal_context_precision(self):
        with localcontext(prec=3):
            for value, unit, expected in (
                ("1", WeightUnit.KG, 1000),
                ("0.25", WeightUnit.KG, 250),
                (Decimal("1.75"), WeightUnit.KG, 1750),
                ("50.5", WeightUnit.KG, 50500),
                (1000, WeightUnit.G, 1000),
            ):
                with self.subTest(value=value, unit=unit):
                    self.assertEqual(weight_in_grams(value, unit), expected)

    def test_rejects_fractional_negative_non_numeric_and_overflow(self):
        for value, unit in (
            ("1.01", "g"),
            ("0.0001", "kg"),
            ("-1", "g"),
            ("NaN", "kg"),
            (True, "g"),
            (1.5, "kg"),
            ("1e100", "g"),
            ("1", "lb"),
        ):
            with self.subTest(value=value, unit=unit), self.assertRaises(ValidationError):
                weight_in_grams(value, unit)

    def test_increment_is_relative_to_minimum(self):
        validate_purchase_weight(450, minimum=200, increment=250)
        for grams in (0, 100, 500):
            with self.subTest(grams=grams), self.assertRaises(ValidationError):
                validate_purchase_weight(grams, minimum=200, increment=250)


class WeightFoundationTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Pantry")
        self.product = Product.objects.create(
            name="Loose rice",
            category=self.category,
            inventory_type=Product.InventoryType.WEIGHT,
            is_active=False,
        )
        self.variant = self.product.default_variant

    def test_weight_draft_has_one_default_sku_and_cannot_publish_or_add_variants(self):
        self.assertTrue(self.variant.sku)
        self.assertEqual(self.variant.inventory_unit, ProductVariant.Unit.KG)
        self.assertEqual(self.product.variants.count(), 1)
        self.assertFalse(Product.objects.visible().filter(pk=self.product.pk).exists())
        with self.assertRaises(ValidationError):
            ProductVariant.objects.create(product=self.product, is_default=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductVariant.objects.bulk_create([ProductVariant(product=self.product)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=self.product.pk).update(is_active=True)
        self.assertEqual(self.product.variants.count(), 1)

    def test_presets_are_sorted_and_revalidated_after_increment_changes(self):
        rule = WeightPurchaseRule.objects.create(
            variant=self.variant,
            pricing_unit=WeightUnit.G,
            minimum_grams=250,
            increment_grams=250,
            preset_grams=[1000, 250, 500],
        )
        rule.refresh_from_db()
        self.assertEqual(rule.preset_grams, [250, 500, 1000])
        self.assertEqual(rule.pricing_unit, WeightUnit.G)
        rule.increment_grams = 500
        with self.assertRaises(ValidationError):
            rule.save()
        rule.refresh_from_db()
        self.assertEqual(rule.increment_grams, 250)
        for presets in ([250, 250], [300], [0], [True], [["250"]], []):
            rule.preset_grams = presets
            with self.subTest(presets=presets), self.assertRaises(ValidationError):
                rule.save()

    def test_weight_pricing_uses_exact_conversion_and_tier_before_standard_sale(self):
        rule = WeightPurchaseRule.objects.create(
            variant=self.variant,
            pricing_unit=WeightUnit.KG,
            minimum_grams=1,
            increment_grams=1,
            allow_custom_weight=True,
        )
        self.variant.regular_price = Decimal("400.00")
        self.assertEqual(price_weight_line(self.variant, 250)["line_total"], Decimal("100.00"))
        self.assertEqual(price_weight_line(self.variant, 1500)["line_total"], Decimal("600.00"))
        self.variant.sale_price = Decimal("350.00")
        self.variant.is_on_sale = True
        admin_form = WeightDiscountTierForm(
            data={
                "rule": rule.pk,
                "name": "Bulk purchase",
                "minimum_grams": "1",
                "threshold_unit": "kg",
                "basis": WeightDiscountTier.Basis.PERCENT,
                "amount": "5",
                "is_active": "on",
                "priority": "0",
            }
        )
        self.assertTrue(admin_form.is_valid(), admin_form.errors)
        tier = admin_form.save()
        self.assertEqual(tier.minimum_grams, 1000)
        self.assertEqual(price_weight_line(self.variant, 500)["line_total"], Decimal("175.00"))
        line = price_weight_line(self.variant, 1500)
        self.assertEqual(line["line_total"], Decimal("570.00"))
        self.assertEqual(line["discount_amount"], Decimal("30.00"))
        self.assertEqual(line["discount_name"], "Bulk purchase")

    def test_gram_prices_and_fixed_discounts_use_the_configured_basis(self):
        rule = WeightPurchaseRule.objects.create(
            variant=self.variant,
            pricing_unit=WeightUnit.G,
            minimum_grams=25,
            increment_grams=25,
            allow_custom_weight=True,
        )
        self.variant.regular_price = Decimal("12.00")
        self.assertEqual(price_weight_line(self.variant, 25)["line_total"], Decimal("300.00"))
        tier = WeightDiscountTier.objects.create(
            rule=rule, name="Weight offer", minimum_grams=25, basis="line", amount=Decimal("10")
        )
        self.assertEqual(price_weight_line(self.variant, 25)["line_total"], Decimal("290.00"))
        tier.basis = "unit"
        tier.save()
        self.assertEqual(price_weight_line(self.variant, 25)["line_total"], Decimal("50.00"))
        tier.amount = Decimal("13")
        tier.save()
        self.assertEqual(price_weight_line(self.variant, 25)["line_total"], Decimal("0.00"))
        rule.allow_custom_weight = True
        rule.preset_grams = []
        rule.save()
        for field in ("minimum_grams", "increment_grams"):
            setattr(rule, field, 0)
            with self.subTest(field=field), self.assertRaises(ValidationError):
                rule.save()
            rule.refresh_from_db()

    def test_legacy_kg_and_each_stay_sellable_without_weight_configuration(self):
        legacy = create_product(name="Legacy flour", category=self.category, unit="kg", stock="2.5")
        each = create_product(
            name="Packaged flour",
            category=self.category,
            stock=3,
            inventory_type=Product.InventoryType.EACH,
        )
        ProductVariant.objects.create(product=legacy, inventory_unit="kg")
        self.assertIsNone(legacy.inventory_type)
        self.assertEqual(Product.objects.visible().count(), 2)
        self.assertEqual(each.default_variant.available_stock, 3)
        with self.assertRaises(ValidationError):
            ProductVariant.objects.create(product=each, inventory_unit=ProductVariant.Unit.KG)
        self.assertEqual(legacy.default_variant.available_stock, Decimal("2.5"))
        with self.assertRaises(ValidationError):
            WeightPurchaseRule.objects.create(
                variant=legacy.default_variant,
                pricing_unit=WeightUnit.KG,
                minimum_grams=250,
                increment_grams=250,
                allow_custom_weight=True,
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=legacy.pk).update(inventory_type=Product.InventoryType.WEIGHT)
        out = StringIO()
        call_command("check_weight_inventory", stdout=out)
        report = json.loads(out.getvalue())
        self.assertEqual(report["multiple_sku_product_ids"], [legacy.pk])
        self.assertEqual(report["kg_balances"], 1)

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_weight_stock_actions_use_one_gram_balance_and_keep_retries_safe(self):
        admin = get_user_model().objects.create_superuser("weight-adjuster")
        self.client.force_login(admin)
        WeightPurchaseRule.objects.create(
            variant=self.variant,
            pricing_unit=WeightUnit.KG,
            minimum_grams=250,
            increment_grams=250,
            allow_custom_weight=True,
        )
        adjustment = reverse("admin:catalog_stock_adjustment", args=[self.variant.pk])
        history = reverse("admin:catalog_stock_history", args=[self.variant.pk])
        page = self.client.get(adjustment)
        self.assertContains(page, 'name="unit"')
        self.assertContains(page, "Record opening stock")

        def submit(action, quantity, unit, key=None):
            return self.client.post(
                adjustment,
                {
                    "action": action,
                    "quantity": quantity,
                    "unit": unit,
                    "reason": "Physical count",
                    "operation_key": key or uuid4(),
                },
            )

        self.assertRedirects(submit("opening", "50.5", "kg"), history)
        self.assertRedirects(submit("adjustment", "-750", "g"), history)
        self.assertContains(submit("adjustment", "0.0001", "kg"), "whole grams")
        self.assertContains(submit("adjustment", "-100", "kg"), "outside its allowed limits")
        key = uuid4()
        self.assertRedirects(submit("set", "0.125", "kg", key), history)
        self.assertRedirects(submit("adjustment", "50", "g"), history)
        self.assertRedirects(submit("set", "125", "g", key), history)
        self.assertRedirects(submit("threshold", "0.5", "kg"), history)
        balance = self.product.variants.get().inventory_balance
        self.assertEqual(balance.inventory_unit, "g")
        self.assertEqual(balance.on_hand, 175)
        self.assertEqual(balance.low_stock_threshold, 500)
        self.assertEqual(StockMovement.objects.filter(variant_key=self.variant.pk).count(), 4)
        with self.assertRaises(IntegrityError), transaction.atomic():
            type(balance).objects.filter(pk=balance.pk).update(on_hand=Decimal("175.1"))
        overview = self.client.get(
            reverse("admin:catalog_stock_overview"), {"status": "below_minimum"}
        )
        self.assertContains(overview, "Loose rice")
        self.assertContains(overview, "175 g")
        self.assertContains(self.client.get(history), "Set stock")
