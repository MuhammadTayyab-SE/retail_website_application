import json
from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.http import require_POST, require_safe

from catalog.forms import validate_photo_upload
from catalog.models import Deal, DealItem, DealPhoto, DealSettings, ProductVariant
from catalog.pricing import rounded_money
from catalog.schedule import ScheduleForm
from catalog.views import deal_image_response
from config.admin import site
from config.admin_lists import (
    list_filter,
    stat_card,
    status_counts,
    status_filter,
    status_stats,
)


class DealImageInput(forms.ClearableFileInput):
    """Show the saved image through an admin page, because uploads have no public address."""

    template_name = "catalog/widgets/deal_image.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        if self.is_initial(value):
            photo = value.instance
            context["preview_url"] = (
                reverse("admin:catalog_deal_photo", args=[photo.pk])
                if isinstance(photo, DealPhoto)
                else reverse("admin:deal-settings-banner")
            )
        return context


class DealForm(ScheduleForm):
    class Meta:
        model = Deal
        fields = (
            "name",
            "slug",
            "description",
            "is_active",
            "starts_at",
            "ends_at",
            "show_on_homepage",
            "display_order",
            "discount_type",
            "fixed_price",
            "percentage_discount",
            "fixed_discount_amount",
            "allow_additional_discounts",
        )
        labels = {
            "is_active": "Deal is active",
            "show_on_homepage": "Show on home page",
            "allow_additional_discounts": "Allow additional discounts",
        }
        help_texts = {
            "is_active": "Allow customers to see and buy this deal.",
            "show_on_homepage": "Include this deal in the home page deals section.",
            "allow_additional_discounts": "Let other discounts apply on top of the deal price.",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            **{
                name: forms.CheckboxInput(
                    attrs={"role": "switch", "class": "category-boolean-switch"}
                )
                for name in ("is_active", "show_on_homepage", "allow_additional_discounts")
            },
        }


class DealItemInlineForm(forms.ModelForm):
    class Meta:
        model = DealItem
        fields = ("variant", "quantity", "unit", "position")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Keep the saved item so a deal can still be switched off after its product is.
        self.fields["variant"].queryset = ProductVariant.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.variant_id)
        ).select_related("product")
        self.fields["variant"].label_from_instance = lambda variant: (
            f"{variant.product.name} — {variant.sku} ({variant.label}) [{variant.inventory_unit}]"
        )


class DealItemInlineFormSet(forms.models.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(form.errors for form in self.forms if not form.cleaned_data.get("DELETE")):
            return
        variant_ids = {
            form.cleaned_data["variant"].pk
            for form in self.forms
            if form.cleaned_data
            and not form.cleaned_data.get("DELETE")
            and form.cleaned_data.get("variant")
        }
        if len(variant_ids) < 2:
            raise forms.ValidationError("A deal must contain at least two distinct SKUs.")

        original = sum(
            form.instance.original_line_total
            for form in self.forms
            if form.cleaned_data.get("variant") and not form.cleaned_data.get("DELETE")
        )
        error = self.instance.price_error(original)
        if error:
            raise forms.ValidationError(error)


class DealItemInline(admin.TabularInline):
    model = DealItem
    form = DealItemInlineForm
    formset = DealItemInlineFormSet
    extra = 1
    fields = ("variant", "quantity", "unit", "position")


class DealPhotoForm(forms.ModelForm):
    class Meta:
        widgets = {"image": DealImageInput(attrs={"accept": "image/jpeg,image/png,image/webp"})}

    def clean_image(self):
        return validate_photo_upload(self.cleaned_data["image"])


class DealPhotoSet(forms.models.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if (
            sum(
                bool(form.cleaned_data.get("is_primary"))
                for form in self.forms
                if not form.cleaned_data.get("DELETE")
            )
            > 1
        ):
            raise forms.ValidationError("Select only one primary image.")


class DealPhotoInline(admin.TabularInline):
    form = DealPhotoForm
    formset = DealPhotoSet
    model = DealPhoto
    extra = 1
    fields = ("image", "alt_text", "position", "is_primary")


class DealSettingsForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["featured_deal"].empty_label = "Automatic (first eligible deal)"

    def clean_vertical_banner(self):
        return validate_photo_upload(self.cleaned_data["vertical_banner"])

    def clean_banner_destination(self):
        value = self.cleaned_data["banner_destination"]
        if value and not (
            value.startswith("/") and not value.startswith("//") and chr(92) not in value
        ):
            return forms.URLField(assume_scheme="https").clean(value)
        return value

    class Meta:
        model = DealSettings
        fields = (
            "enabled",
            "section_heading",
            "navigation_label",
            "see_more_label",
            "featured_deal",
            "maximum_displayed_deals",
            "vertical_banner",
            "banner_destination",
        )
        labels = {
            "enabled": "Enable bundle deals",
            "see_more_label": "See More button text",
            "maximum_displayed_deals": "Maximum deals to show",
            "banner_destination": "Banner link",
        }
        help_texts = {
            "enabled": "Turn off to hide deals and stop bundle purchases without losing settings.",
            "featured_deal": "Automatic selection follows the homepage display order.",
            "maximum_displayed_deals": "Includes the featured deal.",
            "vertical_banner": (
                "Recommended size is 800 px wide by 1200 px tall (2:3). "
                "Keep text and logos near the center because the edges may be cropped. "
                "Choose a JPEG, PNG or WebP image up to 8 MB."
            ),
            "banner_destination": "Optional. Enter a storefront path or a full URL.",
        }
        widgets = {
            "maximum_displayed_deals": forms.NumberInput(attrs={"min": 1}),
            "enabled": forms.CheckboxInput(attrs={"role": "switch", "class": "deal-switch"}),
            "vertical_banner": DealImageInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }


@admin.register(Deal, site=site)
class DealAdmin(admin.ModelAdmin):
    form = DealForm
    inlines = (DealItemInline, DealPhotoInline)
    fieldsets = (
        (
            "Basic Info",
            {
                "fields": (
                    ("name", "slug"),
                    "description",
                    "display_order",
                    ("starts_at", "ends_at"),
                    "is_active",
                    "show_on_homepage",
                )
            },
        ),
        (
            "Pricing",
            {
                "fields": (
                    "discount_type",
                    ("fixed_price", "percentage_discount", "fixed_discount_amount"),
                    "allow_additional_discounts",
                )
            },
        ),
    )
    change_form_template = "admin/catalog/deal/change_form.html"
    change_list_template = "admin/catalog/deal/change_list.html"
    search_fields = ("name", "slug", "description", "items__variant__sku")
    list_filter = ("is_active", "show_on_homepage", "discount_type")
    list_display = (
        "deal_image",
        "name",
        "item_count",
        "original_total_display",
        "selling_price_display",
        "discount_type",
        "available_quantity",
        "active_status",
        "display_order",
        "created_at",
        "updated_at",
    )
    actions = ("activate_deals", "deactivate_deals")

    def changelist_view(self, request, extra_context=None):
        # Empty select values mean all deals, not an exact match on an empty string.
        if request.method == "GET":
            params = request.GET.copy()
            for field in ("is_active__exact", "show_on_homepage__exact", "discount_type__exact"):
                if params.get(field) == "":
                    params.pop(field)
            if params != request.GET:
                return redirect(reverse("admin:catalog_deal_changelist", query=params))
        extra_context = {
            **(extra_context or {}),
            "has_change_permission": self.has_change_permission(request),
            "has_delete_permission": self.has_delete_permission(request),
            "deals_enabled": DealSettings.is_enabled(),
            "list_stats": [
                *status_stats(request, status_counts(Deal.objects.all()), "Total deals"),
                stat_card(
                    request,
                    "Homepage visible",
                    Deal.objects.filter(show_on_homepage=True).count(),
                    "home",
                    {"show_on_homepage__exact": "1"},
                ),
            ],
            "list_filters": [
                status_filter(request),
                list_filter(
                    request,
                    "show_on_homepage__exact",
                    "Homepage",
                    "Any visibility",
                    [("1", "On homepage"), ("0", "Hidden")],
                ),
                list_filter(
                    request,
                    "discount_type__exact",
                    "Pricing method",
                    "All methods",
                    Deal.DiscountType.choices,
                ),
            ],
        }
        return super().changelist_view(request, extra_context=extra_context)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .prefetch_related(
                "items__variant__product",
                "items__variant__inventory_balance",
                "items__variant__weight_purchase_rule",
                "photos",
            )
        )

    def get_urls(self):
        return [
            path(
                "pricing-preview/",
                self.admin_site.admin_view(self.pricing_preview),
                name="catalog_deal_pricing_preview",
            ),
            path(
                "photos/<int:pk>/",
                self.admin_site.admin_view(require_safe(self.photo_view)),
                name="catalog_deal_photo",
            ),
        ] + super().get_urls()

    def photo_view(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return deal_image_response(request, get_object_or_404(DealPhoto, pk=pk).image)

    @method_decorator(require_POST)
    def pricing_preview(self, request):
        if not (
            self.has_view_permission(request)
            or self.has_change_permission(request)
            or self.has_add_permission(request)
        ):
            raise PermissionDenied
        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid pricing preview request."}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"error": "Invalid pricing preview request."}, status=400)
        items = payload.get("items")
        if not isinstance(items, list):
            return JsonResponse({"error": "Add at least two deal items."}, status=400)
        original = Decimal("0")
        seen = set()
        for row in items:
            if not isinstance(row, dict):
                return JsonResponse({"error": "Invalid component."}, status=400)
            form = DealItemInlineForm({**row, "position": 0})
            if not form.is_valid():
                return JsonResponse({"error": str(next(iter(form.errors.values()))[0])}, status=400)
            if form.instance.variant_id in seen:
                return JsonResponse({"error": "Choose distinct SKUs."}, status=400)
            seen.add(form.instance.variant_id)
            original += form.instance.original_line_total
        deal = Deal(discount_type=str(payload.get("discount_type", "fixed")))
        try:
            for field in ("fixed_price", "percentage_discount", "fixed_discount_amount"):
                setattr(
                    deal, field, Deal._meta.get_field(field).clean(payload.get(field) or None, deal)
                )
        except ValidationError as exc:
            return JsonResponse({"error": exc.messages[0]}, status=400)
        error = deal.price_error(original)
        if len(seen) < 2:
            error = "A deal must contain at least two distinct SKUs."
        final_price = deal.price_for(original) if not error else original
        return JsonResponse(
            {
                "original": str(original),
                "final": str(final_price),
                "saving": str(rounded_money(original - final_price)),
                "error": error,
            }
        )

    @admin.display(description="Image")
    def deal_image(self, obj):
        photos = list(obj.photos.all())
        photo = next((photo for photo in photos if photo.is_primary), None)
        photo = photo or next(iter(photos), None)
        if photo:
            return format_html(
                '<img src="{}" alt="{}" class="deal-admin-thumb">',
                reverse("admin:catalog_deal_photo", args=[photo.pk]),
                photo.alt_text or obj.name,
            )
        return "No image"

    @admin.display(description="Items")
    def item_count(self, obj):
        return obj.items.count()

    @admin.display(description="Original")
    def original_total_display(self, obj):
        return f"PKR {obj.original_total:.2f}"

    @admin.display(description="Selling")
    def selling_price_display(self, obj):
        return f"PKR {obj.selling_price:.2f}"

    @admin.display(description="Available")
    def available_quantity(self, obj):
        return obj.available_bundle_quantity

    @admin.display(boolean=True, description="Active")
    def active_status(self, obj):
        return obj.is_active

    @admin.action(description="Activate selected deals")
    def activate_deals(self, request, queryset):
        if not self.has_change_permission(request):
            raise PermissionDenied
        queryset.update(is_active=True)

    @admin.action(description="Deactivate selected deals")
    def deactivate_deals(self, request, queryset):
        if not self.has_change_permission(request):
            raise PermissionDenied
        queryset.update(is_active=False)


@site.admin_view
@require_safe
def deal_settings_banner(request):
    if not (
        request.user.has_perm("catalog.view_dealsettings")
        or request.user.has_perm("catalog.change_dealsettings")
    ):
        raise PermissionDenied
    settings = get_object_or_404(DealSettings.objects.exclude(vertical_banner=""), pk=1)
    return deal_image_response(request, settings.vertical_banner)


def deal_settings(request):
    can_change = request.user.has_perm("catalog.change_dealsettings")
    if not can_change and (
        request.method == "POST" or not request.user.has_perm("catalog.view_dealsettings")
    ):
        raise PermissionDenied
    settings = DealSettings.objects.filter(pk=1).first() or DealSettings()
    form = DealSettingsForm(
        request.POST if request.method == "POST" else None,
        request.FILES or None,
        instance=settings,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Deal settings saved.")
        return HttpResponseRedirect(reverse("admin:deal-settings"))
    return TemplateResponse(
        request,
        "retail_admin/deal_settings.html",
        {
            "title": "Deal of the Week",
            "settings_form": form,
            "can_change_deals": can_change,
            **site.each_context(request),
        },
    )
