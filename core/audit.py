"""Activity log: who did what and when. Written for money changes, settings and owner actions."""
from .models import AuditLog


def _ip(request):
    if not request:
        return None
    ip = request.META.get("REMOTE_ADDR") or None
    return ip if ip and len(ip) <= 45 else None


def log(request, action, text, college=None, user=None):
    u = user or (request.user if request and request.user.is_authenticated else None)
    who = "system"
    if u:
        who = f"{u.get_full_name() or u.first_name or u.login_id} ({u.login_id}, {u.get_role_display()})"
    college = college or getattr(request, "college", None) or getattr(u, "college", None)
    AuditLog.objects.create(college=college, user=u, who=who[:160], action=action[:40], text=str(text)[:400], ip=_ip(request))
