"""FeeNest API for a college's own ERP or app. Each college makes its own keys in Settings > API keys.
Send the key as:  Authorization: Bearer fn_xxxxxxxx...   Docs: /docs/api/"""
import hashlib
import json
import secrets
from functools import wraps

from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt

from . import services as sv
from .models import ApiKey, College, Payment, Student

PER_MINUTE = 120


def new_key(college, name, can_write):
    prefix = secrets.token_hex(4)
    raw = f"fn_{prefix}{secrets.token_urlsafe(30)}"
    ApiKey.objects.create(college=college, name=name, prefix=prefix, key_hash=hashlib.sha256(raw.encode()).hexdigest(), can_write=can_write)
    return raw


def _err(msg, status):
    return JsonResponse({"error": msg}, status=status)


def api(write=False):
    def deco(view):
        @csrf_exempt
        @wraps(view)
        def inner(request, *a, **k):
            h = request.headers.get("Authorization", "")
            raw = h[7:].strip() if h.startswith("Bearer ") else ""
            if not raw.startswith("fn_") or len(raw) < 20:
                return _err("Send your API key as: Authorization: Bearer fn_...", 401)
            key = ApiKey.objects.select_related("college").filter(prefix=raw[3:11], active=True).first()
            if not key or not secrets.compare_digest(key.key_hash, hashlib.sha256(raw.encode()).hexdigest()):
                return _err("This API key is not valid.", 401)
            if key.college.status != College.ACTIVE:
                return _err("This college is not active on FeeNest.", 403)
            if write and not key.can_write:
                return _err("This key can only read. Make a key that can add students.", 403)
            slot = f"api:{key.pk}:{int(timezone.now().timestamp() // 60)}"
            cache.add(slot, 0, 70)
            if cache.incr(slot) > PER_MINUTE:
                return _err(f"Too many requests. At most {PER_MINUTE} a minute.", 429)
            if not key.last_used or (timezone.now() - key.last_used).total_seconds() > 300:
                ApiKey.objects.filter(pk=key.pk).update(last_used=timezone.now())
            request.api_key, request.college = key, key.college
            return view(request, *a, **k)
        return inner
    return deco


def _money(x):
    return f"{x:.2f}"


def _student(s, dues=None):
    out = {"reg_no": s.reg_no, "name": s.name, "course": s.course.name, "year": s.year, "section": s.section, "phone": s.phone,
           "email": s.email, "parent_name": s.parent_name, "parent_phone": s.parent_phone, "hostel": s.hostel, "bus": s.bus,
           "active": s.active, "language": s.language}
    if dues is not None:
        today = timezone.localdate()
        out["dues"] = [{"id": d.pk, "fee": d.label, "amount": _money(d.amount), "concession": _money(d.concession), "late_fee": _money(d.fine),
                        "paid": _money(d.paid), "pending": _money(d.pending), "last_date": d.due_date.isoformat(),
                        "overdue": d.pending > 0 and d.due_date < today,
                        "checking": _money(getattr(d, "checking", 0) or 0)} for d in dues]
        out["pending"] = _money(sum(d.pending for d in dues))
    return out


@api()
def students(request):
    if request.method == "POST":
        return add_student(request)
    qs = request.college.students.select_related("course").order_by("reg_no")
    page = max(int(request.GET.get("page", "1")) if request.GET.get("page", "1").isdecimal() else 1, 1)
    rows = list(qs[(page - 1) * 200: page * 200 + 1])
    return JsonResponse({"page": page, "next": page + 1 if len(rows) > 200 else None, "students": [_student(s) for s in rows[:200]]})


@api()
def student(request, reg_no):
    s = request.college.students.select_related("course").filter(reg_no__iexact=reg_no).first()
    if not s:
        return _err("No student with this registration number.", 404)
    from . import paylinks
    out = _student(s, list(sv.with_paid(s.dues.select_related("fee"))))
    out["pay_url"] = request.build_absolute_uri(paylinks.make(s)) if s.active else None
    out["can_pay"] = {"upi": s.college.any_upi, "bank": s.college.any_bank}
    return JsonResponse(out)


@api(write=True)
def add_student(request):
    """Add a student, or change one with the same registration number. Their fees are added like in the office."""
    from . import audit
    from .forms import StudentForm
    try:
        data = json.loads(request.body.decode() or "{}")
    except ValueError:
        return _err("Send JSON.", 400)
    if not isinstance(data, dict):
        return _err("Send one student as a JSON object.", 400)
    c = request.college
    course = c.courses.filter(name__iexact=str(data.get("course", "")).strip()).first()
    if not course:
        return _err("course must be the exact name of one of your courses.", 400)
    old = c.students.filter(reg_no__iexact=str(data.get("reg_no", "")).strip()).first()
    fields = {f: data.get(f, getattr(old, f, "") if old else "") for f in ("reg_no", "name", "section", "phone", "email", "parent_name", "parent_phone")}
    fields.update(course=course.pk, year=data.get("year", old.year if old else 1), language=data.get("language", old.language if old else "en"))
    for b in ("hostel", "bus", "whatsapp_ok"):
        if data.get(b, getattr(old, b, False) if old else False):
            fields[b] = "on"
    if data.get("active", old.active if old else True):
        fields["active"] = "on"
    form = StudentForm(fields, instance=old, college=c)
    if not form.is_valid():
        return _err({k: [str(e) for e in v] for k, v in form.errors.items()}, 400)
    if not old and sv.room_left(c) <= 0:
        return _err(f"Your plan allows {c.plan.max_students} students.", 403)
    s = form.save()
    sv.sync_student(s)
    audit.log(None, "api_student", f"API key {request.api_key.name}: student {s.reg_no} {'changed' if old else 'added'}", college=c)
    return JsonResponse(_student(s, list(sv.with_paid(s.dues.select_related("fee")))), status=200 if old else 201)


@api()
def payments(request):
    """Paid (and cancelled) payments, newest last, since a time: ?since=2026-12-01T00:00:00+05:30"""
    qs = request.college.payments.filter(status__in=[Payment.PAID, Payment.CANCELLED]).select_related("student").prefetch_related("lines__due__fee").order_by("paid_at", "pk")
    since = parse_datetime(request.GET.get("since", "") or "")
    if request.GET.get("since") and not since:
        return _err("since must be a date and time like 2026-12-01T00:00:00+05:30", 400)
    if since:
        qs = qs.filter(paid_at__gt=since)
    rows = list(qs[:501])
    return JsonResponse({"more": len(rows) > 500, "payments": [{
        "receipt_no": p.receipt_no, "status": p.status, "reg_no": p.student.reg_no, "amount": _money(p.total), "method": p.method,
        "utr": p.utr, "paid_at": p.paid_at.isoformat() if p.paid_at else None,
        "lines": [{"fee": l.due.label, "amount": _money(l.amount)} for l in p.lines.all()]} for p in rows[:500]]})


# ---- Pay inside the college's own ERP ----------------------------------------------------------
# The ERP shows the UPI QR / bank details itself and sends the UTR back. Money goes straight to the
# college's own UPI or bank account; FeeNest only records it and the office checks it as usual.

def _payee_info(p):
    a = sv.payee(p)
    if p.method == Payment.BANK:
        return {"account_name": a.bank_account_name, "account_no": a.bank_account_no, "ifsc": a.bank_ifsc, "bank": a.bank_name}
    return {"upi_id": a.upi_id, "upi_name": a.upi_name or p.college.name}


def _payment(p, with_qr=False):
    out = {"id": str(p.token), "status": p.status, "status_text": p.get_status_display(), "method": p.method,
           "total": _money(p.total), "receipt_no": p.receipt_no or None, "utr": p.utr or None, "note": sv.note(p),
           "reason": p.note if p.status == Payment.FAILED else "", "created_at": p.created_at.isoformat(),
           "lines": [{"fee": l.due.label, "amount": _money(l.amount)} for l in p.lines.all()]}
    if p.status == Payment.CREATED:
        out["pay_to"] = _payee_info(p)
        if p.method == Payment.UPI:
            out["upi_link"] = sv.upi_link(p)
            if with_qr:
                import segno
                out["qr_svg"] = segno.make(out["upi_link"], error="m").svg_inline(scale=6, border=2, dark="#16211f")
    return out


def _find_student(request, reg_no):
    return request.college.students.select_related("course", "college").filter(reg_no__iexact=reg_no, active=True).first()


@api(write=True)
def start_pay(request, reg_no):
    """Body: {"method": "upi" | "bank", "dues": {"<due id>": "<amount>", ...}}  -> a payment with the QR / bank details."""
    from decimal import Decimal, InvalidOperation
    if request.method != "POST":
        return _err("Use POST.", 405)
    s = _find_student(request, reg_no)
    if not s:
        return _err("No active student with this registration number.", 404)
    try:
        data = json.loads(request.body.decode() or "{}")
        wanted = {int(k): Decimal(str(v)).quantize(Decimal("0.01")) for k, v in (data.get("dues") or {}).items()}
    except (ValueError, TypeError, InvalidOperation, AttributeError):
        return _err("dues must be {due id: amount in rupees}.", 400)
    method = Payment.BANK if data.get("method") == "bank" else Payment.UPI
    accs = {d.fee.account for d in s.dues.filter(pk__in=list(wanted)).select_related("fee__account")}
    if len(accs) == 1:
        a = accs.pop() or s.college
        if (method == Payment.UPI and not a.upi_id) or (method == Payment.BANK and not a.bank_ready):
            return _err("This way of paying is not set up for these fees yet. Choose another, or pay at the college office.", 400)
    try:
        s.payments.filter(status=Payment.CREATED).update(status=Payment.FAILED, note="Replaced by a newer payment")
        p = sv.start_payment(s, wanted, method)
    except sv.PayError as e:
        return _err(str(e), 400)
    return JsonResponse(_payment(Payment.objects.prefetch_related("lines__due__fee").get(pk=p.pk), with_qr=True), status=201)


def _student_payment(request, reg_no, pid):
    import uuid
    try:
        uuid.UUID(str(pid))
    except ValueError:
        return None
    return request.college.payments.select_related("student", "college", "account").prefetch_related("lines__due__fee") \
        .filter(token=pid, student__reg_no__iexact=reg_no).first()


@api(write=True)
def payment_detail(request, reg_no, pid):
    """GET: status of one payment.  POST {"utr": "..."}: the student says it is paid; the office checks it.
    POST {"cancel": true}: drop an unpaid payment."""
    p = _student_payment(request, reg_no, pid)
    if not p:
        return _err("No such payment for this student.", 404)
    if request.method == "POST":
        try:
            data = json.loads(request.body.decode() or "{}")
        except ValueError:
            return _err("Send JSON.", 400)
        if data.get("cancel"):
            Payment.objects.filter(pk=p.pk, status=Payment.CREATED).update(status=Payment.FAILED, note="Cancelled by the student")
        else:
            utr = str(data.get("utr", "")).replace(" ", "").replace("-", "").strip().upper()
            if p.method == Payment.BANK and not (6 <= len(utr) <= 22 and utr.isalnum() and utr.isascii()):
                return _err("Enter the UTR or reference number your bank showed (6 to 22 letters and numbers).", 400)
            if p.method == Payment.UPI and not (len(utr) == 12 and utr.isdigit()):
                return _err("Enter the 12-digit UTR (UPI reference number) from your UPI app.", 400)
            try:
                sv.submit_utr(p, utr)
            except sv.PayError as e:
                return _err(str(e), 400)
        p = _student_payment(request, reg_no, pid)
    return JsonResponse(_payment(p, with_qr=p.status == Payment.CREATED))


@api()
def student_payments(request, reg_no):
    s = _find_student(request, reg_no)
    if not s:
        return _err("No active student with this registration number.", 404)
    rows = s.payments.exclude(status=Payment.CREATED).prefetch_related("lines__due__fee").order_by("-created_at")[:30]
    return JsonResponse({"payments": [_payment(p) for p in rows]})


@api()
def payment_receipt(request, reg_no, pid):
    from django.http import HttpResponse
    from .receipt import receipt_pdf
    p = _student_payment(request, reg_no, pid)
    if not p or p.status not in (Payment.PAID, Payment.CANCELLED):
        return _err("The receipt is ready after the college confirms the payment.", 404)
    return HttpResponse(receipt_pdf(p), content_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{p.receipt_no}.pdf"'})


@api()
def waiting_payments(request):
    """Payments students say are done (UTR given), waiting for the office to find the money in the bank."""
    rows = request.college.payments.filter(status=Payment.SUBMITTED).select_related("student", "college", "account") \
        .prefetch_related("lines__due__fee").order_by("submitted_at")[:200]
    out = []
    for p in rows:
        x = _payment(p)
        x.update(reg_no=p.student.reg_no, name=p.student.name, submitted_at=p.submitted_at.isoformat() if p.submitted_at else None)
        out.append(x)
    return JsonResponse({"payments": out})


@api(write=True)
def check_payment(request, pid):
    """POST {"action": "confirm"} when the money is in the bank (gives the receipt), or {"action": "reject", "reason": "..."}."""
    import uuid
    from . import audit
    if request.method != "POST":
        return _err("Use POST.", 405)
    try:
        uuid.UUID(str(pid))
        data = json.loads(request.body.decode() or "{}")
    except ValueError:
        return _err("Send JSON.", 400)
    p = request.college.payments.select_related("student").filter(token=pid).first()
    if not p:
        return _err("No such payment.", 404)
    who = str(data.get("by", ""))[:60]
    try:
        if data.get("action") == "confirm":
            sv.confirm_upi(p)
            audit.log(None, "api_payment_confirmed", f"API key {request.api_key.name}: {p.student.reg_no} UTR {p.utr} confirmed by {who}", college=request.college)
        elif data.get("action") == "reject":
            reason = str(data.get("reason", "")).strip()[:200] or "Payment not found in the college bank account"
            sv.reject_upi(p, reason)
            audit.log(None, "api_payment_rejected", f"API key {request.api_key.name}: {p.student.reg_no} UTR {p.utr} rejected by {who}: {reason}", college=request.college)
        else:
            return _err('action must be "confirm" or "reject".', 400)
    except sv.PayError as e:
        return _err(str(e), 400)
    p = request.college.payments.select_related("student", "college", "account").prefetch_related("lines__due__fee").get(pk=p.pk)
    return JsonResponse(_payment(p))
