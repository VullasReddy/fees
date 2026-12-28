"""Add the real SVCN college to FeeNest: no sample students, fees or payments.
Students come from the SVCN ERP through the API.

    python manage.py add_svcn_college [--email office@college.in --phone 9xxxxxxxxx]

It also makes an API key for the ERP and saves it in svcn_api_key.txt (never put this file on GitHub).
The college admin sets their own password with "Forgot password" on the college login page.
UPI, bank and KYC details are left empty: the college admin fills them in Settings."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import api
from core.models import College, Course, Plan, User

SLUG = "svcn"
NAME = "Sree Venkateswara College of Engineering"
BRANCHES = ["CSE", "ECE", "EEE", "MECH", "CIVIL", "IT", "AI&DS"]


class Command(BaseCommand):
    help = "Add the SVCN college with no sample data, and make an API key for the SVCN ERP."

    def add_arguments(self, p):
        p.add_argument("--email", default="", help="College office email (can be added later in Settings)")
        p.add_argument("--phone", default="", help="College office mobile, 10 digits (can be added later)")

    @transaction.atomic
    def handle(self, *a, email, phone, **k):
        phone = phone.strip()
        if phone and not (phone.isdigit() and len(phone) == 10):
            raise CommandError("Phone must be 10 digits.")
        plan = Plan.objects.order_by("-max_students").first()
        if not plan:
            raise CommandError("No plans yet. Run: python manage.py seed (it adds the plans).")
        c, made = College.objects.get_or_create(slug=SLUG, defaults=dict(
            name=NAME, short_name="SVCN", color="#a82424", city="Nellore", state="Andhra Pradesh",
            phone=phone, email=email.strip(), plan=plan, status=College.ACTIVE))
        if not made:
            self.stdout.write("SVCN college is already in FeeNest. Nothing changed in it.")
        for b in BRANCHES:
            Course.objects.get_or_create(college=c, name=f"B.Tech {b}", defaults={"years": 4})
        uname = User.make_username(c, "admin")
        if not User.objects.filter(username=uname).exists():
            u = User(username=uname, role=User.ADMIN, college=c, email=email.strip(), first_name="SVCN admin")
            u.set_unusable_password()
            u.save()
        from pathlib import Path
        keyfile = Path("svcn_api_key.txt")
        if not made and keyfile.exists() and c.api_keys.filter(name="SVCN ERP", active=True).exists():
            self.stdout.write(self.style.SUCCESS("SVCN is already connected. Key file svcn_api_key.txt is kept."))
            return
        key = api.new_key(c, "SVCN ERP", can_write=True)
        with open("svcn_api_key.txt", "w") as f:
            f.write(f"FEENEST_URL=http://127.0.0.1:8001\nFEENEST_COLLEGE={SLUG}\nFEENEST_API_KEY={key}\n")
        self.stdout.write(self.style.SUCCESS(
            f"SVCN ready. Admin login: /c/{SLUG}/login/  ID: admin  (set the password with Forgot password).\n"
            "API key saved in svcn_api_key.txt. The SVCN ERP reads it from there by itself."))
