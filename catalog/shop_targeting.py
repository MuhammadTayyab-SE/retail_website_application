TARGET_ID_FIELDS = ("category", "subcategory", "brand", "product")
MAX_TARGET_IDS = 50


def apply_catalog_targeting(products, values, categories):
    """Apply the shared Shop predicates to the caller's visible product queryset."""
    for name in ("category", "subcategory"):
        selected = {int(value) for value in values.get(name, [])}
        if selected:
            for entry in categories:
                category = entry["category"]
                if category.parent_id in selected:
                    selected.add(category.pk)
            products = products.filter(category_id__in=selected)
    if values.get("brand"):
        products = products.filter(brand_id__in=values["brand"])
    if values.get("product"):
        products = products.filter(pk__in=values["product"])
    if values.get("min_price") is not None:
        products = products.filter(selling_price__gte=values["min_price"])
    if values.get("max_price") is not None:
        products = products.filter(selling_price__lte=values["max_price"])
    if values.get("sale"):
        products = products.filter(display_on_sale=values["sale"] == "sale")
    return products
