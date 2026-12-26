"""Who may open what. Every college page goes through `area`, which ties the page to the user's own college."""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .models import College, User

TRIES, LOCK_SECONDS = 5, 15 * 60


def is_owner(u):
    return u.is_authenticated and u.is_superuser and u.role == User.SUPER


def home_for(u):
    if not u.is_authenticated:
        return redirect("home")
    if is_owner(u):
        return redirect("super")
    if u.college_id and u.role in User.OFFICE:
        return redirect("admin_home", u.college.slug)
    if u.college_id and u.role == User.STUDENT:
        return redirect("student_home", u.college.slug)
    return redirect("home")


def area(*roles):
    def deco(view):
        @wraps(view)
        def inner(request, slug, *a, **k):
            college = get_object_or_404(College.objects.select_related("plan"), slug=slug)
            u = request.user
            if not u.is_authenticated:
                return redirect("college_login", slug)
            if u.college_id != college.pk or u.role not in roles:
                messages.info(request, "That page is not part of your account. This is your own dashboard.")
                return home_for(u)
            request.college = college
            if college.status != College.ACTIVE and not (u.role == User.ADMIN and request.resolver_match.url_name in ("kyc", "verify_email")):
                return render(request, "blocked.html", {"college": college}, status=403)
            if u.role == User.STUDENT:
                request.student = getattr(u, "student", None)
                if not request.student or not request.student.active:
                    logout(request)
                    messages.error(request, "This student account is not active. Contact the college office.")
                    return redirect("college_login", slug)
            if u.must_change_password and request.resolver_match.url_name != "password":
                return redirect("password", slug)
            return view(request, *a, **k)
        return inner
    return deco


def owner_only(view):
    @wraps(view)
    def inner(request, *a, **k):
        if not request.user.is_authenticated:
            return redirect("super_login")
        if not is_owner(request.user):
            return home_for(request.user)
        from django.conf import settings
        if not settings.DEBUG and not request.user.totp_on:  # the owner account must use 2-step login on the live site
            return redirect(reverse("two_step_setup") + "?a=owner")
        return view(request, *a, **k)
    return inner


def locked(key):
    return cache.get("tries:" + key, 0) >= TRIES


def failed(key):
    cache.add("tries:" + key, 0, LOCK_SECONDS)
    try:
        cache.incr("tries:" + key)
    except ValueError:
        pass


def cleared(key):
    cache.delete("tries:" + key)


def on_this_computer(request):
    return request.META.get("REMOTE_ADDR") in ("127.0.0.1", "::1")


def college_context(request):
    c = getattr(request, "college", None)
    if not c:
        return {}
    ctx = {"college": c}
    u = request.user
    if u.is_authenticated and u.role == User.ADMIN and c.status == College.ACTIVE:
        from .billing import overdue
        ctx["bill_overdue"] = overdue(c).exists()
    return ctx
