"""Login-free pay links, like the ones colleges send on WhatsApp. A link opens one student's fees and nothing else.
It stops working after LINK_DAYS days, or at once when the office makes a new link (link_key goes up)."""
from django.core import signing

from .models import Student

LINK_DAYS = 60
_signer = signing.TimestampSigner(salt="feenest.paylink")


def make(student):
    token = _signer.sign(f"{student.pk}.{student.link_key}")
    return f"/c/{student.college.slug}/p/{token}/"


def read(college, token):
    try:
        raw = _signer.unsign(token, max_age=LINK_DAYS * 86400)
        pk, key = (int(x) for x in raw.split("."))
    except (signing.BadSignature, ValueError):
        return None
    return Student.objects.select_related("course", "college").filter(pk=pk, college=college, link_key=key, active=True).first()
