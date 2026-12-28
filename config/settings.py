import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=True)  # the .env file wins, so an edit is picked up on the next restart


def env_list(name, default=""):
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


DEBUG = os.getenv("DEBUG", "False") == "True"
SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Set SECRET_KEY in .env")
    SECRET_KEY = "local-development-only-key"
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "127.0.0.1,localhost")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.messages", "django.contrib.staticfiles", "core",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.sessions.AreaSessionMiddleware",  # a separate login for the owner and for each college
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core.access.college_context",
        "core.sessions.context",
    ], "builtins": ["core.templatetags.fee"]},
}]
WSGI_APPLICATION = "config.wsgi.application"

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL and not DATABASE_URL.startswith(("postgres://", "postgresql://")):
    # A common mistake is pasting the Supabase project link (https://...) instead of the database connection string.
    if not DEBUG:
        raise RuntimeError("DATABASE_URL must start with postgresql:// (Supabase: Connect > Session pooler). It is not a https:// link.")
    import warnings
    warnings.warn("DATABASE_URL is not a postgresql:// connection string, so the local SQLite file is used.")
    DATABASE_URL = ""
if DATABASE_URL:
    import dj_database_url
    # Supabase's session pooler allows only 15 clients. Keeping a connection per server thread used them up
    # ("max clients reached"), so by default each request closes its connection. Set DATABASE_CONN_MAX_AGE
    # (seconds) on a database that allows many connections.
    DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=int(os.getenv("DATABASE_CONN_MAX_AGE", "0")), conn_health_checks=True, ssl_require=os.getenv("DATABASE_SSL", "1") != "0")}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}

AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [{"NAME": f"django.contrib.auth.password_validation.{n}"} for n in (
    "UserAttributeSimilarityValidator", "MinimumLengthValidator", "CommonPasswordValidator", "NumericPasswordValidator")]
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
PRIVATE_ROOT = BASE_DIR / "private_uploads"  # college documents; never put this folder on a public web path
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
DATA_UPLOAD_MAX_MEMORY_SIZE = 12_000_000
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "/login/"
# Own cookie names, so logging in here does not log you out of the college_fees site on the same computer.
SESSION_COOKIE_NAME, CSRF_COOKIE_NAME = "feenest_session", "feenest_csrf"
CSRF_FAILURE_VIEW = "core.views.csrf_failure"
CSRF_USE_SESSIONS = True  # each login keeps its own form token, so logging in elsewhere does not expire forms
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
SESSION_COOKIE_AGE = 60 * 60 * 8
MIN_PART_PAYMENT = 500
LOGIN_URL = "/"
# Shared by all server processes, so the wrong-password lockout counts every try.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache", "LOCATION": BASE_DIR / ".cache"}}

# Address of the site, used in links inside emails (reminders are sent without a web request).
SITE_URL = os.getenv("SITE_URL", "http://127.0.0.1:8001").rstrip("/")

# Email. With no EMAIL_HOST, emails are saved as files in the sent_emails folder so you can read them while testing.
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "FeeNest <no-reply@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
if EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(os.getenv("EMAIL_PORT", "465"))
    EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_SSL = EMAIL_PORT == 465
    EMAIL_USE_TLS = not EMAIL_USE_SSL
    EMAIL_TIMEOUT = 20
else:
    EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
    EMAIL_FILE_PATH = BASE_DIR / "sent_emails"

# On the live server set EMAIL_QUEUE=True and run the email worker (deploy/feenest-mail.service), so pages never wait for the mail server.
EMAIL_QUEUE = os.getenv("EMAIL_QUEUE", "False").lower() in ("1", "true", "yes")

# Error alerts: on the live site, any server error is emailed to the owner, and written to logs/feenest.log.
OWNER_EMAIL = os.getenv("OWNER_EMAIL", "").strip()
ADMINS = [("FeeNest owner", OWNER_EMAIL)] if OWNER_EMAIL else []
(BASE_DIR / "logs").mkdir(exist_ok=True)
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "filters": {"live": {"()": "django.utils.log.RequireDebugFalse"}},
    "handlers": {
        "file": {"class": "logging.handlers.RotatingFileHandler", "filename": str(BASE_DIR / "logs" / "feenest.log"),
                 "maxBytes": 5_000_000, "backupCount": 5, "formatter": "plain", "level": "WARNING"},
        "mail_owner": {"class": "django.utils.log.AdminEmailHandler", "filters": ["live"], "level": "ERROR"},
    },
    "loggers": {"django.request": {"handlers": ["file", "mail_owner"], "level": "WARNING", "propagate": False},
                "core": {"handlers": ["file", "mail_owner"], "level": "WARNING"}},
}
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", str(BASE_DIR / "backups")))
BACKUP_KEEP = int(os.getenv("BACKUP_KEEP", "14"))

# FeeNest's own details, for the plan bills it sends to colleges.
FEENEST_NAME = os.getenv("FEENEST_NAME", "FeeNest")
FEENEST_ADDRESS = os.getenv("FEENEST_ADDRESS", "")
FEENEST_GSTIN = os.getenv("FEENEST_GSTIN", "").strip().upper()
FEENEST_UPI_ID = os.getenv("FEENEST_UPI_ID", "").strip().lower()
FEENEST_UPI_NAME = os.getenv("FEENEST_UPI_NAME", FEENEST_NAME)
GST_PERCENT = 18 if FEENEST_GSTIN else 0
# Shown on the Grievance and Contact pages
FEENEST_PHONE = os.getenv("FEENEST_PHONE", "")
FEENEST_EMAIL = os.getenv("FEENEST_EMAIL", "")
GRIEVANCE_NAME = os.getenv("GRIEVANCE_NAME", "")
GRIEVANCE_EMAIL = os.getenv("GRIEVANCE_EMAIL", "")

# WhatsApp fee reminders (Meta WhatsApp Cloud API). All empty = WhatsApp reminders are off. See deploy/WHATSAPP.md.
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_ID = os.getenv("WHATSAPP_PHONE_ID", "")
WHATSAPP_TEMPLATE = os.getenv("WHATSAPP_TEMPLATE", "")
WHATSAPP_LANG = os.getenv("WHATSAPP_LANG", "en")
WHATSAPP_TEMPLATE_TE = os.getenv("WHATSAPP_TEMPLATE_TE", "")  # same 6 values, approved in Telugu
WHATSAPP_TEMPLATE_HI = os.getenv("WHATSAPP_TEMPLATE_HI", "")  # same 6 values, approved in Hindi
# SMS reminders (DLT registered provider). See core/sms.py
SMS_URL = os.getenv("SMS_URL", "").strip()
SMS_KEY = os.getenv("SMS_KEY", "")
SMS_SENDER = os.getenv("SMS_SENDER", "")
SMS_TEMPLATE_ID = os.getenv("SMS_TEMPLATE_ID", "")
SMS_TEXT = os.getenv("SMS_TEXT", "")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v21.0")
# What you charge a college for each WhatsApp message, added to its monthly plan bill (rupees).
WHATSAPP_PRICE = os.getenv("WHATSAPP_PRICE", "0.20")
BILL_DUE_DAYS = 10

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.getenv("HSTS_SECONDS", "3600"))
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    SESSION_COOKIE_HTTPONLY = True
    if not EMAIL_HOST:
        raise RuntimeError("Set EMAIL_HOST and the other email settings in .env before going live")
    if not DATABASE_URL:
        import warnings
        warnings.warn("DATABASE_URL is empty, so the live site is using the SQLite file. Use PostgreSQL for real colleges.")
