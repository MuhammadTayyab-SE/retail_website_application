from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch

from catalog.models import InventoryBalance, Product, ProductVariant, StockMovement
from catalog.weights import MAX_WEIGHT_GRAMS, WeightUnit, weight_in_grams

MAX_STOCK = Decimal("9999999999.99")
KG_QUANTITY_STEP = Decimal("0.01")
VARIANTS_WITH_STOCK = Prefetch(
    "variants",
    queryset=ProductVariant.objects.select_related("inventory_balance").prefetch_related("photos"),
)


def quantity_text(value):
    return format(Decimal(value).normalize(), "f")


def stock_quantity(value, unit):
    if type(value) not in (Decimal, int, str):
        raise ValidationError("Enter a valid stock quantity.")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValidationError("Enter a valid stock quantity.") from exc
    maximum = MAX_WEIGHT_GRAMS if unit == WeightUnit.G else MAX_STOCK
    if not amount.is_finite() or abs(amount) > maximum:
        raise ValidationError("Enter a valid stock quantity.")
    quantum = KG_QUANTITY_STEP if unit == ProductVariant.Unit.KG else Decimal("1")
    rounded = amount.quantize(quantum)
    if amount != rounded:
        raise ValidationError(f"Enter stock quantities in increments of {quantum} {unit}.")
    return rounded


def stock_input(value, variant, input_unit=None):
    if variant.stock_unit != WeightUnit.G:
        return stock_quantity(value, variant.stock_unit)
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("-"):
            return -weight_in_grams(value[1:], input_unit)
    return weight_in_grams(value, input_unit)


def locked_variant(variant):
    # Checkout locks all parent products by PK, then all variants by PK, before balances.
    product = (
        Product.objects.select_for_update()
        .only("pk", "name", "inventory_type")
        .get(pk=variant.product_id)
    )
    variant = ProductVariant.objects.select_for_update().get(pk=variant.pk, product_id=product.pk)
    variant.product = product
    return variant


def locked_balance(variant):
    balance = InventoryBalance.objects.select_for_update().filter(variant=variant).first()
    if balance is None:
        balance = InventoryBalance(
            variant=variant,
            variant_key=variant.pk,
            product_key=variant.product_id,
            inventory_unit=variant.stock_unit,
        )
    elif balance.inventory_unit != variant.stock_unit:
        raise ValidationError("An inventory unit cannot change after stock tracking starts.")
    balance.sku = variant.sku
    balance.product_name = variant.product.name
    balance.variant_label = variant.label
    return balance


@transaction.atomic
def record_stock_movement(variant, *, kind, amount, operation_key, reason, actor=None):
    # Orders are built on this module, and notifications on orders.
    from notifications.services import stock_changed

    if kind not in StockMovement.Kind.values:
        raise ValidationError("Choose a valid stock movement type.")
    if kind in (StockMovement.Kind.ADJUSTMENT, StockMovement.Kind.SET) and (
        not actor or not actor.pk or not actor.has_perm("catalog.adjust_variant_stock")
    ):
        raise PermissionDenied("You do not have permission to adjust stock.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 255:
        raise ValidationError("Enter a stock movement reason of 1 to 255 characters.")
    if not isinstance(operation_key, str) or not operation_key.strip() or len(operation_key) > 128:
        raise ValidationError("Enter a stock movement operation key.")
    variant = locked_variant(variant)
    unit = variant.stock_unit
    amount = stock_quantity(amount, unit)
    if (
        (kind == StockMovement.Kind.OPENING and amount < 0)
        or (kind == StockMovement.Kind.ADJUSTMENT and amount == 0)
        or (kind == StockMovement.Kind.SET and (unit != WeightUnit.G or amount < 0))
        or (kind == StockMovement.Kind.ORDER and amount >= 0)
        or (kind == StockMovement.Kind.RESTOCK and amount <= 0)
    ):
        raise ValidationError("Enter a valid quantity for this stock movement.")
    identity = {
        "variant_key": variant.pk,
        "kind": kind,
        "reason": reason.strip(),
        "actor_id": actor.pk if actor else None,
    }

    def require_matching_movement(movement):
        stored_amount = movement.after if kind == StockMovement.Kind.SET else movement.amount
        if stored_amount != amount or any(
            getattr(movement, key) != value for key, value in identity.items()
        ):
            raise ValidationError("This operation key already belongs to a different stock change.")
        return movement

    prior = StockMovement.objects.filter(operation_key=operation_key).first()
    if prior is not None:
        return require_matching_movement(prior), False
    balance = locked_balance(variant)
    if kind == StockMovement.Kind.OPENING and balance.pk:
        raise ValidationError("Opening stock can only be recorded once for a new variant.")
    after = amount if kind == StockMovement.Kind.SET else balance.on_hand + amount
    maximum = MAX_WEIGHT_GRAMS if unit == WeightUnit.G else MAX_STOCK
    if after < balance.reserved or after > maximum:
        raise ValidationError("This stock change would put the balance outside its allowed limits.")
    movement, created = StockMovement.objects.get_or_create(
        operation_key=operation_key,
        defaults={
            **identity,
            "amount": after - balance.on_hand,
            "sku": balance.sku,
            "product_key": balance.product_key,
            "product_name": balance.product_name,
            "variant_label": balance.variant_label,
            "inventory_unit": unit,
            "before": balance.on_hand,
            "after": after,
            "actor_name": actor.get_username() if actor else "",
        },
    )
    if not created:
        return require_matching_movement(movement), False
    available_before = balance.available
    balance.on_hand = after
    balance.save()
    stock_changed(variant, available_before, balance)
    return movement, True


@transaction.atomic
def set_stock_threshold(variant, threshold):
    variant = locked_variant(variant)
    threshold = stock_quantity(threshold, variant.stock_unit)
    if threshold < 0:
        raise ValidationError("The low-stock threshold cannot be negative.")
    balance = locked_balance(variant)
    balance.low_stock_threshold = threshold
    balance.save()
    return balance
