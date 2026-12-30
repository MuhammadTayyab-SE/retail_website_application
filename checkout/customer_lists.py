from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from access.customer_views import (
    CUSTOMER_LIST_PAGE_SIZE,
    account_form,
    account_page,
    customer_required,
)
from catalog.inventory import VARIANTS_WITH_STOCK, quantity_text
from catalog.models import Product, ProductVariant
from checkout.customer_cart import add_to_cart
from checkout.models import CustomerCart, ShoppingListItem
from checkout.services import CheckoutError
from checkout.views import request_json


class ListNameForm(forms.Form):
    name = forms.CharField(max_length=80)

    def clean_name(self):
        name = self.cleaned_data["name"]
        if name.casefold() == "wishlist":
            raise forms.ValidationError("Choose a name other than Wishlist.")
        return name


class SelectionForm(forms.Form):
    variant = forms.ModelChoiceField(
        queryset=ProductVariant.objects.none(),
        required=False,
        label="Product option",
        empty_label="Choose later",
    )
    quantity = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        label="Preferred quantity",
    )

    def __init__(self, *args, product, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["variant"].queryset = product.variants.filter(is_active=True)

    def clean(self):
        data = super().clean()
        variant = data.get("variant")
        quantity = data.get("quantity")
        if not variant and quantity is not None:
            self.add_error("quantity", "Choose a product option to save a preferred quantity.")
        if variant:
            quantity = quantity or Decimal("1")
            if variant.inventory_unit != "kg" and quantity != quantity.to_integral_value():
                self.add_error("quantity", "Enter a whole number for this product option.")
            else:
                data["quantity"] = quantity
        return data


class SaveProductForm(SelectionForm):
    shopping_list = forms.ModelChoiceField(queryset=None, required=False)
    new_list = forms.CharField(max_length=80, required=False, label="New list name")

    def __init__(self, *args, profile, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["shopping_list"].queryset = profile.shopping_lists.all()

    def clean(self):
        data = super().clean()
        if not data.get("shopping_list") and not self.errors.keys() & {"shopping_list", "new_list"}:
            name = data.get("new_list", "")
            if not name:
                self.add_error(None, "Choose a list or enter a name for a new one.")
            elif name.casefold() == "wishlist":
                self.add_error("new_list", "Choose a name other than Wishlist.")
        return data


def default_wishlist(profile):
    return profile.shopping_lists.get_or_create(is_wishlist=True, defaults={"name": "Wishlist"})[0]


@require_GET
@never_cache
def storefront_wishlist(request):
    return render(
        request,
        "catalog/storefront/wishlist.html",
        {"page_title": "My wishlist", "page_size": CUSTOMER_LIST_PAGE_SIZE},
    )


@account_page
@require_GET
@customer_required
def account_wishlist(request, profile):
    return render(
        request,
        "catalog/storefront/account_wishlist.html",
        {
            "page_title": "My wishlist",
            "account_navigation": True,
            "page_size": CUSTOMER_LIST_PAGE_SIZE,
        },
    )


@require_GET
@never_cache
def wishlist_products(request):
    raw = request.GET.get("ids", "").split(",")
    if len(raw) > 100 or any(
        not item.isascii() or not item.isdecimal() or len(item) > 18 for item in raw
    ):
        return JsonResponse({"error": "Invalid wishlist products."}, status=400)
    ids = list(dict.fromkeys(map(int, raw)))
    products = (
        Product.objects.visible()
        .filter(pk__in=ids)
        .select_related("category")
        .prefetch_related(VARIANTS_WITH_STOCK)
    )
    by_id = {product.pk: product for product in products}
    return render(
        request,
        "catalog/storefront/wishlist-products.html",
        {
            "saved_products": [(pk, by_id.get(pk)) for pk in ids],
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def wishlist_state(request, profile):
    if request.method == "POST":
        try:
            data = request_json(request)
            additions = data.get("add", [])
            removals = data.get("remove", [])
            for ids in (additions, removals):
                if (
                    not isinstance(ids, list)
                    or len(ids) > 100
                    or any(type(pk) is not int or not 0 < pk < 10**18 for pk in ids)
                ):
                    raise CheckoutError("Invalid wishlist products.")
        except CheckoutError as error:
            return JsonResponse({"error": str(error)}, status=400)
        with transaction.atomic():
            wishlist = profile.shopping_lists.select_for_update().get(
                pk=default_wishlist(profile).pk
            )
            wishlist.items.filter(product_id__in=removals).delete()
            existing = set(
                wishlist.items.filter(product_id__in=additions).values_list("product_id", flat=True)
            )
            available = Product.objects.visible().filter(pk__in=set(additions) - existing)
            wishlist.items.bulk_create(
                [
                    wishlist.items.model(shopping_list=wishlist, product=product)
                    for product in available
                ],
                ignore_conflicts=True,
            )
    products = profile.shopping_lists.filter(is_wishlist=True).values_list(
        "items__product_id", flat=True
    )
    return JsonResponse({"products": sorted({pk for pk in products if pk is not None})})


@account_page
@require_GET
@customer_required
def lists(request, profile):
    page = Paginator(
        profile.shopping_lists.filter(is_wishlist=False), CUSTOMER_LIST_PAGE_SIZE
    ).get_page(request.GET.get("page"))
    return render(
        request,
        "catalog/storefront/account_lists.html",
        {
            "page_title": "Shopping lists",
            "account_navigation": True,
            "lists": page,
        },
    )


@account_page
@require_GET
@customer_required
def list_detail(request, profile, pk):
    selected = get_object_or_404(profile.shopping_lists, pk=pk)
    entries = (
        selected.items.select_related("product", "variant", "variant__inventory_balance")
        .annotate(visible=Exists(Product.objects.visible().filter(pk=OuterRef("product_id"))))
        .prefetch_related(
            Prefetch(
                "product__variants",
                queryset=ProductVariant.objects.filter(is_active=True).select_related(
                    "inventory_balance"
                ),
                to_attr="available_options",
            )
        )
    )
    page = Paginator(entries, CUSTOMER_LIST_PAGE_SIZE).get_page(request.GET.get("page"))
    for entry in page:
        entry.display_option = entry.variant or next(iter(entry.product.available_options), None)
    return render(
        request,
        "catalog/storefront/account_lists.html",
        {
            "page_title": selected.name,
            "account_navigation": True,
            "shopping_list": selected,
            "entries": page,
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def list_name(request, profile, pk=None):
    named = profile.shopping_lists.filter(is_wishlist=False)
    selected = get_object_or_404(named, pk=pk) if pk else None
    title = "Rename shopping list" if selected else "Create shopping list"
    form = ListNameForm(
        request.POST if request.method == "POST" else None,
        initial={"name": selected.name} if selected else None,
    )
    if request.method == "POST" and form.is_valid():
        name = form.cleaned_data["name"]
        try:
            with transaction.atomic():
                if selected:
                    updated = get_object_or_404(named.select_for_update(), pk=pk)
                    updated.name = name
                    updated.save(update_fields=("name",))
                else:
                    updated = profile.shopping_lists.create(name=name)
        except IntegrityError:
            if not named.exclude(pk=pk).filter(name__iexact=name).exists():
                raise
            form.add_error("name", "You already have a shopping list with that name.")
        else:
            return redirect("customer:list-detail", pk=updated.pk)
    return account_form(request, title, "Save list", form, account_navigation=True)


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def list_delete(request, profile, pk):
    if request.method == "POST":
        with transaction.atomic():
            selected = get_object_or_404(
                profile.shopping_lists.select_for_update(), pk=pk, is_wishlist=False
            )
            selected.delete()
        return redirect("customer:lists")
    selected = get_object_or_404(profile.shopping_lists, pk=pk, is_wishlist=False)
    return account_form(
        request,
        "Delete shopping list",
        "Delete list",
        confirm=True,
        notice=f"Delete {selected.name} and its saved items?",
        account_navigation=True,
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def save_product(request, profile, product_id):
    product = get_object_or_404(Product.objects.visible(), pk=product_id)
    options = product.variants.filter(is_active=True)[:2]
    form = SaveProductForm(
        request.POST if request.method == "POST" else None,
        profile=profile,
        product=product,
        # A product with one option needs no choice before it can go in the cart.
        initial={"variant": options[0] if len(options) == 1 else None},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            owned = profile.shopping_lists.select_for_update()
            if data["shopping_list"]:
                target = get_object_or_404(owned, pk=data["shopping_list"].pk)
            else:
                # Locking the profile keeps a double tap from creating the list twice.
                type(profile).objects.select_for_update().get(pk=profile.pk)
                name = data["new_list"]
                target = owned.filter(name__iexact=name).first() or profile.shopping_lists.create(
                    name=name
                )
            target.items.update_or_create(
                product=product,
                variant=data["variant"],
                defaults={"quantity": data["quantity"]},
            )
        messages.success(request, f"{product.name} was saved to {target.name}.")
        return redirect("customer:list-detail", pk=target.pk)
    saved = ShoppingListItem.objects.filter(shopping_list=OuterRef("pk"), product=product)
    return render(
        request,
        "catalog/storefront/account_save_product.html",
        {
            "page_title": "Add to a list",
            "account_navigation": True,
            "form": form,
            "product": product,
            "shopping_lists": profile.shopping_lists.filter(is_wishlist=False).annotate(
                has_product=Exists(saved)
            ),
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def edit_list_item(request, profile, pk, item_id):
    target = get_object_or_404(profile.shopping_lists, pk=pk)
    item = get_object_or_404(target.items.select_related("product"), pk=item_id)
    form = SelectionForm(
        request.POST if request.method == "POST" else None,
        product=item.product,
        initial={"variant": item.variant_id, "quantity": item.quantity},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            target = get_object_or_404(profile.shopping_lists.select_for_update(), pk=pk)
            item = get_object_or_404(target.items, pk=item_id)
            if item.variant_id != (data["variant"].pk if data["variant"] else None):
                target.items.update_or_create(
                    product=item.product,
                    variant=data["variant"],
                    defaults={"quantity": data["quantity"]},
                )
                item.delete()
            else:
                item.quantity = data["quantity"]
                item.save(update_fields=("quantity",))
        messages.success(request, "Saved product options were updated.")
        return redirect("customer:list-detail", pk=pk)
    return account_form(
        request,
        "Edit saved product",
        "Save options",
        form,
        notice=item.product.name,
        account_navigation=True,
    )


@account_page
@require_POST
@customer_required
def remove_list_item(request, profile, pk, item_id):
    with transaction.atomic():
        target = get_object_or_404(profile.shopping_lists.select_for_update(), pk=pk)
        get_object_or_404(target.items, pk=item_id).delete()
    return redirect("customer:list-detail", pk=pk)


@account_page
@require_POST
@customer_required
def list_to_cart(request, profile, pk, item_id=None):
    target = get_object_or_404(profile.shopping_lists, pk=pk)
    entries = target.items.select_related("product")
    entries = [get_object_or_404(entries, pk=item_id)] if item_id else list(entries[:101])
    if len(entries) > 100:
        messages.warning(request, "Only the first 100 saved items can be added at once.")
    additions = []
    for entry in entries[:100]:
        if entry.variant_id:
            additions.append(
                (
                    entry.product.name,
                    {
                        "id": f"live-{entry.product_id}:{entry.variant_id}",
                        "quantity": quantity_text(entry.quantity),
                    },
                )
            )
        else:
            messages.warning(request, f"Choose a product option for {entry.product.name} first.")
    if additions:
        with transaction.atomic():
            cart, _ = CustomerCart.objects.select_for_update().get_or_create(customer=profile)
            results, unavailable = add_to_cart(cart, (line for _, line in additions))
        if unavailable:
            messages.warning(request, "Some items already in your cart are no longer available.")
        added = results.count("")
        if added:
            messages.success(
                request, f"{added} saved item{'s' if added != 1 else ''} added to your cart."
            )
        for (name, _), error in zip(additions, results, strict=True):
            if error:
                messages.warning(request, f"{name} could not be added. {error}")
    return redirect("customer:list-detail", pk=pk)
