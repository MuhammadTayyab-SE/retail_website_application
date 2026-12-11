from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_safe

from catalog.inventory import VARIANTS_WITH_STOCK, quantity_text
from catalog.models import Product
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
                "stock": quantity_text(variant.available_stock),
                "in_stock": variant.available_stock > 0,
                "step": "0.1" if variant.inventory_unit == "kg" else "1",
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
