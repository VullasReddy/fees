from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .templatetags.fee import ink


def receipt_pdf(p):
    c, buf = p.college, BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A5)
    w, h = A5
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
    pdf.drawString(12 * mm, h - 40 * mm, "FEE RECEIPT")
    s = p.student
    rows = [("Receipt number", p.receipt_no), ("Date", timezone.localtime(p.paid_at).strftime("%d %b %Y, %I:%M %p")),
            ("Student", f"{s.name} ({s.reg_no})"), ("Course and year", f"{s.course.name}, year {s.year}"), ("Paid by", p.get_method_display())]
    if p.reference:
        rows.append(("Reference", p.reference))
    rows += [(l.due.label, f"Rs. {l.amount:,.2f}") for l in p.lines.select_related("due__fee")] + [("Total received", f"Rs. {p.total:,.2f}")]
    y = h - 51 * mm
    for label, value in rows:
        if y < 25 * mm:
            pdf.showPage()
            y = h - 20 * mm
        bold = label == "Total received"
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", 10)
        pdf.setFillColor(colors.black if bold else colors.HexColor("#555555"))
        pdf.drawString(12 * mm, y, label[:36])
        pdf.setFillColor(colors.black)
        pdf.drawString(70 * mm, y, str(value)[:36])
        pdf.setStrokeColor(colors.HexColor("#dddddd"))
        pdf.line(12 * mm, y - 3 * mm, w - 12 * mm, y - 3 * mm)
        y -= 9 * mm
    pdf.setFont("Helvetica", 8)
    pdf.setFillColor(colors.HexColor("#555555"))
    pdf.drawString(12 * mm, 12 * mm, "Computer-generated receipt. Made with FeeNest.")
    pdf.save()
    return buf.getvalue()
