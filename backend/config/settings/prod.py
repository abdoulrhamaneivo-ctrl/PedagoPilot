import os

from django.core.exceptions import ImproperlyConfigured

from config.settings.base import *  # noqa: F403

DEBUG = False
# Neon pooled URLs use PgBouncer transaction pooling. PostgreSQL server-side
# cursors cannot survive that transaction boundary, so Django QuerySet.iterator()
# must use regular cursors in production.
DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
DEPLOYMENT_SECRET_KEY = os.environ.get("SECRET_KEY", "")
SECRET_KEY = DEPLOYMENT_SECRET_KEY
if (
    not SECRET_KEY
    or SECRET_KEY.startswith("replace-this-development-only-key")
    or len(SECRET_KEY) < 43
):
    # Render's generated base64 256-bit value is 44 characters and already has
    # sufficient entropy for Django's signing key.
    raise ImproperlyConfigured(
        "A deployment SECRET_KEY of at least 43 characters must be supplied."
    )

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
# Render probes this endpoint over its internal HTTP network. Exempting only
# the non-sensitive health route lets those probes receive 200 without
# weakening HTTPS enforcement for application traffic.
SECURE_REDIRECT_EXEMPT = [r"^health/$"]


def _boolean_environment_setting(name: str, default: bool) -> bool:
    value = os.environ.get(name, "true" if default else "false").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean value.")


SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "0"))
if SECURE_HSTS_SECONDS < 0:
    raise ImproperlyConfigured("SECURE_HSTS_SECONDS must not be negative.")
SECURE_HSTS_INCLUDE_SUBDOMAINS = _boolean_environment_setting(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS", False
)
SECURE_HSTS_PRELOAD = _boolean_environment_setting("SECURE_HSTS_PRELOAD", False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
