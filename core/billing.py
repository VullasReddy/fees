"""Plan bills: what each college pays FeeNest for the software. Colleges pay by UPI to FeeNest's own account."""
import datetime
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from urllib.parse import quote

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from . import mail
from .models import College, Invoice
from .services import PayError


def month_start(d=None):
    d = d or timezone.localdate()
    return d.replace(day=1)


def _fy(d):
    """Indian financial year label, April to March: 2026-27."""
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[2:]}"


def _next_number(period):
    fy = _fy(period)
    prefix = f"FN/{fy}/"
    last = Invoice.objects.filter(number__startswith=prefix).aggregate(m=Max("number"))["m"]
    n = int(last.rsplit("/", 1)[1]) + 1 if last else 1
    return f"{prefix}{n:04d}"


def make_bill(college, period=None):
    """One bill per college per month. Returns the bill, or None for a free plan."""
    period = month_start(period)
    old = Invoice.objects.filter(college=college, period=period).first()
    if old:
        return old
    amount = Decimal(college.plan.price_month)
    wa_count = whatsapp_used(college, _prev_month(period))
    wa_amount = (Decimal(settings.WHATSAPP_PRICE) * wa_count).quantize(Decimal("0.01"), ROUND_HALF_UP)
    if amount + wa_amount <= 0:
        return None
    gst = ((amount + wa_amount) * settings.GST_PERCENT / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    for _ in range(5):  # two runs at once may pick the same number; try the next one
        try:
            with transaction.atomic():
                inv = Invoice.objects.create(college=college, number=_next_number(period), period=period, plan_name=college.plan.name,
                                             amount=amount, gst=gst, total=amount + wa_amount + gst,
                                             whatsapp_count=wa_count, whatsapp_amount=wa_amount, due_date=period + datetime.timedelta(days=settings.BILL_DUE_DAYS - 1))
            break
        except IntegrityError:
            old = Invoice.objects.filter(college=college, period=period).first()
            if old:
                return old
    else:
        raise PayError("Could not make the bill. Try again.")
    mail.send(college.email, f"FeeNest bill {inv.number} for {period:%B %Y}",
              f"Dear {college.name},\n\nYour FeeNest bill for {period:%B %Y} ({inv.plan_name} plan) is ready.\n\n"
              f"Amount: Rs. {inv.total:,.2f}\nPay by: {inv.due_date:%d %b %Y}\n\n"
              f"Log in to see and pay it: {mail.link(f'/c/{college.slug}/admin/billing/')}\n\n{settings.FEENEST_NAME}",
              attach=(f"{inv.number.replace('/', '-')}.pdf", bill_pdf(inv), "application/pdf"))
    return inv


def _prev_month(period):
    return (period - datetime.timedelta(days=1)).replace(day=1)


def whatsapp_used(college, month):
    """WhatsApp messages Meta accepted for this college in that month (one message can cover several fees)."""
    from .models import Reminder
    end = (month + datetime.timedelta(days=32)).replace(day=1)
    return (Reminder.objects.filter(college=college, channel=Reminder.WHATSAPP, sent_at__date__gte=month, sent_at__date__lt=end)
            .exclude(message_id="").exclude(status="failed").values("message_id").distinct().count())


def make_month(period=None):
    made = []
    for c in College.objects.filter(status=College.ACTIVE).select_related("plan"):
        if not Invoice.objects.filter(college=c, period=month_start(period)).exists():
            inv = make_bill(c, period)
            if inv:
                made.append(inv)
    return made


def overdue(college):
    return college.invoices.filter(status__in=[Invoice.DUE, Invoice.SUBMITTED], due_date__lt=timezone.localdate())


def upi_link(inv):
    note = f"{inv.number} {inv.college.slug}"[:50]
    return (f"upi://pay?pa={quote(settings.FEENEST_UPI_ID, safe='@.')}&pn={quote(settings.FEENEST_UPI_NAME)}"
            f"&am={inv.total:.2f}&cu=INR&tn={quote(note)}")


def submit_utr(inv, utr):
    with transaction.atomic():
        inv = Invoice.objects.select_for_update().get(pk=inv.pk)
        if inv.status != Invoice.DUE:
            raise PayError("This bill was already sent for checking.")
        if Invoice.objects.filter(utr=utr).exists():
            raise PayError("This UTR was already used for another bill.")
        inv.utr, inv.status, inv.submitted_at, inv.note = utr, Invoice.SUBMITTED, timezone.now(), ""
        inv.save(update_fields=["utr", "status", "submitted_at", "note"])
    return inv


def mark_paid(inv, reference=""):
    with transaction.atomic():
        inv = Invoice.objects.select_for_update().get(pk=inv.pk)
        if inv.status == Invoice.PAID:
            return inv
        if inv.status == Invoice.CANCELLED:
            raise PayError("This bill was cancelled.")
        inv.status, inv.paid_at = Invoice.PAID, timezone.now()
        inv.reference = reference[:60] or (f"UTR {inv.utr}" if inv.utr else "")
        inv.save(update_fields=["status", "paid_at", "reference"])
    return inv


def reject(inv, reason):
    n = Invoice.objects.filter(pk=inv.pk, status=Invoice.SUBMITTED).update(status=Invoice.DUE, utr="", submitted_at=None, note=reason[:200])
    if not n:
        raise PayError("Only bills waiting for checking can be sent back.")


def bill_pdf(inv):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    c, buf = inv.college, BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    pdf.setFillColor(colors.HexColor("#14594f"))
    pdf.rect(0, h - 30 * mm, w, 30 * mm, fill=1, stroke=0)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(15 * mm, h - 15 * mm, settings.FEENEST_NAME[:40])
    pdf.setFont("Helvetica", 9)
    pdf.drawString(15 * mm, h - 22 * mm, (settings.FEENEST_ADDRESS or "College fee software")[:100])
    if settings.FEENEST_GSTIN:
        pdf.drawRightString(w - 15 * mm, h - 22 * mm, f"GSTIN {settings.FEENEST_GSTIN}")
    pdf.setFillColor(colors.black)
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(15 * mm, h - 45 * mm, "TAX INVOICE" if settings.FEENEST_GSTIN else "BILL")
    y = h - 58 * mm
    rows = [("Bill number", inv.number), ("Date", f"{inv.created_at:%d %b %Y}"), ("Pay by", f"{inv.due_date:%d %b %Y}"),
            ("Billed to", c.legal_name or c.name), ("Address", f"{c.address} {c.city} {c.state} {c.pincode}".strip()[:90])]
    if c.gstin:
        rows.append(("College GSTIN", c.gstin))
    rows += [("", ""), (f"FeeNest software, {inv.plan_name} plan, {inv.period:%B %Y}", f"Rs. {inv.amount:,.2f}")]
    if inv.whatsapp_count:
        rows.append((f"WhatsApp reminders, {inv.whatsapp_count} messages in {_prev_month(inv.period):%B %Y}", f"Rs. {inv.whatsapp_amount:,.2f}"))
    if inv.gst:
        rows.append((f"GST {settings.GST_PERCENT}%", f"Rs. {inv.gst:,.2f}"))
    rows.append(("Total", f"Rs. {inv.total:,.2f}"))
    status = {"paid": f"PAID on {inv.paid_at:%d %b %Y}" if inv.paid_at else "PAID", "cancelled": "CANCELLED"}.get(inv.status, "")
    for label, value in rows:
        bold = label == "Total"
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", 10)
        pdf.drawString(15 * mm, y, label[:70])
        pdf.drawRightString(w - 15 * mm, y, str(value)[:60])
        if label:
            pdf.setStrokeColor(colors.HexColor("#dddddd"))
            pdf.line(15 * mm, y - 3 * mm, w - 15 * mm, y - 3 * mm)
        y -= 9 * mm
    if status:
        pdf.setFont("Helvetica-Bold", 16)
        pdf.setFillColor(colors.HexColor("#1d7a4a" if inv.status == "paid" else "#b3261e"))
        pdf.drawString(15 * mm, y - 6 * mm, status)
    pdf.setFillColor(colors.HexColor("#555555"))
    pdf.setFont("Helvetica", 8)
    if settings.FEENEST_UPI_ID and inv.status != "paid":
        pdf.drawString(15 * mm, 22 * mm, f"Pay by UPI to {settings.FEENEST_UPI_ID} with the note {inv.number}.")
    pdf.drawString(15 * mm, 15 * mm, "Computer-generated bill. Student fees are not part of this bill; they go straight to the college.")
    pdf.save()
    return buf.getvalue()
