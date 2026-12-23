from django.core.management.base import BaseCommand

from core.reminders import send_all


class Command(BaseCommand):
    help = "Send today's fee reminder emails. Run once a day."

    def handle(self, *a, **k):
        done = send_all()
        self.stdout.write(f"Reminder emails sent: {sum(done.values())} " + str(done))
