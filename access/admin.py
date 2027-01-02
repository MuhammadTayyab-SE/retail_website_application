from django import forms
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html, format_html_join
from django.views.decorators.http import require_http_methods

from access.audit import record
from access.customer_auth import customers, email_ready, google_ready
from access.customer_forms import CustomerPhoneForm
from access.models import AuditEvent, CustomerAuthSettings, CustomerProfile, Role, WorkerProfile
from access.phone_numbers import international, phone_countries
from access.role_permissions import ACTIONS, permission_groups, permission_summary
from checkout.fulfilment import NOT_SOLD_STATUSES, ORDER_STATUSES
from checkout.models import Order
from config.admin import site
from config.admin_lists import drop_blank_filters, stat_card


def filter_context(request, name, label, options):
    plural = {
        "Status": "statuses",
        "Role": "roles",
        "Employee": "employees",
        "Module": "modules",
        "Outcome": "outcomes",
        "Action": "actions",
    }
    return {
        "name": name,
        "label": label,
        "options": options,
        "empty_label": f"All {plural.get(label, label.lower())}",
        "selected": request.GET.get(name, ""),
    }


def management_context(
    request, title, description, search_label, placeholder, kind, add_url=None, add_label=None
):
    drop_blank_filters(request)
    return {
        "title": title,
        "management_description": description,
        "management_title": f"All {kind}",
        "management_search": search_label,
        "management_placeholder": placeholder,
        "management_kind": kind,
        "management_add_url": add_url,
        "management_add_label": add_label,
        "management_filters": [],
    }


class PermissionChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class RoleForm(forms.ModelForm):
    permissions = PermissionChoices(
        queryset=Permission.objects.filter(
            Q(content_type__app_label="catalog")
            | Q(
                content_type__app_label="access",
                codename__in=[
                    "view_customerprofile",
                    "view_customerauthsettings",
                    "change_customerauthsettings",
                ],
            )
            | Q(
                content_type__app_label="checkout",
                content_type__model="order",
                codename__in=["view_order", "change_order"],
            )
            | Q(
                content_type__app_label="checkout",
                content_type__model="deliverypolicy",
                codename__in=["view_deliverypolicy", "change_deliverypolicy"],
            )
            | Q(content_type__app_label="checkout", content_type__model="coupon")
            | Q(content_type__app_label="notifications", content_type__model="campaign")
        )
        .exclude(content_type__model__in=["productphoto", "productvariant"])
        .select_related("content_type")
        .order_by("codename"),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        help_text="Turn on what this role can do. Changes apply on the worker's next page.",
    )

    class Meta:
        model = Role
        fields = ["name", "permissions"]

    def permission_switches(self):
        """The permission choices as switches, grouped for the role page."""
        switches = []
        for choice in self["permissions"].subwidgets:
            data = choice.data
            permission = data["value"].instance
            switches.append(
                (
                    permission,
                    {
                        "id": data["attrs"]["id"],
                        "name": data["name"],
                        "value": permission.pk,
                        "checked": data["selected"],
                    },
                )
            )
        return [
            {
                "title": title,
                "modules": [
                    {
                        "name": name,
                        "actions": [
                            {"key": key, "label": label, **actions[key]}
                            for key, label in ACTIONS.items()
                            if key in actions
                        ],
                        "extras": [{"label": label, **switch} for label, switch in extras],
                    }
                    for name, actions, extras in rows
                ],
            }
            for title, rows in permission_groups(switches)
        ]


class SuperAdminOnly:
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)


class WorkerFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"] = forms.ModelChoiceField(
            queryset=Role.objects.all(),
            required=False,
            empty_label="No role",
            help_text="Without a role this person can't open the admin. "
            "Super Admins always have full access.",
        )
        self.fields[
            "is_active"
        ].help_text = "Turn off to stop this person signing in. Their past activity is kept."
        if self.instance.pk:
            self.fields["role"].initial = (
                WorkerProfile.objects.filter(user=self.instance)
                .values_list("role_id", flat=True)
                .first()
            )


class WorkerChangeForm(WorkerFormMixin, UserChangeForm):
    role = forms.ModelChoiceField(queryset=Role.objects.all(), required=False)
    password = None

    def clean(self):
        cleaned = super().clean()
        if (
            self.instance.is_superuser
            and not cleaned.get("is_active")
            and not get_user_model()
            .objects.filter(is_active=True, is_staff=True, is_superuser=True)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError("Keep at least one active Super Admin.")
        return cleaned


class WorkerCreationForm(WorkerFormMixin, UserCreationForm):
    role = forms.ModelChoiceField(queryset=Role.objects.all(), required=False)

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("username", "first_name", "last_name", "email")


@admin.register(get_user_model(), site=site)
class WorkerAdmin(SuperAdminOnly, UserAdmin):
    list_per_page = 25
    list_max_show_all = 25
    change_list_template = "admin/access/management_list.html"
    change_form_template = "admin/access/management_form.html"
    add_form_template = None
    form = WorkerChangeForm
    add_form = WorkerCreationForm
    list_display = ["username", "email", "role_name", "is_active"]
    list_filter = ["is_active", "is_superuser", "workerprofile__role"]
    fieldsets = [
        ("Account", {"fields": ["username", "first_name", "last_name", "email"]}),
        ("Access", {"fields": ["is_active", "role", "reset_password"]}),
    ]
    add_fieldsets = [
        ("Account", {"fields": ["username", "first_name", "last_name", "email"]}),
        (
            "Access & security",
            {
                "fields": [
                    "password1",
                    "password2",
                    "role",
                    "is_active",
                ]
            },
        ),
    ]
    readonly_fields = ["reset_password"]
    filter_horizontal = []
    actions = None

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(customer_profile__isnull=True)
            .select_related("workerprofile__role")
        )

    def changelist_view(self, request, extra_context=None):
        context = management_context(
            request,
            "Team & access",
            "Manage your team and give each person the access they need.",
            "Search team members",
            "Name, username or email",
            "workers",
            "admin:auth_user_add",
            "Add worker",
        )
        context["management_filters"] = [
            filter_context(
                request, "is_active__exact", "Status", [("1", "Active"), ("0", "Inactive")]
            ),
            filter_context(
                request,
                "workerprofile__role__id__exact",
                "Role",
                [(str(role.pk), role.name) for role in Role.objects.all()],
            ),
        ]
        return super().changelist_view(request, {**context, **(extra_context or {})})

    @admin.display(description="Assigned role")
    def role_name(self, obj):
        profile = getattr(obj, "workerprofile", None)
        return (
            "Super Admin"
            if obj.is_superuser
            else (profile.role if profile and profile.role else "No role")
        )

    @admin.display(description="Password")
    def reset_password(self, obj):
        return format_html(
            '<a href="{}">Set a new password</a>',
            reverse("admin:auth_user_password_change", args=[obj.pk]),
        )

    def save_model(self, request, obj, form, change):
        obj.is_staff = True
        super().save_model(request, obj, form, change)
        WorkerProfile.objects.update_or_create(
            user=obj, defaults={"role": form.cleaned_data["role"]}
        )

    def response_add(self, request, obj, post_url_continue=None):
        # UserAdmin reopens the new account because its add form is incomplete. Ours is not.
        return admin.ModelAdmin.response_add(self, request, obj, post_url_continue)

    def has_delete_permission(self, request, obj=None):
        # Deactivate accounts to retain authorship and prevent accidental owner removal.
        return False

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        context = dict(extra_context or {})
        context["title"] = "Worker account" if object_id else "Add worker"
        return super().changeform_view(request, object_id, form_url, context)


class CustomerAuthSettingsForm(forms.ModelForm):
    default_phone_country = forms.ChoiceField(
        choices=[(country, f"{country} ({code})") for country, code, _ in phone_countries()],
        widget=forms.Select(attrs={"data-phone-default-country": ""}),
        label="Default phone country",
    )

    class Media:
        js = ("catalog/storefront/phone-number.js",)

    class Meta:
        model = CustomerAuthSettings
        fields = ("registration_enabled", "google_enabled", "default_phone_country")
        help_texts = {
            "google_enabled": (
                "Customers who use Google can set an email password through account recovery."
            ),
        }

    def clean_registration_enabled(self):
        enabled = self.cleaned_data["registration_enabled"]
        if enabled and not email_ready():
            raise forms.ValidationError(
                "Configure the email transport before opening registration."
            )
        return enabled

    def clean_google_enabled(self):
        enabled = self.cleaned_data["google_enabled"]
        if enabled and not google_ready():
            raise forms.ValidationError("Configure Google and the HTTPS storefront origin first.")
        if not enabled and self.initial.get("google_enabled") and not email_ready():
            if (
                customers()
                .filter(
                    google_identity__isnull=False,
                    user__password__startswith=UNUSABLE_PASSWORD_PREFIX,
                )
                .exists()
            ):
                raise forms.ValidationError(
                    "Configure email recovery for Google customers before turning off Google."
                )
        return enabled


@admin.register(CustomerAuthSettings, site=site)
class CustomerAuthSettingsAdmin(admin.ModelAdmin):
    form = CustomerAuthSettingsForm
    fieldsets = (
        (
            "Email and Google sign-in",
            {
                "fields": (
                    "registration_enabled",
                    "email_delivery",
                    "google_enabled",
                    "google_connection",
                )
            },
        ),
        ("Contact phone numbers", {"fields": ("default_phone_country",)}),
    )
    readonly_fields = ("email_delivery", "google_connection")

    def has_module_permission(self, request):
        return False

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Email delivery")
    def email_delivery(self, obj):
        return "Configured" if email_ready() else "Configuration required"

    @admin.display(description="Google sign-in configuration")
    def google_connection(self, obj):
        return "Configured" if google_ready() else "Configuration required"

    def save_model(self, request, obj, form, change):
        previous = CustomerAuthSettings.objects.select_for_update().get(pk=obj.pk)
        super().save_model(request, obj, form, change)
        if previous.registration_enabled != obj.registration_enabled:
            record(
                "customer_registration_setting_changed",
                "access.customerauthsettings",
                obj.pk,
                details={
                    "before": previous.registration_enabled,
                    "after": obj.registration_enabled,
                },
                request=request,
            )
        if previous.google_enabled != obj.google_enabled:
            record(
                "customer_google_setting_changed",
                "access.customerauthsettings",
                obj.pk,
                details={"before": previous.google_enabled, "after": obj.google_enabled},
                request=request,
            )
        if previous.default_phone_country != obj.default_phone_country:
            record(
                "customer_phone_country_changed",
                "access.customerauthsettings",
                obj.pk,
                details={
                    "before": previous.default_phone_country,
                    "after": obj.default_phone_country,
                },
                request=request,
            )

    def response_post_save_change(self, request, obj):
        return HttpResponseRedirect(reverse("admin:settings"))


def can_view_orders(user):
    return user.has_perm("checkout.view_order") or user.has_perm("checkout.change_order")


def status_badge(label, style=""):
    return format_html('<span class="management-badge {}">{}</span>', style, label)


@admin.register(CustomerProfile, site=site)
class CustomerAdmin(admin.ModelAdmin):
    actions = None
    search_fields = ("email", "user__first_name", "user__last_name")
    list_filter = (("email_verified_at", admin.EmptyFieldListFilter), "user__is_active")
    list_per_page = 25
    list_max_show_all = 25
    ordering = ("-user__date_joined", "-pk")
    change_list_template = "admin/access/management_list.html"
    change_form_template = "admin/access/customer_detail.html"
    fields = readonly_fields = ("email",)

    def changelist_view(self, request, extra_context=None):
        context = management_context(
            request,
            "Customers",
            "Find a customer and check their account.",
            "Search customers",
            "Name or email",
            "customers",
        )
        context["management_filters"] = [
            filter_context(
                request,
                "email_verified_at__isempty",
                "Email",
                [("0", "Verified"), ("1", "Not verified")],
            )
            | {"empty_label": "All customers"},
            filter_context(
                request, "user__is_active__exact", "Status", [("1", "Active"), ("0", "Inactive")]
            ),
        ]
        context["management_stats"] = self.customer_stats(request)
        return super().changelist_view(request, {**context, **(extra_context or {})})

    def customer_stats(self, request):
        counts = (
            self.get_queryset(request)
            .order_by()
            .aggregate(
                total=Count("pk"),
                verified=Count("pk", filter=Q(email_verified_at__isnull=False)),
                inactive=Count("pk", filter=Q(user__is_active=False)),
            )
        )
        return [
            stat_card(request, "Total customers", counts["total"], "total", {}),
            stat_card(
                request,
                "Email verified",
                counts["verified"],
                "active",
                {"email_verified_at__isempty": "0"},
            ),
            stat_card(
                request,
                "Email not verified",
                counts["total"] - counts["verified"],
                "group",
                {"email_verified_at__isempty": "1"},
            ),
            stat_card(
                request,
                "Inactive accounts",
                counts["inactive"],
                "inactive",
                {"user__is_active__exact": "0"},
            ),
        ]

    def get_list_display(self, request):
        columns = ["customer_name", "masked_email", "email_verified"]
        if can_view_orders(request.user):
            columns.append("order_count")
        return [*columns, "joined", "account_active", "row_actions"]

    def render_change_form(self, request, context, *args, obj=None, **kwargs):
        context.update(title=str(obj), customer=obj)
        # Phone numbers and the activity history are for Super Admins only.
        if request.user.is_superuser:
            context["contact_phone"] = international(obj.phone)
        if can_view_orders(request.user):
            context.update(self.order_context(request, obj))
        return super().render_change_form(request, context, *args, obj=obj, **kwargs)

    def order_context(self, request, customer):
        orders = Order.objects.filter(user_id=customer.user_id)
        sold = ~Q(status__in=NOT_SOLD_STATUSES)
        summary = orders.aggregate(
            count=Count("pk"),
            value=Sum("total", filter=sold, default=0),
            unpaid=Sum("total", filter=sold & Q(payment_status="unpaid"), default=0),
            latest=Max("created_at"),
        )
        page = Paginator(orders, 10).get_page(request.GET.get("page"))
        for order in page:
            order.status_label = (
                ORDER_STATUSES["delivery_review"]
                if order.needs_distance_review
                else ORDER_STATUSES.get(order.status, order.status.replace("_", " ").title())
            )
        return {"show_orders": True, "order_summary": summary, "orders": page}

    def get_urls(self):
        return [
            path(
                "<int:object_id>/contact-phone/",
                self.admin_site.admin_view(
                    require_http_methods(["GET", "POST"])(self.contact_phone)
                ),
                name="access_customerprofile_contact_phone",
            ),
            *super().get_urls(),
        ]

    def contact_phone(self, request, object_id):
        if not request.user.is_superuser:
            raise PermissionDenied
        profile = get_object_or_404(self.get_queryset(request), pk=object_id)
        detail_url = reverse("admin:access_customerprofile_change", args=[profile.pk])
        form = CustomerPhoneForm(
            request.POST if request.method == "POST" else None, initial={"phone": profile.phone}
        )
        if request.method == "POST" and form.is_valid():
            with transaction.atomic():
                if profile.update_contact_phone(form.cleaned_data["phone"]):
                    record(
                        "customer_contact_phone_changed",
                        "access.customerprofile",
                        profile.pk,
                        request=request,
                    )
            self.message_user(request, "The customer contact phone was saved.")
            return HttpResponseRedirect(detail_url)
        return TemplateResponse(
            request,
            "retail_admin/customer_contact_phone.html",
            {
                **self.admin_site.each_context(request),
                "title": "Contact phone",
                "customer": profile,
                "form": form,
                "detail_url": detail_url,
            },
        )

    def get_queryset(self, request):
        customers = (
            super()
            .get_queryset(request)
            .filter(
                user__is_staff=False, user__is_superuser=False, user__workerprofile__isnull=True
            )
            .select_related("user")
        )
        if can_view_orders(request.user):
            customers = customers.annotate(order_count=Count("user__order"))
        return customers

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("access.view_customerprofile")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Name", ordering="user__first_name")
    def customer_name(self, obj):
        name = str(obj)
        return format_html(
            '<span class="customer-name"><span class="management-avatar" aria-hidden="true">{}'
            "</span><span>{}</span></span>",
            name[:1].upper(),
            name,
        )

    @admin.display(description="Email")
    def masked_email(self, obj):
        local, _, domain = obj.email.partition("@")
        return f"{local[:1]}***@{domain}"

    @admin.display(description="Email status", ordering="email_verified_at")
    def email_verified(self, obj):
        if obj.email_verified_at:
            return status_badge("Verified")
        return status_badge("Not verified", "warning")

    @admin.display(description="Orders", ordering="order_count")
    def order_count(self, obj):
        return obj.order_count

    @admin.display(description="Status", ordering="user__is_active")
    def account_active(self, obj):
        return status_badge("Active") if obj.user.is_active else status_badge("Inactive", "neutral")

    @admin.display(description="Joined", ordering="user__date_joined")
    def joined(self, obj):
        return date_format(timezone.localtime(obj.user.date_joined), "j M Y")

    @admin.display(description="Actions")
    def row_actions(self, obj):
        return format_html(
            '<a class="management-row-button" data-icon="view" title="View" href="{}" '
            'aria-label="View {}">View</a>',
            reverse("admin:access_customerprofile_change", args=[obj.pk]),
            obj,
        )


@admin.register(Role, site=site)
class RoleAdmin(SuperAdminOnly, admin.ModelAdmin):
    list_per_page = 25
    list_max_show_all = 25
    change_list_template = "admin/access/management_list.html"
    change_form_template = "admin/access/management_form.html"
    form = RoleForm
    list_display = ["name"]
    search_fields = ["name"]
    filter_horizontal = []
    fieldsets = [
        ("Role details", {"fields": ["name"]}),
        ("Module access", {"fields": ["permissions"]}),
    ]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(worker_count=Count("workerprofile", distinct=True))
            .prefetch_related("permissions__content_type")
        )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        context = {"title": "Edit role" if object_id else "Add role", **(extra_context or {})}
        return super().changeform_view(request, object_id, form_url, context)

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(
            request,
            {
                **management_context(
                    request,
                    "Roles",
                    "Give each role the right access to your store.",
                    "Search roles",
                    "Role name",
                    "roles",
                    "admin:access_role_add",
                    "Add role",
                ),
                **(extra_context or {}),
            },
        )
        if change_list := (getattr(response, "context_data", None) or {}).get("cl"):
            for role in change_list.result_list:
                role.access_summary = permission_summary(role.permissions.all())
        return response


@admin.register(AuditEvent, site=site)
class AuditEventAdmin(SuperAdminOnly, admin.ModelAdmin):
    list_per_page = 100
    list_max_show_all = 100
    change_list_template = "admin/access/management_list.html"
    change_form_template = "admin/access/management_form.html"
    list_display = ["occurred_at", "actor_name", "action", "module", "target_id", "outcome"]
    list_filter = ["action", "module", "outcome", "actor_name", "occurred_at"]
    search_fields = ["actor_name", "=actor_id", "=target_id"]
    fields = [
        "occurred_at",
        "actor_detail",
        "activity_detail",
        "changes_detail",
        "outcome",
    ]
    readonly_fields = fields
    actions = None
    date_hierarchy = None

    def get_queryset(self, request):
        queryset = (
            super().get_queryset(request).exclude(action__in=["view", "request"], outcome="success")
        )
        if getattr(request, "_audit_anonymous_filter", False):
            queryset = queryset.filter(actor_name="")
        return queryset

    def get_urls(self):
        return [
            path(
                "history/<str:module>/<str:object_id>/",
                self.admin_site.admin_view(self.history_view),
                name="access_auditevent_history",
            )
        ] + super().get_urls()

    def history_view(self, request, module, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        events = AuditEvent.objects.filter(
            Q(module=module, target_id=object_id)
            | Q(details__subject_module=module, details__subject_id=object_id)
        ).exclude(action__in=["view", "request"], outcome="success")
        latest = events.first()
        subject_name = f"Record #{object_id}"
        subject_type = AuditEvent(module=module).target_type
        if latest:
            subject_name = (
                latest.details.get("subject_name")
                or latest.details.get("target_name")
                or subject_name
            )
            subject_type = latest.details.get("subject_type") or subject_type
        return TemplateResponse(
            request,
            "admin/access/history.html",
            {
                **self.admin_site.each_context(request),
                "title": f"History for {subject_name}",
                "subject_name": subject_name,
                "subject_type": subject_type,
                "events": events,
                "opts": self.model._meta,
            },
        )

    @admin.display(description="Performed by")
    def actor_detail(self, obj):
        return obj.actor_display

    @admin.display(description="Activity")
    def activity_detail(self, obj):
        return format_html(
            "<strong>{}</strong><br><span>{}</span>",
            obj.activity_title,
            obj.activity_summary,
        )

    @admin.display(description="What changed")
    def changes_detail(self, obj):
        if obj.action == "stock_received":
            shipment = obj.details.get("shipment_number") or "Not provided"
            return format_html(
                "<strong>Quantity added:</strong> {}<br>"
                "<strong>New quantity:</strong> {}<br>"
                "<strong>Shipment:</strong> {}",
                obj.details.get("quantity_added"),
                obj.details.get("new_quantity"),
                shipment,
            )
        if not obj.change_items:
            return "No field changes were recorded for this event."
        return format_html(
            '<div class="activity-change-list">{}</div>',
            format_html_join(
                "",
                '<div><strong>{}</strong><span class="activity-before">{}</span>'
                '<span aria-hidden="true">→</span><span class="activity-after">{}</span></div>',
                ((item["field"], item["before"], item["after"]) for item in obj.change_items),
            ),
        )

    def changelist_view(self, request, extra_context=None):
        anonymous_selected = request.GET.get("actor_name") == "__anonymous__"
        if anonymous_selected:
            filters = request.GET.copy()
            del filters["actor_name"]
            request.GET = filters
            request._audit_anonymous_filter = True
        context = management_context(
            request,
            "Activity log",
            "A clear record of who did what across your store.",
            "Search activity",
            "User or record ID",
            "activity",
        )
        visible_events = AuditEvent.objects.exclude(
            action__in=["view", "request"], outcome="success"
        )
        actor_filter = filter_context(
            request,
            "actor_name",
            "Employee",
            [
                (("__anonymous__" if not name else name), name or "Anonymous")
                for name in visible_events.values_list("actor_name", flat=True)
                .distinct()
                .order_by("actor_name")
            ],
        )
        if anonymous_selected:
            actor_filter["selected"] = "__anonymous__"
        context["management_filters"] = [
            actor_filter,
            filter_context(
                request,
                "module",
                "Module",
                [
                    (name, AuditEvent(module=name).module_label)
                    for name in visible_events.values_list("module", flat=True)
                    .distinct()
                    .order_by("module")
                ],
            ),
            filter_context(
                request,
                "outcome",
                "Outcome",
                [("success", "Success"), ("failed", "Failed"), ("denied", "Denied")],
            ),
            filter_context(
                request,
                "action",
                "Action",
                [
                    (name, name.replace("_", " ").title())
                    for name in visible_events.values_list("action", flat=True)
                    .distinct()
                    .order_by("action")
                ],
            ),
            filter_context(request, "occurred_at__date__gte", "From date", []) | {"type": "date"},
            filter_context(request, "occurred_at__date__lte", "To date", []) | {"type": "date"},
        ]
        return super().changelist_view(request, {**context, **(extra_context or {})})

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
