from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.shortcuts import render
from django.views.decorators.http import require_safe

from catalog.inventory import VARIANTS_WITH_STOCK
from catalog.models import Brand, Product
from catalog.shop_forms import ShopFilterForm
from catalog.shop_targeting import TARGET_ID_FIELDS, apply_catalog_targeting
from catalog.views import storefront_categories


@require_safe
def shop(request):
    categories = storefront_categories()
    top_categories = [entry for entry in categories if entry["category"].parent_id is None]
    roots = {}
    for entry in categories:
        category = entry["category"]
        roots[category.pk] = roots[category.parent_id] if category.parent_id else category
    products = (
        Product.objects.visible(category_ids=roots)
        .with_selling_price()
        .select_related("category")
        .prefetch_related(VARIANTS_WITH_STOCK)
    )
    counts = {}
    for row in products.order_by().values("category_id").annotate(total=Count("pk", distinct=True)):
        root_id = roots[row["category_id"]].pk
        counts[root_id] = counts.get(root_id, 0) + row["total"]
    for entry in top_categories:
        entry["product_count"] = counts.get(entry["category"].pk, 0)
    form = ShopFilterForm(request.GET, categories=categories)
    values = form.cleaned_data if form.is_valid() else {}
    if form.errors:
        products = products.none()
    else:
        if values["q"]:
            products = products.filter(
                Q(name__icontains=values["q"]) | Q(variants__sku__icontains=values["q"])
            )
        products = apply_catalog_targeting(products, values, categories)
        if values["unit"]:
            products = products.filter(
                variants__inventory_unit__in=values["unit"], variants__is_active=True
            )
        if values["stock"]:
            products = products.with_selling_stock()
            if values["stock"] == "in":
                products = products.filter(selling_stock__gt=0)
            else:
                products = products.filter(selling_stock=0)
    ordering = {
        "latest": [F("created_at").desc(nulls_last=True), "-pk"],
        "price": ["selling_price", "pk"],
        "price-desc": ["-selling_price", "pk"],
        "name": ["name", "pk"],
    }
    products = products.order_by(*ordering.get(values.get("sort"), ["name", "pk"]))
    page = Paginator(products, 25).get_page(request.GET.get("page"))
    for product in page:
        product.homepage_category = roots[product.category_id]
    parameters = request.GET.copy()
    parameters.pop("page", None)
    parameters.pop("per_page", None)
    applied_filters = []
    child_category_ids = {str(pk) for pk, root in roots.items() if pk != root.pk}
    if values:
        for name in TARGET_ID_FIELDS:
            if not values[name]:
                continue
            parameters.setlist(name, values[name])
            if name == "subcategory":
                continue
            labels = dict(form.fields[name].choices)
            for selected_value in values[name]:
                if name == "category" and selected_value in child_category_ids:
                    continue
                remaining = parameters.copy()
                remaining.setlist(
                    name, [value for value in values[name] if value != selected_value]
                )
                applied_filters.append((labels[selected_value], remaining.urlencode()))
        for name, label in (("sale", "Sale"), ("min_price", "Min. PKR"), ("max_price", "Max. PKR")):
            if values[name] in (None, ""):
                continue
            remaining = parameters.copy()
            remaining.pop(name)
            display_value = (
                dict(form.fields[name].choices)[values[name]]
                if name == "sale"
                else (f"{label} {values[name]:.2f}")
            )
            applied_filters.append((display_value, remaining.urlencode()))
    selected_categories = values.get("category", [])
    selected = next(iter(selected_categories), "")
    has_active_filters = (
        any(values.get(name) for name in (*TARGET_ID_FIELDS, "unit", "sale", "stock"))
        or values.get("min_price") is not None
        or values.get("max_price") is not None
    )
    context = {
        "homepage_categories": top_categories,
        "page_obj": page,
        "page_numbers": page.paginator.get_elided_page_range(
            page.number, on_each_side=2, on_ends=1
        ),
        "filter_form": form,
        "selected_categories": selected_categories,
        "category_filter_scrollable": len(top_categories) > 15,
        "has_active_filters": has_active_filters,
        "applied_filters": applied_filters,
        "filter_values": values,
        "brand_filter_choices": (
            Brand.objects.filter(Q(is_active=True) | Q(pk__in=values["brand"])).values_list(
                "pk", "name"
            )
            if values.get("brand")
            else ()
        ),
        "retained_filters": [
            (name, value)
            for name in ("unit", "stock", "subcategory")
            for value in parameters.getlist(name)
        ]
        + [("category", value) for value in selected_categories if value in child_category_ids],
        "query": request.GET.get("q", "")[:200],
        "selected": selected,
        "selected_category": next(
            (entry["category"] for entry in categories if str(entry["category"].pk) == selected),
            None,
        ),
        "filters_query": parameters.urlencode(),
        "search_parameters": [
            (name, value)
            for name, entries in parameters.lists()
            if name != "q"
            for value in entries
        ],
        "list_view": values.get("view") == "list",
    }
    return render(request, "catalog/shop/page.html", context)
