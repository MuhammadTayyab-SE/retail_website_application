from access.models import CustomerAuthSettings


class TestPhoneBackend:
    outbox = []
    unavailable = set()

    def ready(self, channel):
        return channel in CustomerAuthSettings.PhoneChannel.values

    def send(self, *, channel, phone, code):
        if channel in self.unavailable:
            return False
        self.outbox.append((channel, phone, code))
        return True


def phone_admin_fields():
    settings = CustomerAuthSettings.objects.get(pk=1)
    return {
        field: getattr(settings, field)
        for field in (
            "preferred_phone_channel",
            "phone_code_expiry",
            "phone_resend_delay",
            "phone_max_attempts",
            "phone_hourly_limit",
        )
    }
