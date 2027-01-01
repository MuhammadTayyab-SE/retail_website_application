from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from access.models import AuditEvent
from catalog.models import Category, ProductVariant
from checkout.models import Order, OrderItem
from config.dashboard import STORE_TIMEZONE
from tests.catalog_fixtures import create_product, set_variant_stock


@override_settings(ALLOWED_HOSTS=["testserver"])
class AdminVisualIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser(
            "visual-owner", "visual-owner@example.invalid", "synthetic-visual-owner-831!"
        )
        cls.parent = Category.objects.create(name="Fresh food")
        cls.child = Category.objects.create(name="<Seasonal>", parent=cls.parent, is_active=False)

    def setUp(self):
        self.client.force_login(self.owner)

    def test_dashboard_data_endpoint_returns_real_payload_and_period_filter(self):
        response = self.client.get(
            reverse("admin:dashboard-data"),
            {"period": "7"},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["period"], 7)
        self.assertEqual(payload["orders"], 0)
        self.assertEqual(payload["revenue"], 0)
        self.assertEqual(len(payload["chart"]), 7)
        self.assertIn("inventory", payload)
        self.assertIn("order_overview", payload)

    def test_dashboard_defaults_to_today_and_last_three_days_includes_today(self):
        for day in (7, 8, 9, 10, 11):
            order = Order.objects.create(
                idempotency_key=uuid4(),
                browser_owner=uuid4(),
                contact={},
                address={},
                payment_method="cod",
                payment_status="paid",
                total=100,
            )
            Order.objects.filter(pk=order.pk).update(
                created_at=datetime(2026, 1, day, tzinfo=STORE_TIMEZONE)
            )

        overview = reverse("admin:index")
        with patch(
            "config.dashboard.timezone.localdate", return_value=datetime(2026, 1, 10).date()
        ):
            today = self.client.get(overview)
            recent = self.client.get(overview, {"period": "3"})

        self.assertContains(today, '<option value="1" selected>Today</option>')
        self.assertContains(recent, '<option value="3" selected>Last 3 days</option>')
        self.assertNotContains(recent, "Refresh")
        self.assertContains(recent, 'data-dashboard-period')
        self.assertEqual(today.context["dashboard"]["orders"], 1)
        self.assertEqual(recent.context["dashboard"]["orders"], 3)
        self.assertEqual(len(recent.context["dashboard"]["chart"]), 3)

    def test_dashboard_renders_styles_only_on_the_overview(self):
        response = self.client.get(reverse("admin:index"))
        self.assertTemplateUsed(response, "retail_admin/index.html")
        self.assertContains(response, "catalog/admin/dashboard.css")
        self.assertNotContains(response, "retail-brand-wordmark")
        self.assertNotContains(response, "Close menu")
        self.assertNotContains(response, "shera-store-logo.png")
        self.assertNotContains(
            self.client.get(reverse("admin:catalog_category_changelist")),
            "catalog/admin/dashboard.css",
        )

    def test_dashboard_attention_total_matches_visible_alerts(self):
        dashboard = self.client.get(reverse("admin:index")).context["dashboard"]
        dashboard["inventory"].update(out_of_stock=0, low_stock=1, inactive=4)
        dashboard["pending"] = 7
        dashboard["order_overview"]["pending"] = 7
        with patch("config.admin.dashboard_payload", return_value=dashboard):
            response = self.client.get(reverse("admin:index"))

        self.assertContains(response, "8 alerts")
        self.assertNotContains(response, "12 alerts")

    def test_header_notification_shows_username_initial_and_live_attention_count(self):
        category = Category.objects.create(name="Notification products", parent=self.parent)
        create_product(name="Unavailable product", category=category, stock=0)
        Order.objects.create(
            idempotency_key=uuid4(),
            browser_owner=uuid4(),
            contact={},
            address={},
            payment_method="cod",
            status="placed",
        )

        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, 'class="retail-header-avatar" aria-hidden="true">V</span>')
        self.assertContains(response, 'class="retail-header-notification"')
        self.assertContains(response, 'aria-label="2 alerts requiring attention"')
        self.assertContains(response, 'href="/admin/#needs-attention"')
        header = response.content.decode().split('<div class="retail-header-right">')[1].split("</div>")[0]
        self.assertLess(
            header.index('class="retail-header-notification"'),
            header.index('class="retail-header-avatar"'),
        )
        self.assertContains(
            response,
            ".retail-admin #header .retail-overview-header,.retail-admin #header "
            ".retail-breadcrumbs { display:none; }",
        )
        self.assertNotContains(response, "Super Admin</span>")

    def test_dashboard_groups_sales_and_keeps_stock_and_units_distinct(self):
        pantry = Category.objects.create(name="Pantry")
        product = create_product(name="Rice", category=pantry, unit="kg", stock="3.00")
        out_of_stock = ProductVariant.objects.create(product=product, package_content="Small")
        set_variant_stock(out_of_stock, 0)
        sold = [
            (2025, 12, 31, "500", "paid", "placed"),
            (2026, 1, 3, "100", "paid", "placed"),
            (2026, 1, 4, "200", "paid", "placed"),
            (2026, 1, 5, "400", "unpaid", "placed"),
            (2026, 1, 6, "800", "paid", "cancelled"),
        ]
        for year, month, day, total, payment, status in sold:
            order = Order.objects.create(
                idempotency_key=uuid4(),
                browser_owner=uuid4(),
                contact={},
                address={},
                payment_method="cod",
                payment_status=payment,
                status=status,
                total=total,
            )
            Order.objects.filter(pk=order.pk).update(
                created_at=datetime(year, month, day, 12, tzinfo=STORE_TIMEZONE)
            )
            if day == 3:
                for unit, quantity, variant, revenue in [
                    ("each", "2", out_of_stock, "4.00"),
                    ("", "1", None, "2.00"),
                    ("kg", "1.53", None, "3.06"),
                ]:
                    OrderItem.objects.create(
                        order=order,
                        product=product,
                        variant=variant,
                        name="Rice",
                        inventory_unit=unit,
                        quantity=quantity,
                        regular_price=2,
                        unit_price=2,
                        line_total=revenue,
                    )

        with patch(
            "config.dashboard.timezone.localdate", return_value=datetime(2026, 1, 10).date()
        ):
            response = self.client.get(reverse("admin:index"), {"period": "365"})
        payload = response.context["dashboard"]
        self.assertEqual(
            payload["chart"],
            [{"label": "Jan", "revenue": 300.0, "orders": 3}],
        )
        self.assertEqual(payload["inventory"]["total"], 1)
        self.assertEqual(payload["inventory"]["active"], 1)
        self.assertEqual(payload["inventory"]["out_of_stock"], 0)
        (row,) = payload["top_products"]
        self.assertEqual(row["revenue"], 9.06)
        self.assertEqual(
            row["quantities"],
            [
                {"unit": "each", "quantity": 3, "revenue": 6.0, "historical": False},
                {"unit": "kg", "quantity": 1.53, "revenue": 3.06, "historical": True},
            ],
        )
        self.assertContains(response, "3 items")
        self.assertContains(response, "1.53 kg")
        self.assertContains(response, "(Historical)")
        self.assertNotContains(response, "3 items + 1.53 kg")
        self.assertContains(response, 'id="dashboard-chart-data"')
        self.assertContains(response, 'data-dashboard-metric="', count=2)

    def test_dashboard_query_count_does_not_grow_with_the_period(self):
        counts = []
        for period in ("7", "90"):
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse("admin:index"), {"period": period})
            self.assertContains(response, 'id="dashboard-chart-data"')
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])
        self.assertLessEqual(counts[1], 12)

    def test_shared_shell_renders_across_management_and_account_pages(self):
        urls = [
            reverse("admin:index"),
            reverse("admin:app_list", kwargs={"app_label": "catalog"}),
            reverse("admin:catalog_category_changelist"),
            reverse("admin:catalog_category_add"),
            reverse("admin:catalog_category_change", args=[self.parent.pk]),
            reverse("admin:catalog_category_history", args=[self.parent.pk]),
            reverse("admin:password_change"),
            reverse("admin:settings"),
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "admin/base_site.html")
                self.assertContains(response, "body.retail-admin {")
                self.assertContains(response, "--sidebar-bg:#172638")
                self.assertContains(response, 'class="retail-admin ')
                self.assertContains(response, 'aria-label="Store navigation"', count=1)
                self.assertNotContains(response, 'class="retail-shortcuts"')
                self.assertNotContains(response, "admin/css/nav_sidebar.css")
                self.assertContains(response, 'id="logout-form"')

    def test_parent_categories_precede_categories_in_navigation(self):
        response = self.client.get(reverse("admin:index"))
        html = response.content.decode()
        self.assertLess(
            html.index(f'href="{reverse("admin:catalog_parent_categories")}"'),
            html.index(f'href="{reverse("admin:catalog_category_changelist")}"'),
        )

    def test_invalid_category_submission_retains_shell_and_error_feedback(self):
        response = self.client.post(
            reverse("admin:catalog_category_add"), {"name": "", "position": -1}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")
        self.assertTemplateUsed(response, "admin/base_site.html")
        self.assertEqual(Category.objects.count(), 2)

    def test_category_edit_delete_action_uses_the_shared_destructive_style(self):
        response = self.client.get(reverse("admin:catalog_category_change", args=[self.child.pk]))
        self.assertContains(response, 'name="_save"')
        self.assertNotContains(response, 'name="_continue"')
        self.assertContains(response, 'class="deletelink"')
        self.assertContains(response, ".submit-row a.deletelink {")
        self.assertContains(response, "border:1px solid #fecaca")

    def test_category_lists_use_accessible_icon_actions(self):
        for url, item in (
            (reverse("admin:catalog_category_changelist"), self.child),
            (reverse("admin:catalog_parent_categories"), self.parent),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'class="category-icon-button"')
                self.assertContains(response, f'aria-label="Edit {escape(item.name)}"')
                self.assertContains(response, f'aria-label="Delete {escape(item.name)}"')
                self.assertContains(response, 'viewBox="0 0 24 24"')

    def test_category_lists_use_shared_cards_and_keep_row_controls(self):
        for url in (
            reverse("admin:catalog_category_changelist"),
            reverse("admin:catalog_parent_categories"),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "catalog/admin/list-pages.css")
                self.assertContains(response, '<div class="list-cards">')
                self.assertContains(response, 'name="form-0-position"')
                self.assertContains(response, 'class="field-name"')
                self.assertNotContains(response, ".field-name { position:sticky;")
                self.assertContains(
                    response,
                    ".retail-admin #header { position:sticky; top:0; z-index:30;",
                )

    def test_logout_keeps_shell_and_clears_session(self):
        response = self.client.post(reverse("admin:logout"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "admin/base_site.html")
        self.assertNotContains(response, 'aria-label="Store navigation"')
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_mobile_login_heading_preserves_word_separation(self):
        self.client.logout()
        response = self.client.get(reverse("admin:login"))
        self.assertContains(response, "Good things")
        self.assertContains(response, "start with")
        self.assertContains(response, '</span> <span class="welcome-line">')
        self.assertContains(response, ".welcome-line { display:inline; }")
        self.assertNotContains(response, "h1 br { display: none; }")

    def test_parent_creation_is_independent_even_with_submitted_parent(self):
        url = reverse("admin:catalog_category_add") + "?kind=parent"
        response = self.client.get(url)
        self.assertContains(response, "Add parent category")
        self.assertNotContains(response, 'id="id_parent"')
        response = self.client.post(
            url,
            {"name": "Pantry", "parent": self.parent.pk, "position": 0, "_save": "Save"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(Category.objects.get(name="Pantry").parent_id)
        self.assertTrue(Category.objects.get(name="Pantry").is_parent_category)

    def test_category_active_switch_is_last_section_before_save_on_both_forms(self):
        for suffix in ("", "?kind=parent"):
            with self.subTest(suffix=suffix):
                response = self.client.get(reverse("admin:catalog_category_add") + suffix)
                content = response.content.decode()
                self.assertContains(response, 'name="_save"')
                self.assertContains(response, 'name="_addanother"')
                self.assertNotContains(response, 'name="_continue"')
                self.assertContains(response, 'class="category-availability-editor"')
                self.assertContains(response, 'id="id_is_active"')
                self.assertContains(response, 'class="category-boolean-switch"')
                self.assertContains(response, 'role="switch"')
                self.assertEqual(content.count('id="id_is_active"'), 1)
                if suffix:
                    self.assertContains(response, "Parent category is active")
                else:
                    self.assertContains(response, "Category is active")
                self.assertNotContains(response, 'id="category-availability-heading"')
                availability_position = content.index(
                    '<section class="category-availability-editor"'
                )
                active_position = content.index('id="id_is_active"')
                save_position = content.index('class="submit-row"')
                self.assertLess(
                    availability_position,
                    active_position,
                )
                self.assertLess(active_position, save_position)

    def test_category_creation_allows_optional_parent(self):
        url = reverse("admin:catalog_category_add")
        response = self.client.get(url)
        self.assertContains(response, "Parent category (optional)")
        self.assertFalse(response.context["adminform"].form.fields["parent"].required)
        for name, parent in (("Independent", ""), ("Grouped", self.parent.pk)):
            with self.subTest(parent=parent):
                response = self.client.post(
                    url, {"name": name, "parent": parent, "position": 0, "_save": "Save"}
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(Category.objects.get(name=name).parent_id, parent or None)

    def test_parent_choices_exclude_regular_categories_and_reject_forged_ids(self):
        regular = Category.objects.create(name="Independent category")
        empty_parent = Category.objects.create(name="Empty parent", is_parent_category=True)
        url = reverse("admin:catalog_category_add")
        for form_url in (url, reverse("admin:catalog_category_change", args=[regular.pk])):
            response = self.client.get(form_url)
            choices = response.context["adminform"].form.fields["parent"].queryset
            self.assertEqual(set(choices), {self.parent, empty_parent})
        response = self.client.post(
            url, {"name": "Invalid child", "parent": regular.pk, "position": 0, "_save": "Save"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("parent", response.context["adminform"].form.errors)
        self.assertFalse(Category.objects.filter(name="Invalid child").exists())
        response = self.client.post(
            url, {"name": "Valid child", "parent": empty_parent.pk, "position": 0, "_save": "Save"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Category.objects.get(name="Valid child").parent_id, empty_parent.pk)
        listing = self.client.get(reverse("admin:catalog_category_changelist"))
        parent_filter = listing.context["list_filters"][1]
        self.assertEqual(
            {value for value, _ in parent_filter["options"]},
            {str(self.parent.pk), str(empty_parent.pk)},
        )

    def test_photo_editor_initialization_is_included_in_both_forms(self):
        for suffix in ("", "?kind=parent"):
            with self.subTest(suffix=suffix):
                response = self.client.get(reverse("admin:catalog_category_add") + suffix)
                self.assertContains(response, 'id="id_photo"', count=1)
                self.assertContains(response, "data-photo-image", count=2)
                self.assertContains(response, "URL.createObjectURL(file)")
                self.assertContains(response, 'type="range"', count=3)
                self.assertNotContains(response, 'src="/static/catalog/category_photo.js"')

    def test_category_table_filters_counts_and_read_only_status(self):
        url = reverse("admin:catalog_category_changelist")
        response = self.client.get(url)
        self.assertNotContains(response, '<nav class="retail-breadcrumbs"')
        self.assertContains(response, "Apply filters")
        self.assertContains(response, 'class="list-count">1</span>')
        self.assertContains(response, "Save order")
        self.assertNotContains(response, 'aria-label="Category pages"')
        formset = response.context["cl"].formset
        self.assertIn("position", formset.forms[0].fields)
        self.assertNotIn("is_active", formset.forms[0].fields)
        response = self.client.get(
            url, {"q": "Seasonal", "is_active__exact": "0", "parent__id__exact": self.parent.pk}
        )
        self.assertEqual(list(response.context["cl"].result_list), [self.child])
        self.assertContains(response, 'class="list-count">1</span>')
        response = self.client.get(url, {"q": "no-matching-category"})
        self.assertEqual(response.context["cl"].result_count, 0)
        self.assertNotContains(response, 'class="retail-button category-save"')

    def test_category_pagination_preserves_filters(self):
        Category.objects.bulk_create([Category(name=f"Bulk {i:02}") for i in range(28)])
        response = self.client.get(reverse("admin:catalog_category_changelist"), {"q": "Bulk"})
        self.assertContains(response, 'aria-label="Category pages"')
        self.assertContains(response, "p=2")
        self.assertContains(response, "q=Bulk")
        self.assertEqual(len(response.context["cl"].result_list), 25)
        self.assertContains(response, 'class="list-count">28</span>')
        self.assertContains(response, 'class="paginator-summary">28 categories</span>')
        self.assertNotContains(response, 'class="showall"')

    def test_result_summary_matches_filtered_rows_and_empty_state(self):
        Category.objects.bulk_create(
            [
                Category(name="Active A"),
                Category(name="Active B"),
                Category(name="Inactive", is_active=False),
            ]
        )
        url = reverse("admin:catalog_category_changelist")
        response = self.client.get(url, {"is_active__exact": "1"})
        self.assertEqual(len(response.context["cl"].result_list), 2)
        self.assertContains(response, 'class="list-count">2</span>')
        self.assertContains(response, "<span>2 of 4</span>")
        self.assertNotContains(response, "2 matching")
        self.assertNotContains(response, "status.textContent = summary.textContent.trim()")
        response = self.client.get(url, {"q": "Missing entry"})
        self.assertContains(response, 'class="list-count">0</span>')
        self.assertContains(response, "<span>0 of 4</span>")

    def test_account_actions_are_in_sidebar_and_settings(self):
        response = self.client.get(reverse("admin:index"))
        html = response.content.decode()
        header = html.split('<header id="header">')[1].split("</header>")[0]
        self.assertNotIn("Sign out", header)
        self.assertNotIn("Change password", header)
        sidebar = html.split('<aside id="nav-sidebar"', 1)[1].split("</aside>", 1)[0]
        navigation, profile = sidebar.split('<details class="retail-sidebar-account">', 1)
        self.assertNotIn("Super Admin", navigation)
        self.assertIn("<small>Super Admin</small>", profile)
        self.assertContains(response, 'action="/admin/logout/"', count=1)
        self.assertContains(response, 'href="/admin/password_change/"', count=1)
        self.assertIn('href="/admin/password_change/"', navigation)
        settings = self.client.get(reverse("admin:settings"))
        self.assertContains(settings, 'href="/admin/password_change/"')

    def test_category_list_excludes_parents_but_keeps_independent_categories(self):
        independent = Category.objects.create(name="Independent category")
        empty_parent = Category.objects.create(name="Empty parent", is_parent_category=True)
        response = self.client.get(reverse("admin:catalog_category_changelist"))
        self.assertEqual(set(response.context["cl"].result_list), {self.child, independent})
        self.assertEqual(response.context["cl"].full_result_count, 2)
        self.assertContains(response, 'class="list-count">2</span>')
        edit = self.client.get(reverse("admin:catalog_category_change", args=[empty_parent.pk]))
        self.assertEqual(edit.status_code, 200)
        self.assertNotContains(edit, 'id="id_parent"')
        # Status is a label in the list, not a form field.
        self.assertContains(response, '<span class="management-badge">Active</span>')
        self.assertContains(response, '<span class="management-badge neutral">Inactive</span>')
        form = response.context["cl"].formset.forms[0]
        self.assertNotIn("active_status", form.fields)

    def test_categories_follow_dashboard_and_settings_precede_account(self):
        response = self.client.get(reverse("admin:index"))
        sidebar = response.content.decode().split('<aside id="nav-sidebar"')[1].split("</aside>")[0]
        self.assertEqual(sidebar.count('href="/admin/catalog/category/"'), 1)
        self.assertLess(
            sidebar.index('href="/admin/catalog/category/"'),
            sidebar.index('href="/admin/catalog/view/"'),
        )
        self.assertLess(
            sidebar.index('href="/admin/catalog/view/"'),
            sidebar.index('href="/admin/settings/"'),
        )
        self.assertNotIn('data-nav-group="settings"', sidebar)
        self.assertNotIn('href="/admin/settings/"', sidebar.split("</nav>", 1)[0])
        bottom = sidebar.split('class="retail-navigation-bottom"', 1)[1]
        settings, _ = bottom.split('<details class="retail-sidebar-account">', 1)
        self.assertEqual(settings.count("<a "), 1)
        self.assertIn("Settings Overview", settings)
        self.assertIn('href="/admin/settings/"', settings)

    def test_category_overview_metrics_use_categories_only(self):
        Category.objects.create(name="Independent")
        Category.objects.create(name="Empty parent", is_parent_category=True)
        response = self.client.get(reverse("admin:catalog_category_changelist"))
        self.assertEqual(
            {card["label"]: card["value"] for card in response.context["list_stats"]},
            {"Total": 2, "Active": 1, "Inactive": 1, "Independent": 1},
        )
        self.assertContains(response, 'aria-label="Category overview"')

    def test_parent_categories_page_and_headers(self):
        empty_parent = Category.objects.create(name="Empty parent", is_parent_category=True)
        Category.objects.create(name="Independent")
        url = reverse("admin:catalog_parent_categories")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context["cl"].result_list), {self.parent, empty_parent})
        self.assertEqual(response.context["list_stats"][-1]["value"], 1)
        self.assertContains(response, "Without categories")
        self.assertContains(response, "Add parent category")
        self.assertNotContains(
            self.client.get(reverse("admin:catalog_category_changelist")), "Add parent category"
        )
        self.assertContains(response, "<strong>Parent Categories</strong>")
        self.assertNotContains(response, 'id="category-parent"')
        filtered = self.client.get(url, {"q": "Empty"})
        self.assertEqual(list(filtered.context["cl"].result_list), [empty_parent])
        for route, header in (
            ("catalog_category_changelist", "Categories"),
            ("settings", "Settings"),
        ):
            page = self.client.get(reverse("admin:" + route))
            self.assertContains(page, f"<strong>{header}</strong>")

    def test_delete_popup_is_available_on_both_lists_and_edit_page(self):
        for url in (
            reverse("admin:catalog_category_changelist"),
            reverse("admin:catalog_parent_categories"),
            reverse("admin:catalog_category_change", args=[self.child.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, '<dialog class="category-delete-dialog"', count=1)
                self.assertContains(response, "dialog.showModal()")
                self.assertContains(response, "form.action = link.href")
                self.assertContains(response, "cancelButton.addEventListener('click', close)")

    def test_reference_overview_preserves_live_data_and_account_controls(self):
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "Store overview")
        self.assertContains(response, "Your retail workspace")
        self.assertContains(response, "Sales performance")
        self.assertContains(response, "Inventory health")
        self.assertContains(response, "Top-selling products")
        self.assertContains(response, "Needs attention")
        self.assertContains(response, "Recent activity")
        self.assertContains(response, "Sign out")
        self.assertNotContains(response, "INTERACTIVE PROTOTYPE")
        self.assertNotContains(response, "Role preview")

    def test_dashboard_omits_unused_category_data(self):
        Category.objects.bulk_create(
            [Category(name=f"Dashboard {index:02}") for index in range(11)]
        )
        response = self.client.get(reverse("admin:index"))
        self.assertNotIn("recent_categories", response.context)
        self.assertNotIn("category_summary", response.context)
        self.assertNotContains(response, "dashboard-category-scroll")
        self.assertNotContains(response, 'aria-label="Latest category pages"')
        self.assertContains(response, "Inventory health")
        self.assertContains(response, "Order overview")

    def test_dashboard_recent_activity_is_limited_to_four(self):
        for index in range(6):
            AuditEvent.objects.create(
                actor_id=self.owner.pk,
                actor_name=self.owner.username,
                action="update",
                module="catalog.category",
                target_id=str(index),
                details={"target_name": f"Activity {index}"},
            )
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "Latest updates across your retail workspace")
        self.assertContains(
            response,
            f'href="{reverse("admin:access_auditevent_changelist")}">View all',
        )
        self.assertContains(
            response, '<article class="dashboard-card dashboard-activity-card">', count=1
        )
        self.assertNotContains(response, "Activity 0")
        for index in range(2, 6):
            self.assertContains(response, f"Activity {index}")
