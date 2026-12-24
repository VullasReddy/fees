from django.core.management.base import BaseCommand

from core.services import apply_fines


class Command(BaseCommand):
    help = "Add late fees to dues past their last date. Run once a day."

    def handle(self, *a, **k):
        self.stdout.write(f"Late fees updated on {apply_fines()} dues.")
