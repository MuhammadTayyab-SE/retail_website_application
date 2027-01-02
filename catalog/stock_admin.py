from decimal import Decimal
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_safe

from catalog.inventory import (
    KG_QUANTITY_STEP,
    record_stock_movement,
    set_stock_threshold,
    stock_input,
)
from catalog.models import InventoryBalance, Product, ProductVariant, StockMovement
from catalog.weights import WeightUnit
from config.admin import site
from config.admin_lists import list_filter

STOCK_FILTERS = (
    ("", "All live variants"),
    ("low", "Low stock"),
    ("out", "Out of stock"),
    ("below_minimum", "Below minimum purchase weight"),
    ("in", "In stock"),
    ("archived", "Archived"),
)


def can_adjust_stock(user):
    return user.has_perm("catalog.adjust_variant_stock")


def require_stock_view(request):
    if not (
        request.user.has_perm("catalog.view_inventorybalance") or can_adjust_stock(request.user)
    ):
        raise PermissionDenied


def stock_context(request, title, **context):
    return {
        **site.each_context(request),
        "workspace_header": title,
        "title": title,
        "can_adjust_stock": can_adjust_stock(request.user),
        **context,
    }


@require_safe
def stock_overview(request, section="overview"):
    require_stock_view(request)
    if section == "adjustments" and not can_adjust_stock(request.user):
        raise PermissionDenied
    titles = {"overview": "Stock Overview", "adjustments": "Adjustments", "history": "History"}
    filters = STOCK_FILTERS[:-1] if section == "adjustments" else STOCK_FILTERS
    query = request.GET.get("q", "").replace("\x00", "").strip()[:100]
    status = request.GET.get("status", "")
    if status not in dict(filters):
        status = ""
    if status == "archived":
        rows = InventoryBalance.objects.filter(variant__isnull=True).order_by("product_name", "pk")
        if query:
            rows = rows.filter(
                Q(product_name__icontains=query)
                | Q(variant_label__icontains=query)
                | Q(sku__icontains=query)
            )
    else:
        rows = ProductVariant.objects.select_related(
            "product", "inventory_balance", "weight_purchase_rule"
        ).order_by("product__name", "-is_default", "sku", "pk")
        if query:
            rows = rows.filter(
                Q(product__name__icontains=query)
                | Q(sku__icontains=query)
                | Q(package_content__icontains=query)
                | Q(attributes__icontains=query)
            )
        if status:
            rows = rows.alias(
                available=Coalesce(
                    F("inventory_balance__on_hand") - F("inventory_balance__reserved"), Decimal(0)
                ),
                threshold=Coalesce(F("inventory_balance__low_stock_threshold"), Decimal(0)),
            )
            if status == "low":
                rows = rows.filter(available__gt=0, available__lte=F("threshold"))
            elif status == "out":
                rows = rows.filter(available=0)
            elif status == "in":
                rows = rows.filter(available__gt=F("threshold"))
            elif status == "below_minimum":
                rows = rows.filter(
                    available__gt=0, available__lt=F("weight_purchase_rule__minimum_grams")
                )
            if status in {"low", "in"}:
                rows = rows.filter(
                    Q(weight_purchase_rule__isnull=True)
                    | Q(available__gte=F("weight_purchase_rule__minimum_grams"))
                )
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return TemplateResponse(
        request,
        "retail_admin/stock_overview.html",
        stock_context(
            request,
            titles[section],
            section=section,
            page=page,
            query=query,
            list_filters=[
                list_filter(request, "status", "Stock status", filters[0][1], filters[1:])
                | {"selected": status}
            ],
            archived=status == "archived",
        ),
    )


@require_safe
def stock_history(request, variant_id):
    require_stock_view(request)
    variant = (
        ProductVariant.objects.select_related("product", "inventory_balance")
        .filter(pk=variant_id)
        .first()
    )
    archived = (
        None
        if variant
        else get_object_or_404(InventoryBalance, variant_key=variant_id, variant__isnull=True)
    )
    movements = StockMovement.objects.filter(variant_key=variant_id)
    page = Paginator(movements, 25).get_page(request.GET.get("page"))
    return TemplateResponse(
        request,
        "retail_admin/stock_history.html",
        stock_context(request, "Stock history", variant=variant, archived=archived, page=page),
    )


class AdjustmentForm(forms.Form):
    quantity = forms.CharField(label="Quantity change")
    unit = forms.ChoiceField(label="Weight unit", choices=WeightUnit.choices, initial=WeightUnit.KG)
    action = forms.ChoiceField(
        label="Stock action",
        choices=[
            (StockMovement.Kind.ADJUSTMENT, "Add or remove stock"),
            (StockMovement.Kind.OPENING, "Record opening stock"),
            (StockMovement.Kind.SET, "Set stock level"),
            ("threshold", "Set low-stock threshold"),
        ],
    )
    reason = forms.CharField(max_length=255, widget=forms.Textarea(attrs={"rows": 3}))
    operation_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)

    def __init__(self, variant, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.variant = variant
        unit = variant.stock_unit
        if unit == WeightUnit.G:
            self.fields["quantity"].label = "Weight"
            self.fields["quantity"].help_text = (
                "Use a negative weight to remove stock. Opening stock, set stock and "
                "low-stock thresholds accept nonnegative weights."
            )
            self.fields["quantity"].widget = forms.NumberInput(attrs={"step": "any"})
            return
        self.fields.pop("unit")
        self.fields.pop("action")
        step = KG_QUANTITY_STEP if unit == ProductVariant.Unit.KG else 1
        self.fields["quantity"].widget = forms.NumberInput(attrs={"step": step})
        self.fields["quantity"].help_text = f"Enter a positive or negative amount in {unit}."

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        try:
            quantity = stock_input(cleaned["quantity"], self.variant, cleaned.get("unit"))
            action = cleaned.get("action", StockMovement.Kind.ADJUSTMENT)
            if action == StockMovement.Kind.ADJUSTMENT and quantity == 0:
                raise ValidationError("Enter a nonzero quantity change.")
            if action != StockMovement.Kind.ADJUSTMENT and quantity < 0:
                raise ValidationError("Enter a nonnegative weight.")
        except ValidationError as error:
            self.add_error("quantity", error)
        else:
            cleaned["quantity"] = quantity
        return cleaned


@require_http_methods(["GET", "POST"])
def stock_adjustment(request, variant_id):
    if not can_adjust_stock(request.user):
        raise PermissionDenied
    variant = get_object_or_404(
        ProductVariant.objects.select_related("product", "inventory_balance"), pk=variant_id
    )
    form = AdjustmentForm(variant, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            action = form.cleaned_data.get("action", StockMovement.Kind.ADJUSTMENT)
            if action == "threshold":
                set_stock_threshold(variant, form.cleaned_data["quantity"])
            else:
                record_stock_movement(
                    variant,
                    kind=action,
                    amount=form.cleaned_data["quantity"],
                    operation_key=f"adjustment:{form.cleaned_data['operation_key']}",
                    reason=form.cleaned_data["reason"],
                    actor=request.user,
                )
        except (Product.DoesNotExist, ProductVariant.DoesNotExist):
            form.add_error(None, "This variant is no longer available.")
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request,
                "Low-stock threshold saved."
                if action == "threshold"
                else "Stock adjustment recorded.",
            )
            return HttpResponseRedirect(reverse("admin:catalog_stock_history", args=[variant.pk]))
    return TemplateResponse(
        request,
        "retail_admin/stock_adjustment.html",
        stock_context(request, "Adjust stock", variant=variant, form=form),
    )
