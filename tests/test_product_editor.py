from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.models import Brand, Category, InventoryBalance, Product, ProductPhoto, StockMovement
from tests.test_products import photo_file


@override_settings(ALLOWED_HOSTS=["testserver"])
class ProductEditorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser("product-editor")
        cls.parent = Category.objects.create(name="Produce", is_parent_category=True)
        cls.category = Category.objects.create(name="Fruit", parent=cls.parent)
        cls.brand = Brand.objects.create(name="Apples and Co")

    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media_root = Path(media.name)
        override = override_settings(MEDIA_ROOT=media.name)
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(self.owner)
        self.url = reverse("admin:catalog_product_add")

    def payload(self):
        return {
            "product_editor": "1",
            "name": "Apples",
            "parent_category": self.parent.pk,
            "category": self.category.pk,
            "brand": self.brand.pk,
            "is_active": "on",
            "variant_is_active": "on",
            "is_featured": "on",
            "unit": "each",
            "regular_price": "120.00",
            "opening_stock": "4",
            "photos-TOTAL_FORMS": "1",
            "photos-INITIAL_FORMS": "0",
            "photos-0-image": photo_file("packaged.png"),
            "photos-0-is_primary": "on",
            "photos-0-position": "0",
            "variants-TOTAL_FORMS": "1",
            "variants-INITIAL_FORMS": "0",
            "variants-0-inventory_unit": "kg",
            "variants-0-package_content": "Loose",
            "variants-0-regular_price": "90.00",
            "variants-0-is_active": "on",
            "variants-0-opening_stock": "2.3",
            "variants-0-low_stock_threshold": "0.5",
            "variants-0-photos-TOTAL_FORMS": "1",
            "variants-0-photos-INITIAL_FORMS": "0",
            "variants-0-photos-0-image": photo_file("loose.png"),
            "variants-0-photos-0-is_primary": "on",
            "variants-0-photos-0-position": "0",
        }

    def test_four_tabs_and_two_variant_galleries_use_one_submission(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'role="tab"', count=4)
        for label in ("Basic Info", "Variants", "Photos", "Availability"):
            self.assertContains(response, f">{label}</button>")
        self.assertContains(response, 'class="product-create-layout"')
        self.assertContains(response, "Product preview")
        self.assertContains(response, "Catalog management")
        self.assertContains(response, "Good product listings get noticed.")
        self.assertContains(response, "data-editor-next")
        self.assertContains(response, 'name="_save"')
        self.assertContains(response, "No variants added yet")
        self.assertContains(response, "data-remove-variant")
        self.assertContains(response, "data-panel-content")
        self.assertContains(response, "product_editor.js")
        self.assertContains(response, 'role="switch"')
        self.assertContains(response, "Track inventory")
        self.assertContains(response, "Availability &amp; publishing")
        self.assertContains(response, "Storefront visibility")
        self.assertContains(response, "Featured product")

        response = self.client.post(self.url, self.payload())
        self.assertEqual(response.status_code, 302, getattr(response, "context_data", None))
        product = Product.objects.get(name="Apples")
        self.assertTrue(product.is_featured)
        self.assertEqual(product.brand, self.brand)
        default = product.default_variant
        loose = product.variants.get(package_content="Loose")
        self.assertNotEqual(default.sku, loose.sku)
        self.assertEqual(default.photos.count(), 1)
        self.assertEqual(loose.photos.count(), 1)
        self.assertTrue(default.primary_photo.is_primary)
        self.assertTrue(loose.primary_photo.is_primary)
        self.assertNotEqual(default.primary_photo.image.name, loose.primary_photo.image.name)
        self.assertEqual(default.available_stock, 4)
        self.assertEqual(str(loose.available_stock), "2.30")
        self.assertEqual(str(loose.inventory_balance.low_stock_threshold), "0.50")

    def test_incompatible_parent_and_invalid_nested_stock_do_not_save(self):
        unrelated = Category.objects.create(name="Pantry", is_parent_category=True)
        response = self.client.post(self.url, {**self.payload(), "parent_category": unrelated.pk})
        self.assertContains(response, "Choose a category within the selected parent.")
        response = self.client.post(
            self.url, {**self.payload(), "variants-0-opening_stock": "0.005"}
        )
        self.assertContains(response, "increments of 0.01 kg")
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductPhoto.objects.exists())

    def test_late_variant_failure_rolls_back_product_ledger_and_new_media(self):
        with patch(
            "catalog.forms.VariantForm.save_stock_settings", side_effect=RuntimeError("late")
        ):
            with self.assertRaisesMessage(RuntimeError, "late"):
                self.client.post(self.url, self.payload())
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductPhoto.objects.exists())
        self.assertFalse(InventoryBalance.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        self.assertFalse(any(path.is_file() for path in self.media_root.rglob("*")))
