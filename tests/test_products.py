import tempfile
from io import BytesIO
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from access.models import AuditEvent, Role, WorkerProfile
from catalog.forms import ProductPhotoForm
from catalog.inventory import set_stock_threshold
from catalog.models import Category, Product, ProductPhoto, ProductVariant, StockMovement
from tests.catalog_fixtures import create_photo, create_product, set_variant_stock


def photo_file(name="photo.png", image_format="PNG"):
    stream = BytesIO()
    Image.new("RGB", (20, 20), "green").save(stream, format=image_format)
    return SimpleUploadedFile(name, stream.getvalue(), content_type="image/png")


@override_settings(ALLOWED_HOSTS=["testserver"])
class ProductTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser(
            "owner", password="Synthetic-password-129!"
        )
        cls.parent = Category.objects.create(name="Parent", is_parent_category=True)
        cls.category = Category.objects.create(name="Category", parent=cls.parent)
        cls.independent = Category.objects.create(name="Independent")
        cls.product = create_product(name="Milk", category=cls.category, sku="MILK-1", unit="each")
        cls.variant = cls.product.default_variant
        cls.variant.attributes = {"size": "1 litre"}
        cls.variant.save()
        cls.role = Role.objects.create(name="Product reader")
        cls.role.permissions.set(
            Permission.objects.filter(
                content_type__app_label="catalog",
                codename__in=["view_product", "view_productvariant"],
            )
        )
        cls.worker = get_user_model().objects.create_user("worker", is_staff=True)
        WorkerProfile.objects.create(user=cls.worker, role=cls.role)

    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.media.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

    def product_data(self, **kwargs):
        return {
            "name": "New product",
            "description": "Description",
            "category": self.independent.pk,
            "is_active": "on",
            "sku": " new-1 ",
            "unit": "each",
            "regular_price": "320.50",
            "photos-TOTAL_FORMS": "0",
            "photos-INITIAL_FORMS": "0",
            "photos-MIN_NUM_FORMS": "0",
            "photos-MAX_NUM_FORMS": "1000",
            **kwargs,
        }

    def test_create_product_with_unit_sku_and_attribution(self):
        self.client.force_login(self.owner)
        data = self.product_data(
            opening_stock="48", created_by=self.worker.pk, updated_by=self.worker.pk
        )
        response = self.client.post(reverse("admin:catalog_product_add"), data)
        self.assertEqual(
            response.status_code, 302, response.context and response.context.get("errors")
        )
        product = Product.objects.get(name="New product")
        self.assertEqual(product.variants.filter(is_default=True).count(), 1)
        self.assertEqual(product.default_variant.sku, "NEW-1")
        self.assertEqual(product.default_variant.inventory_unit, "each")
        self.assertEqual(str(product.default_variant.regular_price), "320.50")
        self.assertEqual(product.default_variant.available_stock, 48)
        self.assertEqual(product.created_by, self.owner)
        self.assertTrue(
            AuditEvent.objects.filter(module="catalog.product", action="create").exists()
        )

    def test_weight_product_editor_creates_one_sku_and_persists_canonical_rules(self):
        self.client.force_login(self.owner)
        add = reverse("admin:catalog_product_add")
        response = self.client.get(add)
        self.assertContains(response, 'name="inventory_type"')
        self.assertContains(response, 'name="weight_presets"')
        data = self.product_data(
            name="Loose rice",
            sku="",
            product_editor="1",
            inventory_type="weight",
            is_active="",
            variant_is_active="on",
            minimum_weight="0.25",
            minimum_weight_unit="kg",
            purchase_increment="250",
            purchase_increment_unit="g",
            weight_presets="1 kg\n250 g\n0.5 kg",
            allow_custom_weight="on",
        )
        for overrides, message in (
            ({"weight_presets": "1 kg\n1000 g"}, "Preset weights must be unique."),
            ({"weight_presets": "0.3 kg"}, "250 g steps"),
            ({"variants-TOTAL_FORMS": "1"}, "Weight products support a single default SKU."),
            ({"is_active": "on"}, "Weight checkout must be enabled before publication."),
        ):
            response = self.client.post(add, data | overrides)
            self.assertContains(response, message)
            self.assertFalse(Product.objects.filter(name="Loose rice").exists())

        response = self.client.post(add, data)
        self.assertEqual(response.status_code, 302, getattr(response, "context_data", None))
        product = Product.objects.get(name="Loose rice")
        variant = product.default_variant
        self.assertEqual(product.inventory_type, Product.InventoryType.WEIGHT)
        self.assertFalse(product.is_active)
        self.assertEqual(product.variants.count(), 1)
        self.assertTrue(variant.sku)
        self.assertEqual(variant.inventory_unit, ProductVariant.Unit.KG)
        rule = variant.weight_purchase_rule
        self.assertEqual((rule.minimum_grams, rule.increment_grams), (250, 250))
        self.assertEqual(rule.preset_grams, [250, 500, 1000])
        self.assertTrue(rule.allow_custom_weight)

        edit = reverse("admin:catalog_product_change", args=[product.pk])
        data["sku"] = variant.sku
        response = self.client.get(edit)
        self.assertContains(response, 'name="inventory_type"')
        self.assertNotContains(response, "data-add-variant")
        self.assertContains(response, 'data-gallery-card="default"')
        response = self.client.post(edit, data | {"purchase_increment": "500"})
        self.assertContains(response, "500 g steps")
        rule.refresh_from_db()
        self.assertEqual(rule.increment_grams, 250)
        response = self.client.post(edit, data | {"weight_presets": "0.75 kg"})
        self.assertEqual(response.status_code, 302, getattr(response, "context_data", None))
        rule.refresh_from_db()
        self.assertEqual(rule.preset_grams, [750])

        variant_add = reverse("admin:catalog_product_variant_add", args=[product.pk])
        self.assertEqual(self.client.get(variant_add).status_code, 403)
        self.assertEqual(self.client.post(variant_add, data).status_code, 403)
        self.client.force_login(self.worker)
        self.assertContains(self.client.get(edit), "Minimum 250 g")
        self.assertEqual(self.client.post(edit, data).status_code, 403)

    def test_success_notification_uses_accessible_dismissible_toast(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("admin:catalog_product_change", args=[self.product.pk]),
            self.product_data(
                name="Updated milk",
                sku=self.product.default_variant.sku,
                unit=self.product.default_variant.inventory_unit,
                category=self.product.category_id,
            ),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="success" role="status"')
        self.assertContains(response, 'class="retail-message-icon"')
        self.assertContains(response, "<strong>Success</strong>", html=True)
        self.assertContains(response, 'class="retail-message-close"')
        self.assertContains(response, 'aria-label="Dismiss notification"')
        self.assertContains(response, "window.setTimeout(remove, 250)")

    def test_sku_case_and_whitespace_are_normalized_and_unique_across_products(self):
        self.assertEqual(self.variant.sku, "MILK-1")
        other = create_product(name="Other", category=self.independent)
        with self.assertRaises(ValidationError):
            ProductVariant.objects.create(product=other, sku=" milk-1 ")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductVariant.objects.bulk_create([ProductVariant(product=other, sku=" milk-1 ")])
        self.variant.sku = " milk-1 "
        self.variant.save()

    def test_invalid_attributes_and_empty_names_fail_and_blank_sku_is_generated(self):
        for attributes in [
            [],
            {"size": 1},
            {"": "large"},
            {"size": ""},
            {"Size": "1", " size ": "2"},
        ]:
            with self.assertRaises(ValidationError):
                ProductVariant.objects.create(
                    product=self.product, sku="TEST", attributes=attributes
                )
        generated = ProductVariant.objects.create(product=self.product, sku="  ")
        self.assertRegex(generated.sku, r"^SKU-[0-9]{6,}$")
        with self.assertRaises(ValidationError):
            create_product(name="   ", category=self.independent)
        with self.assertRaises(ValidationError):
            create_product(name="Wrong category", category=self.parent)

    def test_duplicate_product_sku_fails_without_partial_save(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("admin:catalog_product_add"), self.product_data(sku=" milk-1 ")
        )
        self.assertContains(response, "This SKU is already used in the store.")
        self.assertFalse(Product.objects.filter(name="New product").exists())

    def test_inventory_rejects_negative_price_and_invalid_quantity(self):
        self.client.force_login(self.owner)
        for changes in [
            {"regular_price": "-0.01"},
            {"cost": "-0.01"},
            {"opening_stock": "-1"},
            {"opening_stock": "1.5"},
        ]:
            with self.subTest(changes=changes):
                response = self.client.post(
                    reverse("admin:catalog_product_add"), self.product_data(**changes)
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Product.objects.filter(name="New product").exists())

    def test_active_sale_requires_lower_price_and_keeps_dormant_price(self):
        self.client.force_login(self.owner)
        add_url = reverse("admin:catalog_product_add")
        for sale_price in ["", "-1", "320.50", "321.00", "17.001"]:
            with self.subTest(sale_price=sale_price):
                response = self.client.post(
                    add_url, self.product_data(is_on_sale="on", sale_price=sale_price)
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Product.objects.filter(name="New product").exists())

        response = self.client.post(
            add_url, self.product_data(is_on_sale="on", sale_price="240.38", cost="150.00")
        )
        self.assertEqual(response.status_code, 302)
        variant = Product.objects.get(name="New product").default_variant
        self.assertTrue(variant.is_on_sale)
        self.assertEqual(str(variant.cost), "150.00")
        self.assertEqual(str(variant.selling_price), "240.38")

        variant.is_on_sale = False
        variant.save()
        self.assertEqual(str(variant.sale_price), "240.38")
        self.assertEqual(str(variant.selling_price), "320.50")

    def test_variant_price_constraints_apply_to_direct_database_writes(self):
        variant = ProductVariant.objects.filter(pk=self.variant.pk)
        for values in [
            {"regular_price": -1},
            {"cost": -1},
            {"sale_price": -1},
            {"is_on_sale": True},
            {"regular_price": 10, "sale_price": 10, "is_on_sale": True},
        ]:
            with (
                self.subTest(values=values),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                variant.update(**values)

    def test_variant_sale_prices_and_inventory_tag(self):
        variant = self.product.default_variant
        variant.is_on_sale = True
        variant.regular_price = "999.99"
        variant.sale_price = "799.99"
        variant.save()
        self.client.force_login(self.owner)

        form_response = self.client.get(
            reverse("admin:catalog_product_change", args=[self.product.pk])
        )
        self.assertContains(form_response, 'id="id_is_on_sale"')
        self.assertContains(form_response, 'id="id_sale_price"')

        list_response = self.client.get(reverse("admin:catalog_product_changelist"))
        self.assertContains(list_response, 'class="product-sale-tag"')
        self.assertContains(list_response, "20% OFF")
        self.assertContains(list_response, 'aria-label="20 percent off"')
        self.assertContains(list_response, "<del>Rs 999.99</del>", html=True)
        self.assertContains(list_response, "<strong>Rs 799.99</strong>", html=True)

        sale_response = self.client.get(
            reverse("admin:catalog_product_changelist"), {"is_on_sale__exact": "1"}
        )
        self.assertEqual(sale_response.context["cl"].result_count, 1)
        regular_response = self.client.get(
            reverse("admin:catalog_product_changelist"), {"is_on_sale__exact": "0"}
        )
        self.assertEqual(regular_response.context["cl"].result_count, 0)

    def test_product_history_shows_sale_changes_actor_and_field_values(self):
        self.client.force_login(self.owner)
        history_url = reverse(
            "admin:access_auditevent_history", args=["catalog.product", self.product.pk]
        )
        self.assertContains(
            self.client.get(reverse("admin:catalog_product_changelist")), history_url
        )
        response = self.client.post(
            reverse("admin:catalog_product_change", args=[self.product.pk]),
            self.product_data(
                name=self.product.name,
                category=self.category.pk,
                sku=self.product.default_variant.sku,
                unit=self.product.default_variant.inventory_unit,
                regular_price="500.00",
                is_on_sale="on",
                sale_price="400.00",
            ),
        )
        self.assertEqual(response.status_code, 302, response.context and response.context["errors"])
        event = AuditEvent.objects.filter(
            module="catalog.productvariant", action="update", target_id=str(self.variant.pk)
        ).latest("pk")
        self.assertEqual(event.details["subject_name"], "Milk")
        self.assertEqual(
            event.details["changes"]["Active On Sale"], {"before": "No", "after": "Yes"}
        )
        history = self.client.get(history_url)
        self.assertContains(history, "COMPLETE RECORD HISTORY")
        self.assertContains(history, "Started sale for Product")
        self.assertContains(history, "Sale Price")
        self.assertContains(history, "owner")

        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(history_url).status_code, 403)

    def test_inventory_table_stock_boundaries(self):
        self.client.force_login(self.owner)
        url = reverse("admin:catalog_product_changelist")
        for quantity, active, label in [
            (0, True, "Out of stock"),
            (1, True, "Low stock"),
            (10, True, "Low stock"),
            (11, True, "In stock"),
            (12, False, "Inactive"),
        ]:
            with self.subTest(quantity=quantity, active=active):
                set_variant_stock(self.product.default_variant, quantity)
                set_stock_threshold(self.product.default_variant, 10)
                self.product.is_active = active
                self.product.save()
                response = self.client.get(url)
                self.assertContains(response, f">{label}</span>")
                self.assertContains(response, f"{quantity} each")

    def test_receive_stock_checks_permissions_validates_and_records_changes(self):
        url = reverse("admin:catalog_product_stock", args=[self.product.pk])
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"quantity": 5}).status_code, 403)
        self.client.force_login(self.owner)
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'name="shipment_number"')
        self.assertContains(page, "Optional. Add a delivery or shipment reference")
        for quantity in [0, -1, "1.5", "10000000000"]:
            response = self.client.post(url, {"quantity": quantity, "operation_key": uuid4()})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.product.default_variant.available_stock, 0)

        data = {"quantity": 5, "shipment_number": " SHP-0042 ", "operation_key": uuid4()}
        for _ in range(2):
            self.assertRedirects(
                self.client.post(url, data), reverse("admin:catalog_product_changelist")
            )
        self.assertRedirects(
            self.client.post(url, {"quantity": 8, "operation_key": uuid4()}),
            reverse("admin:catalog_product_changelist"),
        )
        self.assertEqual(self.product.default_variant.available_stock, 13)
        receipt = AuditEvent.objects.filter(
            module="catalog.product", action="stock_received", target_id=str(self.product.pk)
        )
        self.assertEqual(receipt.count(), 2)
        first = receipt.earliest("pk")
        self.assertEqual(first.details["quantity_added"], "5")
        self.assertEqual(first.details["new_quantity"], "5")
        self.assertEqual(first.details["shipment_number"], "SHP-0042")
        self.assertEqual(first.details["subject_name"], "Milk")
        self.assertEqual(first.actor_id, self.owner.pk)
        movement = StockMovement.objects.get(operation_key=f"receipt:{data['operation_key']}")
        self.assertEqual(movement.variant_key, self.variant.pk)
        self.assertIn("SHP-0042", movement.reason)

    def test_receive_stock_cannot_overflow_existing_quantity(self):
        set_variant_stock(self.product.default_variant, 9999999999)
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("admin:catalog_product_stock", args=[self.product.pk]),
            {"quantity": 1, "operation_key": uuid4()},
        )
        self.assertContains(response, "outside its allowed limits")
        self.assertEqual(self.product.default_variant.available_stock, 9999999999)

    def test_receive_stock_requires_variant_choice_and_rejects_foreign_variants(self):
        self.client.force_login(self.owner)
        additional = ProductVariant.objects.create(
            product=self.product, inventory_unit=ProductVariant.Unit.KG
        )
        stranger = create_product(name="Unrelated", category=self.independent)
        url = reverse("admin:catalog_product_stock", args=[self.product.pk])
        data = {"quantity": "1.2", "operation_key": uuid4()}
        for forbidden in ["", stranger.default_variant.pk]:
            self.assertEqual(self.client.post(url, {**data, "variant": forbidden}).status_code, 200)
        self.assertFalse(StockMovement.objects.exists())
        response = self.client.post(url, {**data, "variant": additional.pk})
        self.assertRedirects(response, reverse("admin:catalog_product_changelist"))
        additional.refresh_from_db()
        self.assertEqual(str(additional.available_stock), "1.20")
        self.assertEqual(self.product.default_variant.available_stock, 0)

    def test_stock_is_entered_on_product_creation_only(self):
        self.client.force_login(self.owner)
        result = self.client.post(
            reverse("admin:catalog_product_add"),
            self.product_data(unit="kg", opening_stock="4.3", low_stock_threshold="2.1"),
        )
        self.assertEqual(result.status_code, 302)
        product = Product.objects.get(name="New product")
        variant = product.default_variant
        self.assertEqual(str(variant.available_stock), "4.30")
        self.assertEqual(str(variant.inventory_balance.low_stock_threshold), "2.10")
        opening = StockMovement.objects.get(variant_key=variant.pk, kind=StockMovement.Kind.OPENING)
        self.assertEqual(opening.actor_id, self.owner.pk)

        result = self.client.post(
            reverse("admin:catalog_product_change", args=[product.pk]),
            self.product_data(name=product.name, sku=variant.sku, unit="kg", opening_stock="99.0"),
        )
        self.assertContains(result, "Opening stock can only be entered")
        variant.refresh_from_db()
        self.assertEqual(str(variant.available_stock), "4.30")

    def test_product_creation_requires_valid_variant_unit(self):
        self.client.force_login(self.owner)
        for changes in [{"unit": ""}, {"unit": "gallon"}, {"unit": "ml"}]:
            with self.subTest(changes=changes):
                response = self.client.post(
                    reverse("admin:catalog_product_add"), self.product_data(**changes)
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Product.objects.filter(name="New product").exists())

        response = self.client.post(
            reverse("admin:catalog_product_add"), self.product_data(sku="  ")
        )
        self.assertEqual(response.status_code, 302)
        self.assertRegex(
            Product.objects.get(name="New product").default_variant.sku, r"^SKU-[0-9]{6,}$"
        )

    def test_public_visibility_for_product_variant_and_inactive_ancestors(self):
        url = reverse("product-list")
        self.assertContains(self.client.get(url), "MILK-1")
        self.parent.is_active = False
        self.parent.save()
        self.category.refresh_from_db()
        self.product.refresh_from_db()
        self.assertFalse(self.category.is_active)
        self.assertFalse(self.product.is_active)
        self.assertNotContains(self.client.get(url), "MILK-1")
        self.parent.is_active = True
        self.parent.save()
        self.category.is_active = True
        self.category.save()
        self.product.is_active = True
        self.product.save()
        self.variant.is_active = False
        self.variant.save()
        self.assertNotContains(self.client.get(url), "Milk")
        self.variant.is_active = True
        self.variant.save()
        self.assertContains(self.client.get(url), "Milk")
        self.product.is_active = False
        self.product.save()
        self.assertNotContains(self.client.get(url), "Milk")

    def test_product_cannot_be_reactivated_inside_an_inactive_category(self):
        self.category.is_active = False
        self.category.save()
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_active)

        self.product.is_active = True
        self.product.save()
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_active)

        child = Category.objects.create(name="Inactive child", parent=self.category)
        self.assertFalse(child.is_active)

    def test_product_form_explains_why_inactive_category_blocks_activation(self):
        self.parent.is_active = False
        self.parent.save()
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("admin:catalog_product_change", args=[self.product.pk]),
            self.product_data(
                name=self.product.name,
                sku=self.product.default_variant.sku,
                category=self.category.pk,
                unit=self.product.default_variant.inventory_unit,
                is_active="on",
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context["adminform"].form,
            "is_active",
            'This product cannot be activated because the category "Category" is inactive. '
            "Activate that category first.",
        )
        self.assertContains(
            response,
            ".aligned .form-row.errors > ul.errorlist { order:2; float:none; clear:both; }",
        )
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_active)

    def test_inventory_labels_legacy_active_product_in_inactive_category_as_inactive(self):
        Category.objects.filter(pk=self.category.pk).update(is_active=False)
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_active)
        self.assertFalse(self.product.is_effectively_active)

        self.client.force_login(self.owner)
        response = self.client.get(reverse("admin:catalog_product_changelist"))
        row = response.content.decode().split("MILK-1", 1)[1].split("</tr>", 1)[0]
        self.assertIn(">Inactive</span>", row)
        self.assertNotIn(">In stock</span>", row)

    def test_product_list_labels_every_value_for_mobile_cards(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("admin:catalog_product_changelist"))
        self.assertContains(response, "catalog/admin/list-pages.css")
        self.assertContains(response, '<div class="list-cards">')
        row = response.content.decode().split("<tbody>", 1)[1].split("</tr>", 1)[0]
        self.assertIn('data-card="title"', row)
        self.assertIn('data-card="actions"', row)
        for label in ("SKU", "Category", "Price", "Available", "Status"):
            self.assertIn(f'data-label="{label}"', row)

    def test_staff_catalog_matches_reference_grid_and_filters_products(self):
        set_variant_stock(self.product.default_variant, 8)
        set_stock_threshold(self.product.default_variant, 10)
        variant = self.product.default_variant
        variant.regular_price = "500.00"
        variant.sale_price = "400.00"
        variant.is_on_sale = True
        variant.save()
        photo = create_photo(
            product=self.product,
            image=photo_file("catalog.png"),
            alt_text="Milk carton",
            position=0,
        )
        self.client.force_login(self.owner)
        url = reverse("catalog-view")
        response = self.client.get(url)
        self.assertContains(response, "Browse your products")
        self.assertContains(response, 'class="catalog-product-grid"')
        self.assertContains(response, reverse("product-photo", args=[photo.pk]))
        self.assertContains(response, "20% OFF")
        self.assertContains(response, "Rs 400")
        self.assertContains(response, "Low stock")
        self.assertEqual(
            response.context["list_filters"][0]["options"],
            [(str(self.category.pk), self.category.name)],
        )
        self.assertContains(
            response, reverse("admin:catalog_product_change", args=[self.product.pk])
        )
        self.assertContains(response, reverse("admin:catalog_product_add"))
        sidebar = response.content.decode().split('<aside id="nav-sidebar"')[1].split("</aside>")[0]
        self.assertEqual(sidebar.count('aria-current="page"'), 1)
        self.assertIn(f'href="{url}" aria-current="page"', sidebar)
        self.assertNotIn(
            f'href="{reverse("admin:catalog_product_changelist")}" aria-current="page"',
            sidebar,
        )
        self.assertLess(
            sidebar.index(reverse("admin:catalog_product_changelist")),
            sidebar.index(url),
        )

        self.assertNotContains(self.client.get(url, {"q": "unknown"}), "Milk carton")
        self.assertNotContains(
            self.client.get(url, {"category": self.independent.pk}), "Milk carton"
        )
        self.assertContains(self.client.get(url, {"q": "milk-1"}), "Milk carton")

    def test_catalog_handles_malformed_and_unknown_category_filters(self):
        self.client.force_login(self.owner)
        url = reverse("catalog-view")
        malformed = self.client.get(url, {"category": "not-a-number"})
        self.assertEqual(malformed.status_code, 200)
        self.assertContains(malformed, "That category filter is not valid")
        self.assertContains(malformed, "Milk")
        self.assertEqual(malformed.context["list_filters"][0]["selected"], "")

        unknown = self.client.get(url, {"category": "999999"})
        self.assertEqual(unknown.status_code, 200)
        self.assertContains(unknown, "No matching products")

    def test_staff_catalog_requires_product_permission_and_respects_read_only_access(self):
        url = reverse("catalog-view")
        self.assertRedirects(self.client.get(url), f"{reverse('admin:login')}?next={url}")
        self.client.force_login(self.worker)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Milk")
        self.assertNotContains(response, reverse("admin:catalog_product_add"))
        self.assertNotContains(
            response, reverse("admin:catalog_product_change", args=[self.product.pk])
        )

        self.role.permissions.clear()
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_product_edit_permission_and_read_only_direct_urls(self):
        self.client.force_login(self.worker)
        for url in [
            reverse("admin:catalog_product_changelist"),
            reverse("admin:catalog_product_change", args=[self.product.pk]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 200)
        for url in [
            reverse("admin:catalog_product_add"),
            reverse("admin:catalog_product_change", args=[self.product.pk]),
            reverse("admin:catalog_product_delete", args=[self.product.pk]),
        ]:
            self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.role.permissions.add(
            Permission.objects.get(content_type__app_label="catalog", codename="change_product")
        )
        self.role.permissions.add(
            Permission.objects.get(content_type__app_label="catalog", codename="override_sku")
        )
        data = self.product_data(
            name="Updated milk",
            sku="EDITED",
            unit="each",
            category=self.category.pk,
            created_by=self.worker.pk,
        )
        self.assertEqual(
            self.client.post(
                reverse("admin:catalog_product_change", args=[self.product.pk]), data
            ).status_code,
            302,
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.sku, "EDITED")
        self.assertEqual(self.product.default_variant.inventory_unit, "each")
        self.assertEqual(self.product.updated_by, self.worker)
        self.assertIsNone(self.product.created_by)
        self.assertTrue(ProductVariant.objects.filter(pk=self.variant.pk).exists())

    def test_anonymous_unrelated_and_inactive_users_cannot_manage_products(self):
        urls = [
            reverse("admin:catalog_product_changelist"),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302)
        self.role.permissions.clear()
        self.client.force_login(self.worker)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.worker.is_active = False
        self.worker.save()
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_image_validation_and_path_normalization(self):
        for image_format, extension in [("PNG", "png"), ("JPEG", "jpg"), ("WEBP", "webp")]:
            form = ProductPhotoForm(
                data={"position": 0}, files={"image": photo_file("../../test.png", image_format)}
            )
            self.assertTrue(form.is_valid(), form.errors)
            photo = form.save(commit=False)
            photo.variant = self.variant
            photo.save()
            self.assertTrue(photo.image.name.startswith("products/"))
            self.assertTrue(photo.image.name.endswith("." + extension))
            self.assertNotIn("..", photo.image.name)
        for upload in [
            SimpleUploadedFile("bad.jpg", b"not an image", content_type="image/jpeg"),
            photo_file("bad.gif", "GIF"),
        ]:
            form = ProductPhotoForm(data={"position": 0}, files={"image": upload})
            self.assertFalse(form.is_valid())
        oversized = photo_file()
        oversized.size = 8 * 1024 * 1024 + 1
        self.assertFalse(
            ProductPhotoForm(data={"position": 0}, files={"image": oversized}).is_valid()
        )

    def test_private_and_public_photo_permissions_and_visibility(self):
        photo = create_photo(product=self.product, image=photo_file())
        private_url = reverse("product-photo", args=[photo.pk])
        public_url = reverse("public-product-photo", args=[photo.pk])
        self.assertEqual(self.client.get(private_url).status_code, 302)
        response = self.client.get(public_url)
        self.assertEqual(response.status_code, 200)
        for closer in response._resource_closers:
            closer()
        self.client.force_login(self.worker)
        response = self.client.get(private_url)
        self.assertEqual(response.status_code, 200)
        for closer in response._resource_closers:
            closer()
        self.role.permissions.clear()
        self.assertEqual(self.client.get(private_url).status_code, 403)
        self.product.is_active = False
        self.product.save()
        self.assertEqual(self.client.get(public_url).status_code, 404)

    def test_product_delete_confirmation_cascade_audit_and_photo_cleanup(self):
        photo = create_photo(product=self.product, image=photo_file())
        storage, name = photo.image.storage, photo.image.name
        self.client.force_login(self.owner)
        url = reverse("admin:catalog_product_delete", args=[self.product.pk])
        self.assertContains(self.client.get(url), 'name="post" value="yes"')
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {"post": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ProductVariant.objects.filter(pk=self.variant.pk).exists())
        self.assertFalse(storage.exists(name))
        self.assertTrue(
            AuditEvent.objects.filter(action="delete", module="catalog.product").exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="delete", module="catalog.productphoto").exists()
        )

    def test_category_deletion_is_protected_while_product_exists(self):
        with self.assertRaises(ProtectedError):
            self.parent.delete()
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_product_delete_uses_product_permission_without_variant_grants(self):
        self.role.permissions.add(
            Permission.objects.get(content_type__app_label="catalog", codename="delete_product")
        )
        self.client.force_login(self.worker)
        response = self.client.post(
            reverse("admin:catalog_product_delete", args=[self.product.pk]), {"post": "yes"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())

    def test_inline_photo_upload_attribution_and_failed_save(self):
        self.client.force_login(self.owner)
        data = self.product_data(
            **{
                "photos-TOTAL_FORMS": "1",
                "photos-0-image": photo_file(),
                "photos-0-alt_text": "Front of package",
                "photos-0-position": "0",
            }
        )
        response = self.client.post(reverse("admin:catalog_product_add"), data)
        self.assertEqual(response.status_code, 302)
        photo = Product.objects.get(name="New product").default_variant.photos.get()
        self.assertEqual(photo.created_by, self.owner)
        self.assertTrue(photo.image.storage.exists(photo.image.name))
        photo_event = AuditEvent.objects.filter(
            module="catalog.productphoto", action="create", target_id=str(photo.pk)
        ).latest("pk")
        self.assertEqual(photo_event.details["subject_module"], "catalog.product")
        self.assertEqual(photo_event.details["subject_id"], str(photo.variant.product_id))

        data = self.product_data(
            **{
                "name": "Invalid upload",
                "sku": "INVALID-UPLOAD",
                "photos-TOTAL_FORMS": "1",
                "photos-0-position": "0",
                "photos-0-image": SimpleUploadedFile("bad.png", b"invalid"),
            }
        )
        response = self.client.post(reverse("admin:catalog_product_add"), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "photos are not retained after a form error")
        self.assertFalse(Product.objects.filter(name="Invalid upload").exists())
        self.assertTrue(photo.image.storage.exists(photo.image.name))

    def test_new_product_accepts_two_photos_in_one_submission(self):
        self.client.force_login(self.owner)
        add_page = self.client.get(reverse("admin:catalog_product_add"))
        photo_formset = add_page.context["inline_admin_formsets"][0].formset
        self.assertEqual(
            photo_formset.total_form_count(),
            4,
        )
        data = self.product_data(
            **{
                "photos-TOTAL_FORMS": "2",
                "photos-INITIAL_FORMS": "0",
                "photos-0-image": photo_file("front.png"),
                "photos-0-alt_text": "Front package",
                "photos-0-position": "0",
                "photos-1-image": photo_file("back.png"),
                "photos-1-alt_text": "Back package",
                "photos-1-position": "1",
            }
        )
        response = self.client.post(reverse("admin:catalog_product_add"), data)
        self.assertEqual(response.status_code, 302, response.context and response.context["errors"])
        product = Product.objects.get(name="New product")
        self.assertEqual(product.default_variant.photos.count(), 2)
        self.assertEqual(
            list(product.default_variant.photos.values_list("alt_text", "position")),
            [("Front package", 0), ("Back package", 1)],
        )

    def test_product_form_uses_one_multi_photo_picker_and_gallery_controls(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("admin:catalog_product_add"))
        self.assertContains(response, 'id="product-photo-picker"', count=1)
        self.assertContains(
            response, 'type="file" accept="image/jpeg,image/png,image/webp" multiple'
        )
        self.assertContains(response, "Make primary")
        self.assertContains(response, "data-photo-delete")
        self.assertContains(response, "data-photo-previous")
        self.assertContains(response, "data-photo-next")
        self.assertContains(response, "data-photo-priority")
        self.assertContains(response, "Photo priority")
        self.assertContains(response, "reorder(card, Number(event.target.value))")
        self.assertContains(response, "new DataTransfer()")
        self.assertContains(response, "globalThis.initializeProductGalleries")
        self.assertContains(response, 'data-editor-panel="photos"')
        self.assertContains(response, "has-pending-photo")

    def test_existing_product_photo_is_rendered_in_edit_gallery_without_duplicate_title(self):
        photo = create_photo(
            product=self.product,
            image=photo_file("existing.png"),
            alt_text="Existing package",
            position=0,
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse("admin:catalog_product_change", args=[self.product.pk]))
        self.assertContains(response, "<h1>Product details</h1>", html=True)
        self.assertContains(response, ">Delete</a>")
        self.assertContains(response, "retail-button danger deletelink category-delete-link")
        self.assertContains(response, "product-form-actions has-delete")
        self.assertNotContains(response, f"<h2>{self.product.name}</h2>", html=True)
        self.assertNotContains(response, "Record history")
        self.assertContains(response, 'class="product-photo-thumb"', count=1)
        self.assertContains(response, reverse("product-photo", args=[photo.pk]))
        self.assertContains(response, 'value="Existing package"')
        self.assertContains(response, "Make primary")
        self.assertContains(response, "data-photo-delete")
        self.assertContains(response, "image.parentElement !== card")

    def test_product_photo_priority_and_deletion_are_saved(self):
        self.client.force_login(self.owner)
        first = create_photo(
            product=self.product, image=photo_file("first.png"), alt_text="First", position=0
        )
        second = create_photo(
            product=self.product, image=photo_file("second.png"), alt_text="Second", position=1
        )
        data = self.product_data(
            name=self.product.name,
            sku=self.product.default_variant.sku,
            unit=self.product.default_variant.inventory_unit,
            category=self.product.category_id,
            **{
                "photos-TOTAL_FORMS": "2",
                "photos-INITIAL_FORMS": "2",
                "photos-0-id": first.pk,
                "photos-0-image": first.image.name,
                "photos-0-alt_text": first.alt_text,
                "photos-0-position": "1",
                "photos-0-DELETE": "on",
                "photos-1-id": second.pk,
                "photos-1-image": second.image.name,
                "photos-1-alt_text": second.alt_text,
                "photos-1-position": "0",
            },
        )
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("admin:catalog_product_change", args=[self.product.pk]), data
            )
        self.assertEqual(response.status_code, 302, response.context and response.context["errors"])
        self.assertFalse(ProductPhoto.objects.filter(pk=first.pk).exists())
        second.refresh_from_db()
        self.assertEqual(second.position, 0)
        self.assertEqual(self.product.default_variant.photos.first(), second)

    def test_product_add_permission_does_not_require_variant_grants(self):
        self.role.permissions.add(
            Permission.objects.get(content_type__app_label="catalog", codename="add_product")
        )
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(reverse("admin:catalog_product_add")).status_code, 200)

    def test_catalog_forms_use_plain_related_dropdowns(self):
        self.client.force_login(self.owner)
        for route, field in [
            ("catalog_category_add", "parent"),
            ("catalog_product_add", "category"),
        ]:
            response = self.client.get(reverse("admin:" + route))
            self.assertContains(response, f'id="id_{field}"')
            for action in ["add", "change", "delete", "view"]:
                self.assertNotContains(response, f'id="{action}_id_{field}"')
        response = self.client.get(reverse("admin:catalog_category_add") + "?kind=parent")
        self.assertNotContains(response, 'id="add_id_parent"')

    def test_inventory_actions_follow_current_role_permissions(self):
        for model, obj in [("product", self.product)]:
            change_url = reverse(f"admin:catalog_{model}_change", args=[obj.pk])
            delete_url = reverse(f"admin:catalog_{model}_delete", args=[obj.pk])
            for actor, change, delete in [
                (self.owner, True, True),
                (self.worker, False, False),
                (self.worker, True, False),
                (self.worker, False, True),
                (self.worker, True, True),
            ]:
                with self.subTest(model=model, actor=actor.username, change=change, delete=delete):
                    codenames = [f"view_{model}"]
                    if change:
                        codenames.append(f"change_{model}")
                    if delete:
                        codenames.append(f"delete_{model}")
                    self.role.permissions.set(
                        Permission.objects.filter(
                            content_type__app_label="catalog", codename__in=codenames
                        )
                    )
                    self.client.force_login(actor)
                    response = self.client.get(reverse(f"admin:catalog_{model}_changelist"))
                    self.assertContains(
                        response,
                        f'<a class="management-row-button" href="{change_url}">Details</a>',
                        html=True,
                    )
                    if delete or actor.is_superuser:
                        self.assertContains(response, delete_url)
                        self.assertContains(response, f'aria-label="Delete {obj.name}"')
                    else:
                        self.assertNotContains(response, delete_url)
                    stock_url = reverse("admin:catalog_product_stock", args=[obj.pk])
                    if (
                        change and actor.has_perm("catalog.adjust_variant_stock")
                    ) or actor.is_superuser:
                        self.assertContains(response, stock_url)
                    else:
                        self.assertNotContains(response, stock_url)

    def test_product_lists_have_filters_aligned_columns_and_matching_counts(self):
        self.client.force_login(self.owner)
        for model in ["product"]:
            response = self.client.get(reverse(f"admin:catalog_{model}_changelist"))
            self.assertContains(response, 'class="list-toolbar"')
            self.assertContains(response, "<colgroup>")
            self.assertContains(response, "Inventory")
            self.assertContains(response, 'class="list-count">1</span>')
            self.assertContains(response, "Search products or SKU")
            self.assertContains(response, "All categories")
            self.assertContains(response, "On sale")
            self.assertContains(response, "Regular price")
            self.assertNotContains(response, "All statuses")
            self.assertNotContains(response, "All units")
            response = self.client.get(
                reverse(f"admin:catalog_{model}_changelist"), {"is_active__exact": "0"}
            )
            self.assertEqual(response.context["cl"].result_count, 0)
            self.assertContains(response, "<span>0 of 1</span>")

    def test_inventory_uses_showcase_photo_and_category_filter(self):
        photo = create_photo(
            product=self.product,
            image=photo_file("showcase.png"),
            alt_text="Milk package",
            position=0,
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse("admin:catalog_product_changelist"))
        self.assertContains(response, 'class="product-list-thumb"')
        self.assertContains(response, reverse("product-photo", args=[photo.pk]))
        response = self.client.get(
            reverse("admin:catalog_product_changelist"),
            {"category__id__exact": self.independent.pk},
        )
        self.assertEqual(response.context["cl"].result_count, 0)
        self.assertContains(response, "No products match these filters.")

    def test_unit_choices_and_product_sku_database_uniqueness(self):
        self.client.force_login(self.owner)
        for unit in ["kg", "each"]:
            response = self.client.post(
                reverse("admin:catalog_product_add"),
                self.product_data(name=f"Product {unit}", sku=f"UNIT-{unit}", unit=unit),
            )
            self.assertEqual(response.status_code, 302)
            self.assertContains(self.client.get(reverse("product-list")), f"UNIT-{unit.upper()}")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductVariant.objects.bulk_create(
                [ProductVariant(product=self.product, sku=" milk-1 ")]
            )

    def test_dashboard_and_navigation_show_products_without_variant_pages(self):
        variant = self.product.default_variant
        variant.regular_price = "500.00"
        variant.sale_price = "400.00"
        variant.is_on_sale = True
        variant.save()
        for user in [self.owner, self.worker]:
            self.client.force_login(user)
            response = self.client.get(reverse("admin:index"))
            if user.is_superuser:
                self.assertContains(response, "Inventory health")
                self.assertEqual(response.context["dashboard"]["inventory"]["total"], 1)
                self.assertEqual(response.context["dashboard"]["inventory"]["on_sale"], 1)
            else:
                self.assertContains(response, "Latest products")
                self.assertEqual(response.context["product_summary"]["total"], 1)
                self.assertEqual(response.context["product_summary"]["on_sale"], 1)
            self.assertContains(response, "Items on sale")
            self.assertNotContains(response, "/admin/catalog/productvariant/")
            self.assertEqual(self.client.get("/admin/catalog/productvariant/").status_code, 404)
        self.role.permissions.clear()
        self.assertNotContains(self.client.get(reverse("admin:index")), "Latest products")
