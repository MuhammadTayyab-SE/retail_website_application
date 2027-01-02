import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalog.models import Brand, Category, ProductVariant, StorefrontSettings
from catalog.views import public_brand_logo, public_category_photo
from tests.catalog_fixtures import create_photo, create_product, create_products, new_product
from tests.test_products import photo_file


@override_settings(ALLOWED_HOSTS=["testserver"])
class StorefrontTests(TestCase):
    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        settings = override_settings(MEDIA_ROOT=self.media.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.parent = Category.objects.create(name="Food", is_parent_category=True)
        self.category = Category.objects.create(name="Fruit", parent=self.parent)
        self.other = Category.objects.create(name="Pantry")

    def product(self, **kwargs):
        return create_product(
            **{"name": "Apples", "category": self.category, "unit": "kg", **kwargs}
        )

    def test_category_directory_links_active_category_photos_and_shop_filters(self):
        self.category.photo = photo_file("fruit.png")
        self.category.save(update_fields=["photo"])
        hidden = Category.objects.create(name="Hidden display category", is_active=False)

        response = self.client.get(reverse("category-list"))
        self.assertContains(response, f"{reverse('shop')}?category={self.category.pk}")
        self.assertContains(response, reverse("public-category-photo", args=[self.category.pk]))
        self.assertContains(response, "Food / Fruit")
        self.assertNotContains(response, hidden.name)
        self.assertContains(response, 'id="storefront-mobile-menu"')

    def test_brand_directory_links_active_logos_and_hides_inactive_logo_urls(self):
        brand = Brand.objects.create(name="Fresh Orchard", logo=photo_file("brand.png"))
        inactive = Brand.objects.create(
            name="Hidden display brand", is_active=False, logo=photo_file("hidden-brand.png")
        )
        logo = reverse("public-brand-logo", args=[brand.pk])
        response = self.client.get(reverse("storefront-brands"))
        self.assertContains(response, f"{reverse('shop')}?brand={brand.pk}")
        self.assertContains(response, logo)
        self.assertNotContains(response, inactive.name)
        image = public_brand_logo(RequestFactory().get(logo), brand.pk)
        self.addCleanup(image.file_to_stream.close)
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image["Content-Type"], "image/webp")
        self.assertEqual(image["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            self.client.get(reverse("public-brand-logo", args=[inactive.pk])).status_code, 404
        )

    def test_catalog_directories_paginate_in_groups_of_twenty(self):
        Category.objects.bulk_create(
            [Category(name=f"Category {index:02}", parent=self.parent) for index in range(38)]
        )
        Brand.objects.bulk_create([Brand(name=f"Brand {index:02}") for index in range(41)])
        for name, key in (("category-list", "categories"), ("storefront-brands", "brands")):
            seen = set()
            for number, count in enumerate((20, 20, 1), start=1):
                with self.subTest(directory=name, page=number):
                    page = self.client.get(reverse(name), {"page": number})
                    self.assertContains(page, 'class="storefront-directory-tile"', count=count)
                    self.assertContains(page, f"Page {number} of 3")
                    if number < 3:
                        self.assertContains(page, f'href="?page={number + 1}">Next')
                    entries = page.context[key]
                    ids = {
                        entry["category"].pk if key == "categories" else entry.pk
                        for entry in entries
                    }
                    self.assertTrue(seen.isdisjoint(ids))
                    seen.update(ids)
            self.assertEqual(len(seen), 41)

    def test_empty_home_and_safe_methods(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No products are available yet.")
        self.assertEqual(response.context["homepage_sale_products"], [])
        self.assertEqual(self.client.head(reverse("home")).status_code, 200)
        self.assertEqual(self.client.post(reverse("home")).status_code, 405)

    def test_price_rounding_sale_and_stock_use_existing_fields(self):
        self.product(regular_price=Decimal("10.01"), is_on_sale=True, sale_price="5.01")
        self.product(name="Pears", regular_price=20, stock=4)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "PKR 5.01")
        self.assertContains(response, 'aria-label="49.95% off"')
        self.assertContains(response, "-49.95%")
        self.assertContains(response, "PKR 10.01")
        self.assertContains(response, "Out of stock")
        self.assertContains(response, "In stock")
        self.assertEqual(len(response.context["homepage_sale_products"]), 1)

    def test_search_sku_and_parent_descendant_filter(self):
        apple = self.product(sku="APPLE-1")
        self.product(name="Rice", category=self.other)
        response = self.client.get(reverse("home"), {"q": " apple-1 ", "category": self.parent.pk})
        self.assertEqual(list(response.context["page_obj"]), [apple])
        self.assertEqual(response.context["query"], "apple-1")
        self.assertEqual(response.context["homepage_sale_products"], [])
        self.assertEqual(
            self.client.get(reverse("home"), {"q": "missing"}).context["page_obj"].paginator.count,
            0,
        )

    def test_invalid_filters_never_expose_other_products(self):
        self.product()
        for category in ["bogus", "-1", "9" * 100, "١", "999999", "<script>"]:
            with self.subTest(category=category):
                response = self.client.get(reverse("home"), {"category": category, "page": "bad"})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["invalid_category"])
                self.assertEqual(response.context["page_obj"].paginator.count, 0)
        response = self.client.get(reverse("home"), {"q": "<script>alert(1)</script>"})
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;")

    def test_inactive_ancestor_hides_cards_products_and_public_photos(self):
        product = self.product()
        photo = create_photo(product=product, image=photo_file())
        self.category.photo = photo_file("category.png")
        self.category.save()
        url = reverse("public-category-photo", args=[self.category.pk])
        response = public_category_photo(RequestFactory().get(url), self.category.pk)
        self.assertEqual(response.status_code, 200)
        # The direct view response preserves FileResponse's public file handle.
        # Closing the whole response emits request_finished inside the test transaction.
        response.file_to_stream.close()
        # Bypass save cascade to exercise read-time ancestor protection.
        Category.objects.filter(pk=self.parent.pk).update(is_active=False)
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, "Apples")
        self.assertNotIn(
            self.category.pk,
            [entry["category"].pk for entry in response.context["homepage_categories"]],
        )
        self.assertNotContains(response, f"?category={self.category.pk}#rtsb-container-138192095")
        self.assertNotContains(response, url)
        for route, pk in [
            ("public-category-photo", self.category.pk),
            ("public-product-photo", photo.pk),
        ]:
            self.assertEqual(self.client.get(reverse(route, args=[pk])).status_code, 404)

    def test_public_category_photo_validation_missing_and_headers(self):
        url = reverse("public-category-photo", args=[self.category.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.category.photo = photo_file()
        self.category.save()
        response = public_category_photo(RequestFactory().get(url), self.category.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/webp")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Cache-Control"], "private, no-cache")
        self.assertTrue(response.file_to_stream.read().startswith(b"RIFF"))
        response.file_to_stream.close()
        # A browser that already has the picture is not sent it again.
        again = self.client.get(url, headers={"if-none-match": response["ETag"]})
        self.assertEqual((again.status_code, again.content), (304, b""))
        self.category.photo.storage.delete(self.category.photo.name)
        self.assertEqual(self.client.get(url).status_code, 404)
        Category.objects.filter(pk=self.category.pk).update(photo="categories/unsafe.svg")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_visibility_and_photo_order(self):
        product = self.product()
        second = create_photo(product=product, image=photo_file(), position=2)
        first = create_photo(product=product, image=photo_file(), position=1, is_primary=True)
        self.product(name="Hidden product", is_active=False)
        legacy = self.product(name="Inactive default product", unit="each")
        default = legacy.default_variant
        default.is_active = False
        default.save()
        response = self.client.get(reverse("home"))
        self.assertContains(response, reverse("public-product-photo", args=[first.pk]))
        self.assertNotContains(response, reverse("public-product-photo", args=[second.pk]))
        self.assertNotContains(response, "Hidden product")
        self.assertNotContains(response, "Inactive default product")
        ProductVariant.objects.create(product=legacy, sku="LEGACY-1")
        self.assertContains(self.client.get(reverse("home")), "Inactive default product")

    def test_featured_carousel_stays_bounded_without_extra_controls(self):
        create_products(
            [
                new_product(name=f"Item {number:02}", category=self.category, unit="each")
                for number in range(30)
            ]
        )
        # Category hierarchy, visibility hierarchy, page count, products, photos.
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("home"), {"q": "Item", "category": self.parent.pk})
        self.assertLessEqual(len(queries), 15)
        self.assertEqual(len(response.context["page_obj"]), 24)
        self.assertNotContains(response, 'aria-label="Product pages"')
        self.assertNotContains(response, 'class="homepage-featured-category"')
        self.assertNotContains(response, "See all products in Shop")
        self.assertNotContains(response, "Pause autoplay")
        response = self.client.get(
            reverse("home"), {"q": "Item", "category": self.parent.pk, "page": 2}
        )
        self.assertEqual(len(response.context["page_obj"]), 6)
        self.assertEqual(response.context["page_obj"].paginator.count, 30)
        self.assertEqual(
            self.client.get(reverse("home"), {"page": "bad"}).context["page_obj"].number,
            1,
        )

    def test_existing_public_routes_remain_available(self):
        for route in ["health", "category-list", "product-list"]:
            self.assertEqual(self.client.get(reverse(route)).status_code, 200)

    def test_deep_category_path_and_filter_visibility(self):
        nested = Category.objects.create(name="Citrus", parent=self.category)
        product = self.product(category=nested)
        response = self.client.get(reverse("home"), {"category": self.parent.pk})
        self.assertEqual(list(response.context["page_obj"]), [product])
        self.assertIn(
            "Food",
            [entry["path"] for entry in response.context["homepage_categories"]],
        )
        Category.objects.filter(pk=self.category.pk).update(is_active=False)
        response = self.client.get(reverse("home"), {"category": nested.pk})
        self.assertTrue(response.context["invalid_category"])
        self.assertEqual(response.context["page_obj"].paginator.count, 0)

    def test_search_is_bounded_and_public_photo_rejects_unsafe_methods(self):
        response = self.client.get(reverse("home"), {"q": "x" * 201})
        self.assertEqual(response.context["query"], "x" * 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 0)
        self.assertEqual(
            self.client.post(reverse("public-category-photo", args=[self.category.pk])).status_code,
            405,
        )

    def test_sale_collection_and_first_page_have_bounded_queries(self):
        create_products(
            [
                new_product(
                    name=f"Sale {number:02}",
                    category=self.category,
                    unit="each",
                    is_on_sale=True,
                    regular_price="10.00",
                    sale_price="9.00",
                )
                for number in range(30)
            ]
        )
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("home"))
        self.assertLessEqual(len(queries), 15)
        self.assertEqual(len(response.context["page_obj"]), 24)
        self.assertEqual(len(response.context["homepage_sale_products"]), 7)


@override_settings(ALLOWED_HOSTS=["testserver"])
class StorefrontSettingsTests(TestCase):
    def setUp(self):
        self.storefront = StorefrontSettings.objects.get(pk=1)

    @staticmethod
    def footer_from(response):
        html = response.content.decode()
        footer_content = html.index('id="footer-3"')
        start = html.rfind("<footer", 0, footer_content)
        end = html.index("</footer>", footer_content) + len("</footer>")
        return html[start:end]

    def test_footer_is_shared_with_dynamic_details_and_store_links(self):
        self.storefront.store_slogan = "Fresh groceries for your family."
        self.storefront.store_address = "17 Example Road\nLahore"
        self.storefront.store_phone = "+92 (300) 123-4567"
        self.storefront.facebook_url = "https://social.example/facebook"
        self.storefront.save()
        product = create_product(
            name="Footer product",
            category=Category.objects.create(name="Footer category"),
        )

        category_ids = {product.category_id}
        for index in range(7):
            category_ids.add(Category.objects.create(name=f"Footer link {index}").pk)
        hidden = Category.objects.create(name="Hidden footer category", is_active=False)

        footers = []
        for url in (
            reverse("home"),
            reverse("shop"),
            reverse("category-list"),
            reverse("product-list"),
            reverse("product-detail", args=[product.pk]),
            reverse("legal-page", args=["privacy-policy"]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                footer = self.footer_from(response)
                self.assertIn("Fresh groceries for your family.", footer)
                self.assertIn("17 Example Road", footer)
                quick_links = footer.split('id="menu-quick-links"', 1)[1].split("</ul>", 1)[0]
                self.assertEqual(quick_links.count('href="/shop/?category='), 6)
                self.assertEqual(
                    sum(f'href="/shop/?category={pk}"' in quick_links for pk in category_ids), 6
                )
                self.assertNotIn(f'href="/shop/?category={hidden.pk}"', quick_links)
                self.assertIn('href="tel:+923001234567"', footer)
                self.assertIn(
                    'class="icon-zilly-location" aria-hidden="true"></i>\n'
                    "                    <span>17 Example Road",
                    footer,
                )
                self.assertLess(footer.index("17 Example Road"), footer.index("tel:+923001234567"))
                self.assertIn(self.storefront.facebook_url, footer)
                self.assertNotIn("<form", footer)
                self.assertNotIn("<a href=", footer)
                self.assertIn('<a data-live-shop rel="privacy-policy"', footer)
                for obsolete_url in ("/cart/", "/my-orders/", "/my-account/"):
                    self.assertNotIn(f'href="{obsolete_url}"', footer)
                self.assertIn("Quick Links", footer)
                self.assertEqual(footer.count('class="footer-item col-xl col-md-6"'), 4)
                self.assertEqual(footer.count('class="footer-item col-xl col-12"'), 1)
                _, policies = footer.split(">Privacy Policy</h3>", 1)
                policies, newsletter = policies.split(">Sign Up Newsletter</h3>", 1)
                for slug in ("delivery-terms", "returns-and-exchanges"):
                    self.assertEqual(footer.count(reverse("legal-page", args=[slug])), 1)
                    self.assertIn(reverse("legal-page", args=[slug]), policies)
                for link in (
                    reverse("checkout"),
                    reverse("checkout") + "#checkout-summary-title",
                    reverse("track-order"),
                ):
                    self.assertIn(f'href="{link}"', footer)
                self.assertNotIn("Compare", footer)
                self.assertNotIn("Wishlist", footer)
                for icon in (
                    "fa-facebook-f",
                    "fa-x-twitter",
                    "fa-pinterest-p",
                    "fa-instagram",
                    "fa-tiktok",
                ):
                    self.assertIn(icon, footer)
                self.assertIn('aria-label="TikTok unavailable"', footer)
                self.assertIn('href="/account/orders/">My Orders</a>', footer)
                self.assertIn('href="/account/">My account</a>', footer)
                self.assertIn('aria-label="Email address" disabled', newsletter)
                self.assertIn('aria-label="Subscribe to the newsletter" disabled', newsletter)
                self.assertNotIn("payment-logo", footer)
                self.assertIn("shera-store-logo", footer)
                self.assertIn('src="/static/catalog/shera-store-logo.png"', footer)
                self.assertNotIn("brand_01.png", footer)
                self.assertIn("storefront-footer-green", footer)
                footers.append(footer)
        self.assertTrue(all(footer == footers[0] for footer in footers[1:]))
        checkout = self.client.get(reverse("checkout"))
        self.assertContains(checkout, 'id="checkout-summary-title"')
        self.assertContains(checkout, 'id="masthead"')
        self.assertNotContains(checkout, 'id="footer-3"')
        self.assertNotContains(checkout, "storefront-footer-green")
        self.assertRedirects(self.client.get(reverse("deals")), reverse("shop") + "?deals=1")

    @override_settings(
        CUSTOMER_ACCOUNT_ORIGIN="https://testserver",
        EMAIL_HOST="smtp.example.test",
        DEFAULT_FROM_EMAIL="help@example.test",
    )
    def test_guest_can_open_order_tracking_from_the_footer(self):
        url = reverse("track-order")
        footer = self.footer_from(self.client.get(reverse("home")))
        accounts = footer.split('id="menu-accoutns"', 1)[1].split("</ul>", 1)[0]
        self.assertIn(f'href="{url}">Track My Order</a>', accounts)
        response = self.client.get(url, secure=True)
        self.assertContains(response, "<h1>Track My Order</h1>")
        self.assertContains(response, "Track order")

    def test_policy_formatting_and_store_details_are_shown_to_customers(self):
        self.storefront.store_phone = "042 1234567"
        self.storefront.terms_of_use = (
            "# Terms of Use\n\n**Last updated:** [Date]\n\nWelcome to [Store Name].\n\n"
            "## 1. Rules\nAgree not to:\n\n- Cheat <b>us</b>.\n- Spam.\n\n"
            "**Email:** [Support Email]\n\n**Phone:** [Contact Number]"
        )
        self.storefront.save()
        response = self.client.get(reverse("legal-page", args=["terms-of-use"]))
        for html in (
            "<p>Welcome to Shera Store.</p><h2>1. Rules</h2><p>Agree not to:</p>",
            "<ul><li>Cheat &lt;b&gt;us&lt;/b&gt;.</li><li>Spam.</li></ul>",
            "<p><strong>Phone:</strong> 042 1234567</p>",
            f"<strong>Last updated:</strong> {self.storefront.updated_at.day} ",
        ):
            self.assertContains(response, html)
        for leftover in ("# Terms", "**", "[Store Name]", "[Date]", "Email:</strong>"):
            self.assertNotContains(response, leftover)

    def test_all_policy_pages_render_admin_content_as_escaped_plain_text(self):
        policy_fields = {
            "returns_and_exchanges": ("returns-and-exchanges", "Returns & Exchanges"),
            "payment_terms": ("payment-terms", "Payment Terms"),
            "delivery_terms": ("delivery-terms", "Delivery Terms"),
            "payment_and_pricing": ("payment-and-pricing", "Payment & Pricing"),
            "terms_of_use": ("terms-of-use", "Terms of Use"),
            "privacy_policy": ("privacy-policy", "Privacy Policy"),
        }
        for field, (slug, title) in policy_fields.items():
            with self.subTest(slug=slug):
                setattr(
                    self.storefront,
                    field,
                    "<script>alert(1)</script>\nPublished policy text",
                )
                self.storefront.save()
                response = self.client.get(reverse("legal-page", args=[slug]))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, title.replace("&", "&amp;"))
                self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
                self.assertContains(response, "Published policy text")
                self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertEqual(self.client.get(reverse("legal-page", args=["unknown"])).status_code, 404)

    def test_admin_can_update_storefront_details_and_policies(self):
        owner = get_user_model().objects.create_superuser(
            "storefront-owner", password="Synthetic-Storefront-1!"
        )
        self.client.force_login(owner)
        settings_url = reverse("admin:catalog_storefrontsettings_change", args=[1])
        overview = self.client.get(reverse("admin:settings"))
        self.assertContains(overview, "Storefront details &amp; policies")
        self.assertContains(overview, f'<a class="settings-row" href="{settings_url}">')
        catalog = self.client.get(reverse("admin:app_list", args=["catalog"]))
        self.assertNotContains(catalog, 'class="model-storefrontsettings"')
        self.assertNotContains(catalog, f'href="{settings_url}"')
        editor = self.client.get(settings_url)
        self.assertContains(editor, 'href="/admin/settings/" aria-current="location"')
        for index in range(1, 5):
            self.assertContains(editor, f'href="#storefront-section-{index}"')
            self.assertContains(editor, f'<details id="storefront-section-{index}"')
        self.assertContains(editor, "Orders and delivery policies")
        self.assertContains(editor, "Privacy and terms of use")
        maps_url = "https://maps.app.goo.gl/ExampleStore"

        response = self.client.post(
            settings_url,
            {
                "store_slogan": "Groceries for every day.",
                "store_address": "Updated store address",
                "google_maps_url": maps_url,
                "store_phone": "+92 300 555 0101",
                "facebook_url": "",
                "instagram_url": "",
                "x_url": "",
                "pinterest_url": "",
                "tiktok_url": "",
                "returns_and_exchanges": "Updated returns policy",
                "payment_terms": "",
                "delivery_terms": "",
                "payment_and_pricing": "",
                "terms_of_use": "",
                "privacy_policy": "",
                "_save": "Save",
            },
        )
        self.assertRedirects(response, reverse("admin:settings"))
        self.storefront.refresh_from_db()
        self.assertEqual(self.storefront.store_slogan, "Groceries for every day.")
        self.assertEqual(self.storefront.store_address, "Updated store address")
        self.assertEqual(self.storefront.google_maps_url, maps_url)
        footer = self.footer_from(self.client.get(reverse("home")))
        self.assertIn(
            f'href="{maps_url}" target="_blank" rel="noopener noreferrer">'
            "Updated store address</a>",
            footer,
        )
        self.assertNotIn("<strong>Location</strong>", footer)
        invalid = self.client.post(
            settings_url, {"google_maps_url": "https://example.com/maps", "_save": "Save"}
        )
        self.assertEqual(
            invalid.context["adminform"].form.errors["google_maps_url"],
            ["Enter an HTTPS Google Maps link."],
        )
        self.storefront.refresh_from_db()
        self.assertEqual(self.storefront.google_maps_url, maps_url)
        self.assertEqual(self.storefront.returns_and_exchanges, "Updated returns policy")
