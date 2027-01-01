from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import Http404, HttpResponseBadRequest, HttpResponseRedirect
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from catalog import banner_admin, brand_admin, deal_admin, product_admin  # noqa: F401
from catalog.admin_widgets import PlainRelatedChoicesMixin
from catalog.forms import CategoryForm, WeightDiscountTierForm
from catalog.models import (
    Category,
    HomepageNews,
    HomepageNewsSettings,
    Product,
    StorefrontSettings,
    WeightDiscountTier,
)
from config.admin import site
from config.admin_lists import (
    drop_blank_filters,
    list_filter,
    stat_card,
    status_counts,
    status_filter,
    status_stats,
)


@admin.register(WeightDiscountTier, site=site)
class WeightDiscountTierAdmin(admin.ModelAdmin):
    form = WeightDiscountTierForm
    change_list_template = "admin/catalog/weightdiscounttier/change_list.html"
    list_display = ("name", "rule", "minimum_grams", "basis", "amount", "is_active", "priority")
    list_filter = ("basis", "is_active")
    search_fields = ("name", "rule__variant__sku", "rule__variant__product__name")
    list_select_related = ("rule", "rule__variant", "rule__variant__product")

    def has_module_permission(self, request):
        # Keep tier management out of admin navigation until it is ready.
        return False


@admin.register(HomepageNews, site=site)
class HomepageNewsAdmin(admin.ModelAdmin):
    change_list_template = "admin/catalog/homepagenews/change_list.html"
    change_form_template = "admin/catalog/homepagenews/change_form.html"
    list_display = ("text", "is_active", "display_order")
    list_filter = ("is_active",)
    search_fields = ("text",)
    actions = None
    fieldsets = (("Announcement", {"fields": ("text", "is_active", "display_order")}),)

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "text":
            kwargs["label"] = "Announcement text"
            kwargs["widget"] = forms.Textarea(
                attrs={"rows": 4, "placeholder": "Write an announcement for your customers"}
            )
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def get_urls(self):
        return [
            path(
                "visibility/",
                self.admin_site.admin_view(self.set_visibility),
                name="catalog_homepagenews_visibility",
            ),
            path(
                "<int:object_id>/status/",
                self.admin_site.admin_view(self.set_status),
                name="catalog_homepagenews_status",
            ),
        ] + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        drop_blank_filters(request)
        return super().changelist_view(
            request,
            extra_context={
                **(extra_context or {}),
                "list_filters": [status_filter(request)],
                "news_enabled": HomepageNewsSettings.is_enabled(),
                "can_change_news": self.has_change_permission(request),
                "can_delete_news": self.has_delete_permission(request),
            },
        )

    @method_decorator(require_POST)
    def set_visibility(self, request):
        if not self.has_change_permission(request):
            raise PermissionDenied
        state = request.POST.get("enabled")
        if state not in {"0", "1"}:
            return HttpResponseBadRequest("Choose whether announcements are enabled.")
        HomepageNewsSettings.objects.update_or_create(pk=1, defaults={"enabled": state == "1"})
        self.message_user(
            request,
            "Announcements enabled." if state == "1" else "Announcements paused.",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(self.get_list_url(request))

    @method_decorator(require_POST)
    def set_status(self, request, object_id):
        if not self.has_change_permission(request):
            raise PermissionDenied
        item = self.get_object(request, str(object_id))
        if item is None:
            raise Http404
        if not self.has_change_permission(request, item):
            raise PermissionDenied
        state = request.POST.get("active")
        if state not in {"0", "1"}:
            return HttpResponseBadRequest("Choose whether this announcement is active.")
        item.is_active = state == "1"
        with transaction.atomic():
            item.save(update_fields=["is_active"])
            self.log_change(request, item, "Activated." if item.is_active else "Deactivated.")
        self.message_user(
            request, "Announcement activated." if item.is_active else "Announcement deactivated."
        )
        return HttpResponseRedirect(self.get_list_url(request))

    def get_list_url(self, request):
        url = reverse("admin:catalog_homepagenews_changelist")
        query = request.GET.urlencode()
        return f"{url}?{query}" if query else url


@admin.register(Category, site=site)
class CategoryAdmin(PlainRelatedChoicesMixin, admin.ModelAdmin):
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]

    def _parent_record(self, request, obj=None):
        if obj is not None:
            return obj.is_parent_category or obj.children.exists()
        match = request.resolver_match
        return bool(
            (match and match.url_name == "catalog_parent_categories")
            or request.GET.get("kind") == "parent"
        )

    def _allowed(self, request, action, obj=None):
        model = "parentcategory" if self._parent_record(request, obj) else "category"
        return request.user.has_perm(f"catalog.{action}_{model}")

    def has_module_permission(self, request):
        return any(
            request.user.has_perm(f"catalog.{action}_{model}")
            for model in ("category", "parentcategory")
            for action in ("view", "add", "change", "delete")
        )

    def has_view_permission(self, request, obj=None):
        return self._allowed(request, "view", obj) or self._allowed(request, "change", obj)

    def has_add_permission(self, request):
        return self._allowed(request, "add")

    def has_change_permission(self, request, obj=None):
        return self._allowed(request, "change", obj)

    def has_delete_permission(self, request, obj=None):
        return self._allowed(request, "delete", obj)

    def get_deleted_objects(self, objs, request):
        deleted, counts, permissions, protected = super().get_deleted_objects(objs, request)
        for obj in objs:
            for child in Category.objects.filter(pk__in=self._descendant_ids(obj)):
                if not self.has_delete_permission(request, child):
                    permissions.add("categories")
        return deleted, counts, permissions, protected

    def _descendant_ids(self, obj):
        seen, pending = set(), {obj.pk}
        while pending:
            seen.update(pending)
            pending = (
                set(Category.objects.filter(parent_id__in=pending).values_list("pk", flat=True))
                - seen
            )
        return seen

    form = CategoryForm
    change_list_template = "admin/catalog/category/change_list.html"
    change_form_template = "admin/catalog/category/change_form.html"
    delete_confirmation_template = "admin/catalog/category/delete_confirmation.html"
    list_display = [
        "photo_thumbnail",
        "name",
        "parent",
        "position",
        "active_status",
        "edit_category",
    ]
    list_display_links = ["name"]
    fieldsets = [
        ("Category details", {"fields": ["name", "parent", "position", "is_active"]}),
        ("Category photo", {"fields": ["photo", "photo_x", "photo_y", "photo_zoom"]}),
    ]

    def get_urls(self):
        return [
            path(
                "parents/",
                self.admin_site.admin_view(self.changelist_view),
                name="catalog_parent_categories",
            ),
        ] + super().get_urls()

    def get_list_display(self, request):
        @admin.display(description="Actions")
        def permitted_actions(obj):
            links = []
            if request.user.is_superuser:
                links.append(
                    format_html(
                        '<a class="category-icon-button" href="{}" '
                        'aria-label="View history for {}" title="History">'
                        '<svg viewBox="0 0 24 24" fill="none" '
                        'stroke="currentColor" stroke-width="1.7" aria-hidden="true">'
                        '<path d="M3 12a9 9 0 1 0 3-6.7M3 4v6h6" stroke-linecap="round" '
                        'stroke-linejoin="round"/><path d="M12 7v5l3 2" stroke-linecap="round" '
                        'stroke-linejoin="round"/></svg></a>',
                        reverse(
                            "admin:access_auditevent_history",
                            args=["catalog.category", obj.pk],
                        ),
                        obj.name,
                    )
                )
            if self.has_view_permission(request, obj):
                can_change = self.has_change_permission(request, obj)
                label = ("Edit" if can_change else "View") + f" {obj.name}"
                icon = (
                    '<path d="m4 16-.8 4 4-.8L18 9.4 14.6 6Z" stroke-linecap="round" '
                    'stroke-linejoin="round"/><path d="m13.5 7.1 3.4 3.4"/>'
                    if can_change
                    else '<path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z"/>'
                    '<circle cx="12" cy="12" r="2.5"/>'
                )
                links.append(
                    format_html(
                        '<a class="category-icon-button" href="{}" aria-label="{}" title="{}">'
                        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
                        'stroke-width="1.7" aria-hidden="true">{}</svg></a>',
                        reverse("admin:catalog_category_change", args=[obj.pk]),
                        label,
                        label,
                        mark_safe(icon),  # Icon markup is selected from constants above.
                    )
                )
            if self.has_delete_permission(request, obj):
                links.append(
                    format_html(
                        '<a class="category-icon-button category-delete-link" href="{}" '
                        'aria-label="Delete {}" title="Delete {}"><svg viewBox="0 0 24 24" '
                        'fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">'
                        '<path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7" stroke-linecap="round" '
                        'stroke-linejoin="round"/><path d="M10 11v5m4-5v5" stroke-linecap="round"/>'
                        "</svg></a>",
                        reverse("admin:catalog_category_delete", args=[obj.pk]),
                        obj.name,
                        obj.name,
                    )
                )
            return format_html(
                '<span class="category-row-actions">{}</span>',
                format_html_join("", "{}", ((link,) for link in links)),
            )

        permitted_actions.__name__ = "edit_category"
        if request.resolver_match.url_name == "catalog_parent_categories":
            return [
                "photo_thumbnail",
                "name",
                "category_count",
                "position",
                "active_status",
                permitted_actions,
            ]
        fields = list(super().get_list_display(request))
        fields[-1] = permitted_actions
        if not (
            request.user.has_perm("catalog.view_parentcategory")
            or request.user.has_perm("catalog.change_parentcategory")
        ):
            fields.remove("parent")
        return fields

    def get_list_editable(self, request):
        return self.list_editable if self.has_change_permission(request) else []

    def get_changelist_instance(self, request):
        result = super().get_changelist_instance(request)
        result.list_editable = self.get_list_editable(request)
        return result

    @admin.display(description="Categories", ordering="child_count")
    def category_count(self, obj):
        return obj.child_count

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if request.resolver_match.url_name == "catalog_parent_categories":
            return (
                queryset.alias(
                    has_children=Exists(Category.objects.filter(parent_id=OuterRef("pk")))
                )
                .filter(Q(is_parent_category=True) | Q(has_children=True))
                .annotate(child_count=Count("children", distinct=True))
            )
        if request.resolver_match.url_name == "catalog_category_changelist":
            # Keep parent records accessible on their edit/photo pages, but out
            # of this list, including legacy entries already used as parents.
            queryset = queryset.alias(
                has_children=Exists(Category.objects.filter(parent_id=OuterRef("pk")))
            ).filter(is_parent_category=False, has_children=False)
        return queryset

    def get_fieldsets(self, request, obj=None):
        if (obj is None and request.GET.get("kind") == "parent") or (
            obj is not None and obj.is_parent_category
        ):
            fieldsets = [
                ("Parent category details", {"fields": ["name", "position"]}),
                self.fieldsets[1],
                ("Availability", {"fields": ["is_active"]}),
            ]
        else:
            fieldsets = list(super().get_fieldsets(request, obj))
            details_name, details_options = fieldsets[0]
            fieldsets[0] = (
                details_name,
                {
                    **details_options,
                    "fields": [
                        field for field in details_options["fields"] if field != "is_active"
                    ],
                },
            )
            fieldsets.append(("Availability", {"fields": ["is_active"]}))
            if not (
                request.user.has_perm("catalog.view_parentcategory")
                or request.user.has_perm("catalog.change_parentcategory")
            ):
                fieldsets[0] = (
                    fieldsets[0][0],
                    {"fields": [f for f in fieldsets[0][1]["fields"] if f != "parent"]},
                )
        return fieldsets

    def add_view(self, request, form_url="", extra_context=None):
        context = dict(extra_context or {})
        context["adding_parent"] = request.GET.get("kind") == "parent"
        if context["adding_parent"]:
            context["title"] = "Add parent category"
        return super().add_view(request, form_url, context)

    @admin.display(description="Photo")
    def photo_thumbnail(self, obj):
        if not obj.photo:
            return format_html(
                '<span class="list-initial" aria-hidden="true">{}</span>', obj.name[:1].upper()
            )
        return format_html(
            '<span class="category-thumb"><img src="{}" alt="" '
            'style="object-position:{}% {}%;transform:scale({})"></span>',
            reverse("category-photo", args=[obj.pk]),
            obj.photo_x,
            obj.photo_y,
            obj.photo_zoom / 100,
        )

    @admin.display(description="Actions")
    def edit_category(self, obj):
        return format_html(
            '<span class="category-row-actions"><a href="{}">Edit</a>'
            '<a class="category-delete-link" href="{}">Delete</a></span>',
            reverse("admin:catalog_category_change", args=[obj.pk]),
            reverse("admin:catalog_category_delete", args=[obj.pk]),
        )

    @admin.display(description="Status", ordering="is_active")
    def active_status(self, obj):
        return format_html(
            '<span class="management-badge{}">{}</span>',
            "" if obj.is_active else " neutral",
            "Active" if obj.is_active else "Inactive",
        )

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        filters = request.GET.copy()
        for name in ("is_active__exact", "parent__id__exact"):
            if name in filters and not filters[name]:
                del filters[name]
        if filters != request.GET:
            query = filters.urlencode()
            return HttpResponseRedirect(request.path + ("?" + query if query else ""))
        context = dict(extra_context or {})
        context["is_parent_list"] = request.resolver_match.url_name == "catalog_parent_categories"
        if context["is_parent_list"]:
            context["title"] = "Parent Categories"
        list_filters = [status_filter(request)]
        if not context["is_parent_list"] and (
            request.user.has_perm("catalog.view_parentcategory")
            or request.user.has_perm("catalog.change_parentcategory")
        ):
            list_filters.append(
                list_filter(
                    request,
                    "parent__id__exact",
                    "Parent category",
                    "All parents",
                    [
                        (str(pk), name)
                        for pk, name in Category.objects.parents()
                        .order_by("name")
                        .values_list("pk", "name")
                    ],
                )
            )
        categories = self.get_queryset(request)
        if context["is_parent_list"]:
            label, ungrouped = "Without categories", categories.filter(has_children=False)
        else:
            label, ungrouped = "Independent", categories.filter(parent__isnull=True)
        context.update(
            {
                "list_filters": list_filters,
                "list_stats": [
                    *status_stats(request, status_counts(categories)),
                    stat_card(request, label, ungrouped.count(), "group"),
                ],
            }
        )
        return super().changelist_view(request, context)

    def response_post_save_add(self, request, obj):
        if obj.is_parent_category:
            return HttpResponseRedirect(reverse("admin:catalog_parent_categories"))
        return super().response_post_save_add(request, obj)

    def response_post_save_change(self, request, obj):
        if obj.is_parent_category:
            return HttpResponseRedirect(reverse("admin:catalog_parent_categories"))
        return super().response_post_save_change(request, obj)

    list_filter = ["is_active", "parent"]
    search_fields = ["name", "=id"]
    list_editable = ["position"]
    list_per_page = 25
    list_max_show_all = 25
    list_select_related = ["parent"]
    actions = None

    def save_model(self, request, obj, form, change):
        old_photo = Category.objects.get(pk=obj.pk).photo if change else None
        if not change and request.GET.get("kind") == "parent":
            obj.is_parent_category = True
        super().save_model(request, obj, form, change)
        if old_photo and old_photo.name != obj.photo.name:
            transaction.on_commit(lambda: old_photo.storage.delete(old_photo.name))

    def delete_view(self, request, object_id, extra_context=None):
        if request.method == "POST" and request.POST.get("post") != "yes":
            return HttpResponseBadRequest("Confirm deletion before submitting.")
        obj = self.get_object(request, object_id)
        if obj is not None and not self.has_delete_permission(request, obj):
            raise PermissionDenied
        request.deleting_parent_category = bool(
            obj and (obj.is_parent_category or obj.children.exists())
        )
        affected_category_ids = self._descendant_ids(obj) if obj else set()
        protected_product_count = Product.objects.filter(
            category_id__in=affected_category_ids
        ).count()
        if obj and protected_product_count and request.method == "POST":
            obj.is_active = False
            obj.save(update_fields=["is_active", "updated_at", "updated_by"])
            self.log_change(
                request,
                obj,
                f"Deactivated because this category contains {protected_product_count} products.",
            )
            messages.success(
                request,
                f'"{obj}" was deactivated. Its categories and products are now inactive.',
            )
            destination = (
                "admin:catalog_parent_categories"
                if request.deleting_parent_category
                else "admin:catalog_category_changelist"
            )
            return HttpResponseRedirect(reverse(destination))
        context = dict(extra_context or {})
        context["deleting_parent_category"] = request.deleting_parent_category
        context["category_has_products"] = bool(protected_product_count)
        context["protected_product_count"] = protected_product_count
        return super().delete_view(request, object_id, context)

    def response_delete(self, request, obj_display, obj_id):
        if getattr(request, "deleting_parent_category", False):
            return HttpResponseRedirect(reverse("admin:catalog_parent_categories"))
        return super().response_delete(request, obj_display, obj_id)


@admin.register(StorefrontSettings, site=site)
class StorefrontSettingsAdmin(admin.ModelAdmin):
    actions = None
    fieldsets = (
        (
            "Store details",
            {"fields": ("store_slogan", "store_address", "google_maps_url", "store_phone")},
        ),
        (
            "Social media",
            {"fields": ("facebook_url", "instagram_url", "x_url", "pinterest_url", "tiktok_url")},
        ),
        (
            "Orders and delivery policies",
            {
                "fields": (
                    "delivery_terms",
                    "returns_and_exchanges",
                    "payment_terms",
                    "payment_and_pricing",
                ),
                "description": "Use plain text and line breaks for paragraphs.",
            },
        ),
        (
            "Privacy and terms of use",
            {
                "fields": ("privacy_policy", "terms_of_use"),
                "description": "Use plain text and line breaks for paragraphs.",
            },
        ),
    )
    list_display = ("__str__",)

    def has_module_permission(self, request):
        # The editor is linked from Settings.
        return False

    def response_post_save_change(self, request, obj):
        return HttpResponseRedirect(reverse("admin:settings"))

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name in {
            "store_address",
            "returns_and_exchanges",
            "payment_terms",
            "delivery_terms",
            "payment_and_pricing",
            "terms_of_use",
            "privacy_policy",
        }:
            kwargs["widget"] = forms.Textarea(attrs={"rows": 8})
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(pk=1)

    def has_add_permission(self, request):
        return not StorefrontSettings.objects.filter(pk=1).exists() and super().has_add_permission(
            request
        )

    def has_delete_permission(self, request, obj=None):
        return False
