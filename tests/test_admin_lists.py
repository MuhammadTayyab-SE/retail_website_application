from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from access.models import AuditEvent
from catalog.models import Brand, Category, HomepageNews
from checkout.models import Coupon

LIST_URLS = [
    "admin:catalog_parent_categories",
    "admin:catalog_category_changelist",
    "admin:catalog_product_changelist",
    "admin:catalog_brand_changelist",
    "admin:catalog_deal_changelist",
    "admin:catalog_banner_changelist",
    "admin:catalog_homepagenews_changelist",
    "admin:checkout_coupon_changelist",
    "admin:auth_user_changelist",
    "admin:access_role_changelist",
    "admin:access_customerprofile_changelist",
    "admin:access_auditevent_changelist",
    "admin:orders",
    "admin:catalog_stock_overview",
    "catalog-view",
]


@override_settings(ALLOWED_HOSTS=["testserver"])
class AdminListToolbarTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser("owner", password="Synthetic-123!")

    def setUp(self):
        self.client.force_login(self.owner)

    def chips(self, response):
        """Map each removable filter on the page to the query left after removing it."""
        chips = {}
        for part in response.content.decode().split('<a class="list-chip" href="')[1:]:
            url, rest = part.split('"', 1)
            label = rest.split('aria-label="Remove ', 1)[1].split('"', 1)[0]
            chips[label] = parse_qs(urlsplit(url.replace("&amp;", "&")).query)
        return chips

    def test_every_list_shares_one_toolbar_and_keeps_the_search_text(self):
        for name in LIST_URLS:
            with self.subTest(name=name):
                response = self.client.get(reverse(name), {"q": "zebra"})
                self.assertContains(response, 'role="search"', count=1)
                self.assertContains(response, 'class="list-search-button" type="submit"', count=1)
                self.assertContains(response, 'name="q" value="zebra"', count=1)
                self.assertContains(response, "admin/list-toolbar.js")
                self.assertEqual(self.chips(response), {"Search: zebra": {}})

    def test_blank_filters_mean_everything(self):
        Brand.objects.create(name="Brand A")
        HomepageNews.objects.create(text="News A")
        Coupon.objects.create(code="SAVE10", title="Save", discount_percent=10)
        for name in LIST_URLS[:8]:
            with self.subTest(name=name):
                url = reverse(name)
                response = self.client.get(url, {"q": "", "is_active__exact": ""}, follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.context["cl"].result_count,
                    self.client.get(url).context["cl"].result_count,
                )
                self.assertNotContains(response, 'class="list-active"')

    def test_removing_one_filter_keeps_the_others_and_the_sort_order(self):
        parent = Category.objects.create(name="Food", is_parent_category=True)
        Category.objects.create(name="Milk", parent=parent)
        response = self.client.get(
            reverse("admin:catalog_category_changelist"),
            {"q": "Milk", "is_active__exact": "1", "parent__id__exact": parent.pk, "o": "2"},
        )
        self.assertEqual(response.context["cl"].result_count, 1)
        self.assertContains(response, '<input type="hidden" name="o" value="2">', html=True)
        active, in_food = {"is_active__exact": ["1"]}, {"parent__id__exact": [str(parent.pk)]}
        self.assertEqual(
            self.chips(response),
            {
                "Status: Active": {"o": ["2"], **in_food, "q": ["Milk"]},
                "Parent category: Food": {"o": ["2"], **active, "q": ["Milk"]},
                "Search: Milk": {"o": ["2"], **active, **in_food},
            },
        )

    def test_anonymous_activity_filter_survives_removing_the_search(self):
        AuditEvent.objects.create(actor_name="", action="login", module="authentication")
        response = self.client.get(
            reverse("admin:access_auditevent_changelist"),
            {"actor_name": "__anonymous__", "q": "zebra"},
        )
        self.assertEqual(self.chips(response)["Search: zebra"], {"actor_name": ["__anonymous__"]})

    def test_search_text_is_escaped(self):
        response = self.client.get(
            reverse("admin:catalog_brand_changelist"), {"q": '"><script>alert(1)</script>'}
        )
        self.assertNotContains(response, "<script>alert(1)</script>")

    def test_brand_status_button_works_from_the_list(self):
        brand = Brand.objects.create(name="Brand A")
        url = reverse("admin:catalog_brand_deactivate", args=[brand.pk])
        self.assertContains(
            self.client.get(reverse("admin:catalog_brand_changelist")),
            f'formaction="{url}" formmethod="post"',
        )
        self.client.post(url)
        brand.refresh_from_db()
        self.assertFalse(brand.is_active)

    def test_deals_open_the_marketing_menu_group(self):
        response = self.client.get(reverse("admin:catalog_deal_changelist"))
        self.assertContains(response, 'data-nav-group="marketing" open data-nav-current')
        self.assertFalse(response.context["is_settings_workspace"])
        response = self.client.get(reverse("admin:deal-settings"))
        self.assertTrue(response.context["is_settings_workspace"])

    def test_summary_cards_filter_the_list_and_match_its_rows(self):
        Brand.objects.create(name="Brand A")
        Brand.objects.create(name="Brand B", is_active=False)
        Coupon.objects.create(code="SAVE10", title="Save", discount_percent=10)
        parent = Category.objects.create(name="Food", is_parent_category=True)
        Category.objects.create(name="Milk", parent=parent, is_active=False)
        for name in LIST_URLS[:5] + ["admin:checkout_coupon_changelist"]:
            url = reverse(name)
            cards = self.client.get(url).context["list_stats"]
            self.assertTrue(cards[0]["selected"])
            for card in cards:
                if "url" not in card:
                    continue
                with self.subTest(name=name, card=card["label"]):
                    page = self.client.get(card["url"])
                    self.assertEqual(page.status_code, 200)
                    self.assertEqual(page.context["cl"].result_count, card["value"])
                    chosen = [c["label"] for c in page.context["list_stats"] if c.get("selected")]
                    self.assertEqual(chosen, [card["label"]])
