"""Private uploads (college documents). They are never served as public files: only through views that check who asks."""
import uuid

from django import forms
from django.conf import settings
from django.core.files.storage import FileSystemStorage

KINDS = {"pdf": (b"%PDF-", "application/pdf"), "png": (b"\x89PNG\r\n\x1a\n", "image/png"), "jpg": (b"\xff\xd8\xff", "image/jpeg")}


def private_storage():
    return FileSystemStorage(location=settings.PRIVATE_ROOT, base_url=None)


def doc_path(instance, filename):
    return f"colleges/{instance.slug}/{uuid.uuid4().hex}.{filename.rsplit('.', 1)[-1]}"


def kind_of(f):
    f.seek(0)
    head = f.read(16)
    f.seek(0)
    return next((k for k, (magic, _) in KINDS.items() if head.startswith(magic)), None)


def checked(f, allowed, max_mb, label):
    """Look at the bytes, not the file name, so a renamed .exe is refused."""
    if not f:
        return f
    if f.size > max_mb * 1024 * 1024:
        raise forms.ValidationError(f"{label}: the file must be smaller than {max_mb} MB.")
    k = kind_of(f)
    if k not in allowed:
        raise forms.ValidationError(f"{label}: upload a {' or '.join(a.upper() for a in allowed)} file.")
    f.name = f"doc.{k}"
    return f


def content_type(fieldfile):
    with fieldfile.open("rb") as fh:
        head = fh.read(16)
    return next((ct for magic, ct in KINDS.values() if head.startswith(magic)), "application/octet-stream")
