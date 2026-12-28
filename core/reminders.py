"""Fee reminders by email and WhatsApp. Run once a day (daily_jobs.bat on Windows, cron on the server).

Each student gets at most one message a day per channel listing all their reminders, and the same reminder is never sent twice:
- once a few days before the last date (the college chooses how many days),
- then on the 1st, 7th and 14th day after the last date if the fee is still pending.
Email goes to students who have an email. WhatsApp goes to the parent (or student) phone, only if the parent agreed,
the college turned WhatsApp on, and the FeeNest owner connected WhatsApp. SMS goes to the parent (or student) phone when
the college turned SMS on and that family does not get WhatsApp, so nobody gets the same reminder twice by phone.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import mail, paylinks, sms, whatsapp
from .models import College, Reminder
from .services import with_paid

LATE_DAYS = (1, 7, 14)


def _late_round(days_late):
    r = 0
    for i, d in enumerate(LATE_DAYS, 1):
        if days_late >= d:
            r = i
    return r


def _whatsapp_on(college):
    return college.whatsapp_on and whatsapp.configured()


def _to(student, channel):
    if channel == Reminder.EMAIL:
        return student.email
    phone = student.parent_phone or student.phone
    if channel == Reminder.SMS:
        gets_whatsapp = student.whatsapp_ok and _whatsapp_on(student.college)
        return "" if gets_whatsapp else sms.phone10(phone)
    return phone if student.whatsapp_ok else ""


def channels(college):
    out = [Reminder.EMAIL]
    if _whatsapp_on(college):
        out.append(Reminder.WHATSAPP)
    if college.sms_on and sms.configured():
        out.append(Reminder.SMS)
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


TEXT = {
    "en": dict(subject="fee reminder", late_subject="fee overdue", last="last date", passed="passed",
               body="Dear {name} ({reg}),\n\nThis is a reminder from {college} about your fees:\n\n{lines}\n\nTotal to pay: Rs. {total}\n\n"
                    "Pay by UPI or bank transfer here, no login needed: {link}\n"
                    "If you have already paid, please ignore this message or contact the college office.\n\n{college}\n{phone}"),
    "te": dict(subject="ఫీజు గుర్తు", late_subject="ఫీజు గడువు దాటింది", last="చివరి తేదీ", passed="దాటింది",
               body="ప్రియమైన {name} ({reg}),\n\n{college} నుండి మీ ఫీజుల గురించి గుర్తు:\n\n{lines}\n\nకట్టవలసిన మొత్తం: Rs. {total}\n\n"
                    "లాగిన్ అవసరం లేకుండా UPI లేదా బ్యాంక్ ట్రాన్స్‌ఫర్ ద్వారా ఇక్కడ కట్టండి: {link}\n"
                    "మీరు ఇప్పటికే కట్టి ఉంటే, ఈ సందేశాన్ని పట్టించుకోకండి లేదా కాలేజీ ఆఫీసును సంప్రదించండి.\n\n{college}\n{phone}"),
    "hi": dict(subject="फीस रिमाइंडर", late_subject="फीस बकाया", last="अंतिम तिथि", passed="बीत गई",
               body="प्रिय {name} ({reg}),\n\n{college} की ओर से आपकी फीस की याद:\n\n{lines}\n\nकुल देय राशि: Rs. {total}\n\n"
                    "बिना लॉगिन UPI या बैंक ट्रांसफर से यहाँ भुगतान करें: {link}\n"
                    "अगर आप पहले ही भुगतान कर चुके हैं, तो इस संदेश को अनदेखा करें या कॉलेज कार्यालय से संपर्क करें।\n\n{college}\n{phone}"),
}


def _t(student):
    return TEXT.get(student.language, TEXT["en"])


def _body(college, student, items, today, link):
    t, lines, total = _t(student), [], 0
    for d, kind, _ in items:
        when = f"{t['last']} {d.due_date:%d-%m-%Y}" + (f" ({t['passed']})" if d.due_date < today else "")
        lines.append(f"  - {d.label}: Rs. {d.pending:,.0f}, {when}")
        total += d.pending
    return t["body"].format(name=student.name, reg=student.reg_no, college=college.name, lines="\n".join(lines),
                            total=f"{total:,.0f}", link=link, phone=college.phone)


def _send(college, student, items, today, channel):
    link = mail.link(paylinks.make(student))
    late = any(d.due_date < today for d, _, _ in items)
    if channel == Reminder.EMAIL:
        t = _t(student)
        ok = mail.send(student.email, f"{college.name}: {t['late_subject'] if late else t['subject']} - {student.reg_no}",
                       _body(college, student, items, today, link), reply_to=college.email)
        return "sent" if ok else ""
    total = sum(d.pending for d, _, _ in items)
    first = min(d.due_date for d, _, _ in items)
    if channel == Reminder.SMS:
        return sms.send(_to(student, channel), sms.text_for(college, student, total, first, link))
    # Template body, 6 values: {{1}} college, {{2}} student, {{3}} reg no, {{4}} amount, {{5}} last date, {{6}} pay link
    return whatsapp.send_template(_to(student, channel), [college.name, student.name, student.reg_no, f"Rs. {total:,.0f}",
                                                         f"{first:%d-%m-%Y}" + (f" ({_t(student)['passed']})" if late else ""), link],
                                  lang=student.language)


def send_for(college, today=None):
    """Sends today's reminders for one college. Returns the number of messages sent, email, WhatsApp and SMS together."""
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
