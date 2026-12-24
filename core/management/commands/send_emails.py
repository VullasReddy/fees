import time

from django.core.management.base import BaseCommand

from core.mail import send_queued


class Command(BaseCommand):
    help = "Send queued emails. With --loop it keeps running (for the server's email worker)."

    def add_arguments(self, p):
        p.add_argument("--loop", action="store_true")

    def handle(self, *a, loop=False, **k):
        while True:
            sent, failed = send_queued()
            if sent or failed or not loop:
                self.stdout.write(f"Emails sent: {sent}, failed for now: {failed}")
            if not loop:
                return
            time.sleep(10)
