from django.core.management.base import BaseCommand
from django.utils import timezone

from access.models import CustomerAuthThrottle


class Command(BaseCommand):
    help = "Remove expired customer authentication rate-limit records."

    def handle(self, *args, **options):
        count, _ = CustomerAuthThrottle.objects.filter(expires_at__lt=timezone.now()).delete()
        self.stdout.write(f"Removed {count} expired records.")
