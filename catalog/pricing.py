from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from catalog.weights import WeightUnit


def rounded_money(amount):
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def weight_line_amount(rate, grams, pricing_unit):
    """Return the exact amount before the order line is rounded."""
    divisor = 1000 if pricing_unit == WeightUnit.KG else 1
    return rate * grams / divisor


def price_weight_line(variant, grams, *, now=None):
    rule = variant.weight_purchase_rule
    now = now or timezone.now()
    tier = next(
        (
            candidate
            for candidate in rule.tiers.all()
            if candidate.is_active
            and candidate.minimum_grams <= grams
            and (candidate.starts_at is None or candidate.starts_at <= now)
            and (candidate.ends_at is None or now < candidate.ends_at)
        ),
        None,
    )
    rate = variant.regular_price
    regular = weight_line_amount(variant.regular_price, grams, rule.pricing_unit)
    if tier is None:
        rate = variant.selling_price
        amount = weight_line_amount(rate, grams, rule.pricing_unit)
    elif tier.basis == "line":
        amount = max(Decimal(0), regular - tier.amount)
    else:
        discount = rate * tier.amount / 100 if tier.basis == "percent" else tier.amount
        rate = max(Decimal(0), rate - discount)
        amount = weight_line_amount(rate, grams, rule.pricing_unit)
    regular_total = rounded_money(regular)
    line_total = rounded_money(amount)
    return {
        "pricing_unit": rule.pricing_unit,
        "regular_price": variant.regular_price,
        "unit_price": rounded_money(rate),
        "regular_line_total": regular_total,
        "line_total": line_total,
        "discount_amount": regular_total - line_total,
        "discount_name": tier.name if tier else "Sale" if variant.is_on_sale else "",
        "discount_basis": tier.basis if tier else "unit" if variant.is_on_sale else "",
    }
