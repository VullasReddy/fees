import datetime
import io
import re
from decimal import Decimal as D

from django.core import mail as outbox
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from . import services as sv
from .models import College, Course, Fee, Payment, Plan, Student, User

PW = "Strong-pass-77"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"], DEBUG=True)
class Base(TestCase):
    from .testing import AreaClient as client_class

    def setUp(self):
        cache.clear()
        self.plan = Plan.objects.create(name="Small", price_month=100, max_students=5)
        self.a, self.sa = self.make("aaa")
        self.b, self.sb = self.make("bbb")

    def make(self, slug):
        c = College.objects.create(name=slug + " college", slug=slug, short_name=slug, city="x", phone="9000000000", email="a@example.com", plan=self.plan, status="active", email_verified_at=timezone.now(),
                                   upi_id=f"{slug}.fees@sbi", upi_name=f"{slug.upper()} COLLEGE")
        course = Course.objects.create(college=c, name="CSE")
        User.objects.create_user(f"{slug}:admin", password=PW, role="admin", college=c)
        u = User.objects.create_user(f"{slug}:25001", password=PW, role="student", college=c)
        s = Student.objects.create(college=c, reg_no="25001", name=f"Student {slug}", course=course, parent_phone="9000000001", user=u)
        f = Fee.objects.create(college=c, name="Tuition", amount=D("10000"), instalments=3, first_due=timezone.localdate())
        sv.make_dues(f, [s])
        return c, s

    def as_(self, name):
        self.client.logout()
        self.assertTrue(self.client.login(username=name, password=PW))


class MoneyTests(Base):
    def test_instalments_add_up_and_fall_a_month_apart(self):
        d = list(self.sa.dues.all())
        self.assertEqual([x.amount for x in d], [3333, 3333, 3334])
        self.assertEqual(sv.add_months(datetime.date(2027, 1, 31), 1), datetime.date(2027, 2, 28))
        self.assertEqual(sv.add_months(datetime.date(2026, 11, 30), 2), datetime.date(2027, 1, 30))

    def test_paid_once_and_never_too_much(self):
        d = self.sa.dues.first()
        p1, p2 = (sv.start_payment(self.sa, {d.pk: D("3333")}, "cash") for _ in range(2))
        sv.mark_paid(p1.pk)
        no = sv.mark_paid(p1.pk).receipt_no
        self.assertTrue(no.endswith("-00001"))
        with self.assertRaises(sv.PayError):
            sv.mark_paid(p2.pk)
        self.assertEqual(sv.summary(self.a.dues.all())["collected"], 3333)
        with self.assertRaises(sv.PayError):
            sv.start_payment(self.sa, {self.sb.dues.first().pk: D("3333")}, "cash")

    def test_promotion_keeps_old_dues_and_hostel_exit_drops_future_ones(self):
        f = Fee.objects.create(college=self.a, name="Hostel", amount=D("4000"), applies_to="hostel", first_due=timezone.localdate())
        self.sa.hostel = True; self.sa.save(); sv.sync_student(self.sa)
        self.assertEqual(self.sa.dues.count(), 4)
        self.sa.hostel, self.sa.year = False, 2; self.sa.save(); sv.sync_student(self.sa)
        self.assertEqual(self.sa.dues.count(), 3)
        self.assertFalse(f.dues.exists())


class PageTests(Base):
    def test_student_pays_by_upi_and_college_confirms(self):
        r = self.client.post("/c/aaa/login/", {"login_id": "25001", "password": PW})
        self.assertRedirects(r, "/c/aaa/")
        d = self.sa.dues.first()
        for bad in ("100", "99999", "x", "-5", "NaN", "1e99"):
            self.client.post("/c/aaa/pay/", {"due": d.pk, f"amt_{d.pk}": bad})
        self.assertFalse(Payment.objects.exists())
        r = self.client.post("/c/aaa/pay/", {"due": d.pk, f"amt_{d.pk}": "1,000"})
        page = self.client.get(r.url)
        self.assertContains(page, "upi://pay?pa=aaa.fees@sbi&amp;pn=AAA%20COLLEGE&amp;am=1000.00&amp;cu=INR")
        self.assertContains(page, "<svg")
        self.assertContains(self.client.post(r.url, {"utr": "12345"}), "12-digit UTR")
        self.assertContains(self.client.post(r.url, {"utr": "4123 4567 8901"}, follow=True), "Waiting for the college")
        p = Payment.objects.get()
        self.assertEqual((p.status, p.utr, p.receipt_no), ("submitted", "412345678901", ""))
        self.assertEqual(self.client.get(f"/c/aaa/receipt/{p.token}/").status_code, 404)
        # cannot pay the same money again while it is being checked
        self.client.post("/c/aaa/pay/", {"due": d.pk, f"amt_{d.pk}": "3333"})
        self.assertEqual(Payment.objects.count(), 1)
        self.assertContains(self.client.get("/c/aaa/"), "being checked")
        # the student cannot confirm it
        self.assertRedirects(self.client.post("/c/aaa/admin/upi-check/", {"payment": p.pk, "action": "confirm"}), "/c/aaa/", fetch_redirect_response=False)
        # another college cannot confirm it
        self.as_("bbb:admin")
        self.assertEqual(self.client.post("/c/bbb/admin/upi-check/", {"payment": p.pk, "action": "confirm"}).status_code, 404)
        self.as_("aaa:admin")
        self.assertContains(self.client.get("/c/aaa/admin/upi-check/"), "412345678901")
        self.client.post("/c/aaa/admin/upi-check/", {"payment": p.pk, "action": "confirm"})
        p.refresh_from_db()
        self.assertEqual((p.status, p.reference), ("paid", "UTR 412345678901"))
        self.as_("aaa:25001")
        self.assertEqual(self.client.get(f"/c/aaa/receipt/{p.token}/")["Content-Type"], "application/pdf")
        with override_settings(DEBUG=False):
            self.assertEqual(self.client.get("/demo/").status_code, 404)

    def test_duplicate_utr_reject_and_cancel(self):
        d = self.sa.dues.first()
        p1 = sv.start_payment(self.sa, {d.pk: D("1000")}, Payment.UPI)
        sv.submit_utr(p1, "111122223333")
        with self.assertRaises(sv.PayError):
            sv.submit_utr(p1, "111122223334")
        p2 = sv.start_payment(self.sa, {d.pk: D("1000")}, Payment.UPI)
        with self.assertRaises(sv.PayError):
            sv.submit_utr(p2, "111122223333")
        # the same UTR is fine in another college (it is a different bank account)
        sv.submit_utr(sv.start_payment(self.sb, {self.sb.dues.first().pk: D("1000")}, Payment.UPI), "111122223333")
        sv.reject_upi(p1, "Not in our bank")
        with self.assertRaises(sv.PayError):
            sv.confirm_upi(p1)
        self.as_("aaa:25001")
        self.assertContains(self.client.get(f"/c/aaa/pay/{p1.token}/"), "Not in our bank")
        self.assertContains(self.client.post(f"/c/aaa/pay/{p2.token}/", {"cancel": "1"}, follow=True), "Payment cancelled")
        p2.refresh_from_db(); self.assertEqual(p2.status, "failed")
        self.assertEqual(sv.with_paid(self.sa.dues.filter(pk=d.pk))[0].pending, 3333)

    def test_bank_statement_matches_utr_and_exact_amount(self):
        dues = list(self.sa.dues.all())
        ok = sv.start_payment(self.sa, {dues[0].pk: D("3333")}, Payment.UPI); sv.submit_utr(ok, "500000000001")
        big = sv.start_payment(self.sa, {dues[1].pk: D("1500")}, Payment.UPI); sv.submit_utr(big, "500000000002")
        wrong = sv.start_payment(self.sa, {dues[2].pk: D("2000")}, Payment.UPI); sv.submit_utr(wrong, "500000000003")
        csv = ("Date,Narration,Ref,Credit\n"
               "23-12-2026,UPI/500000000001/FN1 25001,500000000001,3333\n"
               "23-12-2026,UPI/500000000002/Arjun,,\"1,500.00\"\n"
               "23-12-2026,UPI/500000000003/short,,200.00\n")
        self.as_("aaa:admin")
        r = self.client.post("/c/aaa/admin/upi-check/", {"statement": SimpleUploadedFile("st.csv", csv.encode())}, follow=True)
        self.assertContains(r, "2 payment(s) found")
        self.assertEqual([Payment.objects.get(pk=x.pk).status for x in (ok, big, wrong)], ["paid", "paid", "submitted"])

    def test_changing_upi_needs_password(self):
        self.as_("aaa:admin")
        self.client.post("/c/aaa/admin/settings/", {"upi_save": 1, "upi_id": "thief@ybl", "upi_name": "X", "password": "wrong"})
        self.assertEqual(College.objects.get(slug="aaa").upi_id, "aaa.fees@sbi")
        self.assertContains(self.client.post("/c/aaa/admin/settings/", {"upi_save": 1, "upi_id": "bad id", "upi_name": "X", "password": PW}), "like collegename@sbi")
        self.client.post("/c/aaa/admin/settings/", {"upi_save": 1, "upi_id": "GFC.Fees@HDFCBANK", "upi_name": "GFC", "password": PW})
        c = College.objects.get(slug="aaa")
        self.assertEqual(c.upi_id, "gfc.fees@hdfcbank"); self.assertIsNotNone(c.upi_changed_at)
        self.client.post("/c/aaa/admin/settings/", {"upi_save": 1, "upi_id": "", "upi_name": "", "password": PW})
        self.as_("aaa:25001")
        d = self.sa.dues.first()
        self.assertContains(self.client.post("/c/aaa/pay/", {"due": d.pk, f"amt_{d.pk}": "1000"}, follow=True), "not set up yet")

    def test_colleges_cannot_see_each_other(self):
        pay = sv.mark_paid(sv.start_payment(self.sb, {self.sb.dues.first().pk: D("3333")}, "cash").pk)
        self.as_("aaa:admin")
        b, fee, due, course = self.sb.pk, self.b.fees.first(), self.sb.dues.last(), self.b.courses.first()
        for u in ("", "students/", "fees/", "payments/", "reports/", "settings/", f"students/{b}/"):
            self.assertEqual(self.client.get(f"/c/bbb/admin/{u}").status_code, 302, u)
        for u in (f"admin/students/{b}/", f"admin/students/{b}/edit/", f"receipt/{pay.token}/"):
            self.assertEqual(self.client.get(f"/c/aaa/{u}").status_code, 404, u)
        for u in (f"students/{b}/login/", f"students/{b}/record/", f"dues/{due.pk}/concession/", f"fees/{fee.pk}/delete/"):
            self.assertEqual(self.client.post(f"/c/aaa/admin/{u}", {"concession": 1, "due": due.pk, "amount": 5, "method": "cash"}).status_code, 404, u)
        self.assertEqual(self.client.post("/c/aaa/admin/settings/", {"del_course": course.pk}).status_code, 404)
        self.assertNotContains(self.client.get("/c/aaa/admin/students/?format=csv"), "Student bbb")
        self.assertContains(self.client.post("/c/aaa/admin/students/add/", {"reg_no": "7", "name": "x", "course": course.pk, "year": 1, "active": "on"}), "valid choice")
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/record/", {"due": due.pk, "amount": 5, "method": "cash"})
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(self.client.get("/super/").status_code, 302)

    def test_student_cannot_open_admin_or_another_students_receipt(self):
        s2 = Student.objects.create(college=self.a, reg_no="25002", name="Two", course=self.sa.course)
        sv.sync_student(s2)
        pay = sv.mark_paid(sv.start_payment(s2, {s2.dues.first().pk: D("3333")}, "cash").pk)
        self.as_("aaa:25001")
        self.assertRedirects(self.client.get("/c/aaa/admin/"), "/c/aaa/")
        self.assertEqual(self.client.get(f"/c/aaa/receipt/{pay.token}/").status_code, 404)

    def test_admin_pages_cash_concession_temp_password(self):
        self.as_("aaa:admin")
        for u in ("", "students/?show=overdue&q=2", "students/?course=x&year=1", "fees/", "fees/add/", "payments/", "payments/?format=csv", "reports/", "settings/", "students/import/", "students/add/"):
            self.assertEqual(self.client.get("/c/aaa/admin/" + u).status_code, 200, u)
        d, url = self.sa.dues.first(), f"/c/aaa/admin/students/{self.sa.pk}/"
        self.client.post(url + "record/", {"due": d.pk, "amount": "333", "method": "cash"})
        self.client.post(f"/c/aaa/admin/dues/{d.pk}/concession/", {"concession": "3001"})
        d.refresh_from_db(); self.assertEqual(d.concession, 0)
        self.client.post(f"/c/aaa/admin/dues/{d.pk}/concession/", {"concession": "3000"})
        self.assertEqual(sv.with_paid(self.sa.dues.all())[0].pending, 0)
        self.assertContains(self.client.get(url), "wa.me/919000000001")
        page = self.client.post(url + "login/", follow=True).content.decode()
        pw = re.search(r"Temporary password for 25001: <b>(\w+)", page).group(1)
        self.assertNotIn(pw, self.client.get(url).content.decode())
        self.client.logout()
        self.assertRedirects(self.client.post("/c/aaa/login/", {"login_id": "25001", "password": pw}), "/c/aaa/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/c/aaa/"), "/c/aaa/password/")
        self.assertRedirects(self.client.post("/c/aaa/password/", {"new_password1": "Own-pass-4455", "new_password2": "Own-pass-4455"}), "/c/aaa/")

    def test_import_and_plan_limit(self):
        self.as_("aaa:admin")
        rows = "reg_no,name,course,year,hostel\n" + "".join(f"2600{i},=N{i},cse,1,yes\n" for i in range(6)) + "27001,Bad,Nope,1,no\n"
        r = self.client.post("/c/aaa/admin/students/import/", {"file": SimpleUploadedFile("s.csv", rows.encode())})
        self.assertContains(r, "4 students saved")
        self.assertContains(r, "not in Settings")
        self.assertEqual(self.a.students.get(reg_no="26000").dues.count(), 3)
        self.assertContains(self.client.get("/c/aaa/admin/students/?format=csv"), "'=N0")
        out = self.client.post("/c/aaa/admin/students/logins/").content.decode()
        self.assertEqual(len(out.strip().splitlines()), 5)

    def test_lockout(self):
        for _ in range(5):
            self.client.post("/c/aaa/login/", {"login_id": "25001", "password": "no"})
        self.assertContains(self.client.post("/c/aaa/login/", {"login_id": "25001", "password": PW}), "Too many wrong tries")
        self.assertRedirects(self.client.post("/c/bbb/login/", {"login_id": "25001", "password": PW}), "/c/bbb/")


PDF = b"%PDF-1.4 sample document"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def signup_data(**kw):
    up = lambda n, b: SimpleUploadedFile(n, b)
    d = dict(slug="new-c", short_name="NC", name="New College", legal_name="New Educational Trust", org_type="trust", pan="aaatn1234q",
             gstin="", affiliation="JNTU-K 123", address="1 Main Road", city="Guntur", state="Andhra Pradesh", pincode="522001",
             phone="9000000009", email="n@example.com", signatory_name="Ravi", signatory_role="Principal", signatory_phone="9000000008",
             id_type="pan", id_last4="1234", admin_name="Ravi", password1=PW, password2=PW, agree="on",
             logo=up("l.png", PNG), pan_doc=up("p.pdf", PDF), reg_doc=up("r.pdf", PDF), id_doc=up("i.jpg", b"\xff\xd8\xff" + b"0" * 30))
    d.update(kw)
    return d


@override_settings(PRIVATE_ROOT="/tmp/feenest_test_uploads")
class KycTests(Base):
    def test_signup_needs_valid_documents(self):
        bad = self.client.post("/signup/", signup_data(pan="12345", gstin="29AAAAA0000A1Z5", agree="",
                                                       reg_doc=SimpleUploadedFile("r.pdf", b"MZ fake exe"), id_type="aadhaar"))
        for text in ("valid PAN", "does not match the PAN", "upload a PDF or PNG or JPG", "masked Aadhaar", "Please agree"):
            self.assertContains(bad, text)
        self.assertFalse(College.objects.filter(slug="new-c").exists())
        self.assertRedirects(self.client.post("/signup/", signup_data(gstin="37AAATN1234Q1Z5")), "/c/new-c/admin/verify-email/")
        code = outbox.outbox[-1].subject[:6]
        self.assertEqual(outbox.outbox[-1].to, ["n@example.com"])
        self.assertRedirects(self.client.get("/c/new-c/admin/details/"), "/c/new-c/admin/verify-email/")
        self.assertContains(self.client.post("/c/new-c/admin/verify-email/", {"code": "000000" if code != "000000" else "111111"}), "The code is wrong")
        self.assertContains(self.client.post("/c/new-c/admin/verify-email/", {"resend": "1"}), "wait a minute")
        self.assertContains(self.client.post("/c/new-c/admin/verify-email/", {"code": code}, follow=True), "waiting for approval")
        c = College.objects.get(slug="new-c")
        self.assertEqual((c.pan, c.status), ("AAATN1234Q", "pending"))
        self.assertTrue(c.pan_doc.name.startswith("colleges/new-c/"))

    def test_owner_checks_documents_then_approves_or_sends_back(self):
        self.client.post("/signup/", signup_data())
        c = College.objects.get(slug="new-c")
        User.objects.create_superuser("owner", password=PW)
        self.as_("owner")
        url = f"/super/college/{c.pk}/"
        self.assertContains(self.client.post(url, {"review": "approve", "check": ["1", "2", "3", "4"]}, follow=True), "email code")
        self.as_("new-c:admin")
        self.client.post("/c/new-c/admin/verify-email/", {"code": outbox.outbox[-1].subject[:6]})
        doc = f"/super/college/{c.pk}/doc/pan_doc/"
        self.as_("new-c:admin")
        self.assertContains(self.client.get("/c/new-c/admin/"), "Waiting for approval", status_code=403)
        self.assertEqual(self.client.get(doc).status_code, 302)
        self.assertEqual(self.client.get("/c/new-c/logo/").status_code, 404)
        self.as_("owner")
        for x in College.objects.all():
            self.assertEqual(self.client.get(f"/super/college/{x.pk}/").status_code, 200)
        r = self.client.get(doc)
        self.assertEqual((r["Content-Type"], r["Content-Security-Policy"]), ("application/pdf", "sandbox"))
        self.assertEqual(self.client.get(f"/super/college/{c.pk}/doc/password/").status_code, 404)
        self.client.post(url, {"review": "approve", "check": ["1", "2"]})
        self.client.post(url, {"review": "reject", "note": ""})
        c.refresh_from_db(); self.assertEqual(c.status, "pending")
        self.client.post(url, {"review": "reject", "note": "PAN copy is not clear"})
        c.refresh_from_db(); self.assertEqual(c.status, "rejected")
        self.as_("new-c:admin")
        self.assertContains(self.client.get("/c/new-c/admin/"), "PAN copy is not clear", status_code=403)
        page = self.client.get("/c/new-c/admin/details/")
        self.assertContains(page, "Already uploaded")
        data = {k: v for k, v in signup_data(name="New College Guntur").items() if k not in ("logo", "pan_doc", "reg_doc", "id_doc", "slug", "short_name", "admin_name", "password1", "password2", "agree")}
        self.client.post("/c/new-c/admin/details/", data)
        c.refresh_from_db(); self.assertEqual((c.status, c.name), ("pending", "New College Guntur"))
        self.as_("owner")
        self.client.post(url, {"review": "approve", "check": ["1", "2", "3", "4"]})
        c.refresh_from_db(); self.assertEqual((c.status, c.reviewed_by.username), ("active", "owner"))
        self.assertEqual(self.client.get("/c/new-c/logo/")["Content-Type"], "image/png")
        self.as_("new-c:admin")
        self.assertContains(self.client.get("/c/new-c/admin/"), "To get started")
        r = self.client.post("/c/new-c/admin/settings/", {"save": 1, "name": "N", "short_name": "N", "color": "#123456", "phone": "9000000009",
                                                          "email": "n@example.com", "logo": SimpleUploadedFile("x.png", b"<svg onload=alert(1)>")})
        self.assertContains(r, "upload a PNG or JPG")
        self.assertRedirects(self.client.get("/c/new-c/admin/details/"), "/c/new-c/admin/settings/")
        College.objects.filter(slug="new-c").update(status="suspended")
        self.assertEqual(self.client.get("/c/new-c/admin/").status_code, 403)


class PublicPageTests(Base):
    def test_pages_and_signup_needs_agreement(self):
        for u in ("/", "/terms/", "/privacy/", "/how-payments-work/", "/signup/", "/login/"):
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertContains(self.client.get("/"), "never holds fee money")
        r = self.client.post("/signup/", signup_data(slug="xx-c", agree=""))
        self.assertContains(r, "Please agree")
        self.assertFalse(College.objects.filter(slug="xx-c").exists())


class ForgotPasswordTests(Base):
    def test_admin_resets_password_by_email_link(self):
        self.a.email = "office@aaa.example.com"; self.a.save()
        self.client.post("/c/aaa/forgot/", {"login_id": "nobody"})
        self.assertEqual(len(outbox.outbox), 0)
        r = self.client.post("/c/aaa/forgot/", {"login_id": "admin"}, follow=True)
        self.assertContains(r, "If this login ID has an email")
        self.assertEqual(outbox.outbox[-1].to, ["office@aaa.example.com"])
        url = re.search(r"http://\S+/reset/\S+/", outbox.outbox[-1].body).group(0).split("8001", 1)[1]
        self.assertContains(self.client.get(url.replace("/aaa/", "/bbb/")), "not valid")  # other college
        self.assertRedirects(self.client.post(url, {"new_password1": "Fresh-pass-9911", "new_password2": "Fresh-pass-9911"}), "/c/aaa/login/")
        self.assertContains(self.client.get(url), "not valid")  # works once
        self.assertTrue(self.client.login(username="aaa:admin", password="Fresh-pass-9911"))

    def test_student_link_goes_to_student_email_and_requests_are_limited(self):
        self.client.post("/c/aaa/forgot/", {"login_id": "25001"})
        self.assertEqual(len(outbox.outbox), 0)  # no email saved for this student
        self.sa.email = "s@example.com"; self.sa.save()
        self.client.post("/c/aaa/forgot/", {"login_id": "25001"})
        self.assertEqual(outbox.outbox[-1].to, ["s@example.com"])
        for _ in range(5):
            self.client.post("/c/aaa/forgot/", {"login_id": "25001"})
        self.assertEqual(len(outbox.outbox), 4)  # 5 requests in 15 minutes, then stopped
        self.assertContains(self.client.post("/c/aaa/forgot/", {"login_id": "25001"}, follow=True), "Too many requests")


class StaffTests(Base):
    def test_admin_adds_staff_and_staff_can_only_do_office_work(self):
        self.as_("aaa:admin")
        self.assertContains(self.client.post("/c/aaa/admin/staff/", {"add": 1, "name": "Ravi", "login_id": "admin", "email": "r@example.com"}), "taken")
        page = self.client.post("/c/aaa/admin/staff/", {"add": 1, "name": "Ravi", "login_id": "Ravi.K", "email": "r@example.com"}, follow=True).content.decode()
        pw = re.search(r"Temporary password for <b>ravi.k</b>: <b>(\w+)", page).group(1)
        self.client.logout()
        self.client.post("/c/aaa/login/", {"login_id": "ravi.k", "password": pw})
        self.assertRedirects(self.client.get("/c/aaa/admin/"), "/c/aaa/password/")
        self.client.post("/c/aaa/password/", {"new_password1": "Staff-pass-5511", "new_password2": "Staff-pass-5511"})
        for u in ("", "students/", f"students/{self.sa.pk}/", "payments/", "upi-check/", "reports/", "reminders/"):
            self.assertEqual(self.client.get("/c/aaa/admin/" + u).status_code, 200, u)
        page = self.client.get(f"/c/aaa/admin/students/{self.sa.pk}/")
        self.assertNotContains(page, "Concession")
        for u in ("fees/", "settings/", "staff/", "billing/", "students/import/"):
            self.assertEqual(self.client.get("/c/aaa/admin/" + u).status_code, 302, u)
        d = self.sa.dues.first()
        self.client.post(f"/c/aaa/admin/dues/{d.pk}/concession/", {"concession": "100"})
        d.refresh_from_db(); self.assertEqual(d.concession, 0)
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/record/", {"due": d.pk, "amount": "500", "method": "cash"})
        p = Payment.objects.get()
        self.assertEqual((p.status, p.recorded_by.username), ("paid", "aaa:ravi.k"))
        # admin turns the login off
        self.as_("aaa:admin")
        staff = User.objects.get(username="aaa:ravi.k")
        self.client.post("/c/aaa/admin/staff/", {"user": staff.pk, "action": "off"})
        self.client.logout()
        self.assertFalse(self.client.login(username="aaa:ravi.k", password="Staff-pass-5511"))
        # another college cannot touch this staff member
        self.as_("bbb:admin")
        self.assertEqual(self.client.post("/c/bbb/admin/staff/", {"user": staff.pk, "action": "on"}).status_code, 404)


class ReminderAndReceiptEmailTests(Base):
    def test_reminders_before_and_after_the_last_date_never_twice(self):
        from . import reminders
        today = timezone.localdate()
        self.sa.email = "s@example.com"; self.sa.save()
        dues = list(self.sa.dues.all())  # today, +1 month, +2 months
        self.assertEqual(reminders.send_for(self.a, today), 1)
        self.assertIn("Tuition (1 of 3)", outbox.outbox[-1].body)
        self.assertEqual(reminders.send_for(self.a, today), 0)
        self.assertEqual(reminders.send_for(self.a, today + datetime.timedelta(days=1)), 1)   # 1 day late
        self.assertIn("overdue", outbox.outbox[-1].subject)
        self.assertEqual(reminders.send_for(self.a, today + datetime.timedelta(days=3)), 0)
        sv.mark_paid(sv.start_payment(self.sa, {dues[0].pk: dues[0].net}, Payment.CASH).pk)
        self.assertEqual(reminders.send_for(self.a, today + datetime.timedelta(days=8)), 0)   # paid, so no 7-day reminder
        self.a.remind_on = False; self.a.save()
        self.assertEqual(reminders.send_all(dues[1].due_date), {"bbb": 0})
        self.assertEqual(len([m for m in outbox.outbox if "bbb" in m.subject]), 0)

    def test_receipt_is_emailed_after_payment(self):
        self.sa.email = "s@example.com"; self.sa.save()
        with self.captureOnCommitCallbacks(execute=True):
            p = sv.mark_paid(sv.start_payment(self.sa, {self.sa.dues.first().pk: D("3333")}, Payment.CASH).pk)
        m = outbox.outbox[-1]
        self.assertIn(p.receipt_no, m.subject)
        self.assertEqual(m.attachments[0][2], "application/pdf")


@override_settings(FEENEST_UPI_ID="feenest@hdfc", FEENEST_GSTIN="36ABCDE1234F1Z5", GST_PERCENT=18)
class BillingTests(Base):
    def test_monthly_bill_paid_by_upi_and_checked_by_owner(self):
        from . import billing
        made = billing.make_month(datetime.date(2026, 12, 5))
        self.assertEqual(len(made), 2)
        self.assertEqual(billing.make_month(datetime.date(2026, 12, 20)), [])
        inv = self.a.invoices.get()
        self.assertEqual((inv.amount, inv.gst, inv.total, inv.number[:11]), (100, 18, 118, "FN/2026-27/"))
        self.assertIn("FeeNest bill", outbox.outbox[-1].subject)
        self.as_("aaa:admin")
        page = self.client.get(f"/c/aaa/admin/billing/?pay={inv.token}")
        self.assertContains(page, "upi://pay?pa=feenest@hdfc&amp;pn=FeeNest&amp;am=118.00")
        self.assertContains(self.client.get("/c/aaa/admin/"), "FeeNest bill is past its date")  # Dec 2026 bill is old by now
        self.assertEqual(self.client.get(f"/bill/{inv.token}/")["Content-Type"], "application/pdf")
        other = self.b.invoices.get()
        self.assertEqual(self.client.get(f"/bill/{other.token}/").status_code, 404)
        self.assertEqual(self.client.post("/c/aaa/admin/billing/", {"bill": str(other.token), "utr": "700000000001"}).status_code, 404)
        self.client.post("/c/aaa/admin/billing/", {"bill": str(inv.token), "utr": "700000000001"})
        inv.refresh_from_db(); self.assertEqual(inv.status, "submitted")
        User.objects.create_superuser("owner", password=PW)
        self.as_("owner")
        self.assertContains(self.client.get("/super/bills/"), "700000000001")
        self.client.post("/super/bills/", {"bill": inv.pk, "action": "reject", "reason": "Not in bank"})
        inv.refresh_from_db(); self.assertEqual((inv.status, inv.note), ("due", "Not in bank"))
        self.client.post("/super/bills/", {"bill": inv.pk, "action": "paid", "reference": "NEFT 123"})
        inv.refresh_from_db(); self.assertEqual((inv.status, inv.reference), ("paid", "NEFT 123"))
        self.assertContains(self.client.post("/super/bills/", {"make": 1}, follow=True), "bill(s) made")


class PayLinkTests(Base):
    def test_link_pays_without_login_and_breaks_when_renewed(self):
        from . import paylinks
        url = paylinks.make(self.sa)
        page = self.client.get(url)
        self.assertContains(page, "Student aaa")
        self.assertEqual(self.client.get(url.replace("/aaa/", "/bbb/")).status_code, 404)   # other college
        self.assertEqual(self.client.get(url[:-3] + "x/").status_code, 404)               # changed link
        d = self.sa.dues.first()
        r = self.client.post(url, {"due": d.pk, f"amt_{d.pk}": "1000"})
        p = Payment.objects.get()
        self.assertRedirects(r, f"{url}pay/{p.token}/")
        self.assertContains(self.client.get(r.url), "upi://pay?pa=aaa.fees@sbi")
        self.client.post(r.url, {"utr": "321098765432"})
        p.refresh_from_db(); self.assertEqual(p.status, "submitted")
        sv.confirm_upi(p)
        self.assertEqual(self.client.get(f"{url}receipt/{p.token}/")["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get(f"{url}statement/2026/")["Content-Type"], "application/pdf")
        self.as_("aaa:admin")
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/new-link/")
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_website_pay_page_checks_phone_and_limits_tries(self):
        r = self.client.post("/c/aaa/pay-fees/", {"reg_no": "25001", "last4": "0001"})
        self.assertTrue(r.url.startswith("/c/aaa/p/"))
        self.assertContains(self.client.post("/c/aaa/pay-fees/", {"reg_no": "25001", "last4": "9999"}), "do not match")
        for _ in range(5):
            self.client.post("/c/aaa/pay-fees/", {"reg_no": "25001", "last4": "9999"})
        self.assertContains(self.client.post("/c/aaa/pay-fees/", {"reg_no": "25001", "last4": "0001"}), "Too many tries")


class FeePageTests(Base):
    def test_anyone_pays_a_fee_page_and_office_confirms(self):
        from .models import Collection, CollectionPayment
        self.as_("aaa:admin")
        self.client.post("/c/aaa/admin/fee-pages/", {"title": "Application form 2027", "slug": "apply-2027", "amount": "500", "min_amount": "1", "ask_email": "on", "active": "on"})
        x = Collection.objects.get()
        self.client.logout()
        page = self.client.get("/c/aaa/f/apply-2027/")
        self.assertContains(page, "₹500")
        self.assertEqual(self.client.get("/c/bbb/f/apply-2027/").status_code, 404)
        r = self.client.post("/c/aaa/f/apply-2027/", {"name": "New Applicant", "phone": "9876543210", "email": "n@example.com"})
        cp = CollectionPayment.objects.get()
        self.assertEqual(cp.amount, 500)
        self.assertContains(self.client.get(r.url), "upi://pay?pa=aaa.fees@sbi")
        self.client.post(r.url, {"utr": "555566667777"})
        cp.refresh_from_db(); self.assertEqual(cp.status, "submitted")
        # the same UTR cannot be used again for a student fee
        p = sv.start_payment(self.sa, {self.sa.dues.first().pk: D("1000")}, Payment.UPI)
        with self.assertRaises(sv.PayError):
            sv.submit_utr(p, "555566667777")
        self.as_("aaa:25001")
        self.assertRedirects(self.client.post("/c/aaa/admin/upi-check/", {"kind": "page", "payment": cp.pk, "action": "confirm"}), "/c/aaa/", fetch_redirect_response=False)
        self.as_("bbb:admin")
        self.assertEqual(self.client.post("/c/bbb/admin/upi-check/", {"kind": "page", "payment": cp.pk, "action": "confirm"}).status_code, 404)
        self.as_("aaa:admin")
        self.assertContains(self.client.get("/c/aaa/admin/upi-check/"), "New Applicant")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/c/aaa/admin/upi-check/", {"kind": "page", "payment": cp.pk, "action": "confirm"})
        cp.refresh_from_db()
        self.assertEqual(cp.status, "paid"); self.assertTrue(cp.receipt_no.startswith("AAA-"))
        self.assertIn(cp.receipt_no, outbox.outbox[-1].subject)
        self.assertEqual(self.client.get(f"/c/aaa/page-receipt/{cp.token}/")["Content-Type"], "application/pdf")
        x.active = False; x.save()
        self.client.logout()
        self.assertContains(self.client.get("/c/aaa/f/apply-2027/"), "not taking payments")

    def test_statement_matches_fee_page_payment(self):
        from .models import Collection, CollectionPayment
        from . import collections_svc
        x = Collection.objects.create(college=self.a, title="Event", slug="event")
        cp = CollectionPayment.objects.create(college=self.a, collection=x, name="A", phone="9876543210", amount=D("250"))
        collections_svc.submit_utr(cp, "888800001111")
        found, left = sv.match_statement(self.a, "23-12-2026,UPI/888800001111/FP1,250.00\n")
        self.assertEqual(len(found), 1)
        cp.refresh_from_db(); self.assertEqual(cp.status, "paid")


class PlanRequestTests(Base):
    def test_more_time_and_split_need_admin_approval(self):
        from .models import PlanRequest
        d1, d2 = list(self.sa.dues.all())[:2]
        self.as_("aaa:25001")
        self.assertContains(self.client.get("/c/aaa/"), "Need more time or parts?")
        bad = self.client.post(f"/c/aaa/request/{d1.pk}/", {"kind": "later", "new_date": str(d1.due_date + datetime.timedelta(days=120)), "reason": "x"})
        self.assertContains(bad, "at most 90")
        self.client.post(f"/c/aaa/request/{d1.pk}/", {"kind": "later", "new_date": str(d1.due_date + datetime.timedelta(days=20)), "reason": "Harvest money comes late"})
        self.client.post(f"/c/aaa/request/{d2.pk}/", {"kind": "split", "parts": "3", "reason": "Please"})
        self.assertEqual(PlanRequest.objects.count(), 2)
        self.assertContains(self.client.get("/c/aaa/"), "Request sent")
        r1, r2 = PlanRequest.objects.order_by("pk")
        self.assertRedirects(self.client.post("/c/aaa/admin/requests/", {"req": r1.pk, "action": "approve"}), "/c/aaa/", fetch_redirect_response=False)
        self.as_("bbb:admin")
        self.assertEqual(self.client.post("/c/bbb/admin/requests/", {"req": r1.pk, "action": "approve"}).status_code, 404)
        self.as_("aaa:admin")
        self.client.post("/c/aaa/admin/requests/", {"req": r1.pk, "action": "approve"})
        d1.refresh_from_db(); self.assertEqual(d1.due_date, r1.new_date)
        self.client.post("/c/aaa/admin/requests/", {"req": r2.pk, "action": "approve"})
        parts = list(self.sa.dues.filter(fee=d2.fee).exclude(pk=d1.pk).exclude(part=3).order_by("due_date"))
        self.assertEqual([p.amount for p in parts], [1111, 1111, 1111])
        self.assertEqual(parts[0].label, "Tuition (2 of 3), part 1 of 3")
        self.assertEqual(sum(x.amount for x in self.sa.dues.all()), 10000)
        self.client.post("/c/aaa/admin/requests/", {"req": r2.pk, "action": "approve"})  # twice does nothing
        self.assertEqual(self.sa.dues.count(), 5)
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/statement/2026/")


@override_settings(WHATSAPP_TOKEN="t", WHATSAPP_PHONE_ID="1", WHATSAPP_TEMPLATE="fee_reminder", WHATSAPP_APP_SECRET="sec", WHATSAPP_VERIFY_TOKEN="v")
class WhatsAppTests(Base):
    def test_reminders_go_only_to_parents_who_agreed_and_stop_on_reply(self):
        import hashlib, hmac, json
        from unittest import mock
        from . import reminders, billing
        from .models import Reminder
        self.a.whatsapp_on = True; self.a.save()
        today = timezone.localdate()
        with mock.patch("core.whatsapp.send_template", return_value="wamid.1") as send:
            self.assertEqual(reminders.send_for(self.a, today), 0)       # parent has not agreed
            self.sa.whatsapp_ok = True; self.sa.save()
            self.assertEqual(reminders.send_for(self.a, today), 1)
            phone, params = send.call_args[0]
            self.assertEqual(phone, "9000000001")
            self.assertEqual(params[:3], ["aaa college", "Student aaa", "25001"])
            self.assertTrue(params[5].startswith("http://127.0.0.1:8001/c/aaa/p/"))
            self.assertEqual(reminders.send_for(self.a, today), 0)       # not twice
        body = json.dumps({"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "read"}],
                                                              "messages": [{"from": "919000000001", "text": {"body": "stop"}}]}}]}]}).encode()
        self.assertEqual(self.client.post("/hooks/whatsapp/", body, content_type="application/json").status_code, 403)  # no signature
        sig = "sha256=" + hmac.new(b"sec", body, hashlib.sha256).hexdigest()
        self.assertEqual(self.client.post("/hooks/whatsapp/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sig).status_code, 200)
        self.sa.refresh_from_db(); self.assertFalse(self.sa.whatsapp_ok)
        self.assertEqual(Reminder.objects.get(channel="whatsapp").status, "read")
        self.assertEqual(self.client.get("/hooks/whatsapp/?hub.mode=subscribe&hub.verify_token=v&hub.challenge=42").content, b"42")
        # charged on next month's bill
        with override_settings(WHATSAPP_PRICE="0.50"):
            inv = billing.make_bill(self.a, (today.replace(day=1) + datetime.timedelta(days=32)).replace(day=1))
        self.assertEqual((inv.whatsapp_count, inv.whatsapp_amount, inv.total), (1, D("0.50"), D("100.50")))


class BankTransferTests(Base):
    def test_neft_payment_flow_and_statement_match(self):
        self.as_("aaa:admin")
        self.client.post("/c/aaa/admin/settings/", {"bank_save": 1, "bank_account_name": "AAA College", "bank_account_no": "1234 5678 9012",
                                                    "bank_ifsc": "sbin0001234", "bank_name": "SBI", "password": "wrong"})
        self.assertFalse(College.objects.get(slug="aaa").bank_ready)
        self.assertContains(self.client.post("/c/aaa/admin/settings/", {"bank_save": 1, "bank_account_name": "AAA College", "bank_account_no": "123",
                                                                        "bank_ifsc": "SBIN0001234", "password": PW}), "6 to 20 digits")
        self.client.post("/c/aaa/admin/settings/", {"bank_save": 1, "bank_account_name": "AAA College", "bank_account_no": "1234 5678 9012",
                                                    "bank_ifsc": "sbin0001234", "bank_name": "SBI", "password": PW})
        c = College.objects.get(slug="aaa")
        self.assertEqual((c.bank_account_no, c.bank_ifsc, c.bank_ready), ("123456789012", "SBIN0001234", True))
        self.as_("aaa:25001")
        self.assertContains(self.client.get("/c/aaa/"), "Bank transfer (NEFT/IMPS)")
        d = self.sa.dues.first()
        r = self.client.post("/c/aaa/pay/", {"due": d.pk, f"amt_{d.pk}": "3333", "how": "bank"})
        p = Payment.objects.get()
        self.assertEqual(p.method, "bank")
        page = self.client.get(r.url)
        self.assertContains(page, "123456789012"); self.assertContains(page, "SBIN0001234")
        self.assertContains(self.client.post(r.url, {"utr": "ab"}), "6 to 22")
        self.client.post(r.url, {"utr": "hdfcn-5202 6123 456"})
        p.refresh_from_db(); self.assertEqual((p.status, p.utr), ("submitted", "HDFCN52026123456"))
        found, left = sv.match_statement(c, "23/12/2026,NEFT-HDFCN52026123456-ARJUN PARENT,,3333.00,\n")
        self.assertEqual(len(found), 1)
        p.refresh_from_db(); self.assertEqual((p.status, p.reference), ("paid", "UTR HDFCN52026123456"))

    def test_card_at_counter_and_bank_off(self):
        self.as_("aaa:admin")
        d = self.sa.dues.first()
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/record/", {"due": d.pk, "amount": "1000", "method": "card", "reference": "POS 4417"})
        p = Payment.objects.get()
        self.assertEqual((p.method, p.status, p.get_method_display()), ("card", "paid", "Card (machine at counter)"))
        self.as_("aaa:25001")
        self.client.post("/c/aaa/pay/", {"due": d.pk, f"amt_{d.pk}": "1000", "how": "bank"})  # bank not set up
        self.assertEqual(Payment.objects.count(), 1)


class TwoStepTests(Base):
    def test_turn_on_then_login_needs_code_and_backup_codes_work_once(self):
        from unittest import mock
        from . import twostep
        self.as_("aaa:admin")
        self.client.get("/account/2-step/")
        secret = self.client.session["2step_secret"]
        now = int(__import__("time").time() // 30)
        self.assertContains(self.client.post("/account/2-step/", {"code": "000000" if twostep._code(secret, now) != "000000" else "111111"}), "The code is wrong")
        page = self.client.post("/account/2-step/", {"code": twostep._code(secret, now)}).content.decode()
        codes = re.findall(r"<div>([A-Z0-9]{5})-([A-Z0-9]{5})</div>", page)
        self.assertEqual(len(codes), 10)
        self.client.logout()
        r = self.client.post("/c/aaa/login/", {"login_id": "admin", "password": PW})
        self.assertRedirects(r, "/login/2-step/?a=c-aaa")
        self.assertRedirects(self.client.get("/c/aaa/admin/"), "/c/aaa/login/", fetch_redirect_response=False)  # not logged in yet
        self.assertContains(self.client.post("/login/2-step/?a=c-aaa", {"code": twostep._code(secret, now)}), "wrong or already used")  # same code twice
        with mock.patch("core.twostep.time.time", return_value=(now + 1) * 30 + 5):
            self.assertRedirects(self.client.post("/login/2-step/?a=c-aaa", {"code": twostep._code(secret, now + 1)}), "/c/aaa/admin/")
        self.client.logout()
        backup = "".join(codes[0])
        self.client.post("/c/aaa/login/", {"login_id": "admin", "password": PW})
        self.assertRedirects(self.client.post("/login/2-step/?a=c-aaa", {"code": backup.lower()}), "/c/aaa/admin/")
        self.client.logout()
        self.client.post("/c/aaa/login/", {"login_id": "admin", "password": PW})
        self.assertContains(self.client.post("/login/2-step/?a=c-aaa", {"code": backup}), "wrong")      # used already
        from .models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action="2step_on").exists())

    def test_owner_must_use_two_step_on_live_site(self):
        User.objects.create_superuser("owner", password=PW)
        self.as_("owner")
        with override_settings(DEBUG=False):
            self.assertRedirects(self.client.get("/super/"), "/account/2-step/?a=owner", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/super/").status_code, 200)


class CancelAndAuditTests(Base):
    def test_admin_cancels_a_receipt_and_fees_open_again(self):
        from .models import AuditLog
        d = self.sa.dues.first()
        self.as_("aaa:admin")
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/record/", {"due": d.pk, "amount": "3333", "method": "cash"})
        p = Payment.objects.get()
        self.assertEqual(sv.with_paid(self.sa.dues.filter(pk=d.pk))[0].pending, 0)
        self.assertTrue(AuditLog.objects.filter(action="payment_recorded", college=self.a).exists())
        self.client.post(f"/c/aaa/admin/payments/{p.pk}/cancel/", {"reason": "no"})
        p.refresh_from_db(); self.assertEqual(p.status, "paid")
        self.client.post(f"/c/aaa/admin/payments/{p.pk}/cancel/", {"reason": "Entered for the wrong student"})
        p.refresh_from_db(); self.assertEqual(p.status, "cancelled")
        self.assertEqual(sv.with_paid(self.sa.dues.filter(pk=d.pk))[0].pending, 3333)
        self.assertEqual(self.client.get(f"/c/aaa/receipt/{p.token}/")["Content-Type"], "application/pdf")
        self.assertContains(self.client.get("/c/aaa/admin/activity/"), "Entered for the wrong student")
        self.as_("bbb:admin")
        self.assertEqual(self.client.post(f"/c/bbb/admin/payments/{p.pk}/cancel/", {"reason": "Entered for the wrong student"}).status_code, 404)
        staff = User.objects.create_user("aaa:cashier", password=PW, role=User.STAFF, college=self.a)
        self.client.force_login(staff)
        self.assertEqual(self.client.get("/c/aaa/admin/activity/").status_code, 302)


class LateFeeTests(Base):
    def test_late_fee_per_day_with_limit_grace_and_waiver(self):
        from .models import Fee
        today = timezone.localdate()
        f = Fee.objects.create(college=self.a, name="Lab", amount=D("1000"), first_due=today - datetime.timedelta(days=10),
                               late_fee=Fee.PER_DAY, late_amount=D("10"), late_max=D("50"), grace_days=2)
        sv.make_dues(f, [self.sa])
        d = self.sa.dues.get(fee=f)
        self.assertEqual(sv.apply_fines(self.a, today - datetime.timedelta(days=9)), 0)   # inside grace
        sv.apply_fines(self.a, today - datetime.timedelta(days=5))                        # 3 days after grace
        d.refresh_from_db(); self.assertEqual(d.fine, 30)
        sv.apply_fines(self.a, today)
        d.refresh_from_db(); self.assertEqual(d.fine, 50)                                  # limit
        self.assertEqual(sv.with_paid(self.sa.dues.filter(pk=d.pk))[0].pending, 1050)
        self.as_("aaa:admin")
        self.assertContains(self.client.get(f"/c/aaa/admin/students/{self.sa.pk}/"), "Late fee ₹50")
        self.client.post(f"/c/aaa/admin/dues/{d.pk}/waive-late-fee/")
        sv.apply_fines(self.a, today)
        d.refresh_from_db(); self.assertEqual((d.fine, d.fine_waived), (0, True))
        once = Fee.objects.create(college=self.a, name="Form", amount=D("200"), first_due=today - datetime.timedelta(days=3),
                                  late_fee=Fee.ONCE, late_amount=D("100"))
        sv.make_dues(once, [self.sa])
        sv.apply_fines(self.a, today)
        self.assertEqual(self.sa.dues.get(fee=once).fine, 100)


class NewYearTests(Base):
    def test_students_move_up_final_year_leaves_and_fees_copy(self):
        from .models import Fee
        self.a.courses.update(years=2)
        s2 = Student.objects.create(college=self.a, reg_no="24001", name="Senior", course=self.sa.course, year=2, phone="9000000003")
        fee = Fee.objects.create(college=self.a, name="Year 2 tuition", amount=D("5000"), year=2, first_due=timezone.localdate())
        sv.make_dues(fee, [s2])
        self.as_("aaa:admin")
        page = self.client.get("/c/aaa/admin/new-year/")
        self.assertContains(page, "Senior (24001")
        self.assertContains(self.client.post("/c/aaa/admin/new-year/", {"confirm": "no", "fee": [fee.pk]}), "Type NEW YEAR")
        self.client.post("/c/aaa/admin/new-year/", {"confirm": "new year", "fee": [fee.pk]})
        self.sa.refresh_from_db(); s2.refresh_from_db()
        self.assertEqual((self.sa.year, self.sa.active, s2.active), (2, True, False))
        new = Fee.objects.get(name="Year 2 tuition", first_due=sv.add_months(fee.first_due, 12))
        self.assertTrue(self.sa.dues.filter(fee=new).exists())
        self.assertEqual(s2.dues.count(), 1)                  # old dues stay


class EmailQueueAndBackupTests(Base):
    def test_queue_sends_later_and_retries(self):
        from unittest import mock
        from . import mail
        from .models import QueuedEmail
        with override_settings(EMAIL_QUEUE=True):
            self.assertTrue(mail.send("x@example.com", "Hello", "Body", attach=("a.pdf", b"%PDF-1", "application/pdf")))
        self.assertEqual(len(outbox.outbox), 0)
        with mock.patch("core.mail.send_now", return_value=False):
            self.assertEqual(mail.send_queued(), (0, 1))
        q = QueuedEmail.objects.get()
        self.assertGreater(q.next_try, timezone.now())
        QueuedEmail.objects.update(next_try=timezone.now())
        self.assertEqual(mail.send_queued(), (1, 0))
        self.assertEqual(outbox.outbox[-1].attachments[0][0], "a.pdf")
        self.assertEqual(mail.send_queued(), (0, 0))

    def test_backup_zip(self):
        import tempfile, zipfile, pathlib
        from django.core.management import call_command
        with tempfile.TemporaryDirectory() as t, override_settings(BACKUP_DIR=pathlib.Path(t), BACKUP_KEEP=2):
            for _ in range(3):
                call_command("backup", stdout=io.StringIO())
                __import__("time").sleep(1.1)
            files = sorted(pathlib.Path(t).glob("*.zip"))
            self.assertEqual(len(files), 2)
            with zipfile.ZipFile(files[-1]) as z:
                self.assertIn("aaa college", z.read("data.json").decode())


class WebsiteTests(TestCase):
    from .testing import AreaClient as client_class

    def test_public_pages_and_demo_request(self):
        from .models import DemoRequest, Post
        for u in ("/", "/book-a-demo/", "/blog/", "/case-studies/", "/tools/cost-calculator/", "/status/", "/about/", "/contact/",
                  "/grievance/", "/security/", "/docs/api/", "/offline/", "/login/"):
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertContains(self.client.get("/"), "Book a demo")
        self.assertEqual(self.client.get("/manifest.webmanifest").json()["short_name"], "FeeNest")
        self.assertIn("serviceWorker", self.client.get("/").content.decode())
        self.assertEqual(self.client.get("/sw.js")["Content-Type"], "application/javascript")
        data = {"name": "Ravi", "college_name": "Sri College", "phone": "9876543210", "email": "r@example.com", "city": "Guntur", "students": "800"}
        self.client.post("/book-a-demo/", {**data, "website": "spam"})
        self.assertEqual(DemoRequest.objects.count(), 0)
        with override_settings(FEENEST_EMAIL="sales@feenest.example"):
            self.assertContains(self.client.post("/book-a-demo/", data), "Thank you")
        self.assertEqual(DemoRequest.objects.get().college_name, "Sri College")
        self.assertEqual({m.to[0] for m in outbox.outbox}, {"sales@feenest.example", "r@example.com"})
        User.objects.create_superuser("owner", password=PW, role=User.SUPER, totp_on=True)  # owner pages need 2-step on a live site
        self.client.login(username="owner", password=PW)
        self.assertContains(self.client.get("/super/leads/"), "Sri College")
        self.client.post("/super/posts/", {"kind": "case", "title": "How Sri College collects fees", "slug": "sri-college", "summary": "Short",
                                           "body": "## Before\n\nQueues.\n\n## After\n\nUPI.", "published": "on"})
        p = Post.objects.get()
        self.assertIsNotNone(p.published_at)
        self.client.logout()
        page = self.client.get("/case-studies/sri-college/")
        self.assertContains(page, "<h2>Before</h2>", html=False)
        self.assertEqual(self.client.get("/blog/sri-college/").status_code, 404)


class AccountsAndFeesTests(Base):
    def test_bus_fee_goes_to_its_own_account(self):
        from .models import FeeAccount, Fee
        self.as_("aaa:admin")
        self.client.post("/c/aaa/admin/accounts/", {"name": "Bus account", "upi_id": "bus@sbi", "upi_name": "AAA BUS", "password": "bad"})
        self.assertFalse(FeeAccount.objects.exists())
        self.client.post("/c/aaa/admin/accounts/", {"name": "Bus account", "upi_id": "BUS@sbi", "upi_name": "AAA BUS", "password": PW})
        acc = FeeAccount.objects.get()
        self.assertEqual(acc.upi_id, "bus@sbi")
        self.client.post("/c/aaa/admin/fees/add/", {"name": "Bus", "amount": "6000", "applies_to": "all", "instalments": "1",
                                                     "first_due": str(timezone.localdate()), "account": acc.pk, "late_amount": "0", "late_max": "0", "grace_days": "0"})
        bus = self.sa.dues.get(fee__name="Bus")
        tuition = self.sa.dues.exclude(fee__name="Bus").first()
        with self.assertRaises(sv.PayError):
            sv.start_payment(self.sa, {bus.pk: D("6000"), tuition.pk: D("1000")}, Payment.UPI)
        self.as_("aaa:25001")
        r = self.client.post("/c/aaa/pay/", {"due": bus.pk, f"amt_{bus.pk}": "6000", "how": "upi"})
        p = Payment.objects.get()
        self.assertEqual(p.account, acc)
        self.assertContains(self.client.get(r.url), "upi://pay?pa=bus@sbi&amp;pn=AAA%20BUS")
        self.client.post("/c/aaa/pay/", {"due": bus.pk, f"amt_{bus.pk}": "6000", "how": "bank"})  # no bank on this account
        self.assertEqual(Payment.objects.count(), 1)

    def test_section_fee_and_fee_for_chosen_students(self):
        from .models import Fee
        Student.objects.filter(pk=self.sa.pk).update(section="B")
        self.as_("aaa:admin")
        base = {"applies_to": "all", "instalments": "1", "first_due": str(timezone.localdate()), "late_amount": "0", "late_max": "0", "grace_days": "0"}
        other = Student.objects.create(college=self.a, reg_no="25002", name="Other", course=self.sa.course, year=1, section="A")
        self.client.post("/c/aaa/admin/fees/add/", {**base, "name": "Lab B", "amount": "500", "section": "b"})
        self.assertTrue(self.sa.dues.filter(fee__name="Lab B").exists()); self.assertFalse(other.dues.filter(fee__name="Lab B").exists())
        self.assertContains(self.client.post("/c/aaa/admin/fees/add/", {**base, "name": "Fine", "amount": "100", "only_reg_nos": "25002, 99999"}), "Not found: 99999")
        self.client.post("/c/aaa/admin/fees/add/", {**base, "name": "Fine", "amount": "100", "only_reg_nos": "25002"})
        self.assertTrue(other.dues.filter(fee__name="Fine").exists()); self.assertFalse(self.sa.dues.filter(fee__name="Fine").exists())
        self.assertContains(self.client.get("/c/aaa/admin/reports/"), "Money received, last 12 months")


class LanguageAndCircularTests(Base):
    def test_telugu_reminder_and_circular_with_pay_link(self):
        from . import circulars, reminders
        from .models import Circular
        self.sa.email, self.sa.language = "s@example.com", "te"; self.sa.save()
        reminders.send_for(self.a, timezone.localdate())
        self.assertIn("కట్టవలసిన మొత్తం", outbox.outbox[-1].body)
        self.as_("aaa:admin")
        self.client.post("/c/aaa/admin/circulars/", {"title": "Exam fee notice", "message": "Pay before exams.", "to": "pending",
                                                     "send_at": (timezone.localtime() + datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")})
        x = Circular.objects.get()
        self.assertEqual(circulars.send_due(), 0)                          # not yet
        self.assertEqual(circulars.send_due(timezone.now() + datetime.timedelta(days=2)), 1)
        m = outbox.outbox[-1]
        self.assertIn("Exam fee notice", m.subject); self.assertIn("/c/aaa/p/", m.body); self.assertIn("మీ బకాయి ఫీజు", m.body)
        self.assertEqual(circulars.send(Circular.objects.get(pk=x.pk)), 0)  # never twice


class ApiTests(Base):
    def test_keys_read_write_and_isolation(self):
        from . import api
        hdr = lambda k: {"HTTP_AUTHORIZATION": f"Bearer {k}"}
        self.assertEqual(self.client.get("/api/v1/students/").status_code, 401)
        read = api.new_key(self.a, "ERP", False)
        write = api.new_key(self.a, "ERP write", True)
        r = self.client.get("/api/v1/students/", **hdr(read))
        self.assertEqual([s["reg_no"] for s in r.json()["students"]], ["25001"])
        one = self.client.get("/api/v1/students/25001/", **hdr(read)).json()
        self.assertEqual(one["pending"], "10000.00")
        self.assertEqual(self.client.get("/api/v1/students/25001/", **hdr(read[:-2] + "xx")).status_code, 401)
        body = {"reg_no": "25050", "name": "Api Student", "course": self.sa.course.name, "year": 1, "phone": "9000000050"}
        self.assertEqual(self.client.post("/api/v1/students/", body, content_type="application/json", **hdr(read)).status_code, 403)
        r = self.client.post("/api/v1/students/", body, content_type="application/json", **hdr(write))
        self.assertEqual(r.status_code, 201); self.assertEqual(r.json()["pending"], "10000.00")
        self.assertEqual(self.client.post("/api/v1/students/", {**body, "course": "Nope"}, content_type="application/json", **hdr(write)).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/students/", {**body, "name": "Renamed"}, content_type="application/json", **hdr(write)).status_code, 200)
        self.assertEqual(Student.objects.get(college=self.a, reg_no="25050").name, "Renamed")
        sv.mark_paid(sv.start_payment(self.sa, {self.sa.dues.first().pk: D("3333")}, Payment.CASH).pk)
        pays = self.client.get("/api/v1/payments/?since=2020-01-01T00:00:00%2B05:30", **hdr(read)).json()["payments"]
        self.assertEqual(pays[0]["amount"], "3333.00")
        other = api.new_key(self.b, "B", False)
        self.assertEqual(self.client.get("/api/v1/students/25001/", **hdr(other)).json()["name"], "Student bbb")
        self.as_("aaa:admin")
        self.assertContains(self.client.post("/c/aaa/admin/api-keys/", {"name": "New", "password": PW}), "Copy this key now")


class RefundTests(Base):
    def test_refund_up_to_paid_amount_voucher_and_no_cancel_after(self):
        from .models import Refund
        d = self.sa.dues.first()
        self.as_("aaa:admin")
        self.client.post(f"/c/aaa/admin/students/{self.sa.pk}/record/", {"due": d.pk, "amount": "3333", "method": "cash"})
        p = Payment.objects.get()
        today = timezone.localdate().isoformat()
        url = f"/c/aaa/admin/payments/{p.pk}/refund/"
        self.assertContains(self.client.get(url), "Can still refund")
        for bad in ({"amount": "5000", "method": "cash", "reason": "Paid twice", "refunded_on": today},
                    {"amount": "100", "method": "bank", "reason": "Paid twice", "refunded_on": today},
                    {"amount": "100", "method": "cash", "reason": "x", "refunded_on": today},
                    {"amount": "100", "method": "cash", "reason": "Paid twice", "refunded_on": "2099-01-01"},
                    {"amount": "-1", "method": "cash", "reason": "Paid twice", "refunded_on": today}):
            self.client.post(url, bad)
        self.assertFalse(Refund.objects.exists())
        self.client.post(url, {"amount": "1000", "method": "bank", "reference": "utr123456", "reason": "Hostel seat not given", "refunded_on": today})
        r = Refund.objects.get()
        self.assertEqual((r.amount, r.reference), (1000, "UTR123456"))
        self.assertTrue(r.refund_no.endswith("-00001"))
        self.client.post(url, {"amount": "2334", "method": "cash", "reason": "Rest given back", "refunded_on": today})
        self.assertEqual(Refund.objects.count(), 1)
        self.client.post(url, {"amount": "2333", "method": "cash", "reason": "Rest given back", "refunded_on": today})
        self.assertEqual(Refund.objects.count(), 2)
        self.assertEqual(sv.with_paid(self.sa.dues.filter(pk=d.pk))[0].pending, 0)  # fees stay paid
        self.client.post(f"/c/aaa/admin/payments/{p.pk}/cancel/", {"reason": "Entered for the wrong student"})
        p.refresh_from_db(); self.assertEqual(p.status, "paid")
        self.assertEqual(self.client.get(f"/c/aaa/refund/{r.pk}/")["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get(f"/c/aaa/receipt/{p.token}/")["Content-Type"], "application/pdf")
        self.assertContains(self.client.get("/c/aaa/admin/refunds/"), r.refund_no)
        self.assertContains(self.client.get("/c/aaa/admin/refunds/?format=csv"), "Hostel seat not given")
        self.assertContains(self.client.get("/c/aaa/admin/reports/"), "after refunds")
        self.assertContains(self.client.get(f"/c/aaa/admin/students/{self.sa.pk}/"), "Refunded")
        self.as_("aaa:25001")
        self.assertEqual(self.client.get(f"/c/aaa/refund/{r.pk}/").status_code, 200)
        self.as_("bbb:admin")
        self.assertEqual(self.client.get(f"/c/bbb/refund/{r.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/c/bbb/admin/payments/{p.pk}/refund/").status_code, 404)
        staff = User.objects.create_user("aaa:cashier", password=PW, role=User.STAFF, college=self.a)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(url).status_code, 302)


class CollegeDataTests(Base):
    def test_download_then_ask_delete_and_owner_deletes_only_that_college(self):
        import zipfile
        from .models import AuditLog, Refund
        d = self.sa.dues.first()
        p = sv.mark_paid(sv.start_payment(self.sa, {d.pk: D("3333")}, "cash").pk)
        sv.record_refund(p, D("100"), "cash", "", "Paid extra", timezone.localdate(), None)
        self.as_("aaa:admin")
        self.assertContains(self.client.post("/c/aaa/admin/your-data/", {"do": "export", "password": "wrong"}), "password is wrong")
        r = self.client.post("/c/aaa/admin/your-data/", {"do": "export", "password": PW})
        self.assertEqual(r["Content-Type"], "application/zip")
        z = zipfile.ZipFile(io.BytesIO(r.content))
        self.assertIn("refunds.csv", z.namelist())
        self.assertIn("25001", z.read("students.csv").decode())
        self.assertIn(p.receipt_no, z.read("payments.csv").decode())
        self.assertNotIn("Student bbb", "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist()))
        self.client.post("/c/aaa/admin/your-data/", {"do": "delete", "password": PW, "confirm": "wrong", "reason": "Moving to another software"})
        self.a.refresh_from_db(); self.assertIsNone(self.a.delete_requested_at)
        self.client.post("/c/aaa/admin/your-data/", {"do": "delete", "password": PW, "confirm": "AAA", "reason": "Moving to another software"})
        self.a.refresh_from_db(); self.assertIsNotNone(self.a.delete_requested_at)
        self.client.post("/c/aaa/admin/your-data/", {"do": "cancel"})
        self.a.refresh_from_db(); self.assertIsNone(self.a.delete_requested_at)
        owner = User.objects.create_superuser("owner", password=PW)
        self.client.force_login(owner)
        self.client.post(f"/super/college/{self.a.pk}/", {"erase": "1", "confirm": "delete aaa"})
        self.assertTrue(Student.objects.filter(college=self.a).exists())  # not asked, so not deleted
        self.client.force_login(User.objects.get(username="aaa:admin"))
        self.client.post("/c/aaa/admin/your-data/", {"do": "delete", "password": PW, "confirm": "aaa", "reason": "Moving to another software"})
        self.client.force_login(owner)
        self.assertContains(self.client.get("/super/"), "Delete asked")
        self.client.post(f"/super/college/{self.a.pk}/", {"erase": "1", "confirm": "delete bbb"})
        self.assertTrue(Student.objects.filter(college=self.a).exists())
        self.client.post(f"/super/college/{self.a.pk}/", {"erase": "1", "confirm": "delete aaa"})
        self.a.refresh_from_db()
        self.assertEqual((self.a.status, self.a.upi_id), ("closed", ""))
        for m in (Student, Payment, Refund, Fee, Course):
            self.assertFalse(m.objects.filter(college=self.a).exists(), m.__name__)
        self.assertFalse(User.objects.filter(college=self.a).exists())
        self.assertEqual(list(AuditLog.objects.filter(college=self.a).values_list("action", flat=True)), ["college_data_deleted"])
        self.assertTrue(Student.objects.filter(college=self.b).exists())
        self.client.logout()
        self.assertNotEqual(self.client.post("/c/aaa/login/", {"login_id": "admin", "password": PW}).status_code, 302)


class CsrfPageTests(Base):
    def test_old_form_token_shows_friendly_page(self):
        from django.test import Client
        cl = Client(enforce_csrf_checks=True)
        r = cl.post("/super/login/", {"username": "owner", "password": "x"})
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "This page expired", status_code=403)
        self.assertContains(r, 'href="/super/login/"', status_code=403)


class SeparateLoginTests(Base):
    def test_owner_and_two_colleges_stay_logged_in_side_by_side(self):
        from django.test import Client
        User.objects.create_superuser("owner", password=PW, role=User.SUPER)
        cl = Client(enforce_csrf_checks=True)
        def post(url, data):
            page = cl.get(url).content.decode()
            token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
            return cl.post(url, {**data, "csrfmiddlewaretoken": token})
        self.assertRedirects(post("/c/aaa/login/", {"login_id": "admin", "password": PW}), "/c/aaa/admin/", fetch_redirect_response=False)
        old_form = cl.get("/c/bbb/login/").content.decode()           # a tab left open on another college
        self.assertRedirects(post("/super/login/", {"login_id": "owner", "password": PW}), "/super/", fetch_redirect_response=False)
        self.assertEqual(cl.get("/c/aaa/admin/").status_code, 200)    # still logged in after the owner logged in
        self.assertEqual(cl.get("/super/").status_code, 200)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', old_form).group(1)
        r = cl.post("/c/bbb/login/", {"login_id": "25001", "password": PW, "csrfmiddlewaretoken": token})  # old tab still works
        self.assertRedirects(r, "/c/bbb/", fetch_redirect_response=False)
        self.assertEqual(cl.get("/").status_code, 200)
        page = cl.get("/c/aaa/admin/").content.decode()
        self.assertIn('action="/logout/?a=c-aaa"', page)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        cl.post("/logout/?a=c-aaa", {"csrfmiddlewaretoken": token})
        self.assertEqual(cl.get("/c/aaa/admin/").status_code, 302)    # this one logged out
        self.assertEqual(cl.get("/super/").status_code, 200)          # the others not
        self.assertEqual(cl.get("/c/bbb/").status_code, 200)


class ScholarshipTests(Base):
    def test_sanctioned_scholarship_comes_off_fees_and_is_tracked(self):
        from .models import Scholarship
        fee = self.a.fees.get()
        self.as_("aaa:admin")
        new = f"/c/aaa/admin/scholarships/new/?student={self.sa.pk}"
        self.client.post(new, {"scheme": "Fee reimbursement", "year": "2026-27", "fee": fee.pk, "amount": "5000", "received": "0", "status": "applied"})
        sch = Scholarship.objects.get()
        self.assertEqual(sum(d.govt for d in self.sa.dues.all()), 0)           # applied: no change yet
        self.client.post(f"/c/aaa/admin/scholarships/{sch.pk}/", {"scheme": "Fee reimbursement", "year": "2026-27", "fee": fee.pk,
                                                                  "amount": "5000", "received": "0", "status": "sanctioned"})
        dues = list(sv.with_paid(self.sa.dues.order_by("due_date")))
        self.assertEqual([d.govt for d in dues], [3333, 1667, 0])              # earliest first
        self.assertEqual(sum(d.pending for d in dues), 5000)
        self.assertContains(self.client.get(f"/c/aaa/admin/students/{self.sa.pk}/"), "Scholarship ₹3,333")
        self.assertContains(self.client.get("/c/aaa/admin/reports/"), "Still to get from schemes")
        self.client.post(f"/c/aaa/admin/scholarships/{sch.pk}/", {"scheme": "Fee reimbursement", "year": "2026-27", "fee": fee.pk,
                                                                  "amount": "5000", "received": "2000", "status": "sanctioned"})
        sch.refresh_from_db(); self.assertEqual((sch.status, sch.to_get), ("part", 3000))
        page = self.client.get("/c/aaa/admin/scholarships/").content.decode()
        self.assertIn("₹3,000", page)
        self.assertContains(self.client.get("/c/aaa/admin/scholarships/?format=csv"), "Fee reimbursement")
        self.client.post(f"/c/aaa/admin/scholarships/{sch.pk}/", {"delete": "1"})
        self.assertEqual(sum(d.govt for d in self.sa.dues.all()), 0)
        self.as_("bbb:admin")
        self.assertEqual(self.client.get(f"/c/bbb/admin/scholarships/new/?student={self.sa.pk}").status_code, 404)

    def test_paid_fees_are_not_covered_and_import_csv(self):
        from .models import Scholarship
        d = self.sa.dues.order_by("due_date").first()
        sv.mark_paid(sv.start_payment(self.sa, {d.pk: d.amount}, "cash").pk)
        self.as_("aaa:admin")
        csv_text = "reg_no,scheme,year,fee,sanctioned,received,status,reference\n25001,State scheme,2026-27,Tuition,9000,0,sanctioned,S1\n99999,State scheme,2026-27,,100,0,sanctioned,\n"
        page = self.client.post("/c/aaa/admin/scholarships/import/", {"file": SimpleUploadedFile("s.csv", csv_text.encode())}).content.decode()
        self.assertIn("1 scholarships saved", page)
        self.assertIn("99999", page)
        self.assertEqual(sum(x.govt for x in self.sa.dues.all()), 6667)        # the paid part is left alone
        self.assertEqual(sv.allocate_scholarships(self.sa), {Scholarship.objects.get().pk: 2333})
        self.assertEqual(self.client.post("/c/aaa/admin/dues/%d/concession/" % self.sa.dues.order_by("due_date").last().pk, {"concession": "5000"}).status_code, 302)
        last = self.sa.dues.order_by("due_date").last()
        self.assertEqual(last.concession, 0)                                   # no room: the scholarship already covers it


class TallyAndCertificateTests(Base):
    def test_tally_xml_day_book_and_80c_certificate(self):
        from .receipt import tuition_paid
        d = self.sa.dues.order_by("due_date").first()
        hostel = Fee.objects.create(college=self.a, name="Hostel & mess", amount=D("2000"), first_due=timezone.localdate())
        sv.make_dues(hostel, [self.sa])
        h = self.sa.dues.get(fee=hostel)
        p = sv.mark_paid(sv.start_payment(self.sa, {d.pk: D("3333"), h.pk: D("2000")}, "cash").pk)
        Fee.objects.filter(pk=d.fee_id).update(tuition=True)
        self.as_("aaa:admin")
        today = timezone.localdate()
        r = self.client.get(f"/c/aaa/admin/tally/?from={today:%Y-%m-%d}&to={today:%Y-%m-%d}&bank=SBI A/c&cash=Cash&ledgers=1&go=xml")
        x = r.content.decode()
        self.assertEqual(r["Content-Type"], "application/xml")
        self.assertIn('<VOUCHER VCHTYPE="Receipt" ACTION="Create">', x)
        self.assertIn(f"<VOUCHERNUMBER>{p.receipt_no}</VOUCHERNUMBER>", x)
        self.assertIn("<LEDGERNAME>Cash</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-5333.00</AMOUNT>", x)
        self.assertIn("<LEDGERNAME>Hostel &amp; mess</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>2000.00</AMOUNT>", x)
        import xml.dom.minidom
        xml.dom.minidom.parseString(r.content)                                 # well formed
        self.a.refresh_from_db(); self.assertEqual(self.a.tally_bank, "SBI A/c")
        self.assertContains(self.client.get(f"/c/aaa/admin/tally/?from={today:%Y-%m-%d}&to={today:%Y-%m-%d}&go=csv"), "Hostel & mess")
        fy = today.year if today.month >= 4 else today.year - 1
        self.assertEqual(tuition_paid(self.sa, fy)[1], 3333)                   # hostel is not tuition
        sv.record_refund(p, D("2500"), "cash", "", "Left the hostel", today, None)
        self.assertEqual(tuition_paid(self.sa, fy)[1], 2833)                   # refund beyond the hostel part comes off tuition
        r = self.client.get(f"/c/aaa/admin/students/{self.sa.pk}/tuition-certificate/{fy}/")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.as_("aaa:25001")
        self.assertEqual(self.client.get(f"/c/aaa/tuition-certificate/{fy}/")["Content-Type"], "application/pdf")
        self.as_("bbb:admin")
        self.assertEqual(self.client.get(f"/c/bbb/admin/students/{self.sa.pk}/tuition-certificate/{fy}/").status_code, 404)


class SmsAndLanguageTests(Base):
    def test_sms_goes_only_to_families_without_whatsapp(self):
        from unittest import mock
        from . import reminders
        from .models import Reminder
        College.objects.filter(pk=self.a.pk).update(remind_on=True, sms_on=True)
        self.a.refresh_from_db()
        with override_settings(SMS_URL="https://sms.example/send?to={phone}&msg={text}&key={key}&s={sender}&t={template_id}", SMS_KEY="k", SMS_SENDER="FEENST", SMS_TEMPLATE_ID="1"):
            with mock.patch("core.sms.urllib.request.urlopen") as op:
                op.return_value.__enter__.return_value.status = 200
                op.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
                self.assertEqual(reminders.send_for(self.a), 1)                # no email on the student, so only the SMS
                url = op.call_args[0][0].full_url
                self.assertIn("to=9000000001", url)
                self.assertIn("Dear%20Parent", url)
                self.assertEqual(Reminder.objects.get().channel, "sms")
                self.assertEqual(reminders.send_for(self.a), 0)                # never twice
        from .sms import phone10
        self.assertEqual((phone10("+91 98765 43210"), phone10("12345")), ("9876543210", ""))

    def test_student_pages_in_telugu_and_hindi(self):
        self.as_("aaa:25001")
        self.assertContains(self.client.get("/c/aaa/"), "You have to pay")
        self.assertContains(self.client.get("/c/aaa/?lang=te"), "మీరు కట్టవలసినది")
        self.assertContains(self.client.get("/c/aaa/"), "మీరు కట్టవలసినది")        # remembered
        self.assertContains(self.client.get("/c/aaa/?lang=hi"), "आपको भुगतान करना है")
        Student.objects.filter(pk=self.sa.pk).update(language="te")
        self.client.logout()
        self.assertContains(self.client.get("/c/aaa/login/?lang=hi"), "रजिस्ट्रेशन नंबर")
