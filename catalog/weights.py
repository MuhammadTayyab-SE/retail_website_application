from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import models

MAX_WEIGHT_GRAMS = 9_999_999_999_990


class WeightUnit(models.TextChoices):
    KG = "kg", "kg"
    G = "g", "g"


def weight_in_grams(value, unit):
    if unit not in WeightUnit.values or type(value) not in (str, int, Decimal):
        raise ValidationError("Enter a weight in kilograms or grams.", code="invalid_weight")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0:
            raise InvalidOperation
        sign, digits, exponent = amount.as_tuple()
        # Changing the exponent keeps every input digit, regardless of Decimal context.
        grams = Decimal((sign, digits, exponent + (3 if unit == WeightUnit.KG else 0)))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("Enter a valid nonnegative weight.", code="invalid_weight") from exc
    if grams > MAX_WEIGHT_GRAMS:
        raise ValidationError("The weight is too large.", code="weight_too_large")
    if grams != grams.to_integral_value():
        raise ValidationError("Weight must resolve to whole grams.", code="fractional_grams")
    return int(grams)


def validate_purchase_weight(grams, *, minimum, increment):
    if type(grams) is not int or not 0 < grams <= MAX_WEIGHT_GRAMS:
        raise ValidationError("Enter a positive weight in whole grams.", code="invalid_weight")
    if grams < minimum:
        raise ValidationError(
            "Choose at least %(minimum)s g.", code="below_minimum", params={"minimum": minimum}
        )
    if (grams - minimum) % increment:
        raise ValidationError(
            "Choose a weight in %(increment)s g steps above the minimum.",
            code="invalid_increment",
            params={"increment": increment},
        )
