"""WhatsApp fee reminders through Meta's WhatsApp Cloud API.

Set these in .env (from developers.facebook.com, your WhatsApp app):
  WHATSAPP_TOKEN        permanent access token
  WHATSAPP_PHONE_ID     phone number ID of your WhatsApp business number
  WHATSAPP_TEMPLATE     name of your approved "utility" template (see deploy/WHATSAPP.md)
  WHATSAPP_APP_SECRET   app secret, to check that delivery updates really come from Meta
  WHATSAPP_VERIFY_TOKEN any long random text, typed again in Meta's webhook settings
Messages go only to parents the college marked as agreed, and stop when a parent replies STOP.
"""
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

log = logging.getLogger(__name__)
STOP_WORDS = {"STOP", "STOP ALL", "UNSUBSCRIBE", "CANCEL", "NO MORE"}


def configured():
    return bool(settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_ID and settings.WHATSAPP_TEMPLATE)


def template_for(lang):
    """A Telugu or Hindi template if one is set (WHATSAPP_TEMPLATE_TE / _HI), else the English one."""
    name = {"te": settings.WHATSAPP_TEMPLATE_TE, "hi": settings.WHATSAPP_TEMPLATE_HI}.get(lang, "")
    return (name, lang) if name else (settings.WHATSAPP_TEMPLATE, settings.WHATSAPP_LANG)


def send_template(phone10, params, lang="en"):
    """Returns Meta's message id, or "" if it was not accepted."""
    if not configured() or not (phone10 and len(phone10) == 10 and phone10.isdigit()):
        return ""
    name, code = template_for(lang)
    body = {"messaging_product": "whatsapp", "to": "91" + phone10, "type": "template",
            "template": {"name": name, "language": {"code": code},
                         "components": [{"type": "body", "parameters": [{"type": "text", "text": str(p)[:200]} for p in params]}]}}
    req = urllib.request.Request(f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_ID}/messages",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return (json.loads(r.read().decode()).get("messages") or [{}])[0].get("id", "")
    except (urllib.error.URLError, ValueError, KeyError, IndexError, TimeoutError):
        log.exception("WhatsApp message to %s failed", phone10[-4:])
        return ""


def signature_ok(raw_body, header):
    secret = settings.WHATSAPP_APP_SECRET
    if not secret or not header or not header.startswith("sha256="):
        return False
    good = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, header[7:])


def handle_update(data):
    """Delivery updates and STOP replies from Meta's webhook."""
    from django.db.models import Q
    from .models import Reminder, Student
    for entry in data.get("entry", []) if isinstance(data, dict) else []:
        for change in entry.get("changes", []):
            v = change.get("value", {}) or {}
            for st in v.get("statuses", []) or []:
                if st.get("id") and st.get("status") in ("sent", "delivered", "read", "failed"):
                    Reminder.objects.filter(message_id=st["id"]).update(status=st["status"])
            for m in v.get("messages", []) or []:
                text = ((m.get("text") or {}).get("body") or (m.get("button") or {}).get("text") or "").strip().upper()
                phone = "".join(ch for ch in str(m.get("from", "")) if ch.isdigit())[-10:]
                if text in STOP_WORDS and len(phone) == 10:
                    Student.objects.filter(Q(parent_phone=phone) | Q(phone=phone)).update(whatsapp_ok=False)
