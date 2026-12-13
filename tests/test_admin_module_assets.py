from django.template.loader import render_to_string
from django.test import SimpleTestCase


class AdminModuleAssetTests(SimpleTestCase):
    def test_catalog_and_inventory_styles_follow_only_their_page(self):
        shell = render_to_string("retail_admin/admin_styles.html")
        list_marker = "Products use matching header/cell insets"
        gallery_marker = "Product gallery: one multi-file picker"
        catalog_marker = "Catalog card grid"
        self.assertNotIn(list_marker, shell)
        self.assertNotIn(gallery_marker, shell)
        self.assertNotIn(catalog_marker, shell)
        self.assertIn("scrollbar-width:thin", shell)

        editor = render_to_string(
            "retail_admin/admin_styles.html",
            {"is_product_editor": True, "uses_product_form_styles": True},
        )
        self.assertIn(gallery_marker, editor)
        self.assertNotIn(catalog_marker, editor)
        catalog = render_to_string("retail_admin/admin_styles.html", {"is_catalog_workspace": True})
        self.assertIn(catalog_marker, catalog)
        self.assertNotIn(gallery_marker, catalog)
        inventory = render_to_string(
            "retail_admin/admin_styles.html", {"is_inventory_workspace": True}
        )
        self.assertIn(".product-stock-badge", inventory)
        self.assertNotIn(gallery_marker, inventory)
        self.assertNotIn(catalog_marker, inventory)
