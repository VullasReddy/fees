"""Fee circulars: a notice to a group of students on a chosen date, each with their own pending amount and pay link."""
from django.db import transaction
from django.utils import timezone

from . import mail, paylinks
from .models import Circular
from .services import with_paid

FOOT = {
    "en": "Your fees pending: Rs. {pending}\nPay by UPI or bank transfer, no login needed: {link}",
    "te": "మీ బకాయి ఫీజు: Rs. {pending}\nలాగిన్ అవసరం లేకుండా ఇక్కడ కట్టండి: {link}",
    "hi": "आपकी बकाया फीस: Rs. {pending}\nबिना लॉगिन यहाँ भुगतान करें: {link}",
}


def audience(circ):
    """Students who get this circular, with their pending amounts."""
    c, today = circ.college, timezone.localdate()
    qs = c.students.filter(active=True).exclude(email="")
    if circ.course_id:
        qs = qs.filter(course_id=circ.course_id)
    if circ.year:
        qs = qs.filter(year=circ.year)
    pend = {}
    for d in with_paid(c.dues.filter(student__in=qs)).filter(pending__gt=0).values("student_id", "pending", "due_date"):
        x = pend.setdefault(d["student_id"], [0, False])
        x[0] += d["pending"]
        x[1] = x[1] or d["due_date"] < today
    out = []
    for s in qs:
        p, late = pend.get(s.pk, (0, False))
        if circ.to == Circular.PENDING and p <= 0 or circ.to == Circular.OVERDUE and not late:
            continue
        out.append((s, p))
    return out


def send(circ):
    with transaction.atomic():  # claim it, so two runs never send it twice
        if not Circular.objects.filter(pk=circ.pk, sent_at=None).update(sent_at=timezone.now()):
            return 0
    n = 0
    for s, pending in audience(circ):
        foot = FOOT.get(s.language, FOOT["en"]).format(pending=f"{pending:,.0f}", link=mail.link(paylinks.make(s)))
        body = f"Dear {s.name} ({s.reg_no}),\n\n{circ.message}\n\n{foot}\n\n{circ.college.name}\n{circ.college.phone}"
        if mail.send(s.email, f"{circ.college.name}: {circ.title}", body, reply_to=circ.college.email):
            n += 1
    Circular.objects.filter(pk=circ.pk).update(sent_count=n)
    return n


def send_due(now=None):
    now = now or timezone.now()
    return sum(send(x) for x in Circular.objects.filter(sent_at=None, send_at__lte=now, college__status="active").select_related("college"))
