"""Every email FeeNest sends: sign-up codes, password links, receipts, fee reminders and plan bills."""
import hashlib
import hmac
import logging
import secrets

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

log = logging.getLogger(__name__)
OTP_MINUTES, OTP_TRIES, OTP_GAP_SECONDS = 10, 5, 60


def send(to, subject, body, attach=None, reply_to=None):
    """Returns True if the email went out (or, with EMAIL_QUEUE on, was queued for the worker).
    A broken mail server never breaks the page."""
    if not to:
        return False
    if settings.EMAIL_QUEUE:
        from .models import QueuedEmail
        QueuedEmail.objects.create(to=to, subject=subject[:200], body=body, reply_to=reply_to or "", next_try=timezone.now(),
                                   attach_name=attach[0][:120] if attach else "", attach_type=attach[2][:60] if attach else "",
                                   attach_data=attach[1] if attach else None)
        return True
    return send_now(to, subject, body, attach, reply_to)


def send_now(to, subject, body, attach=None, reply_to=None):
    msg = EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [to], reply_to=[reply_to] if reply_to else None)
    if attach:
        msg.attach(*attach)
    try:
        msg.send()
        return True
    except Exception:
        log.exception("Email to %s failed", to)
        return False


def link(path):
    return settings.SITE_URL + path


# ---------- sign-up code ----------
def _hash(college, code):
    return hmac.new(settings.SECRET_KEY.encode(), f"{college.pk}:{code}".encode(), hashlib.sha256).hexdigest()


def send_code(college):
    """6-digit code to the college email. Returns an error text, or "" when sent."""
    now = timezone.now()
    if college.otp_sent_at and (now - college.otp_sent_at).total_seconds() < OTP_GAP_SECONDS:
        return "Please wait a minute before asking for a new code."
    code = f"{secrets.randbelow(10**6):06d}"
    college.otp_hash, college.otp_sent_at, college.otp_tries = _hash(college, code), now, 0
    college.save(update_fields=["otp_hash", "otp_sent_at", "otp_tries"])
    ok = send(college.email, f"{code} is your FeeNest code",
              f"Your code to check the email of {college.name} on FeeNest is:\n\n    {code}\n\n"
              f"It works for {OTP_MINUTES} minutes. If you did not sign up on FeeNest, ignore this email.")
    return "" if ok else "The email could not be sent. Check the email address, or try again later."


def check_code(college, code):
    """Returns an error text, or "" when the code is right."""
    from .models import College
    with transaction.atomic():
        c = College.objects.select_for_update().get(pk=college.pk)
        if c.email_verified_at:
            return ""
        if not c.otp_hash or not c.otp_sent_at or (timezone.now() - c.otp_sent_at).total_seconds() > OTP_MINUTES * 60:
            return "The code has expired. Ask for a new code."
        if c.otp_tries >= OTP_TRIES:
            return "Too many wrong codes. Ask for a new code."
        if not hmac.compare_digest(c.otp_hash, _hash(c, (code or "").strip())):
            c.otp_tries += 1
            c.save(update_fields=["otp_tries"])
            return "The code is wrong."
        c.email_verified_at, c.otp_hash = timezone.now(), ""
        c.save(update_fields=["email_verified_at", "otp_hash"])
    return ""


# ---------- receipts ----------
def receipt_email(payment_id):
    """After a payment is confirmed, send the receipt PDF to the student, if the college has their email."""
    from .models import Payment
    from .receipt import receipt_pdf
    p = Payment.objects.select_related("college", "student", "student__course").filter(pk=payment_id, status=Payment.PAID).first()
    if not p or not p.student.email:
        return False
    c = p.college
    return send(p.student.email, f"Fee receipt {p.receipt_no} from {c.name}",
                f"Dear {p.student.name},\n\n{c.name} has received Rs. {p.total:,.2f} from you. The receipt is attached.\n\n"
                f"Receipt number: {p.receipt_no}\n\n{c.name}\n{c.phone}",
                attach=(f"{p.receipt_no}.pdf", receipt_pdf(p), "application/pdf"), reply_to=c.email)


RETRY_MINUTES = (1, 5, 15, 60, 240)


def send_queued(limit=50):
    """Send waiting emails. Failed ones are tried again later, up to 5 times. Returns (sent, failed)."""
    from .models import QueuedEmail
    sent = failed = 0
    now = timezone.now()
    ids = list(QueuedEmail.objects.filter(sent_at=None, next_try__lte=now, tries__lt=len(RETRY_MINUTES)).values_list("pk", flat=True)[:limit])
    for pk in ids:
        with transaction.atomic():
            q = QueuedEmail.objects.select_for_update(skip_locked=True).filter(pk=pk, sent_at=None).first()
            if not q:
                continue
            attach = (q.attach_name, bytes(q.attach_data), q.attach_type) if q.attach_name and q.attach_data is not None else None
            ok = send_now(q.to, q.subject, q.body, attach, q.reply_to or None)
            q.tries += 1
            if ok:
                q.sent_at, q.error, q.attach_data = timezone.now(), "", None  # attachments are not kept after sending
                sent += 1
            else:
                q.error = "Mail server did not accept it"
                q.next_try = timezone.now() + timezone.timedelta(minutes=RETRY_MINUTES[min(q.tries, len(RETRY_MINUTES) - 1)])
                failed += 1
            q.save()
    return sent, failed
