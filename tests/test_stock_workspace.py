from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from access.models import Role, WorkerProfile
from catalog.inventory import set_stock_threshold
from catalog.models import Category, Product, ProductVariant, StockMovement
from catalog.stock_admin import AdjustmentForm
from tests.catalog_fixtures import create_product, set_variant_stock


def worker(username, codename):
    user = get_user_model().objects.create_user(username, is_staff=True)
    role = Role.objects.create(name=username)
    role.permissions.add(
        Permission.objects.get(content_type__app_label="catalog", codename=codename)
    )
    WorkerProfile.objects.create(user=user, role=role)
    return user


class AdjustmentFormTests(SimpleTestCase):
    def test_unit_specific_quantity_and_reason_validation(self):
        data = {"quantity": "-1.23", "reason": "Wrong count", "operation_key": uuid4()}
        kg = ProductVariant(product=Product(), inventory_unit=ProductVariant.Unit.KG)
        each = ProductVariant(product=Product(), inventory_unit=ProductVariant.Unit.EACH)
        self.assertTrue(AdjustmentForm(kg, data).is_valid())
        self.assertIn("quantity", AdjustmentForm(each, data).errors)
        self.assertIn("quantity", AdjustmentForm(kg, {**data, "quantity": "0.005"}).errors)
        self.assertIn("reason", AdjustmentForm(kg, {**data, "reason": " "}).errors)


@override_settings(ALLOWED_HOSTS=["testserver"])
class StockWorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = worker("stock-reader", "view_inventorybalance")
        cls.adjuster = worker("stock-adjuster", "adjust_variant_stock")
        cls.unrelated = worker("product-reader", "view_product")
        cls.category = Category.objects.create(name="Produce")
        cls.product = create_product(
            name="Plums", category=cls.category, stock="1.4", sku="PLUM-LOOSE", unit="kg"
        )
        cls.variant = cls.product.default_variant
        set_stock_threshold(cls.variant, "2.0")
        cls.box = ProductVariant.objects.create(
            product=cls.product, sku="PLUM-BOX", package_content="Box of 8"
        )
        set_variant_stock(cls.box, 8)
        cls.empty = ProductVariant.objects.create(product=cls.product, sku="PLUM-EMPTY")
        old = create_product(name="Legacy plum", category=cls.category, stock=5, sku="PLUM-OLD")
        cls.archived_id = old.default_variant.pk
        old.delete()

    def overview(self):
        return reverse("admin:catalog_stock_overview")

    def history(self, variant=None):
        return reverse("admin:catalog_stock_history", args=[variant or self.variant.pk])

    def adjust(self, variant=None):
        return reverse("admin:catalog_stock_adjustment", args=[variant or self.variant.pk])

    def test_search_and_status_filters_show_the_expected_variant_balances(self):
        self.client.force_login(self.reader)
        expected = {
            "low": (self.variant.pk, "PLUM-LOOSE"),
            "in": (self.box.pk, "PLUM-BOX"),
            "out": (self.empty.pk, "PLUM-EMPTY"),
        }
        for status, (key, sku) in expected.items():
            with self.subTest(status=status):
                response = self.client.get(self.overview(), {"q": "plum", "status": status})
                self.assertEqual([row.pk for row in response.context["page"]], [key])
                self.assertContains(response, sku)
                self.assertNotContains(response, self.adjust(key))
        response = self.client.get(self.overview(), {"status": "archived", "q": "PLUM-OLD"})
        self.assertEqual([row.variant_key for row in response.context["page"]], [self.archived_id])
        self.assertContains(response, "Legacy plum")
        self.assertContains(response, self.history(self.archived_id))

    def test_read_only_and_unrelated_roles_cannot_adjust_directly(self):
        self.client.force_login(self.unrelated)
        for url in (self.overview(), self.history(), self.adjust()):
            self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.history()).status_code, 200)
        self.assertEqual(self.client.get(self.adjust()).status_code, 403)
        self.assertEqual(
            self.client.post(
                self.adjust(), {"quantity": "1.0", "reason": "Forbidden", "operation_key": uuid4()}
            ).status_code,
            403,
        )

    def test_inventory_entry_points_and_sidebar_match_role_and_active_route(self):
        overview = self.overview()
        adjustments = reverse("admin:catalog_stock_adjustments")
        history = reverse("admin:catalog_stock_histories")
        self.client.force_login(self.reader)
        response = self.client.get(history)
        sidebar = (
            response.content.decode().split('<aside id="nav-sidebar"', 1)[1].split("</aside>", 1)[0]
        )
        self.assertIn(f'href="{overview}"', sidebar)
        self.assertIn(f'href="{history}" aria-current="page"', sidebar)
        self.assertNotIn(f'href="{adjustments}"', sidebar)
        self.assertEqual(self.client.get(adjustments).status_code, 403)
        self.assertNotContains(response, "product_editor.js")
        self.assertNotContains(response, "Product gallery: one multi-file picker")
        self.assertNotContains(response, "Catalog card grid")

        self.client.force_login(self.adjuster)
        response = self.client.get(adjustments, {"status": "archived"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["archived"])
        self.assertContains(response, self.adjust())
        self.assertContains(response, f'href="{adjustments}" aria-current="page"')

    def test_archived_history_keeps_recorded_values_and_allows_no_adjustment(self):
        self.client.force_login(self.adjuster)
        response = self.client.get(self.history(self.archived_id))
        self.assertContains(response, "Archived")
        self.assertContains(response, "Opening stock")
        self.assertContains(response, "PLUM-OLD")
        self.assertContains(response, "Legacy plum")
        self.assertEqual(self.client.get(self.adjust(self.archived_id)).status_code, 404)

    def test_adjustment_requires_csrf_and_reason_and_records_once(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.adjuster)
        response = client.get(self.adjust())
        self.assertContains(response, "Record adjustment")
        data = {"quantity": "-0.33", "reason": "Damaged fruit", "operation_key": uuid4()}
        self.assertEqual(client.post(self.adjust(), data).status_code, 403)
        token = client.cookies["csrftoken"].value
        data["csrfmiddlewaretoken"] = token
        for changes in [{"quantity": "-0.005"}, {"quantity": "-1.5"}, {"reason": " "}]:
            self.assertEqual(client.post(self.adjust(), {**data, **changes}).status_code, 200)
        self.assertFalse(StockMovement.objects.filter(kind=StockMovement.Kind.ADJUSTMENT).exists())
        for _ in range(2):
            self.assertRedirects(client.post(self.adjust(), data), self.history())
        self.variant.refresh_from_db()
        self.assertEqual(str(self.variant.available_stock), "1.07")
        movement = StockMovement.objects.get(kind=StockMovement.Kind.ADJUSTMENT)
        self.assertEqual(movement.actor_name, "stock-adjuster")
        self.assertEqual(movement.reason, "Damaged fruit")
        self.assertContains(client.get(self.history()), "Damaged fruit")
