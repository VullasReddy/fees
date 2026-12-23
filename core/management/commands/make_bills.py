from django.core.management.base import BaseCommand

from core.billing import make_month


class Command(BaseCommand):
    help = "Make this month's plan bills for active colleges. Safe to run again: a college gets one bill a month."

    def handle(self, *a, **k):
        made = make_month()
        self.stdout.write(f"Bills made: {len(made)}")
