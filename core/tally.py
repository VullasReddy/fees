"""Tally export: fee receipts and refunds as Tally vouchers (XML), for Gateway of Tally > Import > Vouchers.

Each confirmed payment becomes a Receipt voucher: the college's bank or cash ledger is debited, and one income ledger
per fee head (Tuition fee, Hostel fee, ...) is credited. Each refund becomes a Payment voucher from the bank or cash ledger
to a "Fee refunds" ledger. With "create ledgers" the fee-head and refund ledgers are made first, so the import does not fail.
"""
from decimal import Decimal
from xml.sax.saxutils import escape

from django.utils import timezone

from .models import Payment, Refund

REFUND_LEDGER = "Fee refunds"


def _ledger_for(college, method):
    return (college.tally_cash or "Cash") if method == Payment.CASH else (college.tally_bank or "Bank")


def _entry(ledger, amount, debit):
    # In Tally XML a debit is ISDEEMEDPOSITIVE Yes with a negative amount
    return (f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>{'Yes' if debit else 'No'}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{-amount if debit else amount:.2f}</AMOUNT></ALLLEDGERENTRIES.LIST>")


def _ledger_master(name, parent):
    return (f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><LEDGER NAME="{escape(name, {chr(34): "&quot;"})}" ACTION="Create">'
            f"<NAME.LIST><NAME>{escape(name)}</NAME></NAME.LIST><PARENT>{escape(parent)}</PARENT></LEDGER></TALLYMESSAGE>")


def vouchers(college, start, end):
    """(payments, refunds) in the date range, both inclusive."""
    pays = (college.payments.filter(status=Payment.PAID, paid_at__date__range=(start, end)).select_related("student")
            .prefetch_related("lines__due__fee").order_by("paid_at", "id"))
    refunds = Refund.objects.filter(college=college, refunded_on__range=(start, end)).select_related("student", "payment").order_by("refunded_on", "id")
    return list(pays), list(refunds)


def export_xml(college, start, end, make_ledgers=True):
    pays, refunds = vouchers(college, start, end)
    msgs = []
    if make_ledgers:
        heads = sorted({l.due.fee.name for p in pays for l in p.lines.all()})
        msgs += [_ledger_master(h, "Direct Incomes") for h in heads]
        if refunds:
            msgs.append(_ledger_master(REFUND_LEDGER, "Direct Expenses"))
    for p in pays:
        heads = {}
        for l in p.lines.all():
            heads[l.due.fee.name] = heads.get(l.due.fee.name, Decimal("0")) + l.amount
        when = timezone.localtime(p.paid_at)
        note = f"{p.student.name} ({p.student.reg_no}) {p.get_method_display()}" + (f" UTR {p.utr}" if p.utr else "") + (f" {p.reference}" if p.reference else "")
        body = _entry(_ledger_for(college, p.method), p.total, True) + "".join(_entry(h, a, False) for h, a in heads.items())
        msgs.append(f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER VCHTYPE="Receipt" ACTION="Create"><DATE>{when:%Y%m%d}</DATE>'
                    f"<VOUCHERTYPENAME>Receipt</VOUCHERTYPENAME><VOUCHERNUMBER>{escape(p.receipt_no)}</VOUCHERNUMBER>"
                    f"<NARRATION>{escape(note[:240])}</NARRATION>{body}</VOUCHER></TALLYMESSAGE>")
    for r in refunds:
        note = f"Refund to {r.student.name} ({r.student.reg_no}) against {r.payment.receipt_no}: {r.reason}" + (f" Ref {r.reference}" if r.reference else "")
        body = _entry(REFUND_LEDGER, r.amount, True) + _entry(_ledger_for(college, r.method), r.amount, False)
        msgs.append(f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER VCHTYPE="Payment" ACTION="Create"><DATE>{r.refunded_on:%Y%m%d}</DATE>'
                    f"<VOUCHERTYPENAME>Payment</VOUCHERTYPENAME><VOUCHERNUMBER>{escape(r.refund_no)}</VOUCHERNUMBER>"
                    f"<NARRATION>{escape(note[:240])}</NARRATION>{body}</VOUCHER></TALLYMESSAGE>")
    xml = ("<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA>"
           "<REQUESTDESC><REPORTNAME>All Masters</REPORTNAME></REQUESTDESC><REQUESTDATA>" + "".join(msgs) +
           "</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")
    return xml.encode("utf-8"), len(pays), len(refunds)


def day_book_rows(college, start, end):
    """The same entries as a simple table, for Excel."""
    pays, refunds = vouchers(college, start, end)
    rows = []
    for p in pays:
        for l in p.lines.all():
            rows.append([f"{timezone.localtime(p.paid_at):%d-%m-%Y}", "Receipt", p.receipt_no, p.student.reg_no, p.student.name,
                         _ledger_for(college, p.method), l.due.fee.name, l.amount, p.get_method_display(), p.utr or p.reference])
    for r in refunds:
        rows.append([f"{r.refunded_on:%d-%m-%Y}", "Refund", r.refund_no, r.student.reg_no, r.student.name,
                     REFUND_LEDGER, _ledger_for(college, r.method), r.amount, r.get_method_display(), r.reference])
    return rows
