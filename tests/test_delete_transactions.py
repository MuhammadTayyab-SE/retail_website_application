from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from catalog.models import Brand, Category, Product
from tests.catalog_fixtures import create_product


@override_settings(ALLOWED_HOSTS=["testserver"])
class AdminDeleteTests(TransactionTestCase):
    """TestCase wraps each test in a transaction, which hides row locks taken outside one."""

    def setUp(self):
        self.category = Category.objects.create(name="Dairy")
        self.client.force_login(get_user_model().objects.create_superuser("delete-admin"))

    def delete(self, model, pk):
        name = f"admin:catalog_{model._meta.model_name}"
        response = self.client.post(reverse(f"{name}_delete", args=[pk]), {"post": "yes"})
        self.assertRedirects(response, reverse(f"{name}_changelist"))

    def test_brand_without_products_is_deleted(self):
        brand = Brand.objects.create(name="Unused")
        self.delete(Brand, brand.pk)
        self.assertFalse(Brand.objects.filter(pk=brand.pk).exists())

    def test_brand_with_products_is_deactivated(self):
        brand = Brand.objects.create(name="Used")
        product = create_product(name="Milk", sku="MILK-1", category=self.category, brand=brand)
        self.delete(Brand, brand.pk)
        brand.refresh_from_db()
        product.refresh_from_db()
        self.assertFalse(brand.is_active)
        self.assertEqual(product.brand, brand)

    def test_product_is_deleted(self):
        product = create_product(name="Milk", sku="MILK-1", category=self.category)
        self.delete(Product, product.pk)
        self.assertFalse(Product.objects.filter(pk=product.pk).exists())
