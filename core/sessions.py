"""A separate login for each part of FeeNest, in the same browser.

The owner pages (/super/), every college (/c/<code>/) and the public site each keep their own session cookie.
So the owner, a Sunrise admin and a Green Valley student can be logged in side by side in different tabs,
and logging in or out in one never touches the others. The CSRF secret lives in the session
(CSRF_USE_SESSIONS), so forms in other tabs do not expire either.

A few shared pages (2-step login, 2-step settings, log out) are told which login to use with ?a=<area>.
"""
import re
import time

from django.conf import settings
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.utils.cache import patch_vary_headers
from django.utils.http import http_date

COLLEGE = re.compile(r"^/c/([a-z0-9_-]{1,30})/")
AREA = re.compile(r"^(owner|c-[a-z0-9_-]{1,30})$")
SHARED = ("/login/2-step/", "/account/2-step/", "/logout/")


def area_for_path(path, asked=""):
    m = COLLEGE.match(path)
    if m:
        return "c-" + m.group(1)
    if path.startswith("/super/"):
        return "owner"
    if path in SHARED and AREA.match(asked or ""):
        return asked
    return ""


def area_of(user):
    """The login area a user belongs to."""
    if user.is_superuser:
        return "owner"
    return "c-" + user.college.slug if user.college_id else ""


def cookie_name(area):
    return settings.SESSION_COOKIE_NAME + ("_" + area if area else "")


def move_to(request, area):
    """Call before login() when a page outside the user's area logs them in (sign up, demo): the login is saved
    in that area's cookie, so the next page in that area sees it."""
    request.session_area_out = area


def area_query(request):
    """'?a=<area>' for links to the shared pages."""
    a = getattr(request, "session_area", "")
    return f"?a={a}" if a else ""


class AreaSessionMiddleware(SessionMiddleware):
    def process_request(self, request):
        request.session_area = area_for_path(request.path_info, request.GET.get("a", ""))
        request.session_area_out = None
        request.session = self.SessionStore(request.COOKIES.get(cookie_name(request.session_area)))

    def process_response(self, request, response):
        """Django's own process_response, with the cookie name of the area."""
        try:
            accessed = request.session.accessed
            modified = request.session.modified
            empty = request.session.is_empty()
        except AttributeError:
            return response
        name = cookie_name(request.session_area_out if request.session_area_out is not None else request.session_area)
        if name in request.COOKIES and empty:
            response.delete_cookie(name, path=settings.SESSION_COOKIE_PATH, domain=settings.SESSION_COOKIE_DOMAIN,
                                   samesite=settings.SESSION_COOKIE_SAMESITE)
            need_vary_cookie = True
        else:
            need_vary_cookie = accessed
            moved = request.session_area_out is not None and request.session_area_out != request.session_area
            if (modified or moved or settings.SESSION_SAVE_EVERY_REQUEST) and not empty:
                if request.session.get_expire_at_browser_close():
                    max_age = expires = None
                else:
                    max_age = request.session.get_expiry_age()
                    expires = http_date(time.time() + max_age)
                if response.status_code < 500:
                    try:
                        request.session.save()
                    except UpdateError:
                        raise SessionInterrupted("The request's session was deleted before the request completed.")
                    response.set_cookie(name, request.session.session_key, max_age=max_age, expires=expires,
                                        domain=settings.SESSION_COOKIE_DOMAIN, path=settings.SESSION_COOKIE_PATH,
                                        secure=settings.SESSION_COOKIE_SECURE or None, httponly=settings.SESSION_COOKIE_HTTPONLY or None,
                                        samesite=settings.SESSION_COOKIE_SAMESITE)
                    need_vary_cookie = True
        if need_vary_cookie:
            patch_vary_headers(response, ("Cookie",))
        return response


def context(request):
    """Templates: {{ login_area }} for ?a= on links to the shared pages."""
    return {"login_area": getattr(request, "session_area", "")}
