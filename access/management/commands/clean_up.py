from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

UNCONFIRMED_DAYS = 7


class Command(BaseCommand):
    help = "Daily clean-up: old sessions, old attempt counts and never confirmed sign-ups."

    def handle(self, *args, **options):
        call_command("clearsessions")
        call_command("purge_customer_auth_throttles", stdout=self.stdout)
        # Nobody has ever signed in to these, and the address becomes free to use again.
        unconfirmed = get_user_model().objects.filter(
            customer_profile__email_verified_at__isnull=True,
            customer_profile__isnull=False,
            is_staff=False,
            last_login__isnull=True,
            date_joined__lt=timezone.now() - timedelta(days=UNCONFIRMED_DAYS),
        )
        count = unconfirmed.count()
        unconfirmed.delete()
        self.stdout.write(f"Removed {count} sign-ups that were never confirmed.")
