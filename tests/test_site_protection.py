import tempfile
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from access.customer_auth import visitor_address
from access.models import AuditEvent
from catalog.image_files import small_copy_name
from catalog.models import Brand, Category
from tests.catalog_fixtures import create_product

PASSWORD = "Synthetic-password-129!"


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class SiteProtectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser("owner", password=PASSWORD)
        cls.category = Category.objects.create(name="Pantry")
        cls.product = create_product(
            name="Milk", category=cls.category, sku="MILK-1", unit="each", stock=5
        )

    def admin_sign_in(self, password, address="10.0.0.1"):
        return self.client.post(
            reverse("admin:login"),
            {"username": "owner", "password": password},
            REMOTE_ADDR=address,
        )

    def test_admin_sign_in_stops_repeated_guesses_from_one_visitor_only(self):
        for _ in range(8):
            self.assertContains(self.admin_sign_in("Incorrect"), "Please enter the correct")
        self.assertContains(self.admin_sign_in(PASSWORD), "Too many sign-in attempts")
        self.assertEqual(self.admin_sign_in(PASSWORD, address="10.0.0.2").status_code, 302)

    def test_correct_passwords_never_reach_the_limit(self):
        for _ in range(12):
            self.assertEqual(self.admin_sign_in(PASSWORD).status_code, 302)
            self.client.logout()

    def test_visitor_address_trusts_only_the_proxys_own_entry(self):
        request = RequestFactory().get(
            "/", headers={"x-forwarded-for": "1.1.1.1, 203.0.113.9"}, REMOTE_ADDR="10.0.0.1"
        )
        with override_settings(BEHIND_HTTPS_PROXY=False):
            self.assertEqual(visitor_address(request), "10.0.0.1")
        with override_settings(BEHIND_HTTPS_PROXY=True):
            self.assertEqual(visitor_address(request), "203.0.113.9")

    def test_only_signed_in_admin_page_views_are_recorded(self):
        self.client.get(reverse("admin:index"))
        self.client.get(reverse("admin:login"))
        self.assertFalse(AuditEvent.objects.exists())
        self.client.force_login(self.owner)
        self.client.get(reverse("admin:index"))
        self.assertTrue(AuditEvent.objects.filter(actor_id=self.owner.pk).exists())

    def test_search_with_a_null_character_does_not_crash(self):
        self.client.force_login(self.owner)
        for name in (
            "home",
            "shop",
            "track-order",
            "catalog-view",
            "admin:settings",
            "admin:catalog_product_changelist",
            "admin:catalog_banner_changelist",
            "admin:catalog_stock_overview",
            "admin:catalog_stock_histories",
            "admin:orders",
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name) + "?q=mil%00k", secure=True)
                self.assertEqual(response.status_code, 200)

    def test_product_page_list_is_split_into_pages(self):
        for number in range(30):
            create_product(
                name=f"Item {number:02}", category=self.category, sku=f"I-{number}", unit="each"
            )
        first = self.client.get(reverse("product-list"))
        self.assertLess(len(first.context["products"]), 31)
        last = self.client.get(reverse("product-list"), {"page": "99"})
        names = {item.name for item in first.context["products"]}
        self.assertTrue(names.isdisjoint(item.name for item in last.context["products"]))

    def test_sitemap_lists_visible_products_and_robots_hides_private_pages(self):
        hidden = create_product(
            name="Hidden", category=self.category, sku="H-1", unit="each", is_active=False
        )
        sitemap = self.client.get("/sitemap.xml")
        self.assertContains(sitemap, reverse("product-detail", args=[self.product.pk]))
        self.assertNotContains(sitemap, reverse("product-detail", args=[hidden.pk]))
        robots = self.client.get("/robots.txt")
        self.assertContains(robots, "Disallow: /admin/")
        self.assertContains(robots, "Sitemap: http://testserver/sitemap.xml")

    def test_server_error_page_works_without_the_database(self):
        with self.assertNumQueries(0):
            page = render_to_string("500.html")
        self.assertIn(reverse("shop"), page)

    def test_large_picture_is_sent_small_and_its_copy_goes_with_it(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            upload = BytesIO()
            exif = Image.Exif()
            exif[0x0112] = 6  # taken with the camera turned
            Image.new("RGB", (2000, 1000), "green").save(upload, "JPEG", exif=exif)
            brand = Brand.objects.create(
                name="Orchard", logo=SimpleUploadedFile("logo.jpg", upload.getvalue())
            )
            response = self.client.get(reverse("public-brand-logo", args=[brand.pk]))
            shown = Image.open(BytesIO(b"".join(response.streaming_content)))
            self.assertEqual((shown.format, shown.size), ("WEBP", (400, 800)))

            storage, name = brand.logo.storage, brand.logo.name
            self.assertTrue(storage.exists(small_copy_name(name)))
            with self.captureOnCommitCallbacks(execute=True):
                brand.delete()
            self.assertFalse(storage.exists(name))
            self.assertFalse(storage.exists(small_copy_name(name)))

    def test_damaged_picture_is_sent_as_uploaded(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            brand = Brand.objects.create(name="Damaged")
            name = brand.logo.storage.save("brands/bad.png", BytesIO(b"not a picture"))
            Brand.objects.filter(pk=brand.pk).update(logo=name)
            response = self.client.get(reverse("public-brand-logo", args=[brand.pk]))
            self.assertEqual(response["Content-Type"], "image/png")
            self.assertEqual(b"".join(response.streaming_content), b"not a picture")
