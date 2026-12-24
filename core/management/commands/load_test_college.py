"""Add "Mega Test College" with 5000 sample students, to see how FeeNest behaves with a big college.

Only for testing on your own computer (DEBUG=True). Other colleges are not touched.
Run again: nothing changes. Remove it: python manage.py load_test_college --remove
"""
import datetime
import random
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core import services as sv
from core.models import College, Course, Due, Fee, Payment, PaymentLine, Plan, Student, User

SLUG = "mega"
FIRST = ["Ravi", "Sita", "Anil", "Priya", "Kiran", "Divya", "Teja", "Harika", "Rohit", "Anusha", "Suresh", "Lakshmi", "Vamsi", "Keerthi", "Mahesh", "Pooja"]
LAST = ["Reddy", "Rao", "Sharma", "Goud", "Varma", "Kumar", "Naidu", "Chowdary"]


class Command(BaseCommand):
    help = "Add a sample college with 5000 students (testing only)."

    def add_arguments(self, p):
        p.add_argument("--remove", action="store_true")
        p.add_argument("--students", type=int, default=5000)

    def handle(self, *a, remove=False, students=5000, **k):
        if not settings.DEBUG:
            raise CommandError("Only for testing on your computer (DEBUG=True).")
        if remove:
            c = College.objects.filter(slug=SLUG).first()
            if c:
                from core import college_data
                college_data.erase(c)
                c.invoices.all().delete()
                c.delete()
            self.stdout.write("Mega Test College removed.")
            return
        if College.objects.filter(slug=SLUG).exists():
            c = College.objects.get(slug=SLUG)
            self.stdout.write(f"Mega Test College is already there: {c.students.count()} students.")
            return
        self.make(min(max(students, 1), 20000))

    @transaction.atomic
    def make(self, n):
        rnd, now = random.Random(7), timezone.now()
        plan = Plan.objects.order_by("-max_students").first()
        if plan is None or plan.max_students < n:
            raise CommandError("Run `python manage.py seed` first, so the plans are there.")
        c = College.objects.create(slug=SLUG, name="Mega Test College (sample)", short_name="MEGA", plan=plan, status=College.ACTIVE, city="Guntur",
                                   state="Andhra Pradesh", email="office@mega.example.com", upi_id="mega.sample@example", upi_name="MEGA SAMPLE")
        courses = [Course.objects.create(college=c, name=x, years=3) for x in ("B.Com", "B.Sc", "BBA", "BCA", "B.A")]
        Student.objects.bulk_create([Student(
            college=c, reg_no=str(30000 + i), name=f"{rnd.choice(FIRST)} {rnd.choice(LAST)}", course=courses[i % 5], year=1 + i % 3,
            section="ABCD"[i % 4], phone=f"9{rnd.randint(100000000, 999999999)}", hostel=i % 4 == 0, bus=i % 3 == 0) for i in range(n)], batch_size=500)
        start = timezone.localdate().replace(day=1) - datetime.timedelta(days=60)
        fees = [Fee.objects.create(college=c, name="Tuition fee", amount=Decimal("60000"), instalments=4, first_due=start),
                Fee.objects.create(college=c, name="Exam fee", amount=Decimal("2000"), instalments=1, first_due=start + datetime.timedelta(days=30)),
                Fee.objects.create(college=c, name="Hostel fee", amount=Decimal("40000"), instalments=2, first_due=start, applies_to=Fee.HOSTEL),
                Fee.objects.create(college=c, name="Bus fee", amount=Decimal("15000"), instalments=1, first_due=start, applies_to=Fee.BUS)]
        everyone = list(c.students.all())
        for f in fees:
            sv.make_dues(f, everyone)
        # About 6 in 10 paid the first tuition instalment at the counter
        first = {d.student_id: d for d in Due.objects.filter(college=c, fee=fees[0], part=1)}
        pays = []
        for s in everyone:
            if rnd.random() < 0.6:
                when = now - datetime.timedelta(minutes=rnd.randint(60, 80000))
                pays.append(Payment(college=c, student=s, total=first[s.pk].amount, method=Payment.CASH, status=Payment.PAID, paid_at=when,
                                    receipt_no=f"MEGA-{when:%Y}-{len(pays) + 1:05d}", reference="sample"))
        Payment.objects.bulk_create(pays, batch_size=500)
        PaymentLine.objects.bulk_create([PaymentLine(payment=p, due=first[p.student_id], amount=p.total) for p in pays], batch_size=500)
        College.objects.filter(pk=c.pk).update(receipt_count=len(pays))

        lines = ["", "MEGA TEST COLLEGE (5000 sample students) - only for testing on this computer", ""]
        for username, label, page, extra in [(f"{SLUG}:admin", "Mega Test College: college admin", f"/c/{SLUG}/login/", dict(role=User.ADMIN, first_name="Sample admin")),
                                             (f"{SLUG}:30000", "Mega Test College: student", f"/c/{SLUG}/login/", dict(role=User.STUDENT, first_name=everyone[0].name))]:
            pw = sv.temp_password()
            u = User(username=username, college=c, last_name="(sample)", **extra)
            u.set_password(pw)
            u.save()
            lines += [label, f"  Page: http://127.0.0.1:8001{page}", f"  ID: {u.login_id}", f"  Password: {pw}", ""]
        everyone[0].user = User.objects.get(username=f"{SLUG}:30000")
        everyone[0].save(update_fields=["user"])
        path = settings.BASE_DIR / "sample_logins.txt"
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        path.write_text(old.rstrip() + "\n" + "\n".join(lines), encoding="utf-8")
        self.stdout.write(f"Mega Test College added: {n} students, {Due.objects.filter(college=c).count()} dues, {len(pays)} paid receipts. "
                          "Logins are in sample_logins.txt.")
