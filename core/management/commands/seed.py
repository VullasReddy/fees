"""Two sample colleges, so there is something to look at. Only for a developer computer.
python manage.py seed            create once (does nothing if they exist)
python manage.py seed --fresh    remove the two sample colleges and create them again"""
import datetime
import random
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core import services as sv
from core.models import College, Course, Due, Fee, Payment, PaymentLine, Plan, Student, User

FIRST = "Arjun Meena Kiran Divya Rahul Sneha Vamsi Harika Teja Priya Nikhil Anusha Rohit Bhavana Sai Lahari Manoj Keerthi Ajay Swathi".split()
LAST = "Reddy Naidu Sharma Rao Kumar Goud Varma Chowdary".split()
COLLEGES = [("green", "Green Valley College", "GVC", "#1d5b8f", "Vijayawada", ["B.Tech CSE", "B.Tech ECE", "MBA"]),
            ("sunrise", "Sunrise Institute", "SUN", "#2864C8", "Guntur", ["B.Sc Computers", "B.Com", "BBA"])]


class Command(BaseCommand):
    help = "Create two sample colleges."

    def add_arguments(self, p):
        p.add_argument("--fresh", action="store_true")

    @transaction.atomic
    def handle(self, *a, fresh=False, **k):
        if not settings.DEBUG:
            raise CommandError("Sample data is only for DEBUG=True.")
        for n, price, size, text in [("Starter", 999, 300, "For one small college"), ("Growth", 2499, 1500, "For a growing college"), ("Campus", 5999, 10000, "For large campuses")]:
            Plan.objects.get_or_create(name=n, defaults=dict(price_month=price, max_students=size, summary=text))
        slugs = [c[0] for c in COLLEGES]
        if fresh:
            old = College.objects.filter(slug__in=slugs, email__endswith="@example.com")
            PaymentLine.objects.filter(payment__college__in=old).delete()
            Payment.objects.filter(college__in=old).delete()
            Due.objects.filter(college__in=old).delete()
            Student.objects.filter(college__in=old).delete()
            old.delete()
        elif College.objects.filter(slug__in=slugs).exists():
            for c in College.objects.filter(slug__in=slugs):  # bring sample colleges made by older versions up to date
                if not c.upi_id:
                    College.objects.filter(pk=c.pk).update(upi_id=f"{c.slug}.sample@example", upi_name=f"{c.slug.upper()} SAMPLE")
                self.sample_extras(c)
            self.stdout.write("Sample colleges are already there.")
            return
        rnd, today, out = random.Random(11), timezone.localdate(), ["SAMPLE LOGINS - only for testing on this computer", ""]

        def user(username, label, page, **f):
            pw = sv.temp_password()
            u = User.objects.filter(username=username).first() or User(username=username)
            for key, val in dict(last_name="(sample)", **f).items():
                setattr(u, key, val)
            u.set_password(pw)
            u.save()
            out.extend([label, f"  Page: http://127.0.0.1:8001{page}", f"  ID: {u.login_id}", f"  Password: {pw}", ""])
            return u

        user("owner", "FeeNest owner", "/super/login/", role=User.SUPER, is_superuser=True, first_name="FeeNest owner")
        for idx, (slug, name, short, color, city, names) in enumerate(COLLEGES):
            c = College.objects.create(slug=slug, name=name, short_name=short, color=color, city=city, phone="9000000000", email=f"{slug}@example.com",
                                       plan=Plan.objects.order_by("price_month")[idx], status=College.ACTIVE, upi_id=f"{slug}.sample@example", upi_name=f"{name} (sample)",
                                       legal_name=f"{name} Educational Trust (sample)", org_type="trust", pan=f"AAAT{'GS'[idx]}1234Q", address="Sample Road",
                                       state="Andhra Pradesh", pincode="520001", signatory_name="Sample Principal", signatory_role="Principal",
                                       signatory_phone="9000000000", id_type="pan", id_last4="234Q", submitted_at=timezone.now(), reviewed_at=timezone.now(),
                                       email_verified_at=timezone.now())
            user(f"{slug}:admin", f"{name}: admin", f"/c/{slug}/login/", role=User.ADMIN, college=c, first_name=f"{name} admin")
            courses = [Course.objects.create(college=c, name=n) for n in names]
            for i in range(36):
                yr = i % 3 + 1
                Student.objects.create(college=c, reg_no=f"{26 - yr}{i // 3 + 1:03d}",
                                       name=f"{rnd.choice(FIRST)} {rnd.choice(LAST)}", course=courses[i % len(courses)], year=yr, section=rnd.choice("AB"),
                                       phone=f"90000{i:05d}", parent_name="Sample Parent", parent_phone=f"90001{i:05d}", hostel=rnd.random() < .4, bus=rnd.random() < .4)
            ago = lambda d: today + datetime.timedelta(days=d)
            for nm, amt, to, parts, due in [("Tuition fee", 60000 + idx * 6000, "all", 4, ago(-75)), ("Exam fee", 3000, "all", 1, ago(12)),
                                            ("Hostel fee", 45000, "hostel", 3, ago(-20)), ("Bus fee", 18000, "bus", 2, ago(-5))]:
                f = Fee.objects.create(college=c, name=nm, amount=Decimal(amt), applies_to=to, instalments=parts, first_due=due)
                sv.make_dues(f, c.students.all())
            for s in c.students.all():
                for d in s.dues.select_related("fee"):
                    if s.reg_no != "25001" and d.due_date < ago(10) and rnd.random() < .72 or s.reg_no == "25001" and d.due_date < ago(-60):
                        p = sv.mark_paid(sv.start_payment(s, {d.pk: d.net}, Payment.CASH, reference="sample").pk)
                        when = timezone.now() - datetime.timedelta(days=rnd.randint(0, 40), hours=rnd.randint(0, 8))
                        Payment.objects.filter(pk=p.pk).update(paid_at=when, created_at=when)
            self.sample_extras(c)
            s = c.students.get(reg_no="25001")
            s.user = user(f"{slug}:25001", f"{name}: student {s.name}", f"/c/{slug}/login/", role=User.STUDENT, college=c, first_name=s.name)
            s.save()
        (settings.BASE_DIR / "sample_logins.txt").write_text("\n".join(out), encoding="utf-8")
        self.stdout.write("Two sample colleges created. Logins are in sample_logins.txt.")

    def sample_extras(self, c):
        """A sample staff login, and sample emails for a few students so reminders can be tried."""
        name = f"{c.slug}:office"
        if not User.objects.filter(username=name).exists():
            u = User(username=name, role=User.STAFF, college=c, first_name="Sample cashier", last_name="(sample)", email=f"office@{c.slug}.example.com")
            u.set_unusable_password()
            u.save()
        for st in c.students.filter(email="")[:6]:
            Student.objects.filter(pk=st.pk).update(email=f"{st.reg_no.lower()}@{c.slug}.example.com")
        Student.objects.filter(college=c, whatsapp_ok=False, email__endswith=".example.com").update(whatsapp_ok=True)
        from core.models import Collection
        Collection.objects.get_or_create(college=c, slug="application-2027", defaults=dict(
            title="Application form 2027 (sample)", amount=Decimal("500"), description="Sample fee page. Fill the form and pay by UPI."))
        self.sample_demo(c)

    def sample_demo(self, c):
        """Things to show in a demo, made once: a sample bank account, a UPI and a bank payment waiting for the office,
        a fee-page payment waiting, and student requests. All marked as sample."""
        from core import collections_svc, services as sv
        from core.models import College, CollectionPayment, Payment, PlanRequest
        from core.models import Fee as _Fee
        if not c.fees.exclude(late_fee="").exists():  # sample late fee on the tuition fee, to show in the demo
            f = c.fees.filter(name__icontains="tuition").first() or c.fees.first()
            if f:
                _Fee.objects.filter(pk=f.pk).update(late_fee=_Fee.ONCE, late_amount=Decimal("200"), grace_days=0)
                sv.apply_fines(c)
        _Fee.objects.filter(college=c, name__icontains="tuition").update(tuition=True)
        if not c.scholarships.exists():  # sample fee reimbursement, to show in the demo
            from core.models import Scholarship
            tf = c.fees.filter(tuition=True).first()
            for st, status, amount, got in zip(c.students.filter(active=True).order_by("reg_no")[2:6],
                                               [Scholarship.SANCTIONED, Scholarship.PART, Scholarship.RECEIVED, Scholarship.APPLIED],
                                               [Decimal("20000"), Decimal("15000"), Decimal("10000"), Decimal("20000")],
                                               [Decimal("0"), Decimal("7500"), Decimal("10000"), Decimal("0")]):
                Scholarship.objects.create(college=c, student=st, scheme="Fee reimbursement (sample)", year="2026-27", fee=tf, amount=amount,
                                           received=got, status=status, reference=f"SAMPLE-{st.reg_no}")
                sv.allocate_scholarships(st)
        if not c.refunds.exists():  # one sample refund, to show in the demo
            p = c.payments.filter(status=Payment.PAID, total__gte=1000).order_by("paid_at").first()
            if p:
                sv.record_refund(p, Decimal("500"), "cash", "", "Sample refund: paid Rs. 500 extra", timezone.localtime(p.paid_at).date(), None)
        if not c.bank_account_no:
            College.objects.filter(pk=c.pk).update(bank_account_name=f"{c.name} (sample)", bank_account_no="000011112222",
                                                   bank_ifsc="SBIN0000001", bank_name="Sample bank, not real")
        if c.payments.filter(status=Payment.SUBMITTED).exists():
            return
        open_dues = [d for d in sv.with_paid(c.dues.filter(student__active=True).select_related("student", "fee")) if d.pending >= 1000 and not d.checking]
        used = set()
        picks = []
        for d in open_dues:
            if d.student_id not in used:
                used.add(d.student_id)
                picks.append(d)
            if len(picks) == 4:
                break
        base = 900000000000 + c.pk * 1000
        for i, (d, method) in enumerate(zip(picks[:2], [Payment.UPI, Payment.BANK])):
            try:
                p = sv.start_payment(d.student, {d.pk: Decimal("1000")}, method)
                sv.submit_utr(p, str(base + i) if method == Payment.UPI else f"SBINS{base + i}")
            except sv.PayError:
                pass
        if len(picks) >= 4 and not c.plan_requests.exists():
            today = timezone.localdate()
            PlanRequest.objects.create(college=c, student=picks[2].student, due=picks[2], kind=PlanRequest.LATER,
                                       new_date=picks[2].due_date + timezone.timedelta(days=30), reason="Sample: crop money comes next month.")
            if not picks[3].paid and not picks[3].label_extra:
                PlanRequest.objects.create(college=c, student=picks[3].student, due=picks[3], kind=PlanRequest.SPLIT, parts=3,
                                           reason="Sample: please allow three monthly parts.")
        x = c.collections.filter(slug="application-2027").first()
        if x and not x.payments.exists():
            cp = CollectionPayment.objects.create(college=c, collection=x, name="Sample Applicant", phone="9000000099", amount=x.amount or Decimal("500"))
            collections_svc.submit_utr(cp, str(base + 9))
