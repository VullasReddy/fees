from django.core.management.base import BaseCommand

from core.circulars import send_due


class Command(BaseCommand):
    help = "Send fee circulars whose date has come. Run every 15 minutes, or daily."

    def handle(self, *a, **k):
        self.stdout.write(f"Circular emails sent: {send_due()}")
