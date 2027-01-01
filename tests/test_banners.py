from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from access.models import Role, WorkerProfile
from catalog.banner_forms import BannerForm
from catalog.banner_placements import CATEGORY_RAIL, PLACEMENTS
from catalog.banners import resolve_banners
from catalog.models import Banner, Category, HomepageNews
from catalog.views import storefront_categories
from tests.catalog_fixtures import create_product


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

    def test_settings_overview_and_announcement_controls_respect_permissions(self):
        overview = reverse("admin:settings")
        listing = reverse("admin:catalog_homepagenews_changelist")
        self.admin.set_password("settings-test-password")
        self.admin.save(update_fields=["password"])
        self.client.force_login(self.admin)
        for route in ("password_change", "order-settings", "catalog_banner_changelist"):
            self.assertContains(self.client.get(overview), reverse(f"admin:{route}"))
        self.assertContains(self.client.get(overview), listing)

        item = HomepageNews.objects.create(text="Delivery update")
        HomepageNews.objects.create(text="Welcome offer", is_active=False)
        status = reverse("admin:catalog_homepagenews_status", args=[item.pk])
        self.assertEqual(self.client.get(status).status_code, 405)
        self.assertEqual(self.client.post(status, {"active": "invalid"}).status_code, 400)
        self.assertRedirects(self.client.post(status, {"active": "0"}), listing)
        self.assertNotContains(self.client.get(reverse("home")), "Delivery update")
        filtered = self.client.get(listing, {"q": "Delivery", "is_active__exact": "0"})
        self.assertContains(filtered, "Delivery update")
        self.assertNotContains(filtered, "Welcome offer")
        self.assertContains(filtered, "Clear all")

        reader = get_user_model().objects.create_user("announcement-reader", is_staff=True)
        role = Role.objects.create(name="Announcement reader")
        role.permissions.add(Permission.objects.get(codename="view_homepagenews"))
        WorkerProfile.objects.create(user=reader, role=role)
        self.client.force_login(reader)
        settings_page = self.client.get(overview)
        self.assertContains(settings_page, listing)
        self.assertNotContains(settings_page, "Store operations")
        password_url = reverse("admin:password_change")
        self.assertNotContains(settings_page, f'href="{password_url}"')
        self.assertContains(settings_page, "Your sign-in provider manages your password.")
        self.assertNotContains(self.client.get(listing), 'role="switch"')
        self.assertEqual(self.client.post(status, {"active": "1"}).status_code, 403)
        visibility = reverse("admin:catalog_homepagenews_visibility")
        self.assertEqual(self.client.post(visibility, {"enabled": "0"}).status_code, 403)

    def test_admin_can_manage_homepage_news_and_pause_the_section(self):
        listing = reverse("admin:catalog_homepagenews_changelist")
        self.assertContains(
            self.client.get(listing), '<h1>Announcements <span class="list-count">0</span></h1>'
        )
        self.assertContains(self.client.get(listing), "Add first announcement")
        response = self.client.post(
            reverse("admin:catalog_homepagenews_add"),
            {"text": "New delivery hours", "display_order": 0, "is_active": "on", "_save": "Save"},
        )
        self.assertRedirects(response, listing)
        self.assertContains(self.client.get(reverse("home")), "New delivery hours")
        item = HomepageNews.objects.get()
        edit = reverse("admin:catalog_homepagenews_change", args=[item.pk])
        delete = reverse("admin:catalog_homepagenews_delete", args=[item.pk])
        self.assertContains(self.client.get(listing), edit)
        self.assertContains(self.client.get(listing), delete)
        self.assertRedirects(
            self.client.post(
                edit,
                {"text": "Updated delivery hours", "display_order": 2, "_save": "Save"},
            ),
            listing,
        )
        self.assertNotContains(self.client.get(reverse("home")), "Updated delivery hours")
        self.assertRedirects(
            self.client.post(
                edit,
                {
                    "text": "Updated delivery hours",
                    "display_order": 2,
                    "is_active": "on",
                    "_save": "Save",
                },
            ),
            listing,
        )
        visibility = reverse("admin:catalog_homepagenews_visibility")
        self.assertEqual(self.client.get(visibility).status_code, 405)
        self.assertEqual(self.client.post(visibility, {"enabled": "invalid"}).status_code, 400)
        self.assertRedirects(self.client.post(visibility, {"enabled": "0"}), listing)
        self.assertNotContains(self.client.get(reverse("home")), 'aria-label="Store announcements"')
        self.assertContains(self.client.get(listing), "Enable announcements")
        self.assertRedirects(self.client.post(visibility, {"enabled": "1"}), listing)
        self.assertContains(self.client.get(reverse("home")), "Updated delivery hours")
        self.assertEqual(self.client.get(delete).status_code, 200)
        self.assertTrue(HomepageNews.objects.filter(pk=item.pk).exists())
        self.assertRedirects(self.client.post(delete, {"post": "yes"}), listing)
        self.assertNotContains(self.client.get(reverse("home")), "Updated delivery hours")

    def test_create_banner_and_find_placement(self):
        category = Category.objects.create(name="Pantry")
        placement = self.client.get(reverse("admin:catalog_banner_placements"))
        self.assertContains(placement, "Pantry")
        for page in (placement, self.client.get(reverse("admin:catalog_banner_add"))):
            self.assertNotContains(page, "Deal of the Week left")
            self.assertNotContains(page, "Deal of the Week right")
        add = reverse("admin:catalog_banner_add")
        prefilled = self.client.get(
            add, {"placement": CATEGORY_RAIL, "placement_category": category.pk}
        )
        self.assertContains(prefilled, f'<option value="{category.pk}" selected>Pantry</option>')
        category_lookup = reverse("admin:catalog_banner_lookup", args=["placement_category"])
        self.assertContains(prefilled, f'data-banner-lookup="{category_lookup}"')
        self.assertContains(prefilled, 'name="desktop_image"', count=1)
        self.assertContains(prefilled, 'name="mobile_image"', count=1)
        self.assertContains(prefilled, 'name="target_mode" value="filtered"')
        self.assertContains(prefilled, 'name="_continue"')
        self.assertNotContains(
            prefilled, 'class="retail-button danger banner-editor-delete-action"'
        )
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
        editor = self.client.get(reverse("admin:catalog_banner_change", args=[banner.pk]))
        actions = editor.content.decode().split('class="banner-editor-save-actions">', 1)[1]
        actions = actions.split("</div>", 1)[0]
        delete_url = reverse("admin:catalog_banner_delete", args=[banner.pk])
        self.assertIn(f'href="{delete_url}"', actions)
        self.assertIn('name="_save"', actions)
        self.assertEqual(self.client.get(delete_url).status_code, 200)
        self.assertTrue(Banner.objects.filter(pk=banner.pk).exists())
        preview_url = reverse("admin:catalog_banner_preview", args=[banner.pk, "desktop"])
        preview = self.client.get(preview_url)
        self.assertEqual(preview.headers["Content-Type"], "image/png")
        self.assertTrue(b"".join(preview.streaming_content).startswith(b"\x89PNG"))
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

    def test_banner_list_distinguishes_empty_and_filtered_results(self):
        url = reverse("admin:catalog_banner_changelist")
        self.assertContains(self.client.get(url), "Create first banner")
        active = create_banner(name="Summer savings", is_active=True)
        create_banner(name="Archived holiday", archived_at=timezone.now())
        response = self.client.get(url, {"q": "", "placement__exact": "", "is_active__exact": "1"})
        self.assertEqual(list(response.context["cl"].result_list), [active])
        self.assertContains(response, 'class="list-count">1</span>')
        self.assertContains(response, 'value="1" selected')
        no_results = self.client.get(url, {"q": "Missing promotion"})
        self.assertContains(no_results, "No matching banners")
        self.assertNotContains(no_results, "Create first banner")

    def test_banners_are_in_the_marketing_menu_and_settings(self):
        banner_list = reverse("admin:catalog_banner_changelist")
        response = self.client.get(banner_list)
        sidebar = (
            response.content.decode().split('<aside id="nav-sidebar"', 1)[1].split("</aside>")[0]
        )
        self.assertIn('data-nav-group="marketing" open data-nav-current', sidebar)
        self.assertIn(f'href="{banner_list}" aria-current="page"', sidebar)
        self.assertNotIn('href="/admin/settings/" aria-current', sidebar)
        overview = self.client.get(reverse("admin:settings"))
        self.assertContains(overview, f'<a class="settings-row" href="{banner_list}">')

    def test_placement_directory_links_keep_category_scope_and_prefill_add(self):
        pantry = Category.objects.create(name="Pantry")
        other = Category.objects.create(name="Household")
        banner = create_banner(
            name="Pantry promotion", placement=CATEGORY_RAIL, placement_category=pantry
        )
        create_banner(name="Household promotion", placement=CATEGORY_RAIL, placement_category=other)
        directory = reverse("admin:catalog_banner_placements")
        response = self.client.get(directory, {"q": "pantry"})
        self.assertEqual(response.context["fixed_placements"], [])
        (card,) = response.context["category_placements"]
        self.assertEqual(card["count"], 1)
        self.assertEqual(card["label"], "Pantry")
        scoped_list = self.client.get(card["list_url"])
        self.assertEqual(list(scoped_list.context["cl"].result_list), [banner])
        self.assertContains(scoped_list, 'aria-label="Remove Category: Pantry"')
        self.assertEqual(scoped_list.context["banner_add_url"], card["add_url"])
        self.assertContains(self.client.get(directory, {"q": "Missing"}), "No matching placements")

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

    def test_public_artwork_requires_current_version_and_publication(self):
        banner = create_banner(desktop_image=artwork(), is_active=True)
        version = banner.desktop_image.name.rsplit("/", 1)[-1].split(".", 1)[0]
        url = reverse("banner-artwork", args=[banner.pk, "desktop", version])
        self.client.logout()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))
        self.assertEqual(
            self.client.get(
                reverse("banner-artwork", args=[banner.pk, "desktop", "old-version"])
            ).status_code,
            404,
        )
        Banner.objects.filter(pk=banner.pk).update(is_active=False)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_archive_and_restore_preserve_default_without_republishing(self):
        banner = create_banner(is_default=True, is_active=True)
        url = reverse("admin:catalog_banner_changelist")
        for action in ("archive", "restore"):
            response = self.client.post(
                url, {"action": action, "index": 0, "_selected_action": [banner.pk]}
            )
            self.assertEqual(response.status_code, 302)
            banner.refresh_from_db()
            self.assertTrue(banner.is_default)
            self.assertFalse(banner.is_active)
            self.assertEqual(banner.archived_at is not None, action == "archive")


class BannerResolutionTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Pantry")
        self.product = create_product(
            name="Rice", category=self.category, unit="each", regular_price="500.00", stock=0
        )
        self.now = timezone.now()

    def test_precedence_windows_and_return_to_eligibility(self):
        key = "home.hero.side.top"
        create_banner(is_default=True, is_active=True, alt_text="Fallback artwork")
        create_banner(
            is_active=True,
            priority=10,
            publication=Banner.Publication.SCHEDULED,
            starts_at=self.now,
            ends_at=self.now + timedelta(hours=1),
            target_mode=Banner.Targeting.FILTERED,
            target_ids={"product": [self.product.pk]},
            alt_text="Targeted artwork",
        )
        create_banner(is_active=True, priority=10, alt_text="Later tie")
        self.assertEqual(
            resolve_banners(storefront_categories(), now=self.now)[key][0]["alt"],
            "Targeted artwork",
        )
        later = self.now + timedelta(hours=1)
        self.assertEqual(
            resolve_banners(storefront_categories(), now=later)[key][0]["alt"], "Later tie"
        )
        Banner.objects.filter(alt_text="Later tie").update(is_active=False)
        self.product.is_active = False
        self.product.save()
        self.assertNotIn(key, resolve_banners(storefront_categories(), now=self.now))
        create_product(name="Flour", category=self.category, unit="each", regular_price="200.00")
        self.assertEqual(
            resolve_banners(storefront_categories(), now=self.now)[key][0]["alt"],
            "Fallback artwork",
        )
        self.product.is_active = True
        self.product.save()
        self.assertEqual(
            resolve_banners(storefront_categories(), now=self.now)[key][0]["alt"],
            "Targeted artwork",
        )

    def test_carousel_orders_slides_and_batches_shared_target(self):
        key = "home.hero.carousel"
        for index in range(20):
            create_banner(
                placement=key,
                is_active=True,
                display_order=20 - index,
                alt_text=f"Promo {index}",
                target_mode=Banner.Targeting.FILTERED,
                target_ids={"category": [self.category.pk]},
            )
        categories = storefront_categories()
        with self.assertNumQueries(2):
            slides = resolve_banners(categories)[key]
        self.assertEqual(len(slides), 20)
        self.assertEqual(slides[0]["alt"], "Promo 19")
        self.assertEqual(slides[0]["href"], f"/shop/?category={self.category.pk}")

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_home_carousel_includes_eligible_default_in_slide_order(self):
        for order, alt, active, default in (
            (2, "Default hero slide", True, True),
            (1, "First hero slide", True, False),
            (0, "Inactive hero slide", False, False),
            (3, "Last hero slide", True, False),
        ):
            create_banner(
                placement="home.hero.carousel",
                display_order=order,
                alt_text=alt,
                is_active=active,
                is_default=default,
            )

        response = self.client.get(reverse("home"))
        html = response.content.decode()
        first = html.index('alt="First hero slide"')
        default = html.index('alt="Default hero slide"')
        last = html.index('alt="Last hero slide"')
        self.assertLess(first, default)
        self.assertLess(default, last)
        self.assertContains(response, 'aria-label="Next promotion"')
        self.assertNotContains(response, "Inactive hero slide")

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_home_renders_configured_fixed_placements_and_filtered_links(self):
        for index, key in enumerate(PLACEMENTS.keys() - {CATEGORY_RAIL}):
            create_banner(
                placement=key,
                is_active=True,
                alt_text=f"Managed artwork {index}",
                mobile_image="banners/mobile.png",
                target_mode=Banner.Targeting.FILTERED,
                target_ids={"product": [self.product.pk]},
            )
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        # Both weekly slots hide without deals.
        self.assertContains(response, f'href="/shop/?product={self.product.pk}"', count=9)
        self.assertContains(response, 'media="(max-width: 767px)"')
        self.assertNotContains(response, "15% discount on your first purchase")
        self.assertNotContains(response, "banner_box10.jpg")
        self.assertEqual(
            list(
                self.client.get(reverse("shop"), {"product": self.product.pk}).context["page_obj"]
            ),
            [self.product],
        )

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_promotional_row_appears_between_weekly_deals_and_on_sale(self):
        from catalog.models import Deal

        Deal.objects.create(name="Weekly pack", slug="weekly-pack", fixed_price=1)
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, 'data-id="15681d7"')

        create_banner(
            placement="home.promotions.left", is_active=True, alt_text="Cooking promotion"
        )
        create_banner(placement="home.promotions.center", is_active=True, alt_text="Rice promotion")
        response = self.client.get(reverse("home"))
        html = response.content.decode()
        weekly = html.index('id="deal-of-the-week"')
        cooking = html.index('alt="Cooking promotion"')
        rice = html.index('alt="Rice promotion"')
        sale = html.index('data-id="6acfb28"')
        self.assertLess(weekly, cooking)
        self.assertLess(cooking, rice)
        self.assertLess(rice, sale)
        self.assertNotContains(response, 'class="retail-promo-right"')
        self.assertNotContains(response, 'data-id="84065ce"')

        create_banner(
            placement="home.presale.strip", is_active=True, alt_text="Sale strip promotion"
        )
        html = self.client.get(reverse("home")).content.decode()
        strip = html.index('alt="Sale strip promotion"')
        self.assertLess(html.index('alt="Rice promotion"'), strip)
        self.assertLess(strip, html.index('data-id="6acfb28"'))

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_category_fragments_render_only_their_own_optional_banner(self):
        other = Category.objects.create(name="Household")
        create_product(name="Cleaner", category=other, unit="each", regular_price="200.00")
        empty_url = reverse("homepage-category-section", args=[other.pk])
        self.assertNotContains(self.client.get(empty_url), "retail-banner-category")
        for category in (self.category, other):
            create_banner(
                placement=CATEGORY_RAIL,
                placement_category=category,
                is_active=True,
                mobile_image="banners/mobile.png",
                alt_text=f"{category.name} rail",
            )
        home = self.client.get(reverse("home"))
        self.assertNotContains(home, "Pantry rail")
        self.assertNotContains(home, "Household rail")
        url = reverse("homepage-category-section", args=[self.category.pk])
        section = self.client.get(url)
        self.assertContains(section, "Pantry rail")
        self.assertNotContains(section, "Household rail")
        self.assertContains(section, 'media="(max-width: 767px)"')
        html = section.content.decode()
        self.assertLess(html.index('alt="Pantry rail"'), html.index('class="entry-title"'))
        self.assertTrue(section.content.startswith(b'<section class="homepage-category-section"'))
        self.category.position = 99
        self.category.save()
        home = self.client.get(reverse("home"))
        self.assertEqual(home.context["homepage_category_section_urls"][-1], url)
        self.assertContains(self.client.get(url), "Pantry rail")
        self.category.is_active = False
        self.category.save()
        self.assertEqual(self.client.get(url).status_code, 404)

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_homepage_news_is_hidden_when_empty_and_only_shows_active_items_in_order(self):
        url = reverse("home")
        self.assertNotContains(self.client.get(url), 'aria-label="Store announcements"')
        HomepageNews.objects.create(text="Second announcement", display_order=10)
        HomepageNews.objects.create(text="Unpublished announcement", is_active=False)
        HomepageNews.objects.create(text="First announcement <summer>")
        response = self.client.get(url)
        self.assertNotContains(response, "<h2>News</h2>")
        self.assertNotContains(response, "Unpublished announcement")
        html = response.content.decode()
        self.assertLess(
            html.index("First announcement &lt;summer&gt;"), html.index("Second announcement")
        )
