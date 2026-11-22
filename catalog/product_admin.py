from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Exists, OuterRef
from django.http import HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from access.audit import record
from catalog.admin_widgets import PlainRelatedChoicesMixin
from catalog.forms import ProductForm, ProductPhotoForm, VariantForm, VariantPhotoFormSet
from catalog.models import Brand, Category, Product, ProductPhoto, ProductVariant
from catalog.skus import SKU_LOCK
from config.admin import site


class PhotoInline(admin.StackedInline):
    model = ProductPhoto
    form = ProductPhotoForm
    formset = VariantPhotoFormSet
    fields = ["preview", "image", "alt_text", "position", "is_primary"]
    readonly_fields = ["preview"]
    extra = 1

    def get_extra(self, request, obj=None, **kwargs):
        # New products receive several hidden slots so one multi-file selection
        # doesn't depend on the admin dynamically creating each additional form.
        return 4 if obj is None else 1

    @admin.display(description="Preview")
    def preview(self, obj):
        if not obj.pk or not obj.image:
            return "Select a photo and save to preview."
        return format_html(
            '<img class="product-photo-thumb" src="{}" alt="{}" data-primary="{}">',
            reverse("product-photo", args=[obj.pk]),
            obj.alt_text,
            "true" if obj.is_primary else "false",
        )

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("catalog.view_product") or request.user.has_perm(
            "catalog.change_product"
        )

    def has_add_permission(self, request, obj=None):
        return (
            request.user.has_perm("catalog.add_product")
            if obj is None
            else request.user.has_perm("catalog.change_product")
        )

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm("catalog.change_product")

    def has_delete_permission(self, request, obj=None):
        return self.has_change_permission(request, obj)


class ProductAdminBase(PlainRelatedChoicesMixin, admin.ModelAdmin):
    change_form_template = "admin/catalog/product/change_form.html"
    change_list_template = "admin/catalog/product/change_list.html"
    delete_confirmation_template = "admin/catalog/product/delete_confirmation.html"
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]
    list_per_page = 25
    list_max_show_all = 25
    actions = None

    def changelist_view(self, request, extra_context=None):
        related = Category.objects.exclude(pk__in=Category.objects.parents())
        filter_name = "category__id__exact"
        context = {
            "title": "Inventory",
            "has_change_permission": self.has_change_permission(request),
            "has_delete_permission": self.has_delete_permission(request),
            "can_view_history": request.user.is_superuser,
            "management_filters": [
                {
                    "label": "Category",
                    "name": filter_name,
                    "empty_label": "All categories",
                    "options": [(str(item.pk), item.name) for item in related],
                    "selected": request.GET.get(filter_name, ""),
                },
                {
                    "label": "Sale",
                    "name": "is_on_sale__exact",
                    "empty_label": "All products",
                    "options": [("1", "On sale"), ("0", "Regular price")],
                    "selected": request.GET.get("is_on_sale__exact", ""),
                },
                {
                    "label": "Brand",
                    "name": "brand__id__exact",
                    "empty_label": "All brands",
                    "options": [(str(brand.pk), brand.name) for brand in Brand.objects.all()],
                    "selected": request.GET.get("brand__id__exact", ""),
                },
            ],
            **(extra_context or {}),
        }
        return super().changelist_view(request, context)

    def delete_view(self, request, object_id, extra_context=None):
        if request.method == "POST" and request.POST.get("post") != "yes":
            return HttpResponseBadRequest("Confirm deletion before submitting.")
        return super().delete_view(request, object_id, extra_context)


class DefaultVariantSaleFilter(admin.SimpleListFilter):
    title = "sale"
    parameter_name = "is_on_sale__exact"

    def lookups(self, request, model_admin):
        return [("1", "On sale"), ("0", "Regular price")]

    def queryset(self, request, queryset):
        if self.value() not in {"0", "1"}:
            return queryset
        return queryset.filter(
            Exists(
                ProductVariant.objects.filter(
                    product_id=OuterRef("pk"), is_default=True, is_on_sale=self.value() == "1"
                )
            )
        )


@admin.register(Product, site=site)
class ProductAdmin(ProductAdminBase):
    form = ProductForm
    list_display = ["name", "sku", "category", "is_active"]
    search_fields = ["name", "description", "variants__sku", "variants__barcode"]
    list_filter = [
        "is_active",
        DefaultVariantSaleFilter,
        "category",
        "variants__inventory_unit",
        "brand",
    ]
    list_select_related = ["category", "brand"]
    fieldsets = [
        (
            "Product details",
            {
                "fields": [
                    "name",
                    ("category", "sku"),
                    "brand",
                    ("regular_price", "quantity"),
                    "cost",
                    "unit",
                    "barcode",
                    "package_content",
                    "description",
                    "is_active",
                    "is_on_sale",
                    "sale_price",
                ]
            },
        )
    ]

    @admin.display(description="SKU")
    def sku(self, obj):
        return obj.default_variant.sku

    @admin.display(description="Inventory unit")
    def unit(self, obj):
        return obj.default_variant.get_inventory_unit_display()

    def barcode(self, obj):
        return obj.default_variant.barcode

    def package_content(self, obj):
        return obj.default_variant.package_content

    def get_inline_instances(self, request, obj=None):
        if not self.has_view_or_change_permission(request, obj) and not self.has_add_permission(
            request
        ):
            return []
        inline = PhotoInline(ProductVariant, self.admin_site)
        if not inline.has_add_permission(request, obj):
            inline.max_num = 0
        return [inline]

    def get_formsets_with_inlines(self, request, obj=None):
        variant = obj.default_variant if obj and obj.pk else None
        for inline in self.get_inline_instances(request, obj):
            yield inline.get_formset(request, variant), inline

    def get_formset_kwargs(self, request, obj, inline, prefix):
        variant = obj.default_variant if obj.pk else ProductVariant(product=obj, is_default=True)
        return super().get_formset_kwargs(request, variant, inline, prefix)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        form.save_variant()

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        context = {
            "can_edit_variants": self.has_change_permission(request),
            **(extra_context or {}),
        }
        return super().changeform_view(request, object_id, form_url, context)

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj is not None and request.method == "POST":
            return Product.objects.select_for_update().filter(pk=obj.pk).first()
        return obj

    def get_form(self, request, obj=None, **kwargs):
        if request.method == "POST":
            # Hold the SKU lock through validation/save so racing conflicts stay form errors.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SKU_LOCK])
        return super().get_form(request, obj, **kwargs)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("variants__photos")

    def get_urls(self):
        return [
            path(
                "<int:object_id>/variants/add/",
                self.admin_site.admin_view(self.variant_view),
                name="catalog_product_variant_add",
            ),
            path(
                "<int:object_id>/variants/<int:variant_id>/",
                self.admin_site.admin_view(self.variant_view),
                name="catalog_product_variant_change",
            ),
            path(
                "<int:object_id>/stock/",
                self.admin_site.admin_view(self.stock_view),
                name="catalog_product_stock",
            ),
        ] + super().get_urls()

    def stock_view(self, request, object_id):
        product = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_change_permission(request, product):
            raise PermissionDenied
        form = StockForm(request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            with transaction.atomic():
                product = Product.objects.select_for_update().get(pk=product.pk)
                product.quantity += form.cleaned_data["quantity"]
                if product.quantity > 2147483647:
                    form.add_error("quantity", "The resulting quantity is too large.")
                else:
                    product.save()
                    shipment_number = form.cleaned_data["shipment_number"]
                    record(
                        "stock_received",
                        "catalog.product",
                        product.pk,
                        details={
                            "target_name": product.name,
                            "target_type": "Product",
                            "subject_module": "catalog.product",
                            "subject_id": str(product.pk),
                            "subject_name": product.name,
                            "quantity_added": form.cleaned_data["quantity"],
                            "new_quantity": product.quantity,
                            "shipment_number": shipment_number,
                        },
                        request=request,
                    )
                    message = f"Added {form.cleaned_data['quantity']} units to {product.name}."
                    if shipment_number:
                        message += f" Shipment {shipment_number} was recorded."
                    self.message_user(request, message, messages.SUCCESS)
                    return HttpResponseRedirect(reverse("admin:catalog_product_changelist"))
        return TemplateResponse(
            request,
            "admin/catalog/product/stock.html",
            {
                **self.admin_site.each_context(request),
                "title": "Receive inventory",
                "workspace_header": "Products / Receive inventory",
                "product": product,
                "form": form,
                "opts": self.model._meta,
            },
        )

    def save_formset(self, request, form, formset, change):
        if formset.model is ProductPhoto:
            formset.instance = form.variant
            instances = formset.save(commit=False)
            for photo in formset.deleted_objects:
                photo.delete()
            for photo in instances:
                photo.variant = formset.instance
                photo.save()
            formset.save_m2m()
        else:
            super().save_formset(request, form, formset, change)

    @transaction.atomic
    def variant_view(self, request, object_id, variant_id=None):
        product = get_object_or_404(Product.objects.select_for_update(), pk=object_id)
        if not self.has_view_or_change_permission(request, product):
            raise PermissionDenied
        editable = self.has_change_permission(request, product)
        if request.method == "POST" and not editable or variant_id is None and not editable:
            raise PermissionDenied
        variant = (
            get_object_or_404(ProductVariant, pk=variant_id, product=product)
            if variant_id
            else ProductVariant(product=product)
        )
        if request.method == "POST":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SKU_LOCK])
        form = VariantForm(request.POST if request.method == "POST" else None, instance=variant)
        if not editable:
            for field in form.fields.values():
                field.disabled = True
        inline = PhotoInline(ProductVariant, self.admin_site)
        FormSet = inline.get_formset(request, variant)
        photos = FormSet(
            request.POST if request.method == "POST" else None,
            request.FILES if request.method == "POST" else None,
            instance=variant,
            prefix="photos",
        )
        if request.method == "POST":
            if request.POST.get("_delete") and variant.pk:
                from django.core.exceptions import ValidationError

                try:
                    variant.delete()
                    return HttpResponseRedirect(
                        reverse("admin:catalog_product_change", args=[product.pk])
                    )
                except ValidationError as error:
                    form.add_error(None, error)
            elif form.is_valid() and photos.is_valid():
                form.save()
                instances = photos.save(commit=False)
                for photo in photos.deleted_objects:
                    photo.delete()
                for photo in instances:
                    photo.variant = variant
                    photo.save()
                photos.save_m2m()
                self.message_user(request, "Variant saved.", messages.SUCCESS)
                return HttpResponseRedirect(
                    reverse("admin:catalog_product_variant_change", args=[product.pk, variant.pk])
                )
        from django.contrib.admin.helpers import InlineAdminFormSet

        gallery = InlineAdminFormSet(
            inline,
            photos,
            inline.get_fieldsets(request, variant),
            {},
            inline.readonly_fields,
            model_admin=self,
            has_add_permission=editable,
            has_change_permission=editable,
            has_delete_permission=editable,
            has_view_permission=True,
        )
        return TemplateResponse(
            request,
            "admin/catalog/product/variant_form.html",
            {
                **self.admin_site.each_context(request),
                "opts": Product._meta,
                "title": "Edit variant" if variant.pk else "Add variant",
                "product": product,
                "variant": variant,
                "form": form,
                "gallery": gallery,
                "editable": editable,
                "media": self.media + gallery.media,
                "errors": bool(form.errors) or photos.total_error_count() > 0,
            },
        )


class StockForm(forms.Form):
    quantity = forms.IntegerField(label="Quantity to add", min_value=1, max_value=2147483647)
    shipment_number = forms.CharField(
        label="Shipment number",
        max_length=100,
        required=False,
        help_text="Optional. Add a delivery or shipment reference for the activity log.",
        widget=forms.TextInput(attrs={"placeholder": "e.g. SHP-2026-0042"}),
    )

    def clean_shipment_number(self):
        shipment_number = self.cleaned_data["shipment_number"].strip()
        if shipment_number and not shipment_number.isprintable():
            raise forms.ValidationError("Enter a printable shipment number.")
        return shipment_number
