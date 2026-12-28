from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .templatetags.fee import ink


def _page(college, title, rows, footer="Computer-generated receipt. Made with FeeNest.", size=A5):
    c, buf = college, BytesIO()
    pdf = canvas.Canvas(buf, pagesize=size)
    w, h = size
    pdf.setFillColor(colors.HexColor(c.color))
    pdf.rect(0, h - 28 * mm, w, 28 * mm, fill=1, stroke=0)
    x = 12 * mm
    if c.logo:
        try:
            from reportlab.lib.utils import ImageReader
            with c.logo.open("rb") as fh:
                pdf.drawImage(ImageReader(BytesIO(fh.read())), 10 * mm, h - 25 * mm, 22 * mm, 22 * mm, preserveAspectRatio=True, mask="auto")
            x = 36 * mm
        except Exception:
            pass
    pdf.setFillColor(colors.HexColor(ink(c.color)))
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(x, h - 13 * mm, c.name[:44])
    pdf.setFont("Helvetica", 9)
    pdf.drawString(x, h - 20 * mm, f"{c.city}  |  {c.phone}  |  {c.email}"[:80])
    pdf.setFillColor(colors.black)
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(12 * mm, h - 40 * mm, title)
    y = h - 51 * mm
    for label, value in rows:
        if y < 25 * mm:
            pdf.showPage()
            y = h - 20 * mm
        bold = label.startswith("Total")
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", 10 if size == A5 else 9)
        pdf.setFillColor(colors.black if bold else colors.HexColor("#555555"))
        pdf.drawString(12 * mm, y, label[:40 if size == A5 else 70])
        pdf.setFillColor(colors.black)
        pdf.drawRightString(w - 12 * mm, y, str(value)[:40])
        pdf.setStrokeColor(colors.HexColor("#dddddd"))
        pdf.line(12 * mm, y - 3 * mm, w - 12 * mm, y - 3 * mm)
        y -= 9 * mm if size == A5 else 7.5 * mm
    pdf.setFont("Helvetica", 8)
    pdf.setFillColor(colors.HexColor("#555555"))
    pdf.drawString(12 * mm, 12 * mm, footer)
    pdf.save()
    return buf.getvalue()


def receipt_pdf(p):
    s = p.student
    rows = [("Receipt number", p.receipt_no), ("Date", timezone.localtime(p.paid_at).strftime("%d %b %Y, %I:%M %p")),
            ("Student", f"{s.name} ({s.reg_no})"), ("Course and year", f"{s.course.name}, year {s.year}"), ("Paid by", p.get_method_display())]
    if p.reference:
        rows.append(("Reference", p.reference))
    rows += [(l.due.label, f"Rs. {l.amount:,.2f}") for l in p.lines.select_related("due__fee")] + [("Total received", f"Rs. {p.total:,.2f}")]
    for r in p.refunds.all():
        rows.append((f"Refunded {r.refunded_on:%d %b %Y} ({r.refund_no})", f"- Rs. {r.amount:,.2f}"))
    if p.status == "cancelled":
        rows.append(("CANCELLED", f"{timezone.localtime(p.cancelled_at):%d %b %Y}" if p.cancelled_at else ""))
        rows.append((p.note[:40], ""))
        return _page(p.college, "FEE RECEIPT - CANCELLED, NOT VALID", rows)
    return _page(p.college, "FEE RECEIPT", rows)


def collection_receipt_pdf(cp):
    rows = [("Receipt number", cp.receipt_no), ("Date", timezone.localtime(cp.paid_at).strftime("%d %b %Y, %I:%M %p")),
            ("For", cp.collection.title), ("Name", cp.name), ("Phone", cp.phone)]
    if cp.reg_no:
        rows.append(("Registration number", cp.reg_no))
    rows += [("Paid by", "UPI"), ("Reference", f"UTR {cp.utr}" if cp.utr else "-"), ("Total received", f"Rs. {cp.amount:,.2f}")]
    return _page(cp.college, "RECEIPT", rows)


def fy_range(year):
    """Indian financial year that starts in April of `year`."""
    import datetime
    return datetime.date(year, 4, 1), datetime.date(year + 1, 3, 31)


def statement_pdf(student, year):
    """All fees paid in one financial year, on one page, for income tax or a scholarship office."""
    from reportlab.lib.pagesizes import A4
    start, end = fy_range(year)
    pays = student.payments.filter(status="paid", paid_at__date__range=(start, end)).order_by("paid_at").prefetch_related("lines__due__fee")
    rows = [("Student", f"{student.name} ({student.reg_no})"), ("Course and year", f"{student.course.name}, year {student.year}"),
            ("Financial year", f"1 Apr {start.year} to 31 Mar {end.year}"), ("", "")]
    total = 0
    for p in pays:
        for l in p.lines.all():
            rows.append((f"{timezone.localtime(p.paid_at):%d %b %Y}  {p.receipt_no}  {l.due.label}", f"Rs. {l.amount:,.2f}"))
            total += l.amount
    if not pays:
        rows.append(("No fees paid in this year", ""))
    rows.append(("Total paid in the year", f"Rs. {total:,.2f}"))
    back = 0
    for r in student.refunds.filter(refunded_on__range=(start, end)).order_by("refunded_on"):
        rows.append((f"{r.refunded_on:%d %b %Y}  {r.refund_no}  refund", f"- Rs. {r.amount:,.2f}"))
        back += r.amount
    if back:
        rows.append(("Paid after refunds", f"Rs. {total - back:,.2f}"))
    return _page(student.college, "FEE STATEMENT", rows, footer="Computer-generated statement of fees paid. Made with FeeNest.", size=A4)


def refund_pdf(r):
    p, s = r.payment, r.student
    rows = [("Refund number", r.refund_no), ("Date given back", f"{r.refunded_on:%d %b %Y}"), ("Student", f"{s.name} ({s.reg_no})"),
            ("Course and year", f"{s.course.name}, year {s.year}"), ("Against receipt", p.receipt_no), ("Receipt amount", f"Rs. {p.total:,.2f}"),
            ("Given back by", r.get_method_display())]
    if r.reference:
        rows.append(("UTR / cheque number", r.reference))
    rows += [("Reason", r.reason[:45]), ("Amount given back", f"Rs. {r.amount:,.2f}")]
    return _page(r.college, "REFUND VOUCHER", rows, footer="Paid by the college from its own account. Made with FeeNest.")


def tuition_paid(student, year):
    """Tuition fees paid in a financial year, after refunds, with the receipts. Only fees marked as tuition count:
    hostel, bus, exam, development and other fees are left out, as income tax section 80C allows tuition fees only."""
    start, end = fy_range(year)
    pays = (student.payments.filter(status="paid", paid_at__date__range=(start, end)).order_by("paid_at")
            .prefetch_related("lines__due__fee", "refunds"))
    rows, total = [], 0
    for p in pays:
        part = sum((l.amount for l in p.lines.all() if l.due.fee.tuition), 0)
        if not part:
            continue
        back = sum((r.amount for r in p.refunds.all() if r.refunded_on <= end), 0)
        net = max(part - max(back - (p.total - part), 0), 0)  # a refund is taken from the other fees first
        if net:
            rows.append((p, net))
            total += net
    return rows, total


def tuition_pdf(student, year):
    """Tuition fee certificate for the parent's income tax (section 80C), for one financial year."""
    from reportlab.lib.pagesizes import A4
    start, end = fy_range(year)
    paid, total = tuition_paid(student, year)
    rows = [("Student", f"{student.name} ({student.reg_no})")]
    if student.parent_name:
        rows.append(("Parent / guardian", student.parent_name))
    rows += [("Course and year", f"{student.course.name}, year {student.year}"),
             ("Financial year", f"1 Apr {start.year} to 31 Mar {end.year}"), ("", "")]
    for p, amount in paid:
        rows.append((f"{timezone.localtime(p.paid_at):%d %b %Y}  receipt {p.receipt_no}", f"Rs. {amount:,.2f}"))
    if not paid:
        rows.append(("No tuition fee paid in this year", ""))
    rows += [("Tuition fees paid in the year", f"Rs. {total:,.2f}"), ("", ""),
             ("Not included", "Hostel, bus, exam, development, late fee"), ("", ""),
             ("Seal and signature", "Principal / authorised signatory")]
    return _page(student.college, "TUITION FEE CERTIFICATE", rows, size=A4,
                 footer=f"Certified that the above tuition fees were paid to {student.college.name[:40]} for full-time education. Issued for income tax (section 80C).")
