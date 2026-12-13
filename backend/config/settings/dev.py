import os

from django.core.exceptions import ImproperlyConfigured

from config.settings.base import *  # noqa: F403

DEBUG = os.environ.get("DEBUG", "true").lower() in {"1", "true", "yes"}
SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
if not SECRET_KEY:
    raise ImproperlyConfigured(
        "Set SECRET_KEY from a local environment file before starting Django."
    )
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
