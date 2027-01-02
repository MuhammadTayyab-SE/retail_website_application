"""Minimal local foundation; no implicit credentials or database fallbacks."""

import os

from django.urls import reverse_lazy

from config.environment import configuration

_configuration = configuration(os.environ)
SECRET_KEY = _configuration["SECRET_KEY"]
DEBUG = _configuration["DEBUG"]
ALLOWED_HOSTS = _configuration["ALLOWED_HOSTS"]
CSRF_TRUSTED_ORIGINS = _configuration["CSRF_TRUSTED_ORIGINS"]
DATABASES = _configuration["DATABASES"]
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.sitemaps",
    "django.contrib.staticfiles",
    "catalog",
    "checkout",
    "access.apps.AccessConfig",
    "notifications.apps.NotificationsConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.security_headers.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "access.audit.AuditMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "catalog.views.deal_navigation",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
STATIC_URL = "static/"
STATIC_ROOT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "staticfiles")
CUSTOMER_ACCOUNT_ORIGIN = _configuration["CUSTOMER_ACCOUNT_ORIGIN"]
CUSTOMER_DEV_EMAIL_OUTBOX = _configuration["CUSTOMER_DEV_EMAIL_OUTBOX"]
CUSTOMER_GOOGLE_CLIENT_ID = _configuration["CUSTOMER_GOOGLE_CLIENT_ID"]
CUSTOMER_GOOGLE_CLIENT_SECRET = _configuration["CUSTOMER_GOOGLE_CLIENT_SECRET"]
EMAIL_HOST = _configuration["EMAIL_HOST"]
EMAIL_PORT = _configuration["EMAIL_PORT"]
EMAIL_HOST_USER = _configuration["EMAIL_HOST_USER"]
EMAIL_HOST_PASSWORD = _configuration["EMAIL_HOST_PASSWORD"]
DEFAULT_FROM_EMAIL = _configuration["DEFAULT_FROM_EMAIL"]
if CUSTOMER_DEV_EMAIL_OUTBOX:
    EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
    EMAIL_FILE_PATH = os.path.join(os.path.dirname(STATIC_ROOT), ".local", "customer-outbox")
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 5
PASSWORD_RESET_TIMEOUT = 3600
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG and CUSTOMER_ACCOUNT_ORIGIN.startswith(
    "https://"
)
SESSION_COOKIE_HTTPONLY = True
BEHIND_HTTPS_PROXY = _configuration["BEHIND_HTTPS_PROXY"]
if BEHIND_HTTPS_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    # Hosting checks call the app directly, without the proxy's header.
    SECURE_REDIRECT_EXEMPT = [r"^health/$"]
    SECURE_HSTS_SECONDS = _configuration["HSTS_SECONDS"]
SESSION_COOKIE_SAMESITE = "Lax"
ADMIN_SIGN_IN_CODES = _configuration["ADMIN_SIGN_IN_CODES"]
PUSH_PRIVATE_KEY = _configuration["PUSH_PRIVATE_KEY"]
# Django only prints errors in debug mode. The hosting service keeps what is printed here.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"line": {"format": "{asctime} {levelname} {name} {message}", "style": "{"}},
    "filters": {"live": {"()": "django.utils.log.RequireDebugFalse"}},
    "handlers": {
        "live": {"class": "logging.StreamHandler", "formatter": "line", "filters": ["live"]}
    },
    "root": {"handlers": ["live"], "level": "WARNING"},
    # Missing pages are ordinary on the internet and would hide real errors.
    "loggers": {"django.request": {"level": "ERROR"}},
}
ROOT_URLCONF = "config.urls"
AUTHENTICATION_BACKENDS = ["access.backends.RoleBackend"]
LOGIN_REDIRECT_URL = reverse_lazy("admin:index")
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
USE_TZ = True
TIME_ZONE = "Asia/Karachi"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

MEDIA_ROOT = os.environ.get(
    "MEDIA_ROOT", os.path.join(os.path.dirname(os.path.dirname(__file__)), "media")
)
MEDIA_URL = "/media/"
STORAGES = {
    "default": {"BACKEND": "catalog.image_files.PhotoStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
