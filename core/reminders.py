"""Fee reminder emails. Run once a day (send_reminders.bat on Windows, cron on the server).

Each student gets at most one email a day listing all their reminders, and the same reminder is never sent twice:
- once a few days before the last date (the college chooses how many days),
- then on the 1st, 7th and 14th day after the last date if the fee is still pending.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import mail
from .models import College, Reminder
from .services import with_paid

LATE_DAYS = (1, 7, 14)


def _late_round(days_late):
    r = 0
    for i, d in enumerate(LATE_DAYS, 1):
        if days_late >= d:
            r = i
    return r


def wanted(college, today=None):
    """{student: [(due, kind, round), ...]} that should be reminded today and were not reminded yet."""
    today = today or timezone.localdate()
    dues = (with_paid(college.dues.filter(student__active=True, due_date__lte=today + timezone.timedelta(days=college.remind_days))
                      .select_related("student", "fee"))
            .filter(pending__gt=0).exclude(student__email=""))
    done = set(Reminder.objects.filter(college=college).values_list("due_id", "kind", "round"))
    out = {}
    for d in dues:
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


def _body(college, student, items, today):
    lines = []
    total = 0
    for d, kind, _ in items:
        when = f"last date {d.due_date:%d %b %Y}" + (" (passed)" if d.due_date < today else "")
        lines.append(f"  - {d.label}: Rs. {d.pending:,.0f}, {when}")
        total += d.pending
    return (f"Dear {student.name} ({student.reg_no}),\n\nThis is a reminder from {college.name} about your fees:\n\n" + "\n".join(lines)
            + f"\n\nTotal to pay: Rs. {total:,.0f}\n\nPay by UPI here: {mail.link(f'/c/{college.slug}/login/')}\n"
            "If you have already paid, please ignore this email or contact the college office.\n\n"
            f"{college.name}\n{college.phone}")


def send_for(college, today=None):
    """Sends today's reminders for one college. Returns the number of emails sent."""
    today = today or timezone.localdate()
    sent = 0
    for student, items in wanted(college, today).items():
        try:
            with transaction.atomic():  # record first, so two runs at the same time cannot both send
                made = [Reminder.objects.create(college=college, due=d, kind=k, round=r, to=student.email) for d, k, r in items]
        except IntegrityError:
            continue
        late = any(d.due_date < today for d, _, _ in items)
        subject = f"{college.name}: fee {'overdue' if late else 'reminder'} for {student.reg_no}"
        if mail.send(student.email, subject, _body(college, student, items, today), reply_to=college.email):
            sent += 1
        else:  # not sent, so allow it next time
            Reminder.objects.filter(pk__in=[m.pk for m in made]).delete()
    return sent


def send_all(today=None):
    return {c.slug: send_for(c, today) for c in College.objects.filter(status=College.ACTIVE, remind_on=True)}
