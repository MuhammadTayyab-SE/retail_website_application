from django.db.models import Case, Exists, F, OuterRef, Prefetch, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from catalog.inventory import KG_QUANTITY_STEP, VARIANTS_WITH_STOCK, quantity_text
from catalog.models import Product, ProductPhoto, ProductVariant
from catalog.views import storefront_categories


@require_safe
def product_detail(request, pk):
    product = get_object_or_404(
        Product.objects.visible().select_related("category").prefetch_related(VARIANTS_WITH_STOCK),
        pk=pk,
    )
    variants = [variant for variant in product.variants.all() if variant.is_active]
    photos = [
        {
            "src": reverse("public-product-photo", args=[photo.pk]),
            "alt": photo.alt_text or product.name,
            "variant": str(photo.variant_id),
        }
        for variant in variants
        for photo in sorted(
            variant.photos.all(), key=lambda photo: (not photo.is_primary, photo.position, photo.pk)
        )
    ]
    options = []
    for variant in variants:
        variant.product = product
        stock = variant.available_stock
        options.append(
            {
                "id": str(variant.pk),
                "sku": variant.sku,
                "label": variant.label,
                "unit": variant.inventory_unit,
                "price": str(variant.selling_price),
                "regular_price": str(variant.regular_price),
                "is_on_sale": variant.is_on_sale,
                "discount": str(variant.discount_percentage) if variant.is_on_sale else "",
                "stock": quantity_text(stock),
                "in_stock": stock > 0,
                "step": str(KG_QUANTITY_STEP) if variant.inventory_unit == "kg" else "1",
                "initial_quantity": quantity_text(min(1, stock)) if stock > 0 else "1",
                "description": variant.description or product.description,
            }
        )
    selected = next(
        (option for option in options if option["id"] == request.GET.get("variant")), options[0]
    )
    selected_photos = [photo for photo in photos if photo["variant"] == selected["id"]]
    categories = storefront_categories()
    return render(
        request,
        "catalog/product/page.html",
        {
            "product": product,
            "options": options,
            "selected_option": selected,
            "selected_photos": selected_photos,
            "has_variants": len(variants) > 1,
            "has_available_variants": any(option["in_stock"] for option in options),
            "homepage_categories": [
                entry for entry in categories if entry["category"].parent_id is None
            ],
            "product_data": {
                "options": options,
                "photos": photos,
                "selected": selected["id"],
                "name": product.name,
                "product": str(product.pk),
            },
        },
    )


@require_safe
@never_cache
def similar_products(request, pk):
    categories = {entry["category"].pk: entry["category"] for entry in storefront_categories()}
    category_id = (
        Product.objects.visible(category_ids=categories)
        .filter(pk=pk)
        .order_by("pk")
        .values_list("category_id", flat=True)
        .first()
    )
    if category_id is None:
        return JsonResponse({"error": "Product not found."}, status=404)

    category = categories[category_id]
    scope = {category_id}
    if category.parent_id is not None:
        scope.add(category.parent_id)
        # storefront_categories visits each reachable parent before its children.
        for candidate in categories.values():
            if candidate.parent_id in scope:
                scope.add(candidate.pk)

    buyable_variants = ProductVariant.objects.filter(
        is_active=True, inventory_balance__on_hand__gt=F("inventory_balance__reserved")
    )
    card_variants = (
        buyable_variants.order_by("product_id", *ProductVariant._meta.ordering)
        .distinct("product_id")
        .select_related("inventory_balance")
        .prefetch_related(Prefetch("photos", queryset=ProductPhoto.objects.filter(is_primary=True)))
    )
    products = (
        Product.objects.visible(category_ids=scope)
        .exclude(pk=pk)
        .filter(Exists(buyable_variants.filter(product_id=OuterRef("pk"))))
        .select_related("category")
        .alias(category_rank=Case(When(category_id=category_id, then=0), default=1))
        .order_by("category_rank", "name", "pk")
        .prefetch_related(Prefetch("variants", queryset=card_variants))[:8]
    )
    cards = []
    for product in products:
        variant = product.display_variant
        if variant is None:  # Stock may change between the product and variant queries.
            continue
        detail_url = reverse("product-detail", args=[product.pk], query={"variant": variant.pk})
        cards.append((product, detail_url))
    html = render_to_string("catalog/product/similar_cards.html", {"cards": cards}, request=request)
    return JsonResponse({"count": len(cards), "html": html.strip()})
