from uuid import uuid4

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from access.audit import record
from catalog.admin_widgets import PlainRelatedChoicesMixin
from catalog.forms import (
    ProductEditorVariantFormSet,
    ProductForm,
    ProductPhotoForm,
    VariantForm,
    VariantPhotoFormSet,
)
from catalog.inventory import (
    KG_QUANTITY_STEP,
    VARIANTS_WITH_STOCK,
    quantity_text,
    record_stock_movement,
    stock_input,
)
from catalog.models import Brand, Category, Product, ProductPhoto, ProductVariant, StockMovement
from catalog.skus import SKU_LOCK
from catalog.weights import WeightUnit
from config.admin import site
from config.admin_lists import drop_blank_filters, list_filter, stat_card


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


class ProductVariantsInline(admin.StackedInline):
    model = ProductVariant
    form = VariantForm
    formset = ProductEditorVariantFormSet
    extra = 0
    max_num = 24

    def get_formset(self, request, obj=None, **kwargs):
        return super().get_formset(request, obj, validate_max=True, absolute_max=24, **kwargs)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_default=False)

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("catalog.view_product") or request.user.has_perm(
            "catalog.change_product"
        )

    def has_add_permission(self, request, obj=None):
        return request.user.has_perm(
            "catalog.add_product" if obj is None else "catalog.change_product"
        )

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm("catalog.change_product")

    def has_delete_permission(self, request, obj=None):
        return self.has_add_permission(request, obj)


class ProductAdminBase(PlainRelatedChoicesMixin, admin.ModelAdmin):
    change_form_template = "admin/catalog/product/change_form.html"
    change_list_template = "admin/catalog/product/change_list.html"
    delete_confirmation_template = "admin/catalog/product/delete_confirmation.html"
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]
    list_per_page = 25
    list_max_show_all = 25
    actions = None

    def changelist_view(self, request, extra_context=None):
        drop_blank_filters(request)
        related = Category.objects.exclude(pk__in=Category.objects.parents())
        prices = ProductVariant.objects.filter(is_default=True).aggregate(
            sale=Count("pk", filter=Q(is_on_sale=True)),
            regular=Count("pk", filter=Q(is_on_sale=False)),
        )
        context = {
            "title": "Products",
            "list_stats": [
                stat_card(request, "Total", Product.objects.count(), "total", {}),
                stat_card(request, "On sale", prices["sale"], "sale", {"is_on_sale__exact": "1"}),
                stat_card(
                    request, "Regular price", prices["regular"], "group", {"is_on_sale__exact": "0"}
                ),
            ],
            "has_change_permission": self.has_change_permission(request),
            "can_adjust_stock": self.has_change_permission(request)
            and request.user.has_perm("catalog.adjust_variant_stock"),
            "has_delete_permission": self.has_delete_permission(request),
            "can_view_history": request.user.is_superuser,
            "list_filters": [
                list_filter(
                    request,
                    "category__id__exact",
                    "Category",
                    "All categories",
                    [(str(item.pk), item.name) for item in related],
                ),
                list_filter(
                    request,
                    "is_on_sale__exact",
                    "Sale",
                    "All products",
                    [("1", "On sale"), ("0", "Regular price")],
                ),
                list_filter(
                    request,
                    "brand__id__exact",
                    "Brand",
                    "All brands",
                    [(str(brand.pk), brand.name) for brand in Brand.objects.all()],
                ),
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
            "Basic Info",
            {
                "fields": [
                    "name",
                    "inventory_type",
                    ("parent_category", "category"),
                    "brand",
                    "description",
                ]
            },
        ),
        (
            "Variants",
            {
                "fields": [
                    "sku",
                    ("unit", "package_content"),
                    "barcode",
                    ("cost", "regular_price"),
                    ("is_on_sale", "sale_price"),
                ]
            },
        ),
        (
            "Availability",
            {"fields": [("is_active", "variant_is_active"), "is_featured", "low_stock_threshold"]},
        ),
    ]

    def get_fieldsets(self, request, obj=None):
        fieldsets = list(self.fieldsets)
        if obj is None:
            title, options = fieldsets[-1]
            fieldsets[-1] = (title, {**options, "fields": [*options["fields"], "opening_stock"]})
        if obj is None or obj.inventory_type == Product.InventoryType.WEIGHT:
            fieldsets.append(
                (
                    "Weight purchase rules",
                    {
                        "description": (
                            "Set how customers will buy this SKU when weight checkout is ready. "
                            "Stock is configured separately."
                        ),
                        "fields": [
                            "weight_pricing_unit",
                            ("minimum_weight", "minimum_weight_unit"),
                            ("purchase_increment", "purchase_increment_unit"),
                            "weight_presets",
                            "allow_custom_weight",
                        ],
                    },
                )
            )
        return fieldsets

    def parent_category(self, obj):
        return obj.category.parent

    @admin.display(boolean=True, description="Active default variant")
    def variant_is_active(self, obj):
        return obj.default_variant.is_active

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

    def regular_price(self, obj):
        return obj.default_variant.regular_price

    def cost(self, obj):
        return obj.default_variant.cost

    def sale_price(self, obj):
        return obj.default_variant.sale_price

    @admin.display(boolean=True)
    def is_on_sale(self, obj):
        return obj.default_variant.is_on_sale

    def low_stock_threshold(self, obj):
        balance = getattr(obj.default_variant, "inventory_balance", None)
        return balance.low_stock_threshold if balance is not None else 0

    def get_inline_instances(self, request, obj=None):
        if not self.has_view_or_change_permission(request, obj) and not self.has_add_permission(
            request
        ):
            return []
        inline = PhotoInline(ProductVariant, self.admin_site)
        if not inline.has_add_permission(request, obj):
            inline.max_num = 0
        inlines = [inline]
        if (obj and obj.inventory_type == Product.InventoryType.WEIGHT) or (
            obj is None and request.POST.get("inventory_type") == Product.InventoryType.WEIGHT
        ):
            return inlines
        if (
            request.method != "POST"
            or "product_editor" in request.POST
            or "variants-TOTAL_FORMS" in request.POST
        ):
            variants = ProductVariantsInline(Product, self.admin_site)
            if variants.has_view_permission(request, obj) or variants.has_add_permission(
                request, obj
            ):
                inlines.append(variants)
        return inlines

    def get_formsets_with_inlines(self, request, obj=None):
        variant = obj.default_variant if obj and obj.pk else None
        for inline in self.get_inline_instances(request, obj):
            parent = variant if isinstance(inline, PhotoInline) else obj
            yield inline.get_formset(request, parent), inline

    def get_formset_kwargs(self, request, obj, inline, prefix):
        if isinstance(inline, PhotoInline):
            obj = obj.default_variant if obj.pk else ProductVariant(product=obj, is_default=True)
        return super().get_formset_kwargs(request, obj, inline, prefix)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        form.save_variant(actor=request.user)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        context = {
            "can_adjust_variant_stock": request.user.has_perm("catalog.adjust_variant_stock"),
            "can_view_stock_history": request.user.has_perm("catalog.view_inventorybalance")
            or request.user.has_perm("catalog.adjust_variant_stock"),
            "can_edit_variants": self.has_change_permission(request),
            **(extra_context or {}),
        }
        request.product_editor_uploads = []
        try:
            return super().changeform_view(request, object_id, form_url, context)
        except Exception:
            # Storage writes precede the SQL insert. Only remove uploads rolled back with the form.
            for storage, name in request.product_editor_uploads:
                if not ProductPhoto.objects.filter(image=name).exists():
                    storage.delete(name)
            raise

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
        return super().get_queryset(request).prefetch_related(VARIANTS_WITH_STOCK)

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
        if not self.has_change_permission(request, product) or not request.user.has_perm(
            "catalog.adjust_variant_stock"
        ):
            raise PermissionDenied
        form = StockForm(product, request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            variant = form.cleaned_data["variant"]
            quantity = form.cleaned_data["quantity"]
            shipment = form.cleaned_data["shipment_number"]
            try:
                with transaction.atomic():
                    movement, created = record_stock_movement(
                        variant,
                        kind=StockMovement.Kind.ADJUSTMENT,
                        amount=quantity,
                        operation_key=f"receipt:{form.cleaned_data['operation_key']}",
                        reason=f"Received stock. Shipment {shipment}"
                        if shipment
                        else "Received stock",
                        actor=request.user,
                    )
                    if created:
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
                                "variant_id": movement.variant_key,
                                "sku": movement.sku,
                                "quantity_added": str(movement.amount),
                                "new_quantity": str(movement.after),
                                "shipment_number": shipment,
                            },
                            request=request,
                        )
            except (Product.DoesNotExist, ProductVariant.DoesNotExist):
                form.add_error("variant", "This variant is no longer available.")
            except ValidationError as error:
                form.add_error(None, error)
            else:
                message = f"Added {quantity_text(quantity)} {variant.stock_unit} to {product.name}."
                if shipment:
                    message += f" Shipment {shipment} was recorded."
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

    def save_photos(self, formset, variant, request):
        formset.instance = variant
        instances = formset.save(commit=False)
        for photo in formset.deleted_objects:
            photo.delete()
        for photo in instances:
            photo.variant = variant
            upload = photo.image and not photo.image._committed
            try:
                photo.save()
            finally:
                if upload and photo.image._committed and hasattr(request, "product_editor_uploads"):
                    request.product_editor_uploads.append((photo.image.storage, photo.image.name))
        formset.save_m2m()

    def save_formset(self, request, form, formset, change):
        if formset.model is ProductPhoto:
            self.save_photos(formset, form.variant, request)
            return
        if formset.model is not ProductVariant:
            super().save_formset(request, form, formset, change)
            return
        formset.new_objects = []
        formset.changed_objects = []
        formset.deleted_objects = []
        for variant_form in formset.forms:
            if not variant_form.cleaned_data:
                continue
            variant = variant_form.instance
            if variant_form.cleaned_data.get("DELETE"):
                if variant.pk:
                    formset.deleted_objects.append(variant)
                    variant.delete()
                continue
            creating = variant.pk is None
            if creating or variant_form.has_changed():
                variant.product = formset.instance
                variant_form.save()
                variant_form.save_stock_settings(variant, creating=creating, actor=request.user)
                if creating:
                    formset.new_objects.append(variant)
                else:
                    formset.changed_objects.append((variant, variant_form.changed_data))
            self.save_photos(variant_form.photo_forms, variant, request)

    @transaction.atomic
    def variant_view(self, request, object_id, variant_id=None):
        product = get_object_or_404(Product.objects.select_for_update(), pk=object_id)
        if not self.has_view_or_change_permission(request, product):
            raise PermissionDenied
        if product.inventory_type == Product.InventoryType.WEIGHT:
            if request.method == "POST" or variant_id is None:
                raise PermissionDenied("Configure the default weight SKU on the product page.")
            return HttpResponseRedirect(reverse("admin:catalog_product_change", args=[product.pk]))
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
                try:
                    variant.delete()
                    return HttpResponseRedirect(
                        reverse("admin:catalog_product_change", args=[product.pk])
                    )
                except ValidationError as error:
                    form.add_error(None, error)
            elif form.is_valid() and photos.is_valid():
                creating = variant.pk is None
                form.save()
                form.save_stock_settings(variant, creating=creating, actor=request.user)
                self.save_photos(photos, variant, request)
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
    quantity = forms.CharField(
        label="Quantity to add",
        widget=forms.NumberInput(attrs={"min": KG_QUANTITY_STEP, "step": KG_QUANTITY_STEP}),
    )
    unit = forms.ChoiceField(label="Weight unit", choices=WeightUnit.choices, initial=WeightUnit.KG)
    variant = forms.ModelChoiceField(queryset=ProductVariant.objects.none())
    operation_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    shipment_number = forms.CharField(
        label="Shipment number",
        max_length=100,
        required=False,
        help_text="Optional. Add a delivery or shipment reference for the activity log.",
        widget=forms.TextInput(attrs={"placeholder": "e.g. SHP-2026-0042"}),
    )

    def __init__(self, product, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if product.inventory_type == Product.InventoryType.WEIGHT:
            self.fields["quantity"].widget.attrs.update({"min": 0, "step": "any"})
        else:
            self.fields.pop("unit")
        variants = ProductVariant.objects.filter(product=product).select_related("product")
        self.fields["variant"].queryset = variants
        self.single_variant = variants.first() if variants.count() == 1 else None
        if self.single_variant:
            self.fields["variant"].required = False
            self.fields["variant"].widget = forms.HiddenInput()
            self.initial["variant"] = self.single_variant.pk

    def clean(self):
        cleaned = super().clean()
        variant = cleaned.get("variant") or self.single_variant
        if variant and "quantity" in cleaned:
            try:
                quantity = stock_input(cleaned["quantity"], variant, cleaned.get("unit"))
                if quantity <= 0:
                    raise ValidationError("Enter a positive received quantity.")
            except ValidationError as error:
                self.add_error("quantity", error)
            else:
                cleaned["quantity"] = quantity
                cleaned["variant"] = variant
        return cleaned

    def clean_shipment_number(self):
        shipment_number = self.cleaned_data["shipment_number"].strip()
        if shipment_number and not shipment_number.isprintable():
            raise forms.ValidationError("Enter a printable shipment number.")
        return shipment_number
