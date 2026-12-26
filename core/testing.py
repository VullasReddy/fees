"""Test client that knows FeeNest keeps one login per area (owner, each college)."""
from django.conf import settings
from django.test import Client


class AreaClient(Client):
    def _login(self, user, backend=None):
        super()._login(user, backend)
        from .sessions import area_of, cookie_name
        name = cookie_name(area_of(user))
        if name != settings.SESSION_COOKIE_NAME:
            self.cookies[name] = self.cookies[settings.SESSION_COOKIE_NAME].value
