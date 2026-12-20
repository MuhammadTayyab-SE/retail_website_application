from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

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
