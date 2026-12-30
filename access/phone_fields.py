import phonenumbers
from django import forms

from access.phone_numbers import default_phone_country, example, normalize_phone, phone_countries


class PhoneNumberInput(forms.TextInput):
    template_name = "catalog/storefront/phone_number_input.html"

    class Media:
        css = {"all": ("catalog/storefront/phone-number.css",)}
        js = ("catalog/storefront/phone-number.js",)

    def __init__(self, attrs=None):
        super().__init__({"type": "tel", "autocomplete": "tel-national", **(attrs or {})})

    def value_from_datadict(self, data, files, name):
        return data.get(name), data.get(f"{name}_region")

    def get_context(self, name, value, attrs):
        value, region = value if isinstance(value, tuple) else (value, None)
        if isinstance(value, str) and value.startswith("+") and not region:
            try:
                number = phonenumbers.parse(value)
            except phonenumbers.NumberParseException:
                pass
            else:
                region = phonenumbers.region_code_for_number(number)
                if (
                    region in phonenumbers.SUPPORTED_REGIONS
                    and not number.extension
                    and phonenumbers.is_valid_number(number)
                ):
                    value = phonenumbers.national_significant_number(number)
        region = region if region in phonenumbers.SUPPORTED_REGIONS else default_phone_country()
        attrs = {**(attrs or {}), "placeholder": example(region)}
        context = super().get_context(name, value, attrs)
        context.update(
            phone_region=region,
            phone_countries=phone_countries(),
            calling_code=phonenumbers.country_code_for_region(region),
        )
        return context


class PhoneNumberField(forms.CharField):
    widget = PhoneNumberInput

    def __init__(self, **kwargs):
        super().__init__(max_length=30, **kwargs)

    def clean(self, value):
        value, region = value if isinstance(value, tuple) else (value, None)
        value = super().clean(value)
        if not value:
            return ""
        if region and region not in phonenumbers.SUPPORTED_REGIONS:
            raise forms.ValidationError("Choose a country from the list.")
        return normalize_phone(value, region)
