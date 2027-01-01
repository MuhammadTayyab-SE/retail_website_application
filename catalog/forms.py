import re

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from catalog.inventory import (
    KG_QUANTITY_STEP,
    record_stock_movement,
    set_stock_threshold,
    stock_quantity,
)
from catalog.models import (
    Brand,
    Category,
    Product,
    ProductPhoto,
    ProductVariant,
    StockMovement,
    WeightDiscountTier,
    WeightPurchaseRule,
)
from catalog.weights import WeightUnit, weight_in_grams

WEIGHT_PRESET = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(kg|g)", re.IGNORECASE)


class WeightDiscountTierForm(forms.ModelForm):
    minimum_grams = forms.DecimalField(label="Minimum weight", min_value=0, max_digits=16)
    threshold_unit = forms.ChoiceField(
        label="Minimum weight unit", choices=WeightUnit.choices, initial=WeightUnit.G
    )

    class Meta:
        model = WeightDiscountTier
        fields = (
            "rule",
            "name",
            "minimum_grams",
            "threshold_unit",
            "basis",
            "amount",
            "is_active",
            "starts_at",
            "ends_at",
            "priority",
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("minimum_grams") is not None and cleaned.get("threshold_unit"):
            try:
                grams = weight_in_grams(cleaned["minimum_grams"], cleaned["threshold_unit"])
                if not grams:
                    raise ValidationError("Enter a minimum weight greater than zero.")
                cleaned["minimum_grams"] = grams
            except ValidationError as exc:
                self.add_error("minimum_grams", exc)
        return cleaned


def validate_photo_upload(image):
    if image and hasattr(image, "content_type"):
        if image.size > 8 * 1024 * 1024:
            raise ValidationError("Choose a photo smaller than 8 MB.")
        if image.image.format not in {"JPEG", "PNG", "WEBP"}:
            raise ValidationError("Choose a JPEG, PNG or WebP photo.")
        extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[image.image.format]
        image.name = f"photo.{extension}"
    return image


class BrandLogoInput(forms.ClearableFileInput):
    template_name = "catalog/widgets/brand_logo.html"


class BrandForm(forms.ModelForm):
    class Meta:
        model = Brand
        fields = ["name", "description", "is_active", "logo"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "is_active": forms.CheckboxInput(
                attrs={"role": "switch", "class": "category-boolean-switch"}
            ),
            "logo": BrandLogoInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }
        help_texts = {
            "is_active": (
                "Allow this brand to be chosen for new products. "
                "Products that already use it keep it."
            ),
            "logo": "Optional JPEG, PNG or WebP, up to 8 MB.",
        }

    def clean_logo(self):
        return validate_photo_upload(self.cleaned_data.get("logo"))


class CategoryPhotoInput(forms.ClearableFileInput):
    template_name = "catalog/widgets/category_photo.html"


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = "__all__"
        widgets = {
            "is_active": forms.CheckboxInput(
                attrs={
                    "class": "category-boolean-switch",
                    "role": "switch",
                    "aria-labelledby": "category-active-label",
                    "aria-describedby": "category-active-help",
                }
            ),
            "photo": CategoryPhotoInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
            "photo_x": forms.NumberInput(attrs={"type": "range", "min": 0, "max": 100}),
            "photo_y": forms.NumberInput(attrs={"type": "range", "min": 0, "max": 100}),
            "photo_zoom": forms.NumberInput(attrs={"type": "range", "min": 100, "max": 200}),
        }
        labels = {
            "photo_x": "Horizontal position",
            "photo_y": "Vertical position",
            "photo_zoom": "Zoom",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "parent" in self.fields:
            self.fields["parent"].label = "Parent category (optional)"
            self.fields["parent"].empty_label = "No parent — independent category"
            self.fields["parent"].help_text = "Leave empty or select a parent category."
            self.fields["parent"].queryset = Category.objects.parents().exclude(pk=self.instance.pk)
        for name in ("photo_x", "photo_y", "photo_zoom"):
            if name in self.fields:
                self.fields[name].required = False

    def clean(self):
        cleaned = super().clean()
        for name in ("photo_x", "photo_y", "photo_zoom"):
            if name in self.fields and cleaned.get(name) is None:
                cleaned[name] = getattr(self.instance, name)
        return cleaned

    def clean_photo(self):
        return validate_photo_upload(self.cleaned_data.get("photo"))


class CategoryByParentSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if hasattr(value, "instance"):
            option["attrs"]["data-parent"] = value.instance.parent_id or ""
        return option


class StockSettingsForm(forms.ModelForm):
    opening_stock = forms.CharField(
        required=False,
        help_text="Set the initial quantity when creating the variant.",
        widget=forms.NumberInput(attrs={"min": 0, "step": KG_QUANTITY_STEP}),
    )
    low_stock_threshold = forms.CharField(
        required=False,
        widget=forms.NumberInput(attrs={"min": 0, "step": KG_QUANTITY_STEP}),
    )

    def configure_stock_fields(self, variant):
        if variant.pk:
            self.fields.pop("opening_stock", None)
            balance = getattr(variant, "inventory_balance", None)
            self.initial.setdefault(
                "low_stock_threshold", balance.low_stock_threshold if balance else 0
            )

    def clean_stock_fields(self, unit, cleaned):
        if "opening_stock" not in self.fields and self.add_prefix("opening_stock") in self.data:
            self.add_error(None, "Opening stock can only be entered when creating a variant.")
        if not unit:
            return
        for field in ("opening_stock", "low_stock_threshold"):
            value = cleaned.get(field)
            if value:
                try:
                    amount = stock_quantity(value, unit)
                    if amount < 0:
                        raise ValidationError("Enter a nonnegative stock quantity.")
                except ValidationError as error:
                    self.add_error(field, error)
                else:
                    cleaned[field] = amount

    def save_stock_settings(self, variant, *, creating, actor=None):
        if creating:
            record_stock_movement(
                variant,
                kind=StockMovement.Kind.OPENING,
                amount=self.cleaned_data.get("opening_stock") or 0,
                operation_key=f"opening:{variant.pk}",
                reason="Opening stock",
                actor=actor,
            )
        threshold = self.cleaned_data.get("low_stock_threshold")
        if threshold is not None and threshold != "":
            set_stock_threshold(variant, threshold)


class ProductForm(StockSettingsForm):
    weight_pricing_unit = forms.ChoiceField(
        label="Price per", choices=WeightUnit.choices, initial=WeightUnit.KG, required=False
    )
    minimum_weight = forms.CharField(label="Minimum purchase weight", required=False)
    minimum_weight_unit = forms.ChoiceField(
        label="Minimum weight unit",
        choices=WeightUnit.choices,
        initial=WeightUnit.G,
        required=False,
    )
    purchase_increment = forms.CharField(label="Purchase increment", required=False)
    purchase_increment_unit = forms.ChoiceField(
        label="Increment unit", choices=WeightUnit.choices, initial=WeightUnit.G, required=False
    )
    weight_presets = forms.CharField(
        label="Preset weights",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Enter one weight per line, such as 250 g or 1.5 kg.",
    )
    allow_custom_weight = forms.BooleanField(label="Allow custom weight", required=False)
    parent_category = forms.ModelChoiceField(
        queryset=Category.objects.parents(), required=False, empty_label="Independent category"
    )
    variant_is_active = forms.BooleanField(
        label="Active default variant",
        required=False,
        widget=forms.CheckboxInput(
            attrs={"role": "switch", "aria-label": "Default variant is active"}
        ),
    )
    sku = forms.CharField(
        label="SKU",
        max_length=100,
        required=False,
        help_text="Generated automatically. Manual codes require SKU override permission.",
    )
    unit = forms.ChoiceField(label="Inventory unit", choices=ProductVariant.Unit.choices)
    barcode = forms.CharField(max_length=100, required=False)
    package_content = forms.CharField(
        label="Package content",
        max_length=100,
        required=False,
        help_text="For example, 500 ml or a pack of 6.",
    )

    regular_price = forms.DecimalField(
        label="Regular price (PKR)", min_value=0, max_digits=12, decimal_places=2
    )
    cost = forms.DecimalField(
        label="Cost (PKR)", min_value=0, max_digits=12, decimal_places=2, required=False
    )
    sale_price = forms.DecimalField(
        label="Sale price (PKR)", min_value=0, max_digits=12, decimal_places=2, required=False
    )
    is_on_sale = forms.BooleanField(label="Active on sale", required=False)

    class Meta:
        model = Product
        fields = [
            "name",
            "inventory_type",
            "sku",
            "unit",
            "barcode",
            "package_content",
            "regular_price",
            "cost",
            "sale_price",
            "opening_stock",
            "low_stock_threshold",
            "is_on_sale",
            "description",
            "parent_category",
            "category",
            "brand",
            "is_active",
            "is_featured",
            "variant_is_active",
        ]
        labels = {"name": "Product name", "unit": "Selling unit"}
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "category": CategoryByParentSelect,
            "is_active": forms.CheckboxInput(
                attrs={"role": "switch", "aria-label": "Product is active"}
            ),
            "is_featured": forms.CheckboxInput(
                attrs={"role": "switch", "aria-label": "Featured product"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._creating = self.instance._state.adding
        self.variant = (
            self.instance.default_variant
            if not self._creating
            else ProductVariant(product=self.instance, is_default=True)
        )
        self.configure_stock_fields(self.variant)
        self.weight_rule = None
        if "inventory_type" in self.fields:
            self.fields["inventory_type"].initial = Product.InventoryType.EACH
            if not self._creating:
                self.fields["inventory_type"].disabled = True
                if not self.instance.inventory_type:
                    # Older products have no saved type; show how they are sold.
                    self.fields["inventory_type"].choices = [
                        ("", self.variant.get_inventory_unit_display().capitalize())
                    ]
        if "unit" in self.fields and (
            self.instance.inventory_type
            or (self._creating and self.data.get("inventory_type") in Product.InventoryType.values)
        ):
            self.fields["unit"].required = False
        if self.instance.inventory_type == Product.InventoryType.WEIGHT:
            rule = getattr(self.variant, "weight_purchase_rule", None)
            if rule:
                self.weight_rule = rule
                self.initial.update(
                    weight_pricing_unit=rule.pricing_unit,
                    minimum_weight=rule.minimum_grams,
                    purchase_increment=rule.increment_grams,
                    weight_presets="\n".join(f"{grams} g" for grams in rule.preset_grams),
                    allow_custom_weight=rule.allow_custom_weight,
                )
        self.initial.setdefault("variant_is_active", self.variant.is_active)
        if self.instance.category_id:
            self.initial.setdefault("parent_category", self.instance.category.parent_id)
        for name, value in {
            "sku": self.variant.sku,
            "unit": self.variant.inventory_unit,
            "barcode": self.variant.barcode,
            "package_content": self.variant.package_content,
            "regular_price": self.variant.regular_price,
            "cost": self.variant.cost,
            "sale_price": self.variant.sale_price,
            "is_on_sale": self.variant.is_on_sale,
        }.items():
            self.initial.setdefault(name, value)
        if "category" in self.fields:
            self.fields["category"].queryset = Category.objects.exclude(
                pk__in=Category.objects.parents()
            ).order_by("name")
        if "brand" in self.fields:
            self.fields["brand"].queryset = Brand.objects.filter(
                Q(is_active=True) | Q(pk=self.instance.brand_id)
            )
            self.fields[
                "brand"
            ].help_text = "Optional. Existing products may keep an inactive brand."

    def clean(self):
        cleaned = super().clean()
        inventory_type = cleaned.get("inventory_type") or self.instance.inventory_type
        if inventory_type:
            cleaned["unit"] = (
                ProductVariant.Unit.KG
                if inventory_type == Product.InventoryType.WEIGHT
                else ProductVariant.Unit.EACH
            )
        if inventory_type == Product.InventoryType.WEIGHT:
            if self.data.get("variants-TOTAL_FORMS") not in (None, "", "0"):
                self.add_error(None, "Weight products support a single default SKU.")
            self.clean_weight_rule(cleaned)
            for field in ("opening_stock", "low_stock_threshold"):
                if field in self.fields and cleaned.get(field) not in (None, "", "0"):
                    self.add_error(field, "Use stock adjustments to configure weight stock.")
        else:
            self.clean_stock_fields(cleaned.get("unit"), cleaned)
        category = cleaned.get("category")
        parent = cleaned.get("parent_category")
        if (
            category
            and "parent_category" in self.data
            and category.parent_id != (parent.pk if parent else None)
        ):
            self.add_error("category", "Choose a category within the selected parent.")
        if cleaned.get("is_active") and category:
            current = category
            seen = set()
            while current and current.pk not in seen:
                seen.add(current.pk)
                if not current.is_active:
                    self.add_error(
                        "is_active",
                        f'This product cannot be activated because the category "{current.name}" '
                        "is inactive. Activate that category first.",
                    )
                    break
                current = current.parent
        return cleaned

    def clean_weight_rule(self, cleaned):
        grams = {}
        for field, target in (
            ("minimum_weight", "minimum_grams"),
            ("purchase_increment", "increment_grams"),
        ):
            unit = cleaned.get(f"{field}_unit")
            raw = cleaned.get(field)
            if not raw or not unit:
                self.add_error(field, "Enter a positive weight and choose its unit.")
                continue
            try:
                value = weight_in_grams(raw, unit)
                if not value:
                    raise ValidationError("Enter a positive weight.")
                grams[target] = value
            except ValidationError as error:
                self.add_error(field, error)
        presets = []
        for line in (cleaned.get("weight_presets") or "").splitlines():
            if not line.strip():
                continue
            match = WEIGHT_PRESET.fullmatch(line.strip())
            if not match:
                self.add_error("weight_presets", "Enter one weight per line with kg or g.")
                break
            try:
                presets.append(weight_in_grams(match[1], match[2].lower()))
            except ValidationError as error:
                self.add_error("weight_presets", error)
                break
        if len(grams) != 2 or "weight_presets" in self.errors:
            return
        rule = self.weight_rule or WeightPurchaseRule()
        rule.pricing_unit = cleaned.get("weight_pricing_unit") or rule.pricing_unit or WeightUnit.KG
        rule.preset_grams = presets
        rule.allow_custom_weight = cleaned.get("allow_custom_weight", False)
        for field, value in grams.items():
            setattr(rule, field, value)
        try:
            rule.clean()
        except ValidationError as error:
            self.add_error("weight_presets", error.messages)
        else:
            self.weight_rule = rule

    def _post_clean(self):
        super()._post_clean()
        if self.errors:
            return
        for form_name, field in (
            ("sku", "sku"),
            ("unit", "inventory_unit"),
            ("barcode", "barcode"),
            ("package_content", "package_content"),
            ("regular_price", "regular_price"),
            ("cost", "cost"),
            ("sale_price", "sale_price"),
            ("is_on_sale", "is_on_sale"),
        ):
            setattr(self.variant, field, self.cleaned_data[form_name])
        if "product_editor" in self.data:
            self.variant.is_active = self.cleaned_data["variant_is_active"]
        try:
            self.variant.full_clean(
                exclude=["product", *(["sku"] if not self.variant.sku and self._creating else [])]
            )
        except ValidationError as error:
            for field, errors in error.message_dict.items():
                name = "unit" if field == "inventory_unit" else field
                self.add_error(name if name in self.fields else None, errors)

    def save(self, commit=True):
        product = super().save(commit=False)
        if self._creating:
            product._default_variant_initial = {
                "sku": self.variant.sku,
                "inventory_unit": self.variant.inventory_unit,
                "barcode": self.variant.barcode,
                "package_content": self.variant.package_content,
                "regular_price": self.variant.regular_price,
                "cost": self.variant.cost,
                "sale_price": self.variant.sale_price,
                "is_on_sale": self.variant.is_on_sale,
                "is_active": self.variant.is_active,
            }
        if commit:
            with transaction.atomic():
                product.save()
                self.save_variant()
                self.save_m2m()
        return product

    def save_variant(self, *, actor=None):
        if self._creating:
            self.variant = self.instance.default_variant
        else:
            self.variant.save()
        if self.instance.inventory_type == Product.InventoryType.WEIGHT:
            if self.weight_rule:
                self.weight_rule.variant = self.variant
                self.weight_rule.save()
        else:
            self.save_stock_settings(self.variant, creating=self._creating, actor=actor)
        return self.variant


class VariantForm(StockSettingsForm):
    class Meta:
        model = ProductVariant
        fields = [
            "sku",
            "is_default",
            "barcode",
            "inventory_unit",
            "package_content",
            "regular_price",
            "cost",
            "sale_price",
            "is_on_sale",
            "opening_stock",
            "low_stock_threshold",
            "attributes",
            "description",
            "is_active",
        ]
        widgets = {
            "attributes": forms.Textarea(attrs={"rows": 2}),
            "description": forms.Textarea(attrs={"rows": 3}),
            "is_active": forms.CheckboxInput(
                attrs={"role": "switch", "aria-label": "Variant is active"}
            ),
            "is_default": forms.CheckboxInput(
                attrs={"role": "switch", "aria-label": "Default variant"}
            ),
        }
        help_texts = {
            "sku": "Leave blank to generate a SKU for a new variant.",
            "package_content": "For example, 500 ml or a pack of 6.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.configure_stock_fields(self.instance)

    def clean(self):
        cleaned = super().clean()
        self.clean_stock_fields(cleaned.get("inventory_unit"), cleaned)
        return cleaned

    def _post_clean(self):
        # A new blank SKU is allocated during the atomic save, not during validation.
        if self.instance._state.adding and not self.data.get(self.add_prefix("sku"), "").strip():
            self._generated = True
        super()._post_clean()

    def _get_validation_exclusions(self):
        exclude = super()._get_validation_exclusions()
        # The locked save demotes the previous default before checking its constraint.
        exclude.add("is_default")
        if getattr(self, "_generated", False):
            exclude.add("sku")
        return exclude


class ProductPhotoForm(forms.ModelForm):
    class Meta:
        model = ProductPhoto
        fields = ["image", "alt_text", "position", "is_primary"]
        widgets = {
            "image": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"})
        }

    def _get_validation_exclusions(self):
        # The formset checks the selection; the locked save replaces the old primary.
        return super()._get_validation_exclusions() | {"is_primary"}

    def clean_image(self):
        return validate_photo_upload(self.cleaned_data["image"])


class VariantPhotoFormSet(forms.BaseInlineFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields["id"].queryset = (
            ProductPhoto.objects.filter(variant=self.instance)
            if self.instance.pk
            else ProductPhoto.objects.none()
        )

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        kept = [
            form for form in self.forms if form.cleaned_data and not form.cleaned_data.get("DELETE")
        ]
        if sum(bool(form.cleaned_data.get("is_primary")) for form in kept) > 1:
            raise ValidationError("Choose only one primary photo for this variant.")
        ids = [form.cleaned_data["id"].pk for form in kept if form.cleaned_data.get("id")]
        if len(ids) != len(set(ids)):
            raise ValidationError("A photo cannot appear more than once.")


ProductEditorPhotoFormSet = forms.inlineformset_factory(
    ProductVariant,
    ProductPhoto,
    form=ProductPhotoForm,
    formset=VariantPhotoFormSet,
    extra=0,
    can_delete=True,
    max_num=24,
    validate_max=True,
    absolute_max=24,
)


class ProductEditorVariantFormSet(forms.BaseInlineFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields["id"].queryset = self.get_queryset()
        posted = index is not None and self.is_bound
        form.photo_forms = ProductEditorPhotoFormSet(
            self.data if posted else None,
            self.files if posted else None,
            instance=form.instance,
            prefix=f"{form.prefix}-photos",
        )
        if posted:
            form.empty_permitted = False

    def clean(self):
        super().clean()
        selected_default = 0
        default_sku = self.data.get("sku", "").strip().casefold()
        missing_photos = False
        seen_ids = set()
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE"):
                continue
            variant_key = form.cleaned_data.get("id")
            if variant_key:
                if variant_key.pk != form.instance.pk:
                    raise ValidationError("Choose a variant belonging to this product.")
                if variant_key.pk in seen_ids:
                    raise ValidationError("A variant cannot appear more than once.")
                seen_ids.add(variant_key.pk)
            sku = form.cleaned_data.get("sku", "").strip().casefold()
            if sku and sku == default_sku:
                form.add_error("sku", "This SKU is already assigned to the default variant.")
            selected_default += bool(form.cleaned_data.get("is_default"))
            missing_photos |= not form.photo_forms.is_valid()
        if selected_default > 1:
            raise ValidationError("Choose only one default variant.")
        if missing_photos:
            raise ValidationError("Correct the highlighted errors in the Photos tab.")
