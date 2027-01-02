from django.core.management.base import BaseCommand

from notifications.push import new_private_key


class Command(BaseCommand):
    help = "Print a new PUSH_PRIVATE_KEY for the settings. Create it once for each website."

    def handle(self, *args, **options):
        self.stdout.write(f"PUSH_PRIVATE_KEY={new_private_key()}")
