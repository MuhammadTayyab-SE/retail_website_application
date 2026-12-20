from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from catalog.banner_forms import BannerForm
from catalog.banner_placements import CATEGORY_RAIL
from catalog.models import Banner, Category


def create_banner(**fields):
    values = {
        "name": "Weekly promotion",
        "placement": "home.hero.side.top",
        "desktop_image": "banners/desktop.png",
        "alt_text": "Weekly promotion artwork",
    }
    return Banner.objects.create(**(values | fields))


class BannerModelTests(TestCase):
    def test_group_defaults_and_windows_are_validated(self):
        default = create_banner(is_default=True)
        with self.assertRaises(ValidationError):
            create_banner(is_default=True)
        create_banner(placement="home.hero.side.bottom", is_default=True)
        with self.assertRaises(ValidationError):
            create_banner(starts_at=timezone.now(), ends_at=timezone.now() - timedelta(hours=1))
        duplicate = default.copy_inactive()
        self.assertEqual(duplicate.desktop_image.name, default.desktop_image.name)
        self.assertFalse(duplicate.is_active)
        self.assertFalse(duplicate.is_default)

    def test_category_associations_survive_reorder_and_retire_on_deletion(self):
        root = Category.objects.create(name="Pantry")
        create_banner(placement=CATEGORY_RAIL, placement_category=root, is_default=True)
        with self.assertRaises(ValidationError):
            create_banner(placement=CATEGORY_RAIL, placement_category=root, is_default=True)
        root.position = 27
        root.save()
        banner = Banner.objects.get()
        self.assertEqual(banner.placement_category_id, root.pk)
        root.delete()
        banner.refresh_from_db()
        self.assertIsNone(banner.placement_category_id)
        self.assertEqual(banner.placement, CATEGORY_RAIL)

    def test_cleanup_preserves_shared_images_until_the_last_reference(self):
        original = create_banner()
        duplicate = original.copy_inactive()
        storage = Banner._meta.get_field("desktop_image").storage
        from unittest.mock import patch

        with patch.object(storage, "delete") as delete:
            with self.captureOnCommitCallbacks(execute=True):
                original.delete()
            delete.assert_not_called()
            with self.captureOnCommitCallbacks(execute=True):
                duplicate.delete()
            delete.assert_called_once_with("banners/desktop.png")


def artwork():
    buffer = BytesIO()
    Image.new("RGB", (25, 25), "green").save(buffer, format="PNG")
    return SimpleUploadedFile("promo.png", buffer.getvalue(), content_type="image/png")


@override_settings(ALLOWED_HOSTS=["testserver"])
class BannerAdminTests(TestCase):
    def setUp(self):
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.media.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.admin = get_user_model().objects.create_superuser("banner-admin")
        self.client.force_login(self.admin)

    def test_create_banner_and_find_placement(self):
        category = Category.objects.create(name="Pantry")
        placement = self.client.get(reverse("admin:catalog_banner_placements"))
        self.assertContains(placement, "Pantry")
        add = reverse("admin:catalog_banner_add")
        prefilled = self.client.get(
            add, {"placement": CATEGORY_RAIL, "placement_category": category.pk}
        )
        self.assertContains(prefilled, f'<option value="{category.pk}" selected>Pantry</option>')
        response = self.client.post(
            add,
            {
                "name": "Pantry promotion",
                "placement": CATEGORY_RAIL,
                "placement_category": category.pk,
                "alt_text": "Pantry promotion",
                "desktop_image": artwork(),
                "target_mode": "filtered",
                "category": [category.pk],
                "publication": "manual",
                "priority": 0,
                "display_order": 0,
                "_save": "Save",
            },
        )
        self.assertEqual(
            response.status_code,
            302,
            response.context and response.context["adminform"].form.errors,
        )
        banner = Banner.objects.get()
        self.assertEqual(banner.target_ids, {"category": [category.pk]})
        preview_url = reverse("admin:catalog_banner_preview", args=[banner.pk, "desktop"])
        self.assertEqual(self.client.get(preview_url).headers["Content-Type"], "image/png")
        self.assertEqual(
            self.client.get(reverse("admin:catalog_banner_changelist")).status_code, 200
        )

    def test_lookup_is_searchable_and_staff_only(self):
        category = Category.objects.create(name="Beverages")
        url = reverse("admin:catalog_banner_lookup", args=["category"])
        self.assertEqual(
            self.client.get(url, {"q": "bever"}).json()["results"],
            [{"id": category.pk, "text": "Beverages"}],
        )
        self.assertEqual(self.client.post(url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_artwork_crops_are_independent_and_moves_require_review(self):
        banner = create_banner()
        data = {
            "name": banner.name,
            "placement": "home.promotions.left",
            "alt_text": banner.alt_text,
            "target_mode": "all",
            "publication": "manual",
            "priority": 0,
            "display_order": 0,
            "desktop_crop": '{"x":25,"y":35,"zoom":130}',
            "mobile_crop": '{"x":80,"zoom":115}',
        }
        form = BannerForm(data, instance=banner, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn("review_crop", form.errors)
        form = BannerForm(
            data | {"review_crop": "on"},
            {"mobile_image": artwork()},
            instance=Banner.objects.get(pk=banner.pk),
            user=self.admin,
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved = form.save()
        self.assertEqual(saved.desktop_crop, {"x": 25, "y": 35, "zoom": 130})
        self.assertEqual(saved.mobile_crop, {"x": 80, "zoom": 115})
        invalid = BannerForm(data | {"desktop_crop": '{"x":101}'}, instance=saved, user=self.admin)
        self.assertFalse(invalid.is_valid())
        self.assertIn("desktop_crop", invalid.errors)
