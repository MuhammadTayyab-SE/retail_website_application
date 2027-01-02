from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import AuditEvent, Role, WorkerProfile
from catalog.models import Category


@override_settings(ALLOWED_HOSTS=["testserver"])
class ManagementScreenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_superuser(
            "owner", password="Synthetic-Password-123!"
        )
        cls.role = Role.objects.create(name="Category reader")
        cls.role.permissions.add(
            Permission.objects.get(content_type__app_label="catalog", codename="view_category")
        )
        cls.worker = get_user_model().objects.create_user(
            "worker",
            first_name="Sample",
            last_name="Employee",
            email="worker@example.invalid",
            is_staff=True,
        )
        WorkerProfile.objects.create(user=cls.worker, role=cls.role)

    def setUp(self):
        self.client.force_login(self.owner)

    def test_team_reference_layout_and_role_status_search_filters(self):
        url = reverse("admin:auth_user_changelist")
        response = self.client.get(url)
        self.assertContains(response, "Team &amp; access")
        self.assertContains(response, "Search team members")
        self.assertContains(response, "Sample Employee")
        self.assertContains(response, "Super Admin")
        response = self.client.get(
            url,
            {
                "q": "Sample",
                "workerprofile__role__id__exact": self.role.pk,
                "is_active__exact": "1",
            },
        )
        self.assertEqual(response.context["cl"].result_count, 1)
        self.assertEqual(list(response.context["cl"].result_list), [self.worker])
        self.assertEqual(
            self.client.get(
                url, {"is_active__exact": "", "workerprofile__role__id__exact": ""}
            ).status_code,
            200,
        )

    def test_role_and_activity_screens_use_shared_layout_and_date_filters(self):
        response = self.client.get(reverse("admin:access_role_changelist"))
        self.assertContains(response, "Search roles")
        self.assertContains(response, "Categories (view only)")
        event = AuditEvent.objects.create(
            actor_name="worker",
            action="update",
            module="catalog.category",
            target_id="12",
            details={
                "target_name": "Dairy & eggs",
                "target_type": "Category",
                "changes": {"Name": {"before": "Dairy", "after": "Dairy & eggs"}},
            },
        )
        response = self.client.get(
            reverse("admin:access_auditevent_changelist"),
            {
                "actor_name": "worker",
                "outcome": "success",
                "module": "catalog.category",
                "occurred_at__date__gte": timezone.localdate(event.occurred_at).isoformat(),
                "occurred_at__date__lte": timezone.localdate(event.occurred_at).isoformat(),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["cl"].result_count, 1)
        self.assertContains(response, "Dairy &amp; eggs")
        self.assertContains(response, "Performed by")
        self.assertContains(response, "Updated Category")
        self.assertContains(response, "Dairy")

    def test_anonymous_activity_filter_has_a_distinct_value_and_filters_named_users(self):
        AuditEvent.objects.create(actor_name="", action="login", module="authentication")
        AuditEvent.objects.create(
            actor_name="named-worker", action="update", module="catalog.category", target_id="8"
        )
        url = reverse("admin:access_auditevent_changelist")
        response = self.client.get(url, {"actor_name": "__anonymous__"})
        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(response.context["cl"].result_count, 1)
        self.assertEqual({event.actor_name for event in response.context["cl"].result_list}, {""})
        self.assertContains(response, 'value="__anonymous__" selected')
        self.assertContains(response, '<option value="">All employees</option>')
        self.assertNotContains(response, "named-worker</strong>")

    def test_management_forms_and_sidebar_order(self):
        for url in [
            reverse("admin:auth_user_add"),
            reverse("admin:auth_user_change", args=[self.owner.pk]),
            reverse("admin:access_role_add"),
        ]:
            response = self.client.get(url)
            self.assertContains(response, "management-form-grid")
        role_page = self.client.get(reverse("admin:access_role_add"))
        self.assertContains(role_page, 'role="switch"')
        html = self.client.get(reverse("admin:index")).content.decode()
        parent = html.index('href="/admin/catalog/category/parents/"')
        catalog = html.index('href="/admin/catalog/view/"', parent)
        workers = html.index('href="/admin/auth/user/"', parent)
        self.assertLess(parent, catalog)
        self.assertLess(catalog, workers)
        self.assertIn("Parent Categories</a>", html)

    def test_worker_and_role_forms_offer_switches_and_no_continue_button(self):
        for name, args in [
            ("auth_user_add", []),
            ("auth_user_change", [self.worker.pk]),
            ("access_role_add", []),
            ("access_role_change", [self.role.pk]),
        ]:
            page = self.client.get(reverse(f"admin:{name}", args=args))
            self.assertNotContains(page, 'name="_continue"')
            self.assertContains(page, 'name="_save"')
            html = page.content.decode()
            self.assertGreater(html.count('<input type="checkbox"'), 0)
            self.assertEqual(html.count('<input type="checkbox"'), html.count('role="switch"'))

    def test_role_page_has_a_switch_for_every_permission_and_keeps_saved_ones(self):
        page = self.client.get(reverse("admin:access_role_change", args=[self.role.pk]))
        form = page.context["adminform"].form
        switches = [
            switch
            for group in form.permission_switches()
            for module in group["modules"]
            for switch in module["actions"] + module["extras"]
        ]
        offered = set(form.fields["permissions"].queryset.values_list("pk", flat=True))
        self.assertEqual(len(switches), len(offered))
        self.assertEqual({switch["value"] for switch in switches}, offered)
        saved = Permission.objects.get(content_type__app_label="catalog", codename="view_category")
        self.assertEqual([s["value"] for s in switches if s["checked"]], [saved.pk])
        self.assertNotIn("Other", [group["title"] for group in form.permission_switches()])

    def test_rejected_role_keeps_the_switches_that_were_on(self):
        permission = Permission.objects.get(
            content_type__app_label="catalog", codename="view_brand"
        )
        page = self.client.post(
            reverse("admin:access_role_add"), {"name": "", "permissions": [permission.pk]}
        )
        self.assertContains(page, "This field is required.")
        self.assertContains(page, f'value="{permission.pk}" id="id_permissions_')
        checked = [
            switch["value"]
            for group in page.context["adminform"].form.permission_switches()
            for module in group["modules"]
            for switch in module["actions"]
            if switch["checked"]
        ]
        self.assertEqual(checked, [permission.pk])

    def test_saving_a_new_worker_returns_to_the_list(self):
        password = "Synthetic-Password-456!"
        response = self.client.post(
            reverse("admin:auth_user_add"),
            {
                "username": "packer",
                "password1": password,
                "password2": password,
                "role": self.role.pk,
                "_save": "Save",
            },
        )
        self.assertRedirects(response, reverse("admin:auth_user_changelist"))
        worker = get_user_model().objects.get(username="packer")
        self.assertFalse(worker.is_active)
        self.assertEqual(worker.workerprofile.role, self.role)

    def test_final_active_super_admin_cannot_be_deactivated(self):
        response = self.client.post(
            reverse("admin:auth_user_change", args=[self.owner.pk]),
            {
                "username": "owner",
                "first_name": "",
                "last_name": "",
                "email": "",
                "role": "",
            },
        )
        self.assertContains(response, "Keep at least one active Super Admin.")
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)

    def test_explicit_catalog_assignment_preserves_unknown_creation_time_and_is_idempotent(self):
        legacy = Category.objects.create(name="Legacy parent", is_parent_category=True)
        child = Category.objects.create(name="Legacy child", parent=legacy)
        Category.objects.filter(pk__in=[legacy.pk, child.pk]).update(created_at=None)
        call_command("assign_catalog_owner", "worker", stdout=StringIO())
        self.worker.refresh_from_db()
        self.assertTrue(self.worker.is_superuser)
        self.assertTrue(self.worker.is_staff)
        for category in Category.objects.all():
            self.assertEqual(category.created_by, self.worker)
            self.assertEqual(category.updated_by, self.worker)
            self.assertIsNone(category.created_at)
            self.assertIsNotNone(category.updated_at)
        self.assertEqual(AuditEvent.objects.filter(action="attribution_assignment").count(), 2)
        call_command("assign_catalog_owner", "worker", stdout=StringIO())
        self.assertEqual(AuditEvent.objects.filter(action="attribution_assignment").count(), 2)
