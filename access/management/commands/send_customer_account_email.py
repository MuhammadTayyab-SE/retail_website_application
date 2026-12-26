from django.core.management.base import BaseCommand, CommandError

from access.customer_auth import deliver_account_email, email_ready


class Command(BaseCommand):
    help = "Send a batch of queued customer verification and password reset emails."

    def handle(self, *args, **options):
        if not email_ready():
            raise CommandError("Customer account email delivery is not configured.")
        processed = 0
        for _ in range(50):
            if not deliver_account_email():
                break
            processed += 1
        self.stdout.write(f"Processed {processed} customer email requests.")
