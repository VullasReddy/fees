"""SMS fee reminders through any Indian bulk SMS provider (DLT registered).

Every provider gives an HTTP link to send one SMS. Put it in .env with these words in braces and FeeNest fills them:
  {phone}        10-digit mobile number
  {text}         the message (already URL-encoded)
  {key}          SMS_KEY
  {sender}       SMS_SENDER  (6-letter DLT header, for example FEENST)
  {template_id}  SMS_TEMPLATE_ID  (DLT template id)

Example:
  SMS_URL=https://api.example-sms.in/send?apikey={key}&sender={sender}&numbers=91{phone}&message={text}&template_id={template_id}

In India the message must match the template you registered on the DLT portal word for word, apart from the values.
Register SMS_TEXT below (or your own SMS_TEXT) as a "Service Implicit" template. Values: {name} {reg} {amount} {date} {link} {college}.
"""
import logging
import re
import urllib.parse
import urllib.request

from django.conf import settings

log = logging.getLogger(__name__)

DEFAULT_TEXT = "Dear Parent, fee of Rs {amount} for {name} ({reg}) is due on {date}. Pay here: {link} - {college}"


def configured():
    return bool(getattr(settings, "SMS_URL", ""))


def phone10(number):
    digits = re.sub(r"\D", "", number or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits if len(digits) == 10 and digits[0] in "6789" else ""


def text_for(college, student, amount, date, link):
    t = getattr(settings, "SMS_TEXT", "") or DEFAULT_TEXT
    return t.format(name=student.name[:30], reg=student.reg_no, amount=f"{amount:,.0f}", date=f"{date:%d-%m-%Y}",
                    link=link, college=(college.short_name or college.name)[:30])


def send(number, text):
    """Sends one SMS. Returns the provider's reply (cut short) when it was accepted, or "" when it was not."""
    to = phone10(number)
    if not configured() or not to:
        return ""
    q = urllib.parse.quote
    url = settings.SMS_URL.format(phone=to, text=q(text), key=q(settings.SMS_KEY), sender=q(settings.SMS_SENDER),
                                  template_id=q(settings.SMS_TEMPLATE_ID))
    if not url.startswith("https://"):
        log.error("SMS_URL must start with https://")
        return ""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "FeeNest"}), timeout=15) as r:
            body = r.read(300).decode("utf-8", "replace")
            if 200 <= r.status < 300:
                return body.strip()[:100] or "sent"
            log.warning("SMS not accepted: %s %s", r.status, body[:200])
    except Exception as e:  # a failed SMS must never stop the other reminders
        log.warning("SMS failed: %s", e)
    return ""
