import phonenumbers
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from access.phone_numbers import parse_phone


@never_cache
@require_POST
@sensitive_post_parameters("phone")
def validate_contact_phone(request):
    try:
        number = parse_phone(request.POST.get("phone"), request.POST.get("region"))
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    return JsonResponse(
        {
            "region": phonenumbers.region_code_for_number(number),
            "national": phonenumbers.national_significant_number(number),
        }
    )
