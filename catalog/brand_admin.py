from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.http import FileResponse, Http404, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_POST, require_safe

from catalog.forms import BrandForm
from catalog.models import Brand
from config.admin import site
from config.admin_lists import drop_blank_filters, status_counts, status_filter, status_stats


@admin.register(Brand, site=site)
class BrandAdmin(admin.ModelAdmin):
    form = BrandForm
    change_list_template = "admin/catalog/brand/change_list.html"
    change_form_template = "admin/catalog/brand/change_form.html"
    delete_confirmation_template = "admin/catalog/brand/delete_confirmation.html"
    list_display = ["logo_preview", "name", "is_active", "product_count"]
    search_fields = ["name", "description"]
    list_filter = ["is_active"]
    list_per_page = 25
    list_max_show_all = 25
    actions = None
    readonly_fields = ["logo_preview", "created_by", "created_at", "updated_by", "updated_at"]
    fieldsets = [
        ("Brand information", {"fields": ["name", "description", "is_active"]}),
        ("Logo", {"fields": ["logo_preview", "logo"]}),
        (
            "Record history",
            {
                "fields": ["created_by", "created_at", "updated_by", "updated_at"],
                "classes": ["collapse"],
            },
        ),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(associated_product_count=Count("products"))

    def changelist_view(self, request, extra_context=None):
        drop_blank_filters(request)
        context = {
            "list_filters": [status_filter(request)],
            "list_stats": status_stats(request, status_counts(Brand.objects.all())),
            "can_edit_brands": self.has_change_permission(request),
            "can_delete_brands": self.has_delete_permission(request),
            "can_view_brand_products": request.user.has_perm("catalog.view_product")
            or request.user.has_perm("catalog.change_product"),
            **(extra_context or {}),
        }
        return super().changelist_view(request, context)

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj is not None and request.method == "POST":
            # ModelAdmin wraps POST in a transaction; bind files against the locked current row.
            return Brand.objects.select_for_update().filter(pk=obj.pk).first()
        return obj

    def get_list_display(self, request):
        columns = list(self.list_display)
        if request.user.has_perm("catalog.view_product") or request.user.has_perm(
            "catalog.change_product"
        ):
            columns[-1] = "linked_products"
        return columns

    @admin.display(description="Products", ordering="associated_product_count")
    def product_count(self, obj):
        return obj.associated_product_count

    @admin.display(description="Products", ordering="associated_product_count")
    def linked_products(self, obj):
        return format_html(
            '<a href="{}?brand__id__exact={}">{} product{}</a>',
            reverse("admin:catalog_product_changelist"),
            obj.pk,
            obj.associated_product_count,
            "" if obj.associated_product_count == 1 else "s",
        )

    @admin.display(description="Logo")
    def logo_preview(self, obj):
        if not obj or not obj.pk or not obj.logo:
            return "No logo"
        return format_html(
            '<img class="brand-logo" src="{}" alt="{}">',
            reverse("admin:catalog_brand_logo", args=[obj.pk]),
            obj.name,
        )

    def get_urls(self):
        return [
            path(
                "<int:object_id>/logo/",
                self.admin_site.admin_view(require_safe(self.logo_view)),
                name="catalog_brand_logo",
            ),
            path(
                "<int:object_id>/deactivate/",
                self.admin_site.admin_view(require_POST(self.deactivate_view)),
                name="catalog_brand_deactivate",
            ),
        ] + super().get_urls()

    def logo_view(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        brand = get_object_or_404(Brand, pk=object_id)
        if not brand.logo:
            raise Http404
        content_type = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(
            brand.logo.name.rsplit(".", 1)[-1].lower()
        )
        if not content_type:
            raise Http404
        try:
            response = FileResponse(brand.logo.open("rb"), content_type=content_type)
        except FileNotFoundError as error:
            raise Http404 from error
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @transaction.atomic
    def delete_view(self, request, object_id, extra_context=None):
        if request.method == "POST" and request.POST.get("post") != "yes":
            return HttpResponseBadRequest("Confirm deletion before submitting.")
        obj = self.get_object(request, object_id)
        if obj is not None and not self.has_delete_permission(request, obj):
            raise PermissionDenied
        product_count = obj.products.count() if obj else 0
        if obj and product_count and request.method == "POST":
            with transaction.atomic():
                locked = Brand.objects.select_for_update().filter(pk=obj.pk).first()
                if locked is None:
                    return HttpResponseRedirect(reverse("admin:catalog_brand_changelist"))
                locked.is_active = False
                locked.save(update_fields=["is_active", "updated_at", "updated_by"])
                self.log_change(
                    request,
                    locked,
                    f"Deactivated because {product_count} products use this brand.",
                )
            messages.success(
                request,
                f'"{locked}" was deactivated because products are still assigned to it.',
            )
            return HttpResponseRedirect(reverse("admin:catalog_brand_changelist"))
        context = dict(extra_context or {})
        context["brand_has_products"] = bool(product_count)
        context["protected_product_count"] = product_count
        return super().delete_view(request, object_id, context)

    def deactivate_view(self, request, object_id):
        if not self.has_change_permission(request):
            raise PermissionDenied
        with transaction.atomic():
            brand = Brand.objects.select_for_update().filter(pk=object_id).first()
            if brand is None:
                raise Http404
            brand.is_active = not brand.is_active
            brand.save(update_fields=["is_active", "updated_at", "updated_by"])
            self.log_change(
                request, brand, "Activated brand." if brand.is_active else "Deactivated brand."
            )
        messages.success(
            request, f'"{brand}" was {"activated" if brand.is_active else "deactivated"}.'
        )
        return HttpResponseRedirect(reverse("admin:catalog_brand_changelist"))
