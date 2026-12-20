from django import forms
from django.db.models import Q
from django.urls import reverse

from catalog.banner_placements import CATEGORY_RAIL
from catalog.forms import validate_photo_upload
from catalog.models import Banner, Brand, Category, Product
from catalog.shop_targeting import MAX_TARGET_IDS, TARGET_ID_FIELDS

BANNER_LOOKUP_PERMISSIONS = {
    "placement_category": ("parentcategory", "category"),
    "category": ("parentcategory", "category"),
    "subcategory": ("category", "parentcategory"),
    "brand": ("brand",),
    "product": ("product",),
}


def can_lookup_banner_targets(user, field):
    return any(
        user.has_perm(f"catalog.{action}_{model}")
        for model in BANNER_LOOKUP_PERMISSIONS[field]
        for action in ("view", "change")
    )


class LookupSelect(forms.Select):
    def optgroups(self, name, value, attrs=None):
        original = self.choices
        ids = [
            item
            for item in value
            if item
            and item.isascii()
            and item.isdecimal()
            and len(item) <= 19
            and int(item) <= 2**63 - 1
        ]
        choices = [(str(obj.pk), str(obj)) for obj in original.queryset.filter(pk__in=ids)]
        self.choices = choices if self.allow_multiple_selected else [("", "---------"), *choices]
        try:
            return super().optgroups(name, value, attrs)
        finally:
            self.choices = original


class LookupMultiple(LookupSelect, forms.SelectMultiple):
    allow_multiple_selected = True


class BannerForm(forms.ModelForm):
    category = forms.ModelMultipleChoiceField(
        label="Categories", queryset=Category.objects.none(), required=False, widget=LookupMultiple
    )
    subcategory = forms.ModelMultipleChoiceField(
        label="Subcategories",
        queryset=Category.objects.none(),
        required=False,
        widget=LookupMultiple,
    )
    brand = forms.ModelMultipleChoiceField(
        label="Brands", queryset=Brand.objects.none(), required=False, widget=LookupMultiple
    )
    product = forms.ModelMultipleChoiceField(
        label="Products", queryset=Product.objects.none(), required=False, widget=LookupMultiple
    )

    class Meta:
        model = Banner
        exclude = ["target_ids", "archived_at"]
        widgets = {"placement_category": LookupSelect}

    class Media:
        css = {"screen": ("admin/css/vendor/select2/select2.min.css", "admin/css/autocomplete.css")}
        js = (
            "admin/js/vendor/jquery/jquery.min.js",
            "admin/js/vendor/select2/select2.full.min.js",
            "admin/js/jquery.init.js",
            "catalog/admin/banner-form.js",
        )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if "placement" not in self.fields:
            return
        from catalog.views import storefront_categories

        self.allowed_lookups = {
            name for name in BANNER_LOOKUP_PERMISSIONS if can_lookup_banner_targets(user, name)
        }
        self.fields["placement"].widget.attrs["data-banner-placement"] = ""
        self.fields["target_mode"].widget.attrs["data-banner-target-mode"] = ""
        category_ids = [entry["category"].pk for entry in storefront_categories()]
        visible_categories = Q(pk__in=category_ids)
        self.fields["placement_category"].queryset = Category.objects.filter(
            (Q(parent__isnull=True) & visible_categories)
            | Q(pk=self.instance.placement_category_id)
        )
        saved = self.instance.target_ids
        self.fields["category"].queryset = Category.objects.filter(
            (Q(parent__isnull=True) & visible_categories) | Q(pk__in=saved.get("category", []))
        )
        self.fields["subcategory"].queryset = Category.objects.filter(
            (Q(parent__isnull=False) & visible_categories) | Q(pk__in=saved.get("subcategory", []))
        )
        self.fields["brand"].queryset = Brand.objects.filter(
            Q(is_active=True) | Q(pk__in=saved.get("brand", []))
        )
        self.fields["product"].queryset = Product.objects.filter(
            Q(pk__in=Product.objects.visible(category_ids=category_ids).values("pk"))
            | Q(pk__in=saved.get("product", []))
        )
        for name in TARGET_ID_FIELDS:
            self.initial[name] = self.instance.target_ids.get(name, [])
            if name not in self.allowed_lookups:
                self.fields[name].disabled = True
                self.fields[name].queryset = self.fields[name].queryset.none()
                self.initial[name] = []
        for name in BANNER_LOOKUP_PERMISSIONS:
            field = self.fields[name]
            if name in self.allowed_lookups:
                field.widget.attrs["data-banner-lookup"] = reverse(
                    "admin:catalog_banner_lookup", args=[name]
                )
            else:
                field.disabled = True
                field.help_text = "Catalog view permission is required to change this selection."
        if not self.instance.pk and self.initial.get("placement") == CATEGORY_RAIL:
            placement = self.initial.get("placement_category")
            if placement and "category" in self.allowed_lookups:
                self.initial.update(category=[placement], target_mode=Banner.Targeting.FILTERED)
        if self.is_bound and self.data.get("target_mode") == Banner.Targeting.ALL:
            self.data = self.data.copy()
            for name in (*TARGET_ID_FIELDS, "sale_only", "min_price", "max_price"):
                self.data.pop(name, None)

    def clean_desktop_image(self):
        return validate_photo_upload(self.cleaned_data["desktop_image"])

    def clean_mobile_image(self):
        return validate_photo_upload(self.cleaned_data["mobile_image"])

    def clean(self):
        values = super().clean()
        if values.get("placement") != CATEGORY_RAIL:
            values["placement_category"] = None
        if values.get("target_mode") == Banner.Targeting.ALL:
            return values
        for name in TARGET_ID_FIELDS:
            if name not in self.allowed_lookups or name not in values:
                continue
            records = values[name]
            ids = [record.pk for record in records]
            if len(ids) > MAX_TARGET_IDS:
                self.add_error(name, f"Choose up to {MAX_TARGET_IDS} selections.")
            self.instance.target_ids[name] = sorted(ids)
        return values
