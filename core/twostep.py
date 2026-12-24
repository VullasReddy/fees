"""2-step login with an authenticator app (TOTP, RFC 6238), plus one-time backup codes. No extra package needed."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.contrib.auth.hashers import check_password, make_password

STEP, DIGITS = 30, 6


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret, counter):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS:0{DIGITS}d}"


def uri(user, secret):
    label = quote(f"FeeNest:{user.username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=FeeNest&digits={DIGITS}&period={STEP}"


def check(user, code, secret=None, save=True):
    """True if the code fits now (or 30 seconds either side) and was not used before. Backup codes work once."""
    code = "".join(ch for ch in (code or "") if ch.isalnum()).upper()
    secret = secret or user.totp_secret
    if len(code) == DIGITS and code.isdigit() and secret:
        now = int(time.time() // STEP)
        for c in (now - 1, now, now + 1):
            if c > user.totp_last and hmac.compare_digest(_code(secret, c), code):
                if save:
                    user.totp_last = c
                    user.save(update_fields=["totp_last"])
                return True
        return False
    if len(code) == 10 and user.backup_codes:
        left = user.backup_codes.splitlines()
        for h in left:
            if check_password(code, h):
                left.remove(h)
                user.backup_codes = "\n".join(left)
                user.save(update_fields=["backup_codes"])
                return True
    return False


def new_backup_codes(user):
    """10 codes of 10 letters/numbers. Only hashes are kept; the plain codes are shown once."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(10)]
    user.backup_codes = "\n".join(make_password(c) for c in codes)
    user.save(update_fields=["backup_codes"])
    return codes
