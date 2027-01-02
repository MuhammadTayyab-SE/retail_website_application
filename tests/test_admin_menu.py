import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from access.models import Role, WorkerProfile


def menu_groups(response):
    """Map each open-and-close menu group to its link titles."""
    sidebar = response.content.decode().split('<aside id="nav-sidebar"')[1].split("</aside>")[0]
    return {
        key: re.findall(r"<a [^>]*>([^<]+)</a>", body)
        for key, body in re.findall(
            r'<details class="retail-nav-group"[^>]*data-nav-group="(\w+)"[^>]*>(.*?)</details>',
            sidebar,
            re.S,
        )
    }


class AdminMenuTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser(
            "menu-owner", password="Synthetic-only"
        )
        self.client.force_login(self.owner)

    def login_worker(self, *permissions):
        worker = get_user_model().objects.create_user("menu-worker", is_staff=True)
        role = Role.objects.create(name="Menu role")
        role.permissions.set(Permission.objects.filter(codename__in=permissions))
        WorkerProfile.objects.create(user=worker, role=role)
        self.client.force_login(worker)

    def test_owner_sees_every_page_under_its_category(self):
        self.assertEqual(
            menu_groups(self.client.get(reverse("admin:index"))),
            {
                "catalog": [
                    "Parent Categories",
                    "Categories",
                    "Brands",
                    "Products",
                    "View catalog",
                ],
                "inventory": ["Stock Overview", "Adjustments", "History"],
                "orders": [
                    "Orders overview",
                    "All orders",
                    "Fulfillment",
                    "Delivery center",
                    "Payments &amp; COD",
                    "Needs attention",
                ],
                "marketing": [
                    "Banners",
                    "Announcements",
                    "Deal of the Week",
                    "Bundle deals",
                    "Coupons",
                    "Campaigns",
                ],
                "customers": ["Customer list"],
                "reports": ["Order reports", "Coupon performance"],
                "team": ["Workers", "Roles", "Activity log", "Account &amp; security"],
            },
        )

    def test_each_page_marks_one_link_in_its_own_group(self):
        pages = {
            reverse("admin:catalog_parent_categories"): "catalog",
            reverse("admin:catalog_category_add") + "?kind=parent": "catalog",
            reverse("admin:catalog_category_changelist"): "catalog",
            reverse("admin:catalog_product_add"): "catalog",
            reverse("catalog-view"): "catalog",
            reverse("admin:catalog_stock_overview"): "inventory",
            reverse("admin:orders"): "orders",
            reverse("admin:order-workspace", args=["reports"]): "reports",
            reverse("admin:checkout_coupon_performance"): "reports",
            reverse("admin:checkout_coupon_add"): "marketing",
            reverse("admin:notifications_campaign_add"): "marketing",
            reverse("admin:catalog_homepagenews_changelist"): "marketing",
            reverse("admin:deal-settings"): "marketing",
            reverse("admin:access_customerprofile_changelist"): "customers",
            reverse("admin:access_role_add"): "team",
            reverse("admin:password_change"): "team",
        }
        for url, group in pages.items():
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                sidebar = html.split('<aside id="nav-sidebar"')[1].split("</aside>")[0]
                self.assertEqual(
                    re.findall(r'data-nav-group="(\w+)" open data-nav-current', sidebar), [group]
                )
                self.assertEqual(sidebar.count("aria-current="), 1)

    def test_settings_pages_mark_the_settings_link(self):
        for name, current in (("admin:settings", "page"), ("admin:order-settings", "location")):
            response = self.client.get(reverse(name))
            self.assertContains(response, f'href="/admin/settings/" aria-current="{current}"')
            self.assertNotContains(response, "open data-nav-current")

    def test_single_settings_pages_lead_back_without_repeating_the_other_settings(self):
        for name, args in (
            ("admin:order-settings", []),
            ("admin:deal-settings", []),
            ("admin:catalog_storefrontsettings_change", [1]),
            ("admin:access_customerauthsettings_change", [1]),
            ("admin:password_change", []),
        ):
            with self.subTest(name):
                response = self.client.get(reverse(name, args=args))
                self.assertContains(response, 'class="settings-back" href="/admin/settings/"')
                self.assertNotContains(response, "Settings sections")
        self.assertNotContains(self.client.get(reverse("admin:settings")), "settings-back")

    def test_worker_sees_only_permitted_groups_and_settings(self):
        self.login_worker("view_coupon")
        self.assertEqual(
            menu_groups(self.client.get(reverse("admin:index"))), {"marketing": ["Coupons"]}
        )
        panels = self.client.get(reverse("admin:settings")).context["panels"]
        self.assertEqual(
            {panel["title"]: [row["title"] for row in panel["settings"]] for panel in panels},
            {
                "Promotions": ["Coupons"],
                "Accounts & access": ["Account & security", "Notifications"],
            },
        )
        self.assertEqual(panels[-1]["settings"][0]["url"], "")

    def test_every_settings_link_opens(self):
        panels = self.client.get(reverse("admin:settings")).context["panels"]
        self.assertEqual(sum(len(panel["settings"]) for panel in panels), 14)
        for panel in panels:
            for row in panel["settings"]:
                with self.subTest(row["title"]):
                    url, _, anchor = row["url"].partition("#")
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200)
                    if anchor:
                        self.assertContains(response, f'id="{anchor}"', count=1)

    def test_settings_search_matches_every_word_and_escapes_the_query(self):
        url = reverse("admin:settings")

        def found(query):
            panels = self.client.get(url, {"q": query}).context["panels"]
            return [row["title"] for panel in panels for row in panel["settings"]]

        self.assertEqual(found("  CASH delivery "), ["Payment methods"])
        self.assertEqual(
            found("marketing"),
            [
                "Banners",
                "Announcements",
                "Deal of the Week",
                "Bundle deals",
                "Coupons",
                "Campaigns",
            ],
        )
        response = self.client.get(url, {"q": "<b>nothing</b>"})
        self.assertContains(response, "No settings found for")
        self.assertContains(response, "&lt;b&gt;nothing&lt;/b&gt;")
        self.assertNotContains(response, "<b>nothing</b>")
