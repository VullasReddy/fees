"""A college's own data: download all of it, or delete it when the college leaves FeeNest.

Delete keeps only what FeeNest needs for its own tax records: the college name, code, registered name,
PAN, GSTIN, address and FeeNest's bills to the college. Everything about students, fees, payments,
logins, bank and UPI details and the uploaded documents is removed.
"""
import csv
import io
import zipfile

from django.db import transaction
from django.utils import timezone

from .models import (AuditLog, College, Due, Payment, PaymentLine, Refund, Student, User)


def _safe(v):
    # A leading = + - @ would run as a formula in Excel
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t"):
        return "'" + v
    return "" if v is None else v


def _t(v):
    return timezone.localtime(v).strftime("%d-%m-%Y %H:%M") if v else ""


def _csv(header, rows):
    out = io.StringIO()
    out.write("\ufeff")
    w = csv.writer(out)
    w.writerow(header)
    for r in rows:
        w.writerow([_safe(x) for x in r])
    return out.getvalue().encode("utf-8")


def export_zip(c):
    """All the college's data as CSV files in one zip. Passwords, keys and uploaded document files are not included."""
    files = {
        "college.csv": _csv(["Name", "Code", "Registered name", "PAN", "GSTIN", "City", "State", "Address", "PIN", "Phone", "Email", "Plan", "Status", "UPI ID", "Bank account ending", "IFSC"],
                            [[c.name, c.slug, c.legal_name, c.pan, c.gstin, c.city, c.state, c.address, c.pincode, c.phone, c.email, c.plan.name, c.get_status_display(),
                              c.upi_id, c.bank_account_no[-4:], c.bank_ifsc]]),
        "courses.csv": _csv(["Course", "Years"], [[x.name, x.years] for x in c.courses.all()]),
        "students.csv": _csv(["Reg no", "Name", "Course", "Year", "Section", "Phone", "Email", "Parent", "Parent phone", "Hostel", "Bus", "WhatsApp agreed", "Language", "Active"],
                             [[s.reg_no, s.name, s.course.name, s.year, s.section, s.phone, s.email, s.parent_name, s.parent_phone, s.hostel, s.bus, s.whatsapp_ok,
                               s.language, s.active] for s in Student.objects.filter(college=c).select_related("course")]),
        "fees.csv": _csv(["Fee", "Amount", "For", "Course", "Year", "Section", "Instalments", "First due date", "Late fee", "Account"],
                         [[f.name, f.amount, f.get_applies_to_display(), f.course.name if f.course else "All", f.year or "All", f.section or "All", f.instalments,
                           f.first_due, f.get_late_fee_display(), f.account.name if f.account else "Main"] for f in c.fees.select_related("course", "account")]),
        "dues.csv": _csv(["Reg no", "Name", "Fee", "Last date", "Amount", "Concession", "Scholarship", "Late fee", "Late fee removed"],
                         [[d.student.reg_no, d.student.name, d.label, d.due_date, d.amount, d.concession, d.govt, d.fine, d.fine_waived]
                          for d in Due.objects.filter(college=c).select_related("student", "fee")]),
        "payments.csv": _csv(["Paid on", "Receipt", "Reg no", "Name", "Amount", "Paid by", "Status", "UTR", "Reference", "Note"],
                             [[_t(p.paid_at), p.receipt_no, p.student.reg_no, p.student.name, p.total, p.get_method_display(), p.get_status_display(), p.utr,
                               p.reference, p.note] for p in Payment.objects.filter(college=c).exclude(status=Payment.CREATED).select_related("student")]),
        "payment_lines.csv": _csv(["Receipt", "Reg no", "Fee", "Amount"],
                                  [[l.payment.receipt_no, l.payment.student.reg_no, l.due.label, l.amount]
                                   for l in PaymentLine.objects.filter(payment__college=c, payment__status__in=[Payment.PAID, Payment.CANCELLED]).select_related("payment__student", "due__fee")]),
        "refunds.csv": _csv(["Refund no", "Date", "Receipt", "Reg no", "Name", "Amount", "Given back by", "UTR / cheque", "Reason"],
                            [[r.refund_no, r.refunded_on, r.payment.receipt_no, r.student.reg_no, r.student.name, r.amount, r.get_method_display(), r.reference, r.reason]
                             for r in Refund.objects.filter(college=c).select_related("payment", "student")]),
        "scholarships.csv": _csv(["Reg no", "Name", "Scheme", "Year", "Fee", "Sanctioned", "Received", "Status", "Reference", "Note"],
                                 [[x.student.reg_no, x.student.name, x.scheme, x.year, x.fee.name if x.fee else "All fees", x.amount, x.received,
                                   x.get_status_display(), x.reference, x.note] for x in c.scholarships.select_related("student", "fee")]),
        "fee_page_payments.csv": _csv(["Paid on", "Receipt", "Fee page", "Name", "Phone", "Email", "Reg no", "Amount", "Status", "UTR"],
                                      [[_t(x.paid_at), x.receipt_no, x.collection.title, x.name, x.phone, x.email, x.reg_no, x.amount, x.get_status_display(), x.utr]
                                       for x in c.collection_payments.exclude(status="created").select_related("collection")]),
        "logins.csv": _csv(["Login", "Name", "Role", "Email", "Last login"],
                           [[u.login_id, u.get_full_name() or u.first_name, u.get_role_display(), u.email, _t(u.last_login)] for u in c.users.exclude(role=User.STUDENT)]),
        "activity_log.csv": _csv(["When", "Who", "Action", "What"], [[_t(a.at), a.who, a.action, a.text] for a in AuditLog.objects.filter(college=c)]),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
        z.writestr("README.txt", f"FeeNest data of {c.name} ({c.slug}), downloaded {timezone.localtime():%d %b %Y %H:%M}.\r\n"
                                 "Open the .csv files in Excel or Google Sheets. Passwords and uploaded document files are not included.\r\n")
    return buf.getvalue()


def erase(c):
    """Delete the college's data for good. Cannot be undone. Returns counts of what was removed."""
    with transaction.atomic():
        c = College.objects.select_for_update().get(pk=c.pk)
        n = {"students": c.students.count(), "payments": c.payments.exclude(status=Payment.CREATED).count(), "logins": c.users.count()}
        Refund.objects.filter(college=c).delete()
        PaymentLine.objects.filter(payment__college=c).delete()
        c.payments.all().delete()
        c.collection_payments.all().delete()
        c.collections.all().delete()
        c.plan_requests.all().delete()
        c.dues.all().delete()
        c.circulars.all().delete()
        c.fees.all().delete()
        c.accounts.all().delete()
        c.students.all().delete()
        c.courses.all().delete()
        c.api_keys.all().delete()
        c.users.all().delete()
        AuditLog.objects.filter(college=c).delete()
        files = [getattr(c, f) for f in ("logo", "pan_doc", "reg_doc", "id_doc") if getattr(c, f)]
        for f in ("logo", "pan_doc", "reg_doc", "id_doc"):
            setattr(c, f, "")
        for f in ("upi_id", "upi_name", "bank_account_name", "bank_account_no", "bank_ifsc", "bank_name", "signatory_name", "signatory_role",
                  "signatory_phone", "id_type", "id_last4", "otp_hash", "affiliation"):
            setattr(c, f, "")
        c.remind_on = c.whatsapp_on = False
        c.status, c.data_deleted_at = College.CLOSED, timezone.now()
        c.save()

        def drop_files():
            for f in files:
                try:
                    f.storage.delete(f.name)
                except OSError:
                    pass
        transaction.on_commit(drop_files)
    return n
