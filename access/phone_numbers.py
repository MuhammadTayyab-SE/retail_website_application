import re
from functools import cache

import phonenumbers
from django.core.exceptions import ValidationError


@cache
def phone_countries():
    return tuple(
        (region, f"+{phonenumbers.country_code_for_region(region)}", example(region))
        for region in sorted(phonenumbers.SUPPORTED_REGIONS)
    )


def example(region):
    number = phonenumbers.example_number_for_type(region, phonenumbers.PhoneNumberType.MOBILE)
    return phonenumbers.national_significant_number(number) if number else ""


def default_phone_country():
    from access.models import CustomerAuthSettings

    return (
        CustomerAuthSettings.objects.filter(pk=1)
        .values_list("default_phone_country", flat=True)
        .first()
        or "PK"
    )


def parse_phone(value, region=None):
    value = value.strip() if isinstance(value, str) else ""
    region = region or default_phone_country()
    international = value.startswith(("+", "00"))
    if value.startswith("00"):
        value = "+" + value[2:]
    if len(value) <= 30 and re.fullmatch(r"\+?[0-9 ().-]+", value):
        try:
            number = phonenumbers.parse(value, region)
        except phonenumbers.NumberParseException:
            pass
        else:
            actual_region = phonenumbers.region_code_for_number(number)
            valid_region = international or actual_region == region
            mobile = phonenumbers.number_type(number) in (
                phonenumbers.PhoneNumberType.MOBILE,
                phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
            )
            if not number.extension and valid_region and phonenumbers.is_valid_number(number):
                if actual_region != "PK" or mobile:
                    return number
    if region == "PK" and not international:
        raise ValidationError("Enter a valid Pakistani mobile number, such as 3231234567.")
    raise ValidationError("Enter a valid phone number for the selected country.")


def normalize_phone(value, region=None):
    return phonenumbers.format_number(
        parse_phone(value, region), phonenumbers.PhoneNumberFormat.E164
    )


def international(value):
    """Return a saved number with spaces, which is easier to read than +923001234567."""
    try:
        number = phonenumbers.parse(value)
    except phonenumbers.NumberParseException:
        return value
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
