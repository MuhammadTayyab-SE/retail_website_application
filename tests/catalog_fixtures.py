"""Synthetic catalog builders using the current variant-owned schema."""

from catalog.inventory import record_stock_movement
from catalog.models import InventoryBalance, Product, ProductPhoto, StockMovement


def new_product(
    *,
    sku="",
    unit="each",
    barcode="",
    package_content="",
    stock=0,
    regular_price=0,
    cost=None,
    sale_price=None,
    is_on_sale=False,
    **fields,
):
    product = Product(**fields)
    product._default_variant_initial = {
        "sku": sku,
        "inventory_unit": unit,
        "barcode": barcode,
        "package_content": package_content,
        "regular_price": regular_price,
        "cost": cost,
        "sale_price": sale_price,
        "is_on_sale": is_on_sale,
    }
    product._fixture_stock = stock
    return product


def create_product(**fields):
    return create_products([new_product(**fields)])[0]


def create_products(products):
    for product in products:
        product.save()
        if product._fixture_stock:
            set_variant_stock(product.default_variant, product._fixture_stock)
    return products


def set_variant_stock(variant, stock):
    if not InventoryBalance.objects.filter(variant=variant).update(on_hand=stock):
        record_stock_movement(
            variant,
            kind=StockMovement.Kind.OPENING,
            amount=stock,
            operation_key=f"opening:{variant.pk}",
            reason="Synthetic opening stock",
        )


def create_photo(*, product=None, variant=None, **fields):
    if variant is None:
        variant = product.default_variant
    return ProductPhoto.objects.create(variant=variant, **fields)
