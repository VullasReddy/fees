import csv
import io
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.forms import SetPasswordForm
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.forms import modelformset_factory
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import services as sv
from .access import area, cleared, failed, home_for, is_owner, locked, on_this_computer, owner_only
from django.views.decorators.csrf import csrf_exempt

from . import audit, billing, collections_svc, mail, paylinks, reminders, twostep, whatsapp, yearend
from .forms import (SECTIONS, BankForm, CollectionForm, FeeAccountForm, CollectionPayForm, CourseForm, FeeForm, KycForm, PlanRequestForm, RemindForm, SettingsForm,
                    SignupForm, StaffForm, StudentForm, UpiForm)
from .receipt import collection_receipt_pdf, statement_pdf
from .uploads import content_type
from .models import College, Collection, CollectionPayment, Due, Invoice, Payment, PlanRequest, Plan, Student, User

OFFICE = User.OFFICE

STUDENT_COLUMNS = ["reg_no", "name", "course", "year", "section", "phone", "email", "parent_name", "parent_phone", "hostel", "bus", "whatsapp", "language"]


def csv_file(name, header, rows):
    r = HttpResponse(content_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
    r.write("\ufeff")
    w = csv.writer(r)
    w.writerow(header)
    # A leading = + - @ would run as a formula in Excel
    w.writerows([["'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t") else c for c in row] for row in rows])
    return r


def paged(request, qs, n=30):
    q = request.GET.copy()
    q.pop("page", None)
    page = Paginator(qs, n).get_page(request.GET.get("page"))
    page.query = q.urlencode()
    return page


# ---------- public ----------
def home(request):
    return render(request, "home.html", {"plans": Plan.objects.all()})


def page(request, name):
    return render(request, f"{name}.html")


def signup(request):
    form = SignupForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        plan = Plan.objects.first()
        if not plan:
            messages.error(request, "Sign up is not open yet.")
            return redirect("home")
        d = form.cleaned_data
        with transaction.atomic():
            c = form.save(commit=False)
            c.plan, c.status, c.submitted_at = plan, College.PENDING, timezone.now()
            c.save()
            u = User(username=User.make_username(c, "admin"), role=User.ADMIN, college=c, first_name=d["admin_name"], email=c.email)
            u.set_password(d["password1"])
            u.save()
        from .sessions import move_to
        move_to(request, "c-" + c.slug)
        login(request, u, backend="django.contrib.auth.backends.ModelBackend")
        err = mail.send_code(c)
        if err:
            messages.error(request, err)
        return redirect("verify_email", c.slug)
    return render(request, "signup.html", {"form": form, "sections": _sections(form)})


@area(User.ADMIN)
def verify_email(request):
    """Step 2 of sign up: the 6-digit code sent to the college email."""
    c = request.college
    if c.email_verified_at:
        return render(request, "signup_done.html", {"college": c}) if c.status == College.PENDING else redirect("kyc", c.slug)
    error = ""
    if request.method == "POST":
        if request.POST.get("resend"):
            error = mail.send_code(College.objects.get(pk=c.pk))
            if not error:
                messages.success(request, f"A new code was sent to {c.email}.")
                return redirect("verify_email", c.slug)
        else:
            error = mail.check_code(c, request.POST.get("code", "")[:10])
            if not error:
                messages.success(request, "Email checked.")
                return redirect("verify_email", c.slug)
    return render(request, "verify_email.html", {"c": c, "error": error})


def _sections(form):
    return [(title, [form[n] for n in names if n in form.fields]) for title, names in SECTIONS]


@area(User.ADMIN)
def kyc(request):
    """A college waiting for approval, or sent back for changes, fixes its details here."""
    c = request.college
    if c.status not in (College.PENDING, College.REJECTED):
        return redirect("settings", c.slug)
    if not c.email_verified_at:
        return redirect("verify_email", c.slug)
    fresh = College.objects.get(pk=c.pk)
    form = KycForm(request.POST or None, request.FILES or None, instance=fresh)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        c.status, c.submitted_at = College.PENDING, timezone.now()
        c.save()
        audit.log(request, "kyc_sent", f"KYC sent again by {c.name}", college=c)
        messages.success(request, "Sent again. FeeNest will check the details.")
        return redirect("kyc", c.slug)
    return render(request, "kyc.html", {"form": form, "sections": _sections(form), "c": fresh})


def college_logo(request, slug):
    c = get_object_or_404(College, slug=slug, status=College.ACTIVE)
    if not c.logo:
        raise Http404
    ct = content_type(c.logo)
    if not ct.startswith("image/"):
        raise Http404
    return HttpResponse(c.logo.open("rb").read(), content_type=ct, headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})


DOCS = {"logo": "Logo", "pan_doc": "PAN card", "reg_doc": "Registration certificate", "id_doc": "ID proof"}


@owner_only
def super_doc(request, pk, which):
    c = get_object_or_404(College, pk=pk)
    f = getattr(c, which, None) if which in DOCS else None
    if not f:
        raise Http404
    return HttpResponse(f.open("rb").read(), content_type=content_type(f), headers={
        "Content-Disposition": f'inline; filename="{c.slug}-{which}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
        "Content-Security-Policy": "sandbox"})


def find_college(request):
    if request.user.is_authenticated:
        return home_for(request.user)
    code = request.POST.get("code", "").strip().lower()
    if request.method == "POST":
        if College.objects.filter(slug=code).exists():
            return redirect("college_login", code)
        messages.error(request, "No college uses this code. Check it with your college office.")
    return render(request, "find_college.html", {"code": code})


def _login(request, template, make_username, allowed, ctx):
    if request.method == "POST":
        login_id, pw = request.POST.get("login_id", "").strip()[:60], request.POST.get("password", "")
        name = make_username(login_id)
        if locked(name):
            ctx["error"] = "Too many wrong tries. Try again in 15 minutes."
        else:
            u = authenticate(request, username=name, password=pw) or (pw != pw.strip() and authenticate(request, username=name, password=pw.strip()))
            if u and allowed(u):
                cleared(name)
                if u.totp_on:  # password was right; now the code from the authenticator app
                    request.session["2step_uid"] = u.pk
                    from .sessions import area_query
                    return redirect(reverse("two_step_login") + area_query(request))
                login(request, u)
                if is_owner(u):
                    audit.log(request, "owner_login", "Owner logged in", user=u)
                return home_for(u)
            failed(name)
            ctx["error"] = "The ID or password is wrong."
        ctx["login_id"] = login_id
    return render(request, template, ctx)


def college_login(request, slug):
    c = get_object_or_404(College, slug=slug)
    if request.user.is_authenticated and request.user.college_id == c.pk:
        return home_for(request.user)
    return _login(request, "login.html", lambda i: User.make_username(c, i), lambda u: u.college_id == c.pk, {"college": c})


FORGOT_SENT = "If this login ID has an email, a link to choose a new password was sent to it. The link works for 3 days."


def _reset_email(u):
    if u.role == User.STUDENT:
        return getattr(getattr(u, "student", None), "email", "")
    if u.role == User.ADMIN:
        return u.email or u.college.email
    return u.email


def forgot(request, slug):
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    c = get_object_or_404(College, slug=slug)
    if request.method == "POST":
        login_id = request.POST.get("login_id", "").strip()[:60]
        key = "forgot:" + request.META.get("REMOTE_ADDR", "")
        if locked(key):
            messages.error(request, "Too many requests. Try again in 15 minutes.")
            return redirect("forgot", slug)
        failed(key)  # counts every request, so nobody can flood an inbox
        u = User.objects.filter(username=User.make_username(c, login_id), college=c, is_active=True).select_related("college").first() if login_id else None
        to = _reset_email(u) if u else ""
        if to:
            url = mail.link(f"/c/{c.slug}/reset/{urlsafe_base64_encode(force_bytes(u.pk))}/{default_token_generator.make_token(u)}/")
            mail.send(to, f"Choose a new password for {c.name} on FeeNest",
                      f"Someone asked to change the password of login ID {u.login_id} at {c.name}.\n\nOpen this link to choose a new password:\n{url}\n\n"
                      "The link works for 3 days and only once. If you did not ask for this, ignore this email; your password stays the same.")
        messages.success(request, FORGOT_SENT)
        return redirect("forgot", slug)
    return render(request, "forgot.html", {"college": c})


def reset(request, slug, uid, token):
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.http import urlsafe_base64_decode
    c = get_object_or_404(College, slug=slug)
    try:
        u = User.objects.get(pk=int(urlsafe_base64_decode(uid).decode()), college=c, is_active=True)
    except (ValueError, TypeError, OverflowError, User.DoesNotExist):
        u = None
    if not u or not default_token_generator.check_token(u, token):
        return render(request, "reset.html", {"college": c, "bad": True})
    form = SetPasswordForm(u, request.POST or None)
    if request.method == "POST" and form.is_valid():
        u = form.save(commit=False)
        u.must_change_password = False
        u.save()
        cleared(u.username)
        messages.success(request, "Password changed. Log in with the new password.")
        return redirect("college_login", slug)
    return render(request, "reset.html", {"college": c, "form": form})


def super_login(request):
    if request.user.is_authenticated:
        return home_for(request.user)
    return _login(request, "login.html", lambda i: i, lambda u: u.is_superuser and u.role == User.SUPER, {})


@require_POST
def logout_view(request):
    c = getattr(request.user, "college", None)
    logout(request)
    return redirect("college_login", c.slug) if c else redirect("home")


# ---------- FeeNest owner ----------
@owner_only
def super_home(request):
    colleges = College.objects.select_related("plan").annotate(n=Count("students", filter=Q(students__active=True))).order_by("status", "name")
    paid = dict(Payment.objects.filter(status=Payment.PAID).order_by().values_list("college").annotate(Sum("total")))
    rows = [{"c": c, "collected": paid.get(c.pk, 0), "gw": "UPI set" if c.upi_id else "Not set"} for c in colleges]
    active = [c for c in colleges if c.status == College.ACTIVE]
    return render(request, "super_home.html", {
        "rows": rows, "active": len(active), "waiting": sum(c.status == College.PENDING for c in colleges),
        "students": sum(c.n for c in active), "income": sum(c.plan.price_month for c in active), "collected": sum(paid.values())})


@owner_only
def super_college(request, pk):
    c = get_object_or_404(College.objects.select_related("plan"), pk=pk)
    checks = ["The PAN copy is readable and the PAN and name match", "The registration certificate is in the same name",
              "The authorised person's ID is readable" + (" and the Aadhaar is masked" if c.id_type == "aadhaar" else ""),
              "The phone and email belong to the college"]
    if request.method == "POST" and request.POST.get("erase"):
        from . import college_data as cd
        if not c.delete_requested_at or c.data_deleted_at:
            messages.error(request, "Data is deleted only when the college asks for it.")
        elif request.POST.get("confirm", "").strip().lower() != f"delete {c.slug}".lower():
            messages.error(request, f"Type delete {c.slug} to confirm.")
        else:
            n = cd.erase(c)
            audit.log(request, "college_data_deleted", f"{c.name}: all data deleted on the college's request ({n['students']} students, {n['payments']} payments, {n['logins']} logins)", college=c)
            mail.send(c.email, "Your FeeNest data is deleted", f"All data of {c.name} on FeeNest is deleted: students, fees, payments, logins, bank and UPI details "
                                                               "and the uploaded documents. Only the college name, PAN and FeeNest's bills to you are kept, for tax records.")
            messages.success(request, f"{c.name}: data deleted. {n['students']} students, {n['payments']} payments and {n['logins']} logins removed.")
        return redirect("super_college", pk)
    if request.method == "POST" and request.POST.get("review") in ("approve", "reject"):
        note = request.POST.get("note", "").strip()[:300]
        if request.POST["review"] == "approve":
            missing = [label for f, label in DOCS.items() if not getattr(c, f)] + [label for f, label in [("pan", "PAN"), ("legal_name", "Registered name"), ("signatory_name", "Authorised person")] if not getattr(c, f)]
            if not c.email_verified_at:
                missing.append("email code (the college has not checked its email yet)")
            if missing or len(request.POST.getlist("check")) != len(checks):
                messages.error(request, "Not approved. " + (f"Missing: {', '.join(missing)}. " if missing else "") + "Tick every check after looking at the documents.")
                return redirect("super_college", pk)
            c.status = College.ACTIVE
        else:
            if not note:
                messages.error(request, "Write what the college must fix.")
                return redirect("super_college", pk)
            c.status = College.REJECTED
        c.reviewed_at, c.reviewed_by, c.review_note = timezone.now(), request.user, note
        c.save(update_fields=["status", "reviewed_at", "reviewed_by", "review_note"])
        audit.log(request, "college_review", f"{c.name}: {c.get_status_display()}. {c.review_note}", college=c)
        messages.success(request, f"{c.name}: {c.get_status_display().lower()}.")
        return redirect("super_college", pk)
    if request.method == "POST":
        if request.POST.get("status") in (College.ACTIVE, College.SUSPENDED) and c.status in (College.ACTIVE, College.SUSPENDED):
            c.status = request.POST["status"]
        plan = Plan.objects.filter(pk=request.POST.get("plan") if request.POST.get("plan", "").isdecimal() else 0).first()
        if plan:
            c.plan = plan
        c.save(update_fields=["status", "plan"])
        audit.log(request, "college_saved", f"{c.name}: plan {c.plan}, status {c.get_status_display()}", college=c)
        messages.success(request, f"{c.name}: saved.")
        return redirect("super_college", pk)
    return render(request, "super_college.html", {"c": c, "checks": checks, "docs": [(f, label, bool(getattr(c, f))) for f, label in DOCS.items()], "plans": Plan.objects.all(), "statuses": College.STATUS, "t": sv.summary(c.dues.all()),
                                                  "students": c.students.filter(active=True).count(), "admins": c.users.filter(role=User.ADMIN)})


@owner_only
def super_plans(request):
    Set = modelformset_factory(Plan, fields=["name", "price_month", "max_students", "summary"], extra=1)
    fs = Set(request.POST or None)
    if request.method == "POST" and fs.is_valid():
        fs.save()
        audit.log(request, "plans_saved", "Plans changed")
        messages.success(request, "Plans saved.")
        return redirect("super_plans")
    return render(request, "super_plans.html", {"fs": fs})


# ---------- college admin ----------
def _live_dues(c):
    return c.dues.filter(student__active=True)


@area(*OFFICE)
def admin_home(request):
    c, today = request.college, timezone.localdate()
    dues = _live_dues(c)
    rows = sv.due_rows(dues, "student__course__name")
    near = [r for r in rows if today <= r["due_date"] <= today + timezone.timedelta(days=15) and r["net"] > r["paid"]]
    soon = {"s": sum(r["net"] - r["paid"] for r in near), "n": len({r["student_id"] for r in near})}
    todo = [("Add your courses", c.courses.exists(), "settings"), ("Add students", c.students.exists(), "students"), ("Add fees", c.fees.exists(), "fees")]
    return render(request, "admin_home.html", {
        "tab": "home", "t": sv.summary(rows=rows), "students": c.students.filter(active=True).count(), "todo": [x for x in todo if not x[1]],
        "today": c.payments.filter(status=Payment.PAID, paid_at__date=today).aggregate(s=Sum("total"))["s"] or 0,
        "soon": soon, "courses": sv.breakdown(None, "student__course__name", rows=rows),
        "recent": c.payments.filter(status=Payment.PAID).select_related("student").order_by("-paid_at")[:6]})


def _student_rows(students):
    today, out = timezone.localdate(), {}
    for sid, date, amt, con, govt, fine, paid in sv.with_paid(Due.objects.filter(student__in=students)).order_by().values_list(
            "student_id", "due_date", "amount", "concession", "govt", "fine", "paid"):
        o = out.setdefault(sid, {"expected": 0, "paid": 0, "overdue": 0})
        o["expected"] += amt - con - govt + fine
        o["paid"] += paid
        if date < today:
            o["overdue"] += amt - con - govt + fine - paid
    for s in students:
        o = out.get(s.pk, {"expected": 0, "paid": 0, "overdue": 0})
        s.expected, s.paid, s.overdue, s.pending = o["expected"], o["paid"], o["overdue"], o["expected"] - o["paid"]
    return students


@area(*OFFICE)
def students(request):
    c, g = request.college, request.GET
    qs = c.students.select_related("course", "user")
    qs = qs.filter(active=g.get("show") != "left")
    if g.get("q"):
        qs = qs.filter(Q(reg_no__icontains=g["q"]) | Q(name__icontains=g["q"]) | Q(phone__icontains=g["q"]))
    if g.get("course", "").isdecimal():
        qs = qs.filter(course_id=g["course"])
    if g.get("year", "").isdecimal():
        qs = qs.filter(year=g["year"])
    if g.get("show") in ("due", "overdue"):
        d = sv.with_paid(c.dues.all()).filter(pending__gt=0)
        if g["show"] == "overdue":
            d = d.filter(due_date__lt=timezone.localdate())
        qs = qs.filter(pk__in=d.values("student_id"))
    if g.get("format") == "csv":
        return csv_file("students.csv", ["Reg no", "Name", "Course", "Year", "Section", "Phone", "Parent", "Parent phone", "Total", "Paid", "Pending", "Overdue"],
                        [[s.reg_no, s.name, s.course.name, s.year, s.section, s.phone, s.parent_name, s.parent_phone, s.expected, s.paid, s.pending, s.overdue]
                         for s in _student_rows(list(qs))])
    page = paged(request, qs)
    _student_rows(page.object_list)
    return render(request, "students.html", {"tab": "students", "page": page, "courses": c.courses.all(), "g": g, "years": range(1, 7),
                                             "no_login": c.students.filter(active=True, user=None).count(), "left": sv.room_left(c)})


def _form_page(request, form, title, back, tab, note=""):
    return render(request, "form_page.html", {"form": form, "title": title, "back": back, "tab": tab, "note": note})


@area(*OFFICE)
def student_edit(request, pk=None):
    c = request.college
    s = get_object_or_404(c.students, pk=pk) if pk else None
    if not c.courses.exists():
        messages.info(request, "Add a course first.")
        return redirect("settings", c.slug)
    was_active = bool(s and s.active)
    form = StudentForm(request.POST or None, instance=s, college=c)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["active"] and not was_active and sv.room_left(c) < 1:
            form.add_error(None, f"Your {c.plan} plan allows {c.plan.max_students} students. Ask FeeNest for a bigger plan.")
        else:
            with transaction.atomic():
                s = form.save()
                sv.sync_student(s)
            audit.log(request, "student_saved", f"Student {s.reg_no} {s.name} saved")
            messages.success(request, f"{s.name} saved.")
            return redirect("student", c.slug, s.pk)
    return _form_page(request, form, "Edit student" if pk else "Add a student", "students", "students")


@area(*OFFICE)
def student(request, pk):
    c = request.college
    s = get_object_or_404(c.students.select_related("course", "user"), pk=pk)
    dues = list(sv.with_paid(s.dues.select_related("fee")))
    _student_rows([s])
    phone, late = s.parent_phone or s.phone, s.overdue > 0
    wa = ""
    if phone and s.pending > 0:
        nxt = next((d for d in dues if d.pending > 0), None)
        link = request.build_absolute_uri(paylinks.make(s))
        text = (f"{c.name}: fee reminder for {s.name} ({s.reg_no}). Pending: Rs. {s.pending:,.0f}. "
                + (f"Rs. {s.overdue:,.0f} is past its last date. " if late else f"Next last date: {nxt.due_date:%d %b %Y}. ") + f"Pay here: {link}")
        wa = f"https://wa.me/91{phone}?text={quote(text)}"
    return render(request, "student.html", {"tab": "students", "s": s, "is_admin": request.user.role == User.ADMIN,
                                            "pay_link": request.build_absolute_uri(paylinks.make(s)) if s.active else "", "years": _years(), "dues": dues, "wa": wa, "today": timezone.localdate(), "new_password": request.session.pop("new_password", None),
                                            "payments": s.payments.filter(status__in=[Payment.PAID, Payment.CANCELLED]).annotate(back=Sum("refunds__amount")).order_by("-paid_at"),
                                            "refunds": s.refunds.select_related("payment"), "scholarships": s.scholarships.select_related("fee")})


def _money(v):
    try:
        d = Decimal((v or "").replace(",", "").strip())
        return d.quantize(Decimal("0.01")) if d.is_finite() and abs(d) < 10**8 else None
    except InvalidOperation:
        return None


@area(*OFFICE)
@require_POST
def student_login(request, pk):
    s = get_object_or_404(request.college.students, pk=pk, active=True)
    try:
        request.session["new_password"] = sv.give_login(s)
    except sv.PayError as e:
        messages.error(request, str(e))
    return redirect("student", request.college.slug, pk)


@area(User.ADMIN)
@require_POST
def bulk_logins(request):
    c = request.college
    rows = []
    for s in c.students.filter(active=True, user=None)[:100]:
        try:
            rows.append([s.reg_no, s.name, s.phone, sv.give_login(s), request.build_absolute_uri(f"/c/{c.slug}/login/")])
        except sv.PayError as e:
            rows.append([s.reg_no, s.name, s.phone, "", str(e)])
    return csv_file("student-logins.csv", ["Reg no", "Name", "Phone", "Temporary password", "Login page"], rows)


@area(User.ADMIN)
@require_POST
def concession(request, pk):
    with transaction.atomic():
        d = get_object_or_404(request.college.dues.select_for_update(), pk=pk)
        amt, paid = _money(request.POST.get("concession")), sv.with_paid(Due.objects.filter(pk=pk)).get().paid
        top = d.amount + d.fine - paid - d.govt
        if amt is None or amt < 0 or amt > top:
            messages.error(request, f"The concession must be between ₹0 and ₹{top:,.0f}." + (" Part of this fee is paid by a scholarship." if d.govt else ""))
        else:
            d.concession = amt
            d.save(update_fields=["concession"])
            sv.allocate_scholarships(d.student)
            audit.log(request, "concession", f"Concession Rs. {amt} on {d.label} of {d.student.reg_no}")
            messages.success(request, f"Concession saved for {d.label}.")
    return redirect("student", request.college.slug, d.student_id)


@area(*OFFICE)
@require_POST
def record_payment(request, pk):
    c = request.college
    s = get_object_or_404(c.students, pk=pk)
    amt, due, method = _money(request.POST.get("amount")), request.POST.get("due", ""), request.POST.get("method")
    if amt is None or not due.isdecimal() or method not in (Payment.CASH, Payment.BANK, Payment.CARD):
        messages.error(request, "Choose the fee, the amount and how it was paid.")
    else:
        try:
            p = sv.start_payment(s, {int(due): amt}, method, request.user, request.POST.get("reference", "")[:60], part_ok=False)
            p = sv.mark_paid(p.pk)
            audit.log(request, "payment_recorded", f"{p.get_method_display()} Rs. {p.total} for {p.student.reg_no}, receipt {p.receipt_no}")
            messages.success(request, f"Recorded. Receipt {p.receipt_no}.")
        except sv.PayError as e:
            messages.error(request, str(e))
    return redirect("student", c.slug, pk)


@area(User.ADMIN)
def import_students(request):
    c, errors, done = request.college, [], None
    if request.GET.get("sample"):
        return csv_file("students-sample.csv", STUDENT_COLUMNS, [["25001", "Sample Student", getattr(c.courses.first(), "name", "B.Tech CSE"), 1, "A", "9000000001", "", "Sample Parent", "9000000002", "yes", "no", "yes", "te"]])
    f = request.FILES.get("file")
    if request.method == "POST" and (not f or f.size > 2_000_000):
        errors.append("Choose a CSV file smaller than 2 MB.")
    elif request.method == "POST":
        yes = {"yes", "y", "1", "true"}
        courses = {x.name.lower(): x.pk for x in c.courses.all()}
        existing = {s.reg_no: s for s in c.students.all()}
        done, left = 0, sv.room_left(c)
        for i, row in enumerate(csv.DictReader(io.StringIO(f.read().decode("utf-8-sig", "replace"))), 2):
            row = {k.strip().lower().replace(" ", "_"): (v or "").strip() for k, v in row.items() if isinstance(k, str) and not isinstance(v, list)}
            if not any(row.values()):
                continue
            course = courses.get(row.get("course", "").lower())
            if not course:
                errors.append(f"Line {i}: course \"{row.get('course', '')}\" is not in Settings.")
                continue
            old = existing.get(row.get("reg_no", "").upper())
            adds = not (old and old.active)
            if adds and left < 1:
                errors.append(f"Line {i}: your plan allows {c.plan.max_students} students.")
                continue
            data = {**row, "course": course, "year": row.get("year") or 1, "active": True,
                    "hostel": row.get("hostel", "").lower() in yes, "bus": row.get("bus", "").lower() in yes,
                    "whatsapp_ok": row.get("whatsapp", "").lower() in yes,
                    "language": {"te": "te", "telugu": "te", "hi": "hi", "hindi": "hi"}.get(row.get("language", "").strip().lower(), "en")}
            form = StudentForm(data, instance=old, college=c)
            if form.is_valid():
                with transaction.atomic():
                    s = form.save()
                    sv.sync_student(s)
                existing[s.reg_no] = s
                done += 1
                left -= adds
            else:
                errors.append(f"Line {i}: " + "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items()))
    return render(request, "import.html", {"tab": "students", "errors": errors[:50], "more": max(len(errors) - 50, 0), "done": done, "columns": STUDENT_COLUMNS})


@area(User.ADMIN)
def fees(request):
    c = request.college
    totals = {r["name"]: r for r in sv.breakdown(c.dues.all(), "fee_id")}
    rows = [{"f": f, "t": totals.get(f.pk)} for f in c.fees.select_related("course")]
    return render(request, "fees.html", {"tab": "fees", "rows": rows})


@area(User.ADMIN)
def fee_add(request):
    c = request.college
    form = FeeForm(request.POST or None, college=c, initial={"first_due": timezone.localdate() + timezone.timedelta(days=30)})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            fee = form.save()
            sv.make_dues(fee, c.students.filter(active=True))
        audit.log(request, "fee_added", f"Fee {fee.name} Rs. {fee.amount}, {fee.instalments} part(s), late fee {fee.get_late_fee_display()}")
        messages.success(request, f"{fee.name} added for {fee.dues.values('student').distinct().count()} students.")
        return redirect("fees", c.slug)
    return _form_page(request, form, "Add a fee", "fees", "fees", "Every matching student gets this fee. Instalments fall one month apart. The amount cannot be changed later, so check it first.")


@area(User.ADMIN)
@require_POST
def fee_delete(request, pk):
    with transaction.atomic():
        f = get_object_or_404(request.college.fees.select_for_update(), pk=pk)
        if f.dues.filter(lines__isnull=False).exists():
            messages.error(request, f"{f.name} already has payments, so it cannot be removed.")
        else:
            f.dues.all().delete()
            f.delete()
            audit.log(request, "fee_removed", f"Fee {f.name} removed")
            messages.success(request, "Fee removed.")
    return redirect("fees", request.college.slug)


@area(*OFFICE)
def payments(request):
    c, g = request.college, request.GET
    qs = c.payments.filter(status=Payment.PAID).select_related("student", "student__course").prefetch_related("lines__due__fee", "refunds").order_by("-paid_at", "-id")
    if g.get("q"):
        qs = qs.filter(Q(receipt_no__icontains=g["q"]) | Q(student__reg_no__icontains=g["q"]) | Q(student__name__icontains=g["q"]) | Q(reference__icontains=g["q"]))
    if g.get("show") == "review":
        qs = c.payments.filter(needs_review=True).select_related("student", "student__course").prefetch_related("lines__due__fee").order_by("-id")
    if g.get("method") in dict(Payment.METHODS):
        qs = qs.filter(method=g["method"])
    if g.get("format") == "csv":
        return csv_file("payments.csv", ["Date", "Receipt", "Reg no", "Name", "Course", "Fees", "Amount", "Paid by", "Reference"],
                        [[timezone.localtime(p.paid_at).strftime("%d-%m-%Y %H:%M"), p.receipt_no, p.student.reg_no, p.student.name, p.student.course.name,
                          ", ".join(l.due.label for l in p.lines.all()), p.total, p.get_method_display(), p.reference] for p in qs])
    return render(request, "payments.html", {"tab": "payments", "page": paged(request, qs), "g": g, "methods": Payment.METHODS, "sum": qs.aggregate(s=Sum("total"))["s"],
                                             "review": c.payments.filter(needs_review=True).count(),
                                             "refund_n": c.refunds.count(),
                                             "waiting": c.payments.filter(status=Payment.SUBMITTED).count()})


@area(*OFFICE)
def reports(request):
    c = request.college
    dues = _live_dues(c)
    year_ago = sv.add_months(timezone.localdate(), -12)
    back = c.refunds.filter(refunded_on__gt=year_ago).aggregate(s=Sum("amount"), n=Count("id"))
    got = c.payments.filter(status=Payment.PAID, paid_at__date__gt=year_ago).aggregate(s=Sum("total"))["s"] or 0
    rows = sv.due_rows(dues, "student__course__name", "student__section", "fee__name", "student__year")
    return render(request, "reports.html", {"tab": "reports", "t": sv.summary(rows=rows), "trend": _trend(c), "ontime": _ontime(c, rows),
                                            "sch": _scholarship_totals(c.scholarships.all()),
                                            "back": back["s"] or 0, "back_n": back["n"], "got": got, "net": got - (back["s"] or 0), "groups": [
        (title, sv.breakdown(None, f, rows=rows)) for title, f in (("By course", "student__course__name"), ("By section", "student__section"),
                                                                  ("By fee", "fee__name"), ("By year", "student__year"))]})


def _trend(c):
    """Money received in each of the last 12 months, for the bar chart."""
    from django.db.models.functions import TruncMonth
    start = sv.add_months(timezone.localdate().replace(day=1), -11)
    got = {r["m"].date() if hasattr(r["m"], "date") else r["m"]: r["s"] for r in
           c.payments.filter(status=Payment.PAID, paid_at__date__gte=start).annotate(m=TruncMonth("paid_at")).values("m").annotate(s=Sum("total"))}
    months = [sv.add_months(start, i) for i in range(12)]
    top = max([got.get(m, 0) for m in months] + [1])
    return [{"label": f"{m:%b}", "year": m.year, "amount": got.get(m, 0), "pct": round(float(got.get(m, 0)) * 100 / float(top))} for m in months]


def _ontime(c, rows=None):
    """Of the dues whose last date has passed in the last 12 months: paid by the last date, paid late, still pending."""
    from django.db.models import Max
    today = timezone.localdate()
    start = sv.add_months(today, -12)
    rows = sv.due_rows(_live_dues(c)) if rows is None else rows
    dues = [r for r in rows if start <= r["due_date"] < today]
    last = dict(Payment.objects.filter(status=Payment.PAID, college=c).order_by().values_list("lines__due").annotate(m=Max("paid_at")))
    on = late = open_ = 0
    for d in dues:
        if d["net"] > d["paid"]:
            open_ += 1
        elif d["pk"] in last and timezone.localtime(last[d["pk"]]).date() > d["due_date"]:
            late += 1
        else:
            on += 1
    n = on + late + open_ or 1
    return {"on": on, "late": late, "open": open_, "on_pct": round(on * 100 / n), "late_pct": round(late * 100 / n), "open_pct": round(open_ * 100 / n)}


@area(User.ADMIN)
def settings_view(request):
    c = request.college
    fresh = College.objects.get(pk=c.pk)
    form = SettingsForm(request.POST if "save" in request.POST else None, request.FILES if "save" in request.POST else None, instance=fresh)
    cform = CourseForm(request.POST if "add_course" in request.POST else None, college=c)
    uform = UpiForm(request.POST if "upi_save" in request.POST else None, instance=College.objects.get(pk=c.pk), user=request.user)
    rform = RemindForm(request.POST if "remind_save" in request.POST else None, instance=College.objects.get(pk=c.pk))
    bform = BankForm(request.POST if "bank_save" in request.POST else None, instance=College.objects.get(pk=c.pk), user=request.user)
    if request.method == "POST":
        if "bank_save" in request.POST and bform.is_valid():
            x = bform.save(commit=False)
            x.bank_changed_at = timezone.now()
            x.save(update_fields=["bank_account_name", "bank_account_no", "bank_ifsc", "bank_name", "bank_changed_at"])
            audit.log(request, "bank_changed", f"Bank account set to ending {x.bank_account_no[-4:]}, IFSC {x.bank_ifsc}" if x.bank_ready else "Bank transfer turned off")
            messages.success(request, "Bank account saved." if x.bank_ready else "Bank transfer is turned off.")
            return redirect("settings", c.slug)
        if "remind_save" in request.POST and rform.is_valid():
            rform.save()
            audit.log(request, "reminders_changed", "Reminder settings changed")
            messages.success(request, "Reminder settings saved.")
            return redirect("settings", c.slug)
        if "upi_save" in request.POST and uform.is_valid():
            x = uform.save(commit=False)
            x.upi_changed_at = timezone.now()
            x.save(update_fields=["upi_id", "upi_name", "upi_changed_at"])
            audit.log(request, "upi_changed", f"UPI ID set to {x.upi_id}" if x.upi_id else "UPI turned off")
            messages.success(request, "UPI details saved. Make one small test payment to check them." if x.upi_id else "UPI payments turned off.")
            return redirect("settings", c.slug)
        if "save" in request.POST and form.is_valid():
            form.save()
            audit.log(request, "settings_changed", "College details changed")
            messages.success(request, "Settings saved.")
            return redirect("settings", c.slug)
        if "add_course" in request.POST and cform.is_valid():
            cform.save()
            audit.log(request, "course_added", "Course added")
            messages.success(request, "Course added.")
            return redirect("settings", c.slug)
        if request.POST.get("del_course", "").isdecimal():
            course = get_object_or_404(c.courses, pk=request.POST["del_course"])
            if course.students.exists() or c.fees.filter(course=course).exists():
                messages.error(request, "Students or fees use this course.")
            else:
                course.delete()
            return redirect("settings", c.slug)
    return render(request, "settings.html", {"tab": "settings", "form": form, "cform": cform, "uform": uform, "rform": rform, "bform": bform, "used": c.students.filter(active=True).count(),
                                             "courses": c.courses.annotate(n=Count("students")), "url": request.build_absolute_uri(f"/c/{c.slug}/login/"),
                                             "payfees": request.build_absolute_uri(f"/c/{c.slug}/pay-fees/")})


# ---------- student ----------
@area(User.STUDENT)
def student_home(request):
    s = request.student
    dues = list(sv.with_paid(s.dues.select_related("fee")))
    _student_rows([s])
    return render(request, "student_home.html", {
        "tab": "fees", "s": s, "open": [d for d in dues if d.pending > 0], "waiting": s.payments.filter(status=Payment.SUBMITTED), "cleared": [d for d in dues if d.pending <= 0],
        "today": timezone.localdate(), "can_pay": request.college.any_upi or request.college.any_bank, "payments": s.payments.filter(status=Payment.PAID).order_by("-paid_at"),
        "pay_url": reverse("pay", args=[request.college.slug]), "years": _years(),
        "requests": {r.due_id: r for r in s.plan_requests.order_by("created_at")}})


def _wanted(request):
    """{due id: amount} from the pay form, or None if an amount is not a number."""
    wanted = {}
    for pk in request.POST.getlist("due"):
        amt = _money(request.POST.get(f"amt_{pk}"))
        if not pk.isdecimal() or amt is None:
            return None
        wanted[int(pk)] = amt
    return wanted


def _start_upi(request, c, st):
    """Shared by the logged-in pay form and the pay link. The payer picks UPI or bank transfer (NEFT/IMPS).
    Returns the payment, or None after showing an error."""
    method = Payment.BANK if request.POST.get("how") == "bank" else Payment.UPI
    wanted = _wanted(request)
    if wanted is None:
        messages.error(request, "Enter each amount in rupees.")
        return None
    try:
        accs = {d.fee.account for d in st.dues.filter(pk__in=list(wanted)).select_related("fee__account")}
        if len(accs) == 1:  # check before making anything: is this way of paying set up for the account these fees go to?
            a = accs.pop() or c
            if (method == Payment.UPI and not a.upi_id) or (method == Payment.BANK and not a.bank_ready):
                messages.error(request, "This way of paying is not set up for these fees yet. Please choose another, or pay at the college office.")
                return None
        # one unfinished payment at a time, so old ones do not pile up
        st.payments.filter(status=Payment.CREATED).update(status=Payment.FAILED, note="Replaced by a newer payment")
        return sv.start_payment(st, wanted, method)
    except sv.PayError as e:
        messages.error(request, str(e))
        return None


@area(User.STUDENT)
@require_POST
def pay(request):
    p = _start_upi(request, request.college, request.student)
    return redirect("checkout", request.college.slug, p.token) if p else redirect("student_home", request.college.slug)


def _qr_svg(text):
    import segno
    return segno.make(text, error="m").svg_inline(scale=6, border=2, dark="#16211f")


def _upi_page(request, c, p, ctx):
    """The UPI QR page and what happens after: shared by logged-in students and pay links. ctx has base, back_url, receipt_url."""
    if p.status == Payment.PAID:
        return render(request, "paid.html", {"p": p, "tab": "fees", **ctx})
    if p.status in (Payment.SUBMITTED, Payment.FAILED) or p.method not in (Payment.UPI, Payment.BANK):
        return render(request, "upi_status.html", {"p": p, "tab": "fees", **ctx})
    bank = p.method == Payment.BANK
    a = sv.payee(p)
    ctx["payee"] = a
    if (bank and not a.bank_ready) or (not bank and not a.upi_id):
        raise Http404
    error = ""
    if request.method == "POST":
        if request.POST.get("cancel"):
            Payment.objects.filter(pk=p.pk, status=Payment.CREATED).update(status=Payment.FAILED, note="Cancelled by the student")
            messages.info(request, "Payment cancelled.")
            return redirect(ctx["back_url"])
        utr = request.POST.get("utr", "").replace(" ", "").replace("-", "").strip().upper()
        if bank and not (6 <= len(utr) <= 22 and utr.isalnum() and utr.isascii()):
            error = "Enter the UTR or reference number your bank showed after the transfer (6 to 22 letters and numbers)."
        elif not bank and not (len(utr) == 12 and utr.isdigit()):
            error = "Enter the 12-digit UTR (also called UPI reference number) from your UPI app."
        else:
            try:
                sv.submit_utr(p, utr)
                return redirect(request.path)
            except sv.PayError as e:
                error = str(e)
    if bank:
        return render(request, "bank_pay.html", {"p": p, "tab": "fees", "note": sv.note(p), "error": error, **ctx})
    link = sv.upi_link(p)
    return render(request, "checkout.html", {"p": p, "tab": "fees", "link": link, "qr": _qr_svg(link), "note": sv.note(p), "error": error, **ctx})


@area(User.STUDENT)
def checkout(request, token):
    """Shows the UPI QR and link. After paying, the student types the 12-digit UTR from the UPI app."""
    c = request.college
    p = get_object_or_404(request.student.payments.prefetch_related("lines__due__fee"), token=token)
    return _upi_page(request, c, p, {"back_url": reverse("student_home", args=[c.slug]), "receipt_url": reverse("receipt", args=[c.slug, p.token])})


def _years():
    """Financial years for the statement links: this one and the two before."""
    t = timezone.localdate()
    y = t.year if t.month >= 4 else t.year - 1
    return [(x, f"{x}-{str(x + 1)[2:]}") for x in (y, y - 1, y - 2)]


def _pdf(data, name):
    return HttpResponse(data, content_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@area(User.STUDENT)
def statement(request, year):
    return _pdf(statement_pdf(request.student, year), f"fee-statement-{year}-{str(year + 1)[2:]}.pdf")


@area(User.STUDENT)
def tuition_certificate(request, year):
    from .receipt import tuition_pdf
    return _pdf(tuition_pdf(request.student, year), f"tuition-fee-certificate-{year}-{str(year + 1)[2:]}.pdf")


@area(*OFFICE)
def office_tuition_certificate(request, pk, year):
    from .receipt import tuition_pdf
    s = get_object_or_404(request.college.students.select_related("course"), pk=pk)
    audit.log(request, "tuition_certificate", f"Tuition fee certificate {year}-{str(year + 1)[2:]} for {s.reg_no}")
    return _pdf(tuition_pdf(s, year), f"{s.reg_no}-tuition-fee-certificate-{year}-{str(year + 1)[2:]}.pdf")


@area(*OFFICE)
def office_statement(request, pk, year):
    s = get_object_or_404(request.college.students.select_related("course"), pk=pk)
    return _pdf(statement_pdf(s, year), f"{s.reg_no}-fee-statement-{year}-{str(year + 1)[2:]}.pdf")


@area(*OFFICE)
@require_POST
def new_pay_link(request, pk):
    """Makes a fresh pay link. Every link sent before stops working."""
    s = get_object_or_404(request.college.students, pk=pk)
    Student.objects.filter(pk=s.pk).update(link_key=F("link_key") + 1)
    audit.log(request, "pay_link_renewed", f"New pay link for {s.reg_no}")
    messages.success(request, "New pay link made. Old links do not work any more.")
    return redirect("student", request.college.slug, pk)


@area(User.STUDENT)
def plan_request(request, pk):
    """The student asks for more time, or to pay one fee in monthly parts."""
    c, st = request.college, request.student
    d = get_object_or_404(sv.with_paid(st.dues.select_related("fee")), pk=pk)
    if st.plan_requests.filter(due=d, status=PlanRequest.WAITING).exists():
        messages.info(request, "You already asked about this fee. The college will reply.")
        return redirect("student_home", c.slug)
    form = PlanRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        x = form.cleaned_data
        err = sv.check_request(d, x["kind"], x.get("new_date"), x.get("parts"))
        if err:
            form.add_error(None, err)
        else:
            PlanRequest.objects.create(college=c, student=st, due=d, kind=x["kind"], reason=x["reason"],
                                       new_date=x.get("new_date") if x["kind"] == PlanRequest.LATER else None,
                                       parts=x.get("parts") if x["kind"] == PlanRequest.SPLIT else None)
            messages.success(request, "Sent to the college office. You will see the answer here.")
            return redirect("student_home", c.slug)
    return render(request, "plan_request.html", {"tab": "fees", "d": d, "form": form, "max_days": sv.MAX_EXTRA_DAYS})


@area(User.ADMIN)
def plan_requests(request):
    c = request.college
    if request.method == "POST":
        r = get_object_or_404(c.plan_requests, pk=request.POST.get("req") if request.POST.get("req", "").isdecimal() else 0)
        reply = request.POST.get("reply", "").strip()[:200]
        if request.POST.get("action") == "approve":
            try:
                sv.approve_request(r, request.user)
                PlanRequest.objects.filter(pk=r.pk).update(reply=reply)
                audit.log(request, "request_approved", f"{r.get_kind_display()} approved for {r.student.reg_no}, {r.due.label}")
                messages.success(request, f"Approved for {r.student.name}. The fee is changed.")
            except sv.PayError as e:
                messages.error(request, str(e))
        elif request.POST.get("action") == "reject":
            if PlanRequest.objects.filter(pk=r.pk, status=PlanRequest.WAITING).update(
                    status=PlanRequest.REJECTED, reply=reply or "Not approved.", decided_by=request.user, decided_at=timezone.now()):
                audit.log(request, "request_rejected", f"Request of {r.student.reg_no} not approved")
                messages.info(request, "Not approved. The student can see your reply.")
        return redirect("plan_requests", c.slug)
    qs = c.plan_requests.select_related("student", "due__fee", "decided_by")
    return render(request, "plan_requests.html", {"tab": "requests", "waiting": qs.filter(status=PlanRequest.WAITING),
                                                  "done": qs.exclude(status=PlanRequest.WAITING)[:30]})


# ---------- pay links (no login) ----------
def _link_student(request, slug, token):
    c = get_object_or_404(College, slug=slug, status=College.ACTIVE)
    st = paylinks.read(c, token)
    if not st:
        return c, None
    request.college = c
    return c, st


def link_home(request, slug, token):
    c, st = _link_student(request, slug, token)
    if not st:
        return render(request, "link_bad.html", {"college": c}, status=404)
    if request.method == "POST":
        p = _start_upi(request, c, st)
        if p:
            return redirect("link_pay", slug, token, p.token)
        return redirect(request.path)
    dues = list(sv.with_paid(st.dues.select_related("fee")))
    _student_rows([st])
    return render(request, "link_home.html", {"s": st, "open": [d for d in dues if d.pending > 0], "today": timezone.localdate(),
                                              "can_pay": c.any_upi or c.any_bank, "pay_url": request.path, "token": token, "years": _years(),
                                              "waiting": st.payments.filter(status=Payment.SUBMITTED),
                                              "payments": st.payments.filter(status=Payment.PAID).order_by("-paid_at")})


def link_pay(request, slug, token, ptoken):
    c, st = _link_student(request, slug, token)
    if not st:
        return render(request, "link_bad.html", {"college": c}, status=404)
    p = get_object_or_404(st.payments.prefetch_related("lines__due__fee"), token=ptoken)
    home = reverse("link_home", args=[slug, token])
    return _upi_page(request, c, p, {"base": "public.html", "back_url": home, "receipt_url": reverse("link_receipt", args=[slug, token, p.token])})


def link_receipt(request, slug, token, ptoken):
    from .receipt import receipt_pdf
    c, st = _link_student(request, slug, token)
    if not st:
        raise Http404
    p = get_object_or_404(st.payments, token=ptoken, status=Payment.PAID)
    return _pdf(receipt_pdf(p), f"{p.receipt_no}.pdf")


def link_statement(request, slug, token, year):
    c, st = _link_student(request, slug, token)
    if not st:
        raise Http404
    return _pdf(statement_pdf(st, year), f"fee-statement-{year}-{str(year + 1)[2:]}.pdf")


def pay_fees(request, slug):
    """The page a college links from its own website: registration number + last 4 digits of the phone given to the college."""
    c = get_object_or_404(College, slug=slug, status=College.ACTIVE)
    request.college = c
    error, reg = "", ""
    if request.method == "POST":
        reg, last4 = request.POST.get("reg_no", "").strip().upper()[:20], request.POST.get("last4", "").strip()
        key = f"payfees:{c.pk}:" + request.META.get("REMOTE_ADDR", "")
        if locked(key):
            error = "Too many tries. Try again in 15 minutes."
        else:
            st = c.students.filter(reg_no=reg, active=True).first() if reg else None
            phones = [x for x in (getattr(st, "parent_phone", ""), getattr(st, "phone", "")) if x]
            if st and len(last4) == 4 and any(x.endswith(last4) for x in phones):
                cleared(key)
                return redirect(paylinks.make(st))
            failed(key)
            error = "These details do not match the college records. Check them, or contact the college office."
    return render(request, "pay_fees.html", {"error": error, "reg": reg})


# ---------- fee pages (anyone can pay) ----------
@area(User.ADMIN)
def collections(request):
    c = request.college
    form = CollectionForm(request.POST or None, college=c)
    if request.method == "POST" and form.is_valid():
        x = form.save()
        audit.log(request, "fee_page_added", f"Fee page {x.title}")
        messages.success(request, f"Fee page made: {x.title}.")
        return redirect("collection_edit", c.slug, x.pk)
    rows = c.collections.annotate(paid_n=Count("payments", filter=Q(payments__status=CollectionPayment.PAID)),
                                  paid_sum=Sum("payments__amount", filter=Q(payments__status=CollectionPayment.PAID)))
    return render(request, "collections.html", {"tab": "pages", "rows": rows, "form": form})


@area(User.ADMIN)
def collection_edit(request, pk):
    c = request.college
    x = get_object_or_404(c.collections, pk=pk)
    form = CollectionForm(request.POST or None, instance=x, college=c)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.log(request, "fee_page_changed", f"Fee page {x.title} changed")
        messages.success(request, "Saved.")
        return redirect("collection_edit", c.slug, pk)
    if request.GET.get("format") == "csv":
        return csv_file(f"{x.slug}-payments.csv", ["Date", "Receipt", "Name", "Phone", "Email", "Reg no", "Amount", "UTR", "Status"],
                        [[timezone.localtime(p.paid_at or p.created_at).strftime("%d-%m-%Y %H:%M"), p.receipt_no, p.name, p.phone, p.email, p.reg_no,
                          p.amount, p.utr, p.get_status_display()] for p in x.payments.exclude(status=CollectionPayment.CREATED)])
    return render(request, "collection_edit.html", {"tab": "pages", "x": x, "form": form, "url": request.build_absolute_uri(f"/c/{c.slug}/f/{x.slug}/"),
                                                    "pays": x.payments.exclude(status=CollectionPayment.CREATED)[:100]})


def collection_page(request, slug, cslug):
    c = get_object_or_404(College, slug=slug, status=College.ACTIVE)
    request.college = c
    x = get_object_or_404(c.collections, slug=cslug)
    form = CollectionPayForm(request.POST or None, collection=x)
    if request.method == "POST" and x.is_open and c.upi_id and form.is_valid():
        d = form.cleaned_data
        cp = CollectionPayment.objects.create(college=c, collection=x, name=d["name"], phone=d["phone"], email=d.get("email", ""),
                                              reg_no=(d.get("reg_no") or "").upper(), amount=x.amount or d["amount"])
        return redirect("collection_pay", slug, cslug, cp.token)
    return render(request, "collection_page.html", {"x": x, "form": form, "can_pay": x.is_open and bool(c.upi_id)})


def collection_pay(request, slug, cslug, token):
    c = get_object_or_404(College, slug=slug, status=College.ACTIVE)
    request.college = c
    cp = get_object_or_404(CollectionPayment.objects.select_related("collection"), college=c, collection__slug=cslug, token=token)
    error = ""
    if request.method == "POST" and cp.status == CollectionPayment.CREATED:
        utr = request.POST.get("utr", "").replace(" ", "").strip()
        if not (len(utr) == 12 and utr.isdigit()):
            error = "Enter the 12-digit UTR (also called UPI reference number) from your UPI app."
        else:
            try:
                collections_svc.submit_utr(cp, utr)
                return redirect(request.path)
            except sv.PayError as e:
                error = str(e)
    ctx = {"cp": cp, "error": error}
    if cp.status == CollectionPayment.CREATED and c.upi_id:
        from urllib.parse import quote as q
        ctx["note"] = f"FP{cp.pk} {cp.name}"[:50]
        ctx["link"] = (f"upi://pay?pa={q(c.upi_id, safe='@.')}&pn={q(c.upi_name or c.name)}&am={cp.amount:.2f}&cu=INR&tn={q(ctx['note'])}")
        ctx["qr"] = _qr_svg(ctx["link"])
    return render(request, "collection_pay.html", ctx)


def collection_receipt(request, slug, token):
    c = get_object_or_404(College, slug=slug)
    cp = get_object_or_404(CollectionPayment.objects.select_related("collection", "college"), college=c, token=token, status=CollectionPayment.PAID)
    return _pdf(collection_receipt_pdf(cp), f"{cp.receipt_no}.pdf")


# ---------- WhatsApp webhook (Meta calls this) ----------
@csrf_exempt
def whatsapp_hook(request):
    from django.conf import settings
    import json
    if request.method == "GET":
        if (request.GET.get("hub.mode") == "subscribe" and settings.WHATSAPP_VERIFY_TOKEN
                and request.GET.get("hub.verify_token") == settings.WHATSAPP_VERIFY_TOKEN):
            return HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
        return HttpResponse(status=403)
    if request.method != "POST" or not whatsapp.signature_ok(request.body, request.headers.get("X-Hub-Signature-256", "")):
        return HttpResponse(status=403)
    try:
        whatsapp.handle_update(json.loads(request.body.decode()))
    except ValueError:
        return HttpResponse(status=400)
    return HttpResponse("ok")


@area(*OFFICE)
def upi_check(request):
    """The office matches UPI payments with the bank: one by one, or by uploading the bank statement."""
    c = request.college
    if request.method == "POST":
        if request.FILES.get("statement"):
            f = request.FILES["statement"]
            if f.size > 5_000_000:
                messages.error(request, "Upload a statement smaller than 5 MB.")
            else:
                found, left = sv.match_statement(c, f.read().decode("utf-8-sig", "replace"), request.user)
                audit.log(request, "statement_matched", f"Bank statement: {len(found)} payment(s) confirmed")
                messages.success(request, f"{len(found)} payment(s) found in the statement and confirmed. {len(left)} still waiting.")
            return redirect("upi_check", c.slug)
        pk = request.POST.get("payment", "")
        if request.POST.get("kind") == "page":
            cp = get_object_or_404(c.collection_payments, pk=pk) if pk.isdecimal() else None
            if cp is None:
                raise Http404
            try:
                if request.POST.get("action") == "confirm":
                    cp = collections_svc.confirm(cp, request.user)
                    audit.log(request, "page_payment_confirmed", f"Fee page payment Rs. {cp.amount} from {cp.name}, UTR {cp.utr}, receipt {cp.receipt_no}")
                    messages.success(request, f"Confirmed. Receipt {cp.receipt_no}.")
                elif request.POST.get("action") == "reject":
                    collections_svc.reject(cp, request.POST.get("reason", "").strip() or "The college did not find this payment in its bank.")
                    audit.log(request, "page_payment_rejected", f"Fee page payment {cp.pk} not received")
                    messages.info(request, "Marked as not received.")
            except sv.PayError as e:
                messages.error(request, str(e))
            return redirect("upi_check", c.slug)
        p = get_object_or_404(c.payments, pk=pk) if pk.isdecimal() else None
        if p is None:
            raise Http404
        try:
            if request.POST.get("action") == "confirm":
                p = sv.confirm_upi(p, request.user)
                audit.log(request, "payment_confirmed", f"{p.get_method_display()} Rs. {p.total} for {p.student.reg_no}, UTR {p.utr}, receipt {p.receipt_no}")
                messages.success(request, f"Confirmed. Receipt {p.receipt_no}.")
            elif request.POST.get("action") == "reject":
                sv.reject_upi(p, request.POST.get("reason", "").strip() or "The college did not find this payment in its bank.")
                audit.log(request, "payment_rejected", f"Payment {p.pk} of {p.student.reg_no} not received, UTR {p.utr}")
                messages.info(request, "Marked as not received.")
        except sv.PayError as e:
            messages.error(request, str(e))
        return redirect("upi_check", c.slug)
    waiting = c.payments.filter(status=Payment.SUBMITTED).select_related("student", "student__course").prefetch_related("lines__due__fee").order_by("submitted_at")
    pages = c.collection_payments.filter(status=CollectionPayment.SUBMITTED).select_related("collection").order_by("submitted_at")
    return render(request, "upi_check.html", {"tab": "upi", "waiting": waiting, "pages": pages, "count": waiting.count() + pages.count(),
                                              "total": (waiting.aggregate(s=Sum("total"))["s"] or 0) + (pages.aggregate(s=Sum("amount"))["s"] or 0)})


# ---------- both ----------
@area(User.ADMIN, User.STAFF, User.STUDENT)
def receipt(request, token):
    from .receipt import receipt_pdf
    qs = request.student.payments if request.user.role == User.STUDENT else request.college.payments
    p = get_object_or_404(qs, token=token, status__in=[Payment.PAID, Payment.CANCELLED])
    return HttpResponse(receipt_pdf(p), content_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{p.receipt_no}.pdf"'})


@area(User.ADMIN, User.STAFF, User.STUDENT)
def password(request):
    form = SetPasswordForm(request.user, request.POST or None)
    first = request.user.must_change_password
    wrong = ""
    if request.method == "POST":
        if not first and not request.user.check_password(request.POST.get("old_password", "")):
            wrong = "Your present password is wrong."
        elif form.is_valid():
            u = form.save(commit=False)
            u.must_change_password = False
            u.save()
            update_session_auth_hash(request, u)
            audit.log(request, "password_changed", "Own password changed")
            messages.success(request, "Password changed.")
            return home_for(u)
    return render(request, "password.html", {"form": form, "first": first, "wrong": wrong, "tab": "password"})


# ---------- one-click sample logins, only on the developer's own computer ----------
DEMO = {"owner": ("owner", "FeeNest owner"), "green-admin": ("green:admin", "Green Valley: college admin"), "green-student": ("green:25001", "Green Valley: student"), "green-staff": ("green:office", "Green Valley: office staff"),
        "sunrise-admin": ("sunrise:admin", "Sunrise: college admin"), "sunrise-student": ("sunrise:25001", "Sunrise: student"),
        "mega-admin": ("mega:admin", "Mega Test College (5000 students): college admin"), "mega-student": ("mega:30000", "Mega Test College: student")}


def demo(request, who=None):
    from django.conf import settings
    if not settings.DEBUG or not on_this_computer(request):
        raise Http404
    if not who:
        return render(request, "demo.html", {"demo": [(k, v[1]) for k, v in DEMO.items()]})
    u = User.objects.filter(username=DEMO.get(who, ("",))[0], is_active=True, last_name="(sample)").first()
    if not u:
        raise Http404
    from .sessions import area_of, move_to
    move_to(request, area_of(u))
    login(request, u, backend="django.contrib.auth.backends.ModelBackend")
    return home_for(u)


# ---------- staff ----------
@area(User.ADMIN)
def staff(request):
    c = request.college
    form = StaffForm(request.POST if "add" in request.POST else None, college=c)
    if request.method == "POST":
        if "add" in request.POST and form.is_valid():
            d, pw = form.cleaned_data, sv.temp_password()
            u = User(username=User.make_username(c, d["login_id"]), role=User.STAFF, college=c, first_name=d["name"][:150], email=d["email"], must_change_password=True)
            u.set_password(pw)
            u.save()
            audit.log(request, "staff_password", f"Staff {u.login_id}: new temporary password made")
            request.session["new_password"] = (u.login_id, pw)
            return redirect("staff", c.slug)
        pk = request.POST.get("user", "")
        u = get_object_or_404(c.users, pk=pk, role=User.STAFF) if pk.isdecimal() else None
        if u is None and "add" not in request.POST:
            raise Http404
        if u and request.POST.get("action") == "reset":
            pw = sv.temp_password()
            u.set_password(pw)
            u.must_change_password = u.is_active = True
            u.save()
            audit.log(request, "staff_password", f"Staff {u.login_id}: new temporary password made")
            request.session["new_password"] = (u.login_id, pw)
            return redirect("staff", c.slug)
        if u and request.POST.get("action") in ("off", "on"):
            u.is_active = request.POST["action"] == "on"
            u.save(update_fields=["is_active"])
            audit.log(request, "staff_login", f"Staff {u.login_id} login {'on' if u.is_active else 'off'}")
            messages.success(request, f"{u.first_name}: login {'turned on' if u.is_active else 'turned off'}.")
            return redirect("staff", c.slug)
    return render(request, "staff.html", {"tab": "staff", "form": form, "people": c.users.filter(role=User.STAFF).order_by("-is_active", "first_name"),
                                          "new_password": request.session.pop("new_password", None)})


# ---------- reminders ----------
@area(*OFFICE)
def reminders_view(request):
    c, today = request.college, timezone.localdate()
    if request.method == "POST" and request.POST.get("send"):
        n = reminders.send_for(c)
        messages.success(request, f"{n} reminder email(s) sent." if n else "No new reminders to send today.")
        return redirect("reminders", c.slug)
    late = (sv.with_paid(_live_dues(c).filter(due_date__lt=today).select_related("student")).filter(pending__gt=0)
            .order_by().values("student").annotate(total=Sum("pending")).order_by("-total"))
    studs = {s.pk: s for s in c.students.filter(pk__in=[r["student"] for r in late[:200]])}
    rows = []
    link = request.build_absolute_uri(f"/c/{c.slug}/login/")
    for r in late[:200]:
        s, phone = studs[r["student"]], studs[r["student"]].parent_phone or studs[r["student"]].phone
        text = f"{c.name}: fee reminder for {s.name} ({s.reg_no}). Rs. {r['total']:,.0f} is past its last date. Pay here: {link}"
        rows.append({"s": s, "total": r["total"], "wa": f"https://wa.me/91{phone}?text={quote(text)}" if phone else ""})
    waiting = reminders.wanted(c) if c.remind_on else {}
    return render(request, "reminders.html", {"tab": "reminders", "rows": rows, "more": max(late.count() - 200, 0), "waiting": sum(len(v) for v in waiting.values()),
                                              "people": len(waiting), "recent": c.reminders.select_related("due__student", "due__fee").order_by("-sent_at")[:20]})


# ---------- plan bills ----------
def _uuid(v):
    import uuid
    try:
        return uuid.UUID(str(v))
    except ValueError:
        return None


@area(User.ADMIN)
def bills(request):
    from django.conf import settings
    c = request.college
    error, pay = "", None
    if request.method == "POST":
        inv = c.invoices.filter(token=_uuid(request.POST.get("bill"))).first()
        utr = request.POST.get("utr", "").replace(" ", "").strip()
        if not inv:
            raise Http404
        if not (len(utr) == 12 and utr.isdigit()):
            error, pay = "Enter the 12-digit UTR from your UPI app.", inv
        else:
            try:
                billing.submit_utr(inv, utr)
                messages.success(request, "Sent. FeeNest will check it and mark the bill paid.")
                return redirect("bills", c.slug)
            except sv.PayError as e:
                error, pay = str(e), inv
    if not pay and request.GET.get("pay"):
        pay = c.invoices.filter(token=_uuid(request.GET["pay"]), status=Invoice.DUE).first()
    ctx = {"tab": "bills", "invoices": c.invoices.all(), "pay": pay, "error": error, "upi": settings.FEENEST_UPI_ID, "today": timezone.localdate()}
    if pay and settings.FEENEST_UPI_ID:
        ctx["link"] = billing.upi_link(pay)
        ctx["qr"] = _qr_svg(ctx["link"])
    return render(request, "bills.html", ctx)


def bill_pdf(request, token):
    from .access import is_owner
    inv = get_object_or_404(Invoice.objects.select_related("college"), token=token)
    u = request.user
    if not (u.is_authenticated and (is_owner(u) or (u.role == User.ADMIN and u.college_id == inv.college_id))):
        raise Http404
    return HttpResponse(billing.bill_pdf(inv), content_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{inv.number.replace("/", "-")}.pdf"', "Cache-Control": "no-store"})


@owner_only
def super_bills(request):
    if request.method == "POST":
        if request.POST.get("make"):
            made = billing.make_month()
            audit.log(request, "bills_made", f"{len(made)} plan bill(s) made")
            messages.success(request, f"{len(made)} bill(s) made for {timezone.localdate():%B %Y}.")
            return redirect("super_bills")
        pk = request.POST.get("bill", "")
        inv = get_object_or_404(Invoice, pk=pk) if pk.isdecimal() else None
        if not inv:
            raise Http404
        try:
            act = request.POST.get("action")
            if act == "paid":
                billing.mark_paid(inv, request.POST.get("reference", "").strip())
                audit.log(request, "bill_paid", f"Bill {inv.number} marked paid", college=inv.college)
                messages.success(request, f"{inv.number} marked paid.")
            elif act == "reject":
                billing.reject(inv, request.POST.get("reason", "").strip() or "FeeNest did not find this payment.")
                audit.log(request, "bill_rejected", f"Bill {inv.number} sent back", college=inv.college)
                messages.info(request, f"{inv.number} sent back to the college.")
            elif act == "cancel" and inv.status in (Invoice.DUE, Invoice.SUBMITTED):
                Invoice.objects.filter(pk=inv.pk).update(status=Invoice.CANCELLED)
                audit.log(request, "bill_cancelled", f"Bill {inv.number} cancelled", college=inv.college)
                messages.info(request, f"{inv.number} cancelled.")
        except sv.PayError as e:
            messages.error(request, str(e))
        return redirect("super_bills")
    qs = Invoice.objects.select_related("college")
    show = request.GET.get("show", "open")
    if show == "open":
        qs = qs.filter(status__in=[Invoice.DUE, Invoice.SUBMITTED])
    return render(request, "super_bills.html", {"page": paged(request, qs), "show": show, "today": timezone.localdate(),
                                                "checking": Invoice.objects.filter(status=Invoice.SUBMITTED).count(),
                                                "unpaid": Invoice.objects.filter(status__in=[Invoice.DUE, Invoice.SUBMITTED]).aggregate(s=Sum("total"))["s"] or 0})



# ---------- 2-step login ----------
def two_step_login(request):
    """Second step after the password: 6-digit code from the authenticator app, or a backup code."""
    uid = request.session.get("2step_uid")
    u = User.objects.filter(pk=uid, is_active=True, totp_on=True).first() if uid else None
    if not u:
        return redirect("home")
    error = ""
    if request.method == "POST":
        key = f"2step:{u.pk}"
        if locked(key):
            error = "Too many wrong codes. Try again in 15 minutes."
        elif twostep.check(u, request.POST.get("code", "")[:20]):
            cleared(key)
            request.session.pop("2step_uid", None)
            login(request, u, backend="django.contrib.auth.backends.ModelBackend")
            audit.log(request, "login_2step", "Logged in with 2-step code", user=u)
            return home_for(u)
        else:
            failed(key)
            error = "The code is wrong or already used. Use the newest code in your app."
    return render(request, "two_step_login.html", {"error": error, "college": u.college})


@login_required
def two_step_setup(request):
    """Turn on 2-step login: scan the QR in an authenticator app, type one code, save the backup codes."""
    u = request.user
    if u.role == User.STUDENT:
        return home_for(u)
    ctx = {"error": ""}
    if request.method == "POST" and request.POST.get("off"):
        if not u.check_password(request.POST.get("password", "")) or not twostep.check(u, request.POST.get("code", "")):
            ctx["error"] = "The password or the code is wrong."
        elif is_owner(u) and not settings.DEBUG:
            ctx["error"] = "The owner account must keep 2-step login on the live site."
        else:
            u.totp_on, u.totp_secret, u.backup_codes = False, "", ""
            u.save(update_fields=["totp_on", "totp_secret", "backup_codes"])
            audit.log(request, "2step_off", "2-step login turned off")
            messages.info(request, "2-step login turned off.")
            return redirect("two_step_setup")
    elif request.method == "POST" and not u.totp_on:
        secret = request.session.get("2step_secret", "")
        if secret and twostep.check(u, request.POST.get("code", ""), secret=secret):
            u.totp_secret, u.totp_on = secret, True
            u.save(update_fields=["totp_secret", "totp_on", "totp_last"])
            request.session.pop("2step_secret", None)
            audit.log(request, "2step_on", "2-step login turned on")
            return render(request, "two_step_codes.html", {"codes": twostep.new_backup_codes(u), "base": _base_for(u)})
        ctx["error"] = "The code is wrong. Check the time on your phone and type the newest code."
    elif request.method == "POST" and request.POST.get("new_codes"):
        if not twostep.check(u, request.POST.get("code", "")):
            ctx["error"] = "The code is wrong."
        else:
            audit.log(request, "2step_codes", "New backup codes made")
            return render(request, "two_step_codes.html", {"codes": twostep.new_backup_codes(u), "base": _base_for(u)})
    if not u.totp_on:
        secret = request.session.get("2step_secret") or twostep.new_secret()
        request.session["2step_secret"] = secret
        ctx.update(secret=" ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), qr=_qr_svg(twostep.uri(u, secret)))
    ctx.update(u=u, left=len(u.backup_codes.splitlines()) if u.backup_codes else 0, base=_base_for(u), tab="twostep")
    if u.college_id:
        request.college = u.college
    return render(request, "two_step_setup.html", ctx)


def _base_for(u):
    return "app.html"


# ---------- cancel, waive ----------
@area(User.ADMIN)
@require_POST
def cancel_payment(request, pk):
    p = get_object_or_404(request.college.payments.select_related("student"), pk=pk)
    try:
        sv.cancel_payment(p, request.user, request.POST.get("reason", ""))
        audit.log(request, "payment_cancelled", f"Receipt {p.receipt_no} Rs. {p.total} of {p.student.reg_no} cancelled: {request.POST.get('reason', '')[:150]}")
        messages.success(request, f"Receipt {p.receipt_no} cancelled. The fees are pending again.")
    except sv.PayError as e:
        messages.error(request, str(e))
    return redirect("student", request.college.slug, p.student_id)


@area(User.ADMIN)
@require_POST
def waive_fine(request, pk):
    d = get_object_or_404(request.college.dues.select_related("student", "fee"), pk=pk)
    if d.fine:
        audit.log(request, "late_fee_waived", f"Late fee Rs. {d.fine} waived on {d.label} of {d.student.reg_no}")
    sv.waive_fine(d)
    messages.success(request, f"Late fee removed from {d.label}. It will not be added again.")
    return redirect("student", request.college.slug, d.student_id)


# ---------- new academic year ----------
@area(User.ADMIN)
def new_year(request):
    c = request.college
    error = ""
    if request.method == "POST" and request.POST.get("years_save"):
        for co in c.courses.all():
            v = request.POST.get(f"years_{co.pk}", "")
            if v.isdecimal() and 1 <= int(v) <= 6 and int(v) != co.years:
                co.years = int(v)
                co.save(update_fields=["years"])
        audit.log(request, "course_years", "Course lengths changed")
        messages.success(request, "Course lengths saved.")
        return redirect("new_year", c.slug)
    info = yearend.plan(c)
    if request.method == "POST":
        if request.POST.get("confirm", "").strip().upper() != "NEW YEAR":
            error = "Type NEW YEAR in the box to confirm."
        else:
            ids = [int(x) for x in request.POST.getlist("fee") if x.isdecimal()]
            moved, left, copied, dues = yearend.run(c, ids, request.user)
            audit.log(request, "new_year", f"New academic year: {moved} moved up, {left} left, {copied} fees copied, {dues} dues made")
            messages.success(request, f"Done. {moved} students moved up a year, {left} final-year students marked as left, "
                                      f"{copied} fees copied to next year ({dues} dues). Old pending fees are kept.")
            return redirect("admin_home", c.slug)
    return render(request, "new_year.html", {"tab": "newyear", "info": info, "error": error, "recent": c.year_changed_at, "courses": c.courses.all()})


# ---------- activity ----------
@area(User.ADMIN)
def activity(request):
    from .models import AuditLog
    qs = AuditLog.objects.filter(college=request.college)
    q = request.GET.get("q", "").strip()[:60]
    if q:
        qs = qs.filter(Q(text__icontains=q) | Q(who__icontains=q) | Q(action__icontains=q))
    return render(request, "activity.html", {"tab": "activity", "page": paged(request, qs), "q": q})


@owner_only
def super_activity(request):
    from .models import AuditLog
    qs = AuditLog.objects.select_related("college")
    q = request.GET.get("q", "").strip()[:60]
    if q:
        qs = qs.filter(Q(text__icontains=q) | Q(who__icontains=q) | Q(action__icontains=q) | Q(college__name__icontains=q))
    return render(request, "activity.html", {"page": paged(request, qs), "q": q, "owner": True})



# ---------- public website ----------
def _site(**k):
    return {"site": settings, **k}


def demo_request(request):
    from .forms import DemoRequestForm
    form = DemoRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data.get("website"):
            return render(request, "demo_thanks.html")
        key = "demo:" + request.META.get("REMOTE_ADDR", "")
        if locked(key):
            form.add_error(None, "Too many requests from here. Please call or email us instead.")
        else:
            failed(key)
            d = form.save()
            to = settings.FEENEST_EMAIL or settings.OWNER_EMAIL
            if to:
                mail.send(to, f"Demo request: {d.college_name}, {d.city}",
                          f"{d.name} ({d.role})\n{d.phone}\n{d.email}\n{d.college_name}, {d.city}\nStudents: {d.students or '-'}\n\n{d.message}")
            mail.send(d.email, "We got your FeeNest demo request",
                      f"Dear {d.name},\n\nThank you. We will call you on {d.phone} within one working day to fix a time for the demo.\n\nFeeNest")
            return render(request, "demo_thanks.html", {"d": d})
    return render(request, "demo_request.html", {"form": form})


@owner_only
def super_leads(request):
    from .models import DemoRequest
    if request.method == "POST":
        d = get_object_or_404(DemoRequest, pk=request.POST.get("lead") if request.POST.get("lead", "").isdecimal() else 0)
        st = request.POST.get("status")
        if st in dict(DemoRequest._meta.get_field("status").choices):
            d.status, d.note = st, request.POST.get("note", "")[:300]
            d.save(update_fields=["status", "note"])
        return redirect("super_leads")
    return render(request, "super_leads.html", {"page": paged(request, DemoRequest.objects.all()),
                                                "statuses": DemoRequest._meta.get_field("status").choices})


def _blocks(body):
    """Plain text to safe paragraphs and headings."""
    out = []
    for part in (body or "").replace("\r", "").split("\n\n"):
        part = part.strip()
        if part.startswith("## "):
            out.append(("h", part[3:]))
        elif part:
            out.append(("p", part))
    return out


def posts(request, kind):
    from .models import Post
    return render(request, "posts.html", {"kind": kind, "posts": Post.objects.filter(kind=kind, published=True),
                                          "heading": "Blog" if kind == Post.BLOG else "Case studies"})


def post(request, kind, slug):
    from .models import Post
    p = get_object_or_404(Post, kind=kind, slug=slug, published=True)
    return render(request, "post.html", {"p": p, "blocks": _blocks(p.body)})


@owner_only
def super_posts(request, pk=None):
    from .forms import PostForm
    from .models import Post
    obj = get_object_or_404(Post, pk=pk) if pk else None
    form = PostForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        x = form.save(commit=False)
        if x.published and not x.published_at:
            x.published_at = timezone.localdate()
        x.save()
        messages.success(request, "Saved.")
        return redirect("super_post", x.pk)
    return render(request, "super_posts.html", {"form": form, "obj": obj, "posts": Post.objects.all()})


def cost_calculator(request):
    return render(request, "cost_calculator.html", {"plans": Plan.objects.all()})


def status_page(request):
    """Public service status: is the site up, is the database answering, are emails going out."""
    from django.db import connection
    from .models import QueuedEmail
    checks = []
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        checks.append(("Website and database", True, "Working"))
    except Exception:
        checks.append(("Website and database", False, "Problem"))
    waiting = QueuedEmail.objects.filter(sent_at=None, created_at__lt=timezone.now() - timezone.timedelta(minutes=15)).count()
    checks.append(("Emails", waiting == 0, "Going out" if waiting == 0 else "Delayed"))
    return render(request, "status.html", {"checks": checks, "now": timezone.now()})


def info_page(request, name):
    from .models import Post
    ctx = _site()
    if name == "about":
        ctx["photos"] = {k: Post.photo_url(k, 1200 if k in ("about", "campus") else 800, 630 if k in ("about", "campus") else 420) for k in Post.PHOTOS}
    return render(request, f"{name}.html", ctx)



# ---------- extra accounts per fee head ----------
@area(User.ADMIN)
def accounts(request, pk=None):
    c = request.college
    obj = get_object_or_404(c.accounts, pk=pk) if pk else None
    form = FeeAccountForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        x = form.save(commit=False)
        x.college = c
        x.save()
        audit.log(request, "account_saved", f"Account {x.name}: UPI {x.upi_id or '-'}, bank ending {x.bank_account_no[-4:] if x.bank_account_no else '-'}")
        messages.success(request, f"{x.name} saved. Choose it on a fee to send that fee's money there.")
        return redirect("accounts", c.slug)
    return render(request, "accounts.html", {"tab": "settings", "form": form, "obj": obj,
                                             "rows": c.accounts.annotate(n=Count("fees"))})



# ---------- fee circulars ----------
@area(User.ADMIN)
def circulars_view(request):
    from . import circulars
    from .forms import CircularForm
    from .models import Circular
    c = request.college
    form = CircularForm(request.POST or None, college=c, initial={"send_at": timezone.localtime().replace(second=0, microsecond=0)})
    if request.method == "POST" and request.POST.get("send_now"):
        x = get_object_or_404(c.circulars, pk=request.POST["send_now"] if request.POST["send_now"].isdecimal() else 0, sent_at=None)
        n = circulars.send(x)
        audit.log(request, "circular_sent", f"Circular {x.title} sent to {n}")
        messages.success(request, f"Sent to {n} student(s).")
        return redirect("circulars", c.slug)
    if request.method == "POST" and request.POST.get("delete"):
        c.circulars.filter(pk=request.POST["delete"] if request.POST["delete"].isdecimal() else 0, sent_at=None).delete()
        return redirect("circulars", c.slug)
    if request.method == "POST" and form.is_valid():
        x = form.save(commit=False)
        x.college, x.created_by = c, request.user
        x.save()
        audit.log(request, "circular_made", f"Circular {x.title} for {x.send_at:%d %b %Y %H:%M}")
        messages.success(request, f"Circular saved. It goes to {len(circulars.audience(x))} student(s) on {timezone.localtime(x.send_at):%d %b %Y, %I:%M %p}.")
        return redirect("circulars", c.slug)
    rows = [(x, None if x.sent_at else len(circulars.audience(x))) for x in c.circulars.select_related("course")[:30]]
    return render(request, "circulars.html", {"tab": "circulars", "form": form, "rows": rows})



# ---------- API keys (college) and docs ----------
@area(User.ADMIN)
def api_keys(request):
    from . import api
    from .models import ApiKey
    c, new = request.college, None
    if request.method == "POST":
        if request.POST.get("revoke", "").isdecimal():
            k = get_object_or_404(c.api_keys, pk=request.POST["revoke"])
            ApiKey.objects.filter(pk=k.pk).update(active=False)
            audit.log(request, "api_key_off", f"API key {k.name} turned off")
            messages.info(request, f"Key {k.name} turned off.")
            return redirect("api_keys", c.slug)
        name = request.POST.get("name", "").strip()[:60]
        if not request.user.check_password(request.POST.get("password", "")):
            messages.error(request, "The password is wrong.")
        elif not name:
            messages.error(request, "Give the key a name, like College ERP.")
        else:
            new = api.new_key(c, name, bool(request.POST.get("can_write")))
            audit.log(request, "api_key_made", f"API key {name} made{' (can add students)' if request.POST.get('can_write') else ''}")
    return render(request, "api_keys.html", {"tab": "settings", "keys": c.api_keys.order_by("-created_at"), "new": new})


def api_docs(request):
    return render(request, "api_docs.html", {"base": settings.SITE_URL})


# ---------- phone app (PWA) ----------
def manifest(request):
    from django.http import JsonResponse
    from django.templatetags.static import static
    return JsonResponse({"name": "FeeNest", "short_name": "FeeNest", "start_url": "/login/", "scope": "/", "display": "standalone",
                         "background_color": "#ffffff", "theme_color": "#14594f", "description": "College fees: pay, receipts, office",
                         "icons": [{"src": static("icon-192.png"), "sizes": "192x192", "type": "image/png"},
                                   {"src": static("icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}]},
                        content_type="application/manifest+json")


def service_worker(request):
    js = """const C='feenest-v1';
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(['/offline/'])));self.skipWaiting()});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))));self.clients.claim()});
self.addEventListener('fetch',e=>{if(e.request.mode==='navigate'){e.respondWith(fetch(e.request).catch(()=>caches.match('/offline/')))}});"""
    return HttpResponse(js, content_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


# ---------- refunds ----------
def _date(v):
    import datetime
    try:
        return datetime.date.fromisoformat((v or "").strip())
    except ValueError:
        return None


@area(User.ADMIN)
def refund(request, pk):
    from .models import Refund
    c = request.college
    p = get_object_or_404(c.payments.select_related("student", "student__course"), pk=pk, status=Payment.PAID)
    if request.method == "POST":
        try:
            r = sv.record_refund(p, _money(request.POST.get("amount")), request.POST.get("method"), request.POST.get("reference"),
                                 request.POST.get("reason"), _date(request.POST.get("refunded_on")), request.user)
            audit.log(request, "refund_recorded", f"Refund {r.refund_no} Rs. {r.amount} to {p.student.reg_no} against {p.receipt_no}: {r.reason[:120]}")
            messages.success(request, f"Refund {r.refund_no} saved. The fees stay paid.")
            return redirect("student", c.slug, p.student_id)
        except sv.PayError as e:
            messages.error(request, str(e))
    done = sv.refunded(p)
    return render(request, "refund.html", {"tab": "payments", "p": p, "done": done, "left": p.total - done, "methods": Refund.METHODS,
                                           "today": timezone.localdate(), "rows": p.refunds.all(), "post": request.POST})


@area(*OFFICE)
def refunds(request):
    c, q = request.college, request.GET.get("q", "").strip()[:40]
    qs = c.refunds.select_related("student", "payment")
    if q:
        qs = qs.filter(Q(refund_no__icontains=q) | Q(student__reg_no__icontains=q) | Q(student__name__icontains=q) | Q(payment__receipt_no__icontains=q))
    if request.GET.get("format") == "csv":
        return csv_file("refunds.csv", ["Refund no", "Date", "Receipt", "Reg no", "Name", "Amount", "Given back by", "UTR / cheque", "Reason"],
                        [[r.refund_no, r.refunded_on.strftime("%d-%m-%Y"), r.payment.receipt_no, r.student.reg_no, r.student.name, r.amount,
                          r.get_method_display(), r.reference, r.reason] for r in qs])
    return render(request, "refunds.html", {"tab": "payments", "page": paged(request, qs), "q": q, "sum": qs.aggregate(s=Sum("amount"))["s"]})


@area(User.ADMIN, User.STAFF, User.STUDENT)
def refund_voucher(request, pk):
    from .receipt import refund_pdf
    qs = request.student.refunds if request.user.role == User.STUDENT else request.college.refunds
    r = get_object_or_404(qs.select_related("payment", "student__course", "college"), pk=pk)
    return HttpResponse(refund_pdf(r), content_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{r.refund_no}.pdf"'})


# ---------- the college's own data: download or delete ----------
@area(User.ADMIN)
def college_data(request):
    from . import college_data as cd
    c = request.college
    error = ""
    if request.method == "POST":
        what = request.POST.get("do")
        if what == "cancel" and c.delete_requested_at:
            c.delete_requested_at, c.delete_requested_by, c.delete_reason = None, "", ""
            c.save(update_fields=["delete_requested_at", "delete_requested_by", "delete_reason"])
            audit.log(request, "delete_request_cancelled", "Request to delete the college data was taken back")
            messages.success(request, "Request taken back. Nothing will be deleted.")
            return redirect("college_data", c.slug)
        if not request.user.check_password(request.POST.get("password", "")):
            error = "The password is wrong."
        elif what == "export":
            audit.log(request, "data_downloaded", "All college data downloaded")
            return HttpResponse(cd.export_zip(c), content_type="application/zip",
                                headers={"Content-Disposition": f'attachment; filename="feenest-{c.slug}-{timezone.localdate():%Y%m%d}.zip"', "Cache-Control": "no-store"})
        elif what == "delete":
            if request.POST.get("confirm", "").strip().lower() != c.slug.lower():
                error = f"Type the college code {c.slug} to confirm."
            elif len(request.POST.get("reason", "").strip()) < 5:
                error = "Write why you want to leave FeeNest (at least 5 letters)."
            else:
                u = request.user
                c.delete_requested_at, c.delete_reason = timezone.now(), request.POST["reason"].strip()[:300]
                c.delete_requested_by = f"{u.get_full_name() or u.first_name} ({u.login_id})"[:160]
                c.save(update_fields=["delete_requested_at", "delete_requested_by", "delete_reason"])
                audit.log(request, "delete_requested", f"Asked FeeNest to delete all data: {c.delete_reason[:200]}")
                to = getattr(settings, "OWNER_EMAIL", "") or getattr(settings, "FEENEST_EMAIL", "")
                if to:
                    mail.send(to, f"Data delete request: {c.name}", f"{c.name} ({c.slug}) asked to delete all its FeeNest data.\n"
                                                                     f"By: {c.delete_requested_by}\nReason: {c.delete_reason}\n\nOpen: {mail.link(reverse('super_college', args=[c.pk]))}")
                mail.send(c.email, "We got your request to delete your FeeNest data",
                          f"{c.name} asked FeeNest to delete all its data. We will do it within 7 working days and email you.\n"
                          "Download your data first from Settings > Your data. If you did not ask for this, log in and press 'Take back the request'.")
                messages.success(request, "Request sent. FeeNest will delete the data within 7 working days. Download your data before that.")
                return redirect("college_data", c.slug)
    return render(request, "college_data.html", {"tab": "settings", "error": error, "counts": {
        "Students": c.students.count(), "Fees": c.fees.count(), "Payments": c.payments.exclude(status=Payment.CREATED).count(),
        "Refunds": c.refunds.count(), "Logins": c.users.count()}})


def csrf_failure(request, reason=""):
    """Friendly page when a form's security token is old (e.g. after logging in in another tab)."""
    from django.utils.http import url_has_allowed_host_and_scheme
    again = request.path if url_has_allowed_host_and_scheme(request.path, allowed_hosts=None) else "/"
    return render(request, "csrf_failure.html", {"again": again}, status=403)


# ---------- scholarships / fee reimbursement ----------
SCHOLARSHIP_COLUMNS = ["reg_no", "scheme", "year", "fee", "sanctioned", "received", "status", "reference", "note"]


def _scholarship_totals(qs):
    from .models import Scholarship
    live = qs.filter(status__in=[Scholarship.SANCTIONED, Scholarship.PART, Scholarship.RECEIVED])
    t = live.aggregate(s=Sum("amount"), r=Sum("received"))
    return {"sanctioned": t["s"] or 0, "received": t["r"] or 0, "to_get": (t["s"] or 0) - (t["r"] or 0),
            "applied": qs.filter(status=Scholarship.APPLIED).count(), "students": live.values("student").distinct().count()}


@area(*OFFICE)
def scholarships(request):
    from .models import Scholarship
    c = request.college
    qs = c.scholarships.select_related("student", "student__course", "fee")
    status, scheme, q = request.GET.get("status", ""), request.GET.get("scheme", "").strip()[:60], request.GET.get("q", "").strip()[:40]
    if status in dict(Scholarship.STATUS):
        qs = qs.filter(status=status)
    if scheme:
        qs = qs.filter(scheme=scheme)
    if q:
        qs = qs.filter(Q(student__reg_no__icontains=q) | Q(student__name__icontains=q) | Q(reference__icontains=q))
    if request.GET.get("format") == "csv":
        return csv_file("scholarships.csv", SCHOLARSHIP_COLUMNS + ["name", "still_to_get"],
                        [[x.student.reg_no, x.scheme, x.year, x.fee.name if x.fee else "", x.amount, x.received, x.status, x.reference, x.note,
                          x.student.name, x.to_get] for x in qs])
    live = Q(status__in=[Scholarship.SANCTIONED, Scholarship.PART, Scholarship.RECEIVED])
    schemes = (c.scholarships.values("scheme").annotate(n=Count("id"), s=Sum("amount", filter=live), r=Sum("received", filter=live)).order_by("scheme"))
    return render(request, "scholarships.html", {"tab": "scholarships", "page": paged(request, qs), "t": _scholarship_totals(qs),
                                                 "schemes": schemes, "statuses": Scholarship.STATUS, "status": status, "scheme": scheme, "q": q})


@area(User.ADMIN)
def scholarship_edit(request, pk=None):
    from .forms import ScholarshipForm
    c = request.college
    sch = get_object_or_404(c.scholarships.select_related("student"), pk=pk) if pk else None
    student = sch.student if sch else get_object_or_404(c.students, pk=request.GET.get("student") or 0)
    form = ScholarshipForm(request.POST or None, instance=sch, college=c,
                           initial={} if sch else {"year": f"{timezone.localdate().year}-{str(timezone.localdate().year + 1)[2:]}"})
    if request.method == "POST" and request.POST.get("delete") and sch:
        sch.delete()
        sv.allocate_scholarships(student)
        audit.log(request, "scholarship_deleted", f"Scholarship {sch.scheme} of {student.reg_no} deleted")
        messages.success(request, "Scholarship deleted. The student's fees are back to normal.")
        return redirect("student", c.slug, student.pk)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            x = form.save(commit=False)
            x.student, x.status = student, form.cleaned_data["status"]
            x.save()
            left = sv.allocate_scholarships(student)
        audit.log(request, "scholarship_saved", f"Scholarship {x.scheme} of {student.reg_no}: Rs. {x.amount} sanctioned, Rs. {x.received} received, {x.status}")
        if left.get(x.pk):
            messages.info(request, f"₹{left[x.pk]:,.0f} of this scholarship could not be used, because those fees are already paid. "
                                   "When the scheme pays, give that money back to the student and record it as a refund.")
        messages.success(request, "Scholarship saved. The student now pays only their own share.")
        return redirect("student", c.slug, student.pk)
    return render(request, "scholarship_form.html", {"tab": "scholarships", "form": form, "s": student, "sch": sch})


@area(User.ADMIN)
def import_scholarships(request):
    from .forms import ScholarshipForm
    from .models import Scholarship
    c, errors, done = request.college, [], None
    if request.GET.get("sample"):
        return csv_file("scholarships-sample.csv", SCHOLARSHIP_COLUMNS,
                        [["25001", "Fee reimbursement", "2026-27", "Tuition fee", "35000", "0", "sanctioned", "SCH12345", ""]])
    f = request.FILES.get("file")
    if request.method == "POST" and (not f or f.size > 2_000_000):
        errors.append("Choose a CSV file smaller than 2 MB.")
    elif request.method == "POST":
        students = {s.reg_no: s for s in c.students.all()}
        fees = {x.name.lower(): x.pk for x in c.fees.all()}
        statuses = {k: k for k, _ in Scholarship.STATUS} | {v.lower(): k for k, v in Scholarship.STATUS}
        done, touched = 0, set()
        for i, row in enumerate(csv.DictReader(io.StringIO(f.read().decode("utf-8-sig", "replace"))), 2):
            row = {k.strip().lower().replace(" ", "_"): (v or "").strip() for k, v in row.items() if isinstance(k, str) and not isinstance(v, list)}
            if not any(row.values()):
                continue
            s = students.get(row.get("reg_no", "").upper())
            if not s:
                errors.append(f"Line {i}: no student with registration number \"{row.get('reg_no', '')}\".")
                continue
            fee = fees.get(row.get("fee", "").lower()) if row.get("fee") else None
            if row.get("fee") and not fee:
                errors.append(f"Line {i}: fee \"{row['fee']}\" is not in Fees.")
                continue
            old = c.scholarships.filter(student=s, scheme=row.get("scheme", ""), year=row.get("year", "")).first()
            data = {"scheme": row.get("scheme", ""), "year": row.get("year", ""), "fee": fee, "amount": row.get("sanctioned") or "0",
                    "received": row.get("received") or "0", "status": statuses.get(row.get("status", "").lower(), "sanctioned"),
                    "reference": row.get("reference", ""), "note": row.get("note", "")}
            form = ScholarshipForm(data, instance=old, college=c)
            if form.is_valid():
                x = form.save(commit=False)
                x.student, x.status = s, form.cleaned_data["status"]
                x.save()
                touched.add(s.pk)
                done += 1
            else:
                errors.append(f"Line {i}: " + "; ".join(f"{k}: {' '.join(v)}" for k, v in form.errors.items()))
        for s in c.students.filter(pk__in=touched):
            sv.allocate_scholarships(s)
        if done:
            audit.log(request, "scholarships_imported", f"{done} scholarship rows imported")
    return render(request, "scholarships_import.html", {"tab": "scholarships", "errors": errors[:50], "done": done, "columns": SCHOLARSHIP_COLUMNS})


# ---------- Tally export ----------
@area(User.ADMIN, User.STAFF)
def tally_export(request):
    import datetime
    from . import tally
    c, today = request.college, timezone.localdate()
    fy = today.year if today.month >= 4 else today.year - 1
    start, end = _date(request.GET.get("from")) or datetime.date(fy, 4, 1), _date(request.GET.get("to")) or today
    error = ""
    if request.GET.get("go"):
        if start > end or (end - start).days > 400:
            error = "Choose a 'from' date before the 'to' date, at most about one year apart."
        else:
            bank, cash = request.GET.get("bank", "").strip()[:80] or "Bank", request.GET.get("cash", "").strip()[:80] or "Cash"
            if (bank, cash) != (c.tally_bank, c.tally_cash):
                College.objects.filter(pk=c.pk).update(tally_bank=bank, tally_cash=cash)
                c.tally_bank, c.tally_cash = bank, cash
            name = f"feenest-{c.slug}-{start:%Y%m%d}-{end:%Y%m%d}"
            audit.log(request, "tally_export", f"Tally export {start:%d-%m-%Y} to {end:%d-%m-%Y}")
            if request.GET.get("go") == "csv":
                return csv_file(name + ".csv", ["Date", "Type", "Voucher no", "Reg no", "Name", "Debit ledger", "Credit ledger", "Amount", "Paid by", "UTR / ref"],
                                tally.day_book_rows(c, start, end))
            data, _, _ = tally.export_xml(c, start, end, make_ledgers=bool(request.GET.get("ledgers")))
            return HttpResponse(data, content_type="application/xml", headers={"Content-Disposition": f'attachment; filename="{name}.xml"'})
    pays, refunds = tally.vouchers(c, start, end)
    return render(request, "tally.html", {"tab": "payments", "start": start, "end": end, "error": error, "n_pay": len(pays),
                                          "n_ref": len(refunds), "sum_pay": sum(p.total for p in pays), "sum_ref": sum(r.amount for r in refunds)})
