"""Fee reminders by email and WhatsApp. Run once a day (daily_jobs.bat on Windows, cron on the server).

Each student gets at most one message a day per channel listing all their reminders, and the same reminder is never sent twice:
- once a few days before the last date (the college chooses how many days),
- then on the 1st, 7th and 14th day after the last date if the fee is still pending.
Email goes to students who have an email. WhatsApp goes to the parent (or student) phone, only if the parent agreed,
the college turned WhatsApp on, and the FeeNest owner connected WhatsApp.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import mail, paylinks, whatsapp
from .models import College, Reminder
from .services import with_paid

LATE_DAYS = (1, 7, 14)


def _late_round(days_late):
    r = 0
    for i, d in enumerate(LATE_DAYS, 1):
        if days_late >= d:
            r = i
    return r


def _to(student, channel):
    if channel == Reminder.EMAIL:
        return student.email
    return (student.parent_phone or student.phone) if student.whatsapp_ok else ""


def channels(college):
    out = [Reminder.EMAIL]
    if college.whatsapp_on and whatsapp.configured():
        out.append(Reminder.WHATSAPP)
    return out


def wanted(college, today=None, channel=Reminder.EMAIL):
    """{student: [(due, kind, round), ...]} that should be reminded today on this channel and were not reminded yet."""
    today = today or timezone.localdate()
    dues = with_paid(college.dues.filter(student__active=True, due_date__lte=today + timezone.timedelta(days=college.remind_days))
                     .select_related("student", "student__college", "fee")).filter(pending__gt=0)
    done = set(Reminder.objects.filter(college=college, channel=channel).values_list("due_id", "kind", "round"))
    out = {}
    for d in dues:
        if not _to(d.student, channel):
            continue
        if d.due_date >= today:
            item = (d, Reminder.BEFORE, 0)
        else:
            r = _late_round((today - d.due_date).days)
            if not r:
                continue
            item = (d, Reminder.LATE, r)
        if (d.pk, item[1], item[2]) not in done:
            out.setdefault(d.student, []).append(item)
    return out


def _body(college, student, items, today, link):
    lines, total = [], 0
    for d, kind, _ in items:
        when = f"last date {d.due_date:%d %b %Y}" + (" (passed)" if d.due_date < today else "")
        lines.append(f"  - {d.label}: Rs. {d.pending:,.0f}, {when}")
        total += d.pending
    return (f"Dear {student.name} ({student.reg_no}),\n\nThis is a reminder from {college.name} about your fees:\n\n" + "\n".join(lines)
            + f"\n\nTotal to pay: Rs. {total:,.0f}\n\nPay by UPI here, no login needed: {link}\n"
            "If you have already paid, please ignore this message or contact the college office.\n\n"
            f"{college.name}\n{college.phone}")


def _send(college, student, items, today, channel):
    link = mail.link(paylinks.make(student))
    late = any(d.due_date < today for d, _, _ in items)
    if channel == Reminder.EMAIL:
        ok = mail.send(student.email, f"{college.name}: fee {'overdue' if late else 'reminder'} for {student.reg_no}",
                       _body(college, student, items, today, link), reply_to=college.email)
        return "sent" if ok else ""
    total = sum(d.pending for d, _, _ in items)
    first = min(d.due_date for d, _, _ in items)
    # Template body, 6 values: {{1}} college, {{2}} student, {{3}} reg no, {{4}} amount, {{5}} last date, {{6}} pay link
    return whatsapp.send_template(_to(student, channel), [college.name, student.name, student.reg_no, f"Rs. {total:,.0f}",
                                                         f"{first:%d %b %Y}" + (" (passed)" if late else ""), link])


def send_for(college, today=None):
    """Sends today's reminders for one college. Returns the number of messages sent, email and WhatsApp together."""
    today = today or timezone.localdate()
    sent = 0
    for channel in channels(college):
        for student, items in wanted(college, today, channel).items():
            try:
                with transaction.atomic():  # record first, so two runs at the same time cannot both send
                    made = [Reminder.objects.create(college=college, due=d, kind=k, round=r, channel=channel, to=_to(student, channel))
                            for d, k, r in items]
            except IntegrityError:
                continue
            result = _send(college, student, items, today, channel)
            if result:
                sent += 1
                Reminder.objects.filter(pk__in=[m.pk for m in made]).update(
                    status="sent", message_id="" if channel == Reminder.EMAIL else result)
            else:  # not sent, so allow it next time
                Reminder.objects.filter(pk__in=[m.pk for m in made]).delete()
    return sent


def send_all(today=None):
    return {c.slug: send_for(c, today) for c in College.objects.filter(status=College.ACTIVE, remind_on=True)}
