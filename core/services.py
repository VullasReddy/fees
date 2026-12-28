"""Money rules. Every function takes objects that already belong to one college."""
import calendar
from collections import defaultdict
from decimal import ROUND_DOWN, Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import College, Due, Fee, Payment, PaymentLine, Student, User

ZERO = Decimal("0")
MONEY = DecimalField(max_digits=12, decimal_places=2)


class PayError(Exception):
    pass


def _sum_lines(status):
    return Subquery(PaymentLine.objects.filter(due=OuterRef("pk"), payment__status=status).order_by().values("due")
                    .annotate(s=Sum("amount")).values("s"), output_field=MONEY)


def with_paid(dues):
    """paid = confirmed. checking = UPI payments the student says are done, waiting for the college to check."""
    return dues.annotate(paid=Coalesce(_sum_lines(Payment.PAID), Value(ZERO), output_field=MONEY),
                         checking=Coalesce(_sum_lines(Payment.SUBMITTED), Value(ZERO), output_field=MONEY)).annotate(
        pending=F("amount") - F("concession") - F("govt") + F("fine") - F("paid"))


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    return d.replace(year=y, month=m + 1, day=min(d.day, calendar.monthrange(y, m + 1)[1]))


def make_dues(fee, students):
    """Split the fee into monthly instalments. Rounding goes into the last one, so parts always add up."""
    n = fee.instalments
    part = (fee.amount / n).quantize(Decimal("1"), rounding=ROUND_DOWN) if n > 1 else fee.amount
    rows = [Due(college=fee.college, student=s, fee=fee, part=i + 1, due_date=add_months(fee.first_due, i),
                amount=part if i < n - 1 else fee.amount - part * (n - 1))
            for s in students if fee.applies(s) for i in range(n)]
    Due.objects.bulk_create(rows, ignore_conflicts=True)
    from .models import Scholarship  # a new fee may be one a sanctioned scholarship pays for
    for st in Student.objects.filter(pk__in=Scholarship.objects.filter(student__in=[s.pk for s in students]).values("student_id")):
        allocate_scholarships(st)
    return len(rows)


def sync_student(student):
    """After adding or editing a student: add missing dues. If they left the hostel or bus, drop future unpaid dues of it.
    Dues from earlier years always stay, so promoting a student never wipes out old pending fees."""
    if not student.active:
        return
    for fee in student.college.fees.all():
        if fee.applies(student):
            if not student.dues.filter(fee=fee).exists():
                make_dues(fee, [student])
        elif fee.applies_to != fee.ALL and not getattr(student, fee.applies_to):
            student.dues.filter(fee=fee, due_date__gte=timezone.localdate(), lines=None).delete()


def due_rows(dues, *fields):
    """Each due as a dict with net (amount - concession - scholarship + late fee) and paid (confirmed payments), plus the asked fields.
    Two plain queries, so totals stay fast with thousands of students on any database."""
    paid = dict(PaymentLine.objects.filter(due__in=dues.order_by().values("pk"), payment__status=Payment.PAID).order_by()
                .values("due").annotate(s=Sum("amount")).values_list("due", "s"))
    out = []
    for r in dues.order_by().values("pk", "amount", "concession", "govt", "fine", "due_date", "student_id", *fields):
        r["net"] = r["amount"] - r["concession"] - r["govt"] + r["fine"]
        r["paid"] = paid.get(r["pk"], ZERO)
        out.append(r)
    return out


def summary(dues=None, rows=None):
    """Totals for a set of dues."""
    today = timezone.localdate()
    rows = due_rows(dues) if rows is None else rows
    t = {"expected": sum((r["net"] for r in rows), ZERO), "collected": sum((r["paid"] for r in rows), ZERO),
         "overdue": sum((r["net"] - r["paid"] for r in rows if r["due_date"] < today and r["net"] > r["paid"]), ZERO)}
    t["pending"] = t["expected"] - t["collected"]
    t["pct"] = round(t["collected"] * 100 / t["expected"]) if t["expected"] else 0
    return t


def breakdown(dues, field, rows=None):
    rows = due_rows(dues, field) if rows is None else rows
    out = defaultdict(lambda: {"expected": ZERO, "collected": ZERO, "students": set()})
    for r in rows:
        g = out[r[field]]
        g["expected"] += r["net"]
        g["collected"] += r["paid"]
        g["students"].add(r["student_id"])
    return [{"name": k, "expected": g["expected"], "collected": g["collected"], "pending": g["expected"] - g["collected"],
             "students": len(g["students"]), "pct": round(g["collected"] * 100 / g["expected"]) if g["expected"] else 0}
            for k, g in sorted(out.items(), key=lambda x: str(x[0]))]


def start_payment(student, wanted, method, user=None, reference="", part_ok=True):
    """wanted: {due id: amount}. Only this student's own dues are looked at."""
    dues = {d.pk: d for d in with_paid(student.dues.select_related("fee"))}
    lines = []
    for pk, amt in wanted.items():
        d = dues.get(pk)
        open_ = (d.pending - d.checking) if d else 0
        if not d or open_ <= 0:
            raise PayError("One of the selected fees is already paid or waiting for the college to check a payment.")
        low = min(Decimal(settings.MIN_PART_PAYMENT), open_) if part_ok else Decimal("1")
        if amt < low or amt > open_:
            raise PayError(f"{d.label}: enter between ₹{low:,.0f} and ₹{open_:,.0f}.")
        lines.append((d, amt))
    if not lines:
        raise PayError("Select at least one fee.")
    accounts = {d.fee.account_id for d, _ in lines}
    if len(accounts) > 1:
        raise PayError("These fees go to different bank accounts of the college. Pay them one account at a time: "
                       + "; ".join(sorted({d.fee.account.name if d.fee.account_id else "main account" for d, _ in lines})) + ".")
    with transaction.atomic():
        p = Payment.objects.create(college=student.college, student=student, total=sum(a for _, a in lines), method=method,
                                   recorded_by=user, reference=reference, account_id=accounts.pop())
        PaymentLine.objects.bulk_create([PaymentLine(payment=p, due=d, amount=a) for d, a in lines])
    return p


def mark_paid(payment_id, reference="", allow_over=False):
    """Give a receipt exactly once. Counter payments may never go over what is pending.
    Online money is already taken, so it is recorded anyway and flagged for a refund."""
    with transaction.atomic():
        college = College.objects.select_for_update().get(payments=payment_id)  # one receipt at a time per college
        p = Payment.objects.select_for_update().get(pk=payment_id)
        if p.status == Payment.PAID:
            return p
        lines = list(p.lines.all())
        pending = dict(with_paid(Due.objects.filter(pk__in=[l.due_id for l in lines])).values_list("pk", "pending"))
        over = any(l.amount > pending[l.due_id] for l in lines)
        if over and not allow_over:
            raise PayError("This fee was paid in the meantime. Nothing was recorded.")
        college.receipt_count += 1
        college.save(update_fields=["receipt_count"])
        p.status, p.paid_at = Payment.PAID, timezone.now()
        p.receipt_no = f"{college.short_name.upper()}-{p.paid_at:%Y}-{college.receipt_count:05d}"
        p.reference = reference or p.reference
        if over:
            p.needs_review, p.note = True, "More than the pending amount was paid. Return the extra to the student."
        p.save()
        pk = p.pk
        transaction.on_commit(lambda: _receipt_email(pk))
        return p


def _receipt_email(pk):
    from .mail import receipt_email
    receipt_email(pk)


def temp_password():
    from django.utils.crypto import get_random_string
    return get_random_string(10, "abcdefghjkmnpqrstuvwxyz23456789")


def give_login(student):
    """New temporary password. The student must choose their own at the first login."""
    pw = temp_password()
    name = User.make_username(student.college, student.reg_no)
    other = User.objects.filter(username=name).exclude(role=User.STUDENT).first()
    if other and other.pk != student.user_id:
        raise PayError(f"The login ID {student.reg_no} is already used by a staff member. Change the staff login ID first.")
    with transaction.atomic():
        u = student.user or User(username=name)
        u.role, u.college, u.first_name, u.must_change_password, u.is_active = User.STUDENT, student.college, student.name[:150], True, True
        u.set_password(pw)
        u.save()
        if student.user_id != u.pk:
            student.user = u
            student.save()
    return pw


def room_left(college):
    return college.plan.max_students - Student.objects.filter(college=college, active=True).count()






def payee(p):
    """Where this payment's money goes: a fee head's own account, or the college's main account."""
    return p.account if p.account_id else p.college


def upi_link(p):
    """Standard UPI deep link: opens any UPI app with the right account, amount and note already filled."""
    from urllib.parse import quote
    a = payee(p)
    return (f"upi://pay?pa={quote(a.upi_id, safe='@.')}&pn={quote(a.upi_name or p.college.name)}&am={p.total:.2f}&cu=INR"
            f"&tn={quote(note(p))}")


def note(p):
    return f"FN{p.pk} {p.student.reg_no}"[:50]


def submit_utr(p, utr):
    """The student says the UPI payment is done. The college still has to check it in its bank."""
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=p.pk)
        if p.status != Payment.CREATED:
            raise PayError("This payment was already sent for checking.")
        from .models import CollectionPayment
        if Payment.objects.filter(college_id=p.college_id, utr=utr).exists() or \
                CollectionPayment.objects.filter(college_id=p.college_id, utr=utr).exists():
            raise PayError("This UTR was already used for another payment. Check the number in your UPI or bank app.")
        p.utr, p.status, p.submitted_at = utr, Payment.SUBMITTED, timezone.now()
        p.save(update_fields=["utr", "status", "submitted_at"])
    return p


def confirm_upi(p, user=None):
    """The college found the money in its bank. Give the receipt."""
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=p.pk)
        if p.status == Payment.PAID:
            return p
        if p.status != Payment.SUBMITTED:
            raise PayError("Only payments waiting for checking can be confirmed.")
        p.recorded_by = user
        p.save(update_fields=["recorded_by"])
        return mark_paid(p.pk, f"UTR {p.utr}", allow_over=True)


def reject_upi(p, reason):
    n = Payment.objects.filter(pk=p.pk, status=Payment.SUBMITTED).update(status=Payment.FAILED, needs_review=False, note=reason[:200])
    if not n:
        raise PayError("Only payments waiting for checking can be rejected.")


def _amounts(cells):
    """Numbers in a statement line, like 3333, 3,333.00 or Rs.3333 Cr."""
    import re
    out = set()
    for cell in cells:
        for tok in cell.split():
            m = re.fullmatch(r"(?:rs\.?|inr|₹)?([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?:cr|dr)?", tok.strip().lower())
            if m:
                try:
                    out.add(Decimal(m.group(1).replace(",", "")))
                except ArithmeticError:
                    pass
    return out


def match_statement(college, text, user=None):
    """Read a bank statement (CSV) and confirm every waiting payment whose UTR and the exact amount are on the same line."""
    import csv
    import re
    from .models import CollectionPayment
    waiting = {p.utr: p for p in college.payments.filter(status=Payment.SUBMITTED)}
    waiting.update({p.utr: p for p in college.collection_payments.filter(status=CollectionPayment.SUBMITTED)})
    found = []
    for row in csv.reader(text.splitlines()):
        line = " ".join(row)
        up = line.upper()
        utrs = {u for u in waiting if u in up}  # the UTR may sit inside longer narration text, like NEFT-HDFCN52026...
        if not utrs:
            continue
        amounts = _amounts(row)
        for u in utrs:
            p = waiting[u]
            if (p.amount if isinstance(p, CollectionPayment) else p.total) in amounts:
                if isinstance(p, CollectionPayment):
                    from .collections_svc import confirm
                    confirm(p, user)
                else:
                    confirm_upi(p, user)
                found.append(p)
                del waiting[u]
    return found, list(waiting.values())


# ---------- more time / pay in parts ----------
MAX_EXTRA_DAYS = 90


def check_request(due, kind, new_date=None, parts=None):
    """Returns an error text, or "" if the request makes sense."""
    d = with_paid(Due.objects.filter(pk=due.pk)).get()
    if d.pending <= 0:
        return "This fee is already paid."
    if d.checking:
        return "A payment for this fee is being checked. Wait for it first."
    if kind == "later":
        if not new_date or new_date <= d.due_date:
            return "Choose a date after the present last date."
        if (new_date - d.due_date).days > MAX_EXTRA_DAYS:
            return f"You can ask for at most {MAX_EXTRA_DAYS} more days."
    elif kind == "split":
        if parts not in (2, 3, 4):
            return "Choose 2, 3 or 4 parts."
        if d.paid:
            return "Part of this fee is already paid, so it cannot be split. Ask for more time instead."
        if d.label_extra:
            return "This fee was split already."
    else:
        return "Choose what you need."
    return ""


def approve_request(req, user):
    """Apply an approved request to the due. Old reminders of that due are cleared so they start again."""
    from .models import PlanRequest, Reminder
    with transaction.atomic():
        req = PlanRequest.objects.select_for_update().select_related("due__fee").get(pk=req.pk)
        if req.status != PlanRequest.WAITING:
            raise PayError("This request was already decided.")
        d = Due.objects.select_for_update().select_related("fee").get(pk=req.due_id)
        err = check_request(d, req.kind, req.new_date, req.parts)
        if err:
            raise PayError(err)
        if req.kind == PlanRequest.LATER:
            d.due_date = req.new_date
            d.save(update_fields=["due_date"])
        else:
            n, base_label = req.parts, d.label.removeprefix(d.fee.name).strip()
            share = (d.amount / n).quantize(Decimal("1"), rounding=ROUND_DOWN)
            amounts = [share] * (n - 1) + [d.amount - share * (n - 1)]
            if d.concession > amounts[0]:
                raise PayError("The concession on this fee is bigger than one part. Change the concession first.")
            start = max(d.due_date, timezone.localdate())
            tag = lambda k: (f"{base_label}, part {k} of {n}" if base_label else f"(part {k} of {n})")[:40]
            for k in range(2, n + 1):
                Due.objects.create(college=d.college, student=d.student, fee=d.fee, part=d.part * 100 + k, amount=amounts[k - 1],
                                   due_date=add_months(start, k - 1), label_extra=tag(k))
            d.amount, d.due_date, d.label_extra = amounts[0], start, tag(1)
            d.save(update_fields=["amount", "due_date", "label_extra"])
        Reminder.objects.filter(due=d).delete()
        req.status, req.decided_by, req.decided_at = PlanRequest.APPROVED, user, timezone.now()
        req.save(update_fields=["status", "decided_by", "decided_at"])
    return req


# ---------- late fees ----------
def apply_fines(college=None, today=None):
    """Adds the late fee to dues still pending after the last date (plus grace days). Runs daily.
    The fine only grows (per day) up to its limit, and never comes back once the office waives it.
    A payment waiting for the office check holds the fine where it is."""
    today = today or timezone.localdate()
    fees = Fee.objects.exclude(late_fee=Fee.NO_FINE).filter(late_amount__gt=0)
    if college:
        fees = fees.filter(college=college)
    changed = 0
    for fee in fees.select_related("college"):
        if fee.college.status != "active":
            continue
        dues = with_paid(fee.dues.filter(fine_waived=False, due_date__lt=today, student__active=True)).filter(pending__gt=0, checking=0)
        for d in dues:
            want = fee.fine_for(d.due_date, today)
            if want > d.fine:
                Due.objects.filter(pk=d.pk, fine_waived=False).update(fine=want)
                changed += 1
    return changed


def waive_fine(due):
    Due.objects.filter(pk=due.pk).update(fine=0, fine_waived=True)


# ---------- cancel a confirmed payment ----------
def cancel_payment(p, user, reason):
    """Undo a payment confirmed by mistake. The receipt number stays used and the receipt shows CANCELLED,
    the fees it paid become pending again, and the UTR cannot be used again."""
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise PayError("Write why the payment is cancelled (at least 5 letters).")
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=p.pk)
        if p.status != Payment.PAID:
            raise PayError("Only paid payments can be cancelled.")
        if p.refunds.exists():
            raise PayError("Money from this receipt was refunded, so it cannot be cancelled. The refund record stays.")
        p.status, p.cancelled_at, p.cancelled_by = Payment.CANCELLED, timezone.now(), user
        p.note = f"Cancelled: {reason}"[:200]
        p.save(update_fields=["status", "cancelled_at", "cancelled_by", "note"])
    return p


def refunded(p):
    from .models import Refund
    return Refund.objects.filter(payment=p).aggregate(s=Sum("amount"))["s"] or ZERO


def record_refund(p, amount, method, reference, reason, on, user):
    """Write down money the college already gave back from its own account. The fees stay paid:
    to make them pending again, cancel the receipt instead (only when nothing was refunded)."""
    from .models import College, Refund
    reason, reference = (reason or "").strip(), (reference or "").strip().upper()
    if amount is None or amount <= 0:
        raise PayError("Enter the amount given back.")
    if method not in dict(Refund.METHODS):
        raise PayError("Choose how the money was given back.")
    if method != Refund.CASH and len(reference) < 4:
        raise PayError("Enter the UTR or cheque number of the refund.")
    if len(reason) < 5:
        raise PayError("Write why the money was given back (at least 5 letters).")
    if on is None or on > timezone.localdate():
        raise PayError("Enter the date the money was given back. It cannot be in the future.")
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=p.pk)
        if p.status != Payment.PAID:
            raise PayError("Only a paid receipt can have a refund.")
        if on < timezone.localtime(p.paid_at).date():
            raise PayError("The refund date cannot be before the payment date.")
        left = p.total - refunded(p)
        if amount > left:
            raise PayError(f"At most Rs. {left:,.2f} of this receipt can still be refunded.")
        c = College.objects.select_for_update().get(pk=p.college_id)
        c.refund_count += 1
        c.save(update_fields=["refund_count"])
        return Refund.objects.create(college=c, payment=p, student_id=p.student_id, amount=amount, method=method, reference=reference[:60],
                                     reason=reason[:200], refunded_on=on, recorded_by=user,
                                     refund_no=f"{c.short_name.upper()}-RF-{on:%Y}-{c.refund_count:05d}")


def allocate_scholarships(student):
    """Spread every sanctioned scholarship of the student over their dues (that fee, or all fees), earliest last date first.
    A scholarship only covers fee money that is still unpaid: not late fees, not what was already paid or given as concession.
    Returns {scholarship id: amount that could not be placed}, e.g. when the student had already paid that fee."""
    from .models import Scholarship
    with transaction.atomic():
        Student.objects.select_for_update().filter(pk=student.pk).first()
        dues = list(with_paid(Due.objects.filter(student=student)).order_by("due_date", "fee_id", "part"))
        room = {d.pk: max(min(d.amount - d.concession, d.amount - d.concession + d.fine - d.paid), ZERO) for d in dues}
        want = {d.pk: ZERO for d in dues}
        left_over = {}
        for sch in Scholarship.objects.filter(student=student).order_by("created_at", "id"):
            if not sch.counts:
                continue
            left = sch.amount
            for d in dues:
                if left <= 0:
                    break
                if sch.fee_id and d.fee_id != sch.fee_id:
                    continue
                take = min(left, room[d.pk])
                want[d.pk] += take
                room[d.pk] -= take
                left -= take
            if left > 0:
                left_over[sch.pk] = left
        for d in dues:
            if d.govt != want[d.pk]:
                Due.objects.filter(pk=d.pk).update(govt=want[d.pk])
    return left_over
