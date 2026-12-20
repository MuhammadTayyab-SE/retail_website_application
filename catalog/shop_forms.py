from django import forms
from django.db.models import Exists, OuterRef

from catalog.models import Brand, Product, ProductVariant
from catalog.shop_targeting import MAX_TARGET_IDS


class CatalogIdChoices(forms.MultipleChoiceField):
    """Validate and label only the catalog IDs submitted with this request."""

    def clean(self, value):
        values = self.to_python(value)
        if len(values) > MAX_TARGET_IDS or any(
            not item.isascii()
            or not item.isdecimal()
            or len(item) > 19
            or not 0 < int(item) <= 9223372036854775807
            for item in values
        ):
            raise forms.ValidationError("Enter valid catalog selections.")
        ids = {int(item) for item in values}
        records = self.queryset.in_bulk(ids)
        self.choices = [
            (
                str(pk),
                record.name if getattr(record, "shop_visible", True) else "Unavailable product",
            )
            for pk, record in sorted(records.items())
        ]
        return super().clean(list(dict.fromkeys(str(int(item)) for item in values)))


class ShopFilterForm(forms.Form):
    q = forms.CharField(required=False, max_length=200, label="Search products")
    category = forms.MultipleChoiceField(required=False)
    subcategory = forms.MultipleChoiceField(required=False)
    brand = CatalogIdChoices(required=False)
    product = CatalogIdChoices(required=False)
    unit = forms.MultipleChoiceField(required=False, choices=ProductVariant.Unit.choices)
    min_price = forms.DecimalField(
        required=False, min_value=0, max_digits=12, decimal_places=2, label="Minimum price"
    )
    max_price = forms.DecimalField(
        required=False, min_value=0, max_digits=12, decimal_places=2, label="Maximum price"
    )
    sale = forms.ChoiceField(
        required=False,
        choices=[("", "All products"), ("sale", "On sale"), ("regular", "Regular price")],
    )
    stock = forms.ChoiceField(
        required=False,
        choices=[("", "Any availability"), ("in", "In stock"), ("out", "Out of stock")],
    )
    sort = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Default sorting"),
            ("latest", "Sort by latest"),
            ("price", "Price: low to high"),
            ("price-desc", "Price: high to low"),
            ("name", "Product name: A to Z"),
        ],
    )
    view = forms.ChoiceField(required=False, choices=[("grid", "Grid"), ("list", "List")])

    def __init__(self, *args, categories, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["brand"].queryset = Brand.objects.all()
        public_products = Product.objects.visible(
            category_ids=[entry["category"].pk for entry in categories]
        )
        self.fields["product"].queryset = Product.objects.annotate(
            shop_visible=Exists(public_products.filter(pk=OuterRef("pk")))
        )
        category_ids = {str(entry["category"].pk) for entry in categories}
        # Resolve readable category links before validating against the live choices.
        if self.is_bound:
            category_names = {
                entry["category"].name.casefold(): str(entry["category"].pk) for entry in categories
            }
            data = self.data.copy()
            supplied = (
                data.getlist("category") if hasattr(data, "getlist") else data.get("category", [])
            )
            if isinstance(supplied, str):
                supplied = [supplied]
            resolved = [
                str(value)
                if str(value) in category_ids
                else category_names.get(str(value).strip().casefold(), str(value))
                for value in supplied
            ]
            if hasattr(data, "setlist"):
                data.setlist("category", resolved)
            else:
                data["category"] = resolved
            self.data = data
        self.fields["category"].choices = [
            (str(entry["category"].pk), entry["category"].name) for entry in categories
        ]
        self.fields["subcategory"].choices = [
            (str(entry["category"].pk), entry["path"])
            for entry in categories
            if entry["category"].parent_id is not None
        ]

    def clean(self):
        values = super().clean()
        minimum, maximum = values.get("min_price"), values.get("max_price")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise forms.ValidationError("Minimum price must not exceed maximum price.")
        return values
