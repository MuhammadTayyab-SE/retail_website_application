from access.models import CustomerAuthSettings


def phone_admin_fields():
    return {"default_phone_country": CustomerAuthSettings.objects.get(pk=1).default_phone_country}
