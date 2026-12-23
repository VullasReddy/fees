"""Fee pages anyone can pay (application, admission, events). Same UPI flow as student fees: pay, type the UTR, the office confirms."""
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import College, CollectionPayment
from .services import PayError


def submit_utr(cp, utr):
    with transaction.atomic():
        cp = CollectionPayment.objects.select_for_update().get(pk=cp.pk)
        if cp.status != CollectionPayment.CREATED:
            raise PayError("This payment was already sent for checking.")
        from .models import Payment
        if Payment.objects.filter(college_id=cp.college_id, utr=utr).exists() or \
                CollectionPayment.objects.filter(college_id=cp.college_id, utr=utr).exists():
            raise PayError("This UTR was already used for another payment. Check the number in your UPI app.")
        cp.utr, cp.status, cp.submitted_at = utr, CollectionPayment.SUBMITTED, timezone.now()
        try:
            cp.save(update_fields=["utr", "status", "submitted_at"])
        except IntegrityError:
            raise PayError("This UTR was already used for another payment.")
    return cp


def confirm(cp, user=None):
    with transaction.atomic():
        college = College.objects.select_for_update().get(pk=cp.college_id)  # one receipt number at a time
        cp = CollectionPayment.objects.select_for_update().get(pk=cp.pk)
        if cp.status == CollectionPayment.PAID:
            return cp
        if cp.status != CollectionPayment.SUBMITTED:
            raise PayError("Only payments waiting for checking can be confirmed.")
        college.receipt_count += 1
        college.save(update_fields=["receipt_count"])
        cp.status, cp.paid_at, cp.recorded_by = CollectionPayment.PAID, timezone.now(), user
        cp.receipt_no = f"{college.short_name.upper()}-{cp.paid_at:%Y}-{college.receipt_count:05d}"
        cp.save(update_fields=["status", "paid_at", "recorded_by", "receipt_no"])
        pk = cp.pk
        transaction.on_commit(lambda: _email(pk))
    return cp


def reject(cp, reason):
    if not CollectionPayment.objects.filter(pk=cp.pk, status=CollectionPayment.SUBMITTED).update(status=CollectionPayment.FAILED, note=reason[:200]):
        raise PayError("Only payments waiting for checking can be rejected.")


def _email(pk):
    from . import mail
    from .receipt import collection_receipt_pdf
    cp = CollectionPayment.objects.select_related("college", "collection").filter(pk=pk).first()
    if cp and cp.email:
        c = cp.college
        mail.send(cp.email, f"Receipt {cp.receipt_no} from {c.name}",
                  f"Dear {cp.name},\n\n{c.name} has received Rs. {cp.amount:,.2f} for {cp.collection.title}. The receipt is attached.\n\n{c.name}\n{c.phone}",
                  attach=(f"{cp.receipt_no}.pdf", collection_receipt_pdf(cp), "application/pdf"), reply_to=c.email)
