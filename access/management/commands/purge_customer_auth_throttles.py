from django.core.management.base import BaseCommand
from django.utils import timezone

from access.models import CheckoutPhoneChallenge, CustomerAuthThrottle
from checkout.models import OrderAccessChallenge


class Command(BaseCommand):
    help = "Remove expired customer authentication rate-limit records."

    def handle(self, *args, **options):
        count, _ = CustomerAuthThrottle.objects.filter(expires_at__lt=timezone.now()).delete()
        expired, _ = CheckoutPhoneChallenge.objects.filter(expires_at__lte=timezone.now()).delete()
        count += expired
        expired, _ = OrderAccessChallenge.objects.filter(expires_at__lte=timezone.now()).delete()
        count += expired
        self.stdout.write(f"Removed {count} expired records.")
