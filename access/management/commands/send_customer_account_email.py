from django.core.management.base import BaseCommand, CommandError

from access.customer_auth import deliver_account_email, email_ready
from checkout.order_access import deliver_order_access_email
from notifications.services import deliver_messages


class Command(BaseCommand):
    help = "Send waiting account emails, order updates, staff alerts and campaigns."

    def handle(self, *args, **options):
        # Browser notifications work without email, so they come before its check.
        self.stdout.write(f"Processed {deliver_messages()} notifications.")
        if not email_ready():
            raise CommandError("Customer account email delivery is not configured.")
        processed = 0
        for _ in range(50):
            delivered = deliver_account_email() + deliver_order_access_email()
            if not delivered:
                break
            processed += delivered
        self.stdout.write(f"Processed {processed} customer email requests.")
