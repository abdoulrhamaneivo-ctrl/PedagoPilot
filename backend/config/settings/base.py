import ipaddress
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parents[2]


def _positive_integer_setting(name: str, default: int) -> int:
    raw_value = os.environ.get(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a positive integer.") from exc
    if value <= 0:
        raise ImproperlyConfigured(f"{name} must be a positive integer.")
    return value


def _boolean_setting(name: str, default: bool) -> bool:
    raw_value = os.environ.get(name, "true" if default else "false").strip().lower()
    if raw_value in {"1", "true", "yes", "on"}:
        return True
    if raw_value in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean value.")


def _optional_positive_integer_setting(name: str) -> int | None:
    raw_value = os.environ.get(name, "").strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a positive integer or blank.") from exc
    if value <= 0:
        raise ImproperlyConfigured(f"{name} must be a positive integer or blank.")
    return value


def _ip_address_list_setting(name: str) -> tuple[str, ...]:
    """Parse an optional comma-separated list of exact trusted proxy IPs."""
    raw_value = os.environ.get(name, "").strip()
    if not raw_value:
        return ()
    addresses: list[str] = []
    for item in raw_value.split(","):
        try:
            addresses.append(str(ipaddress.ip_address(item.strip())))
        except ValueError as exc:
            raise ImproperlyConfigured(f"{name} must contain valid IP addresses.") from exc
    return tuple(addresses)


DECLARATION_LATE_AFTER_HOURS = _positive_integer_setting("DECLARATION_LATE_AFTER_HOURS", 24)

PRIVATE_IMPORT_ROOT = Path(
    os.environ.get("PRIVATE_IMPORT_ROOT", "/var/lib/pedago-private/imports")
).expanduser()
# Keep malware scanning enabled unless an administrator explicitly disables it.
IMPORT_ANTIVIRUS_ENABLED = _boolean_setting("IMPORT_ANTIVIRUS_ENABLED", True)
CLAMAV_HOST = os.environ.get("CLAMAV_HOST", "").strip()
CLAMAV_PORT = _positive_integer_setting("CLAMAV_PORT", 3310)
try:
    CLAMAV_TIMEOUT_SECONDS = float(os.environ.get("CLAMAV_TIMEOUT_SECONDS", "5"))
except ValueError as exc:
    raise ImproperlyConfigured("CLAMAV_TIMEOUT_SECONDS must be a number.") from exc
if CLAMAV_TIMEOUT_SECONDS <= 0 or CLAMAV_TIMEOUT_SECONDS > 30:
    raise ImproperlyConfigured("CLAMAV_TIMEOUT_SECONDS must be greater than 0 and at most 30.")
IMPORT_DOWNLOAD_URL_TTL_SECONDS = _positive_integer_setting("IMPORT_DOWNLOAD_URL_TTL_SECONDS", 300)
if IMPORT_DOWNLOAD_URL_TTL_SECONDS > 900:
    raise ImproperlyConfigured("IMPORT_DOWNLOAD_URL_TTL_SECONDS must not exceed 900.")

IMPORT_LLM_PROVIDER = os.environ.get("IMPORT_LLM_PROVIDER", "disabled").strip().lower()
if IMPORT_LLM_PROVIDER not in {"disabled", "openrouter", "nvidia", "deepseek"}:
    raise ImproperlyConfigured(
        "IMPORT_LLM_PROVIDER must be 'disabled', 'openrouter', 'nvidia', or 'deepseek'."
    )
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
NVIDIA_API_KEY = os.environ.get("NVIDIA_API_KEY", "").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
IMPORT_LLM_MODEL = os.environ.get("IMPORT_LLM_MODEL", "deepseek-flash").strip()
if not IMPORT_LLM_MODEL or len(IMPORT_LLM_MODEL) > 120:
    raise ImproperlyConfigured("IMPORT_LLM_MODEL must contain 1–120 characters.")
IMPORT_LLM_TIMEOUT_SECONDS = _positive_integer_setting("IMPORT_LLM_TIMEOUT_SECONDS", 90)
if IMPORT_LLM_TIMEOUT_SECONDS > 180:
    raise ImproperlyConfigured("IMPORT_LLM_TIMEOUT_SECONDS must not exceed 180.")

# The import service enforces the exact 10 MiB file limit after multipart parsing.
DATA_UPLOAD_MAX_MEMORY_SIZE = 11 * 1024 * 1024

SECRET_KEY = os.environ.get("SECRET_KEY", "")
DEBUG = False
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]
# Render injects its public hostname at runtime; include it without accepting
# arbitrary Host headers or forcing the value to be duplicated in deployment config.
render_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if render_hostname and render_hostname not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(render_hostname)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.accounts.apps.AccountsConfig",
    "apps.referentiel.apps.ReferentielConfig",
    "apps.imports.apps.ImportsConfig",
    "apps.planning.apps.PlanningConfig",
    "apps.suivi.apps.SuiviConfig",
    "apps.progression.apps.ProgressionConfig",
    "apps.dashboard.apps.DashboardConfig",
    "apps.alerts.apps.AlertsConfig",
    "apps.reports.apps.ReportsConfig",
    "apps.assistant.apps.AssistantConfig",
    "apps.audit.apps.AuditConfig",
]

AUTH_USER_MODEL = "accounts.Utilisateur"

MIDDLEWARE = [
    "api.middleware.RequestIdMiddleware",
    "api.middleware.TrustedForwardedProtoMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "csp.middleware.CSPMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.SessionActivityMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

database_url = os.environ.get("DATABASE_URL", "").strip()
database_options: dict[str, object] = {"options": "-c timezone=UTC"}
if database_url:
    # Accept Neon/managed Postgres URLs as a server-side secret. Never log this
    # parsed structure because it contains the database password.
    parsed_database_url = urlsplit(database_url)
    if (
        parsed_database_url.scheme not in {"postgres", "postgresql"}
        or not parsed_database_url.hostname
        or not parsed_database_url.path.strip("/")
    ):
        raise ImproperlyConfigured("DATABASE_URL must be a PostgreSQL connection URL.")
    try:
        database_port = parsed_database_url.port or 5432
    except ValueError as exc:
        raise ImproperlyConfigured("DATABASE_URL contains an invalid port.") from exc
    database_query = parse_qs(parsed_database_url.query, keep_blank_values=True)
    ssl_mode = database_query.get("sslmode", ["require"])[0]
    if ssl_mode not in {"require", "verify-ca", "verify-full"}:
        raise ImproperlyConfigured("DATABASE_URL must require TLS for managed Postgres.")
    database_options.update({"sslmode": ssl_mode, "prepare_threshold": None})
    channel_binding = database_query.get("channel_binding", [""])[0]
    if channel_binding:
        database_options["channel_binding"] = channel_binding
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed_database_url.path.lstrip("/")),
            "USER": unquote(parsed_database_url.username or ""),
            "PASSWORD": unquote(parsed_database_url.password or ""),
            "HOST": parsed_database_url.hostname,
            "PORT": database_port,
            "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "0")),
            "OPTIONS": database_options,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "pedago_pilot"),
            "USER": os.environ.get("POSTGRES_USER", "pedago_pilot"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),
            "OPTIONS": database_options,
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 6},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

AUTH_SESSION_IDLE_TIMEOUT_SECONDS = int(os.environ.get("AUTH_SESSION_IDLE_TIMEOUT_SECONDS", "1800"))
AUTH_SESSION_ABSOLUTE_TIMEOUT_SECONDS = int(
    os.environ.get("AUTH_SESSION_ABSOLUTE_TIMEOUT_SECONDS", "28800")
)
AUTH_LOGIN_FAILURE_LIMIT = int(os.environ.get("AUTH_LOGIN_FAILURE_LIMIT", "5"))
AUTH_LOGIN_FAILURE_WINDOW_SECONDS = int(os.environ.get("AUTH_LOGIN_FAILURE_WINDOW_SECONDS", "900"))
AUTH_LOGIN_LOCKOUT_DELAYS_SECONDS = tuple(
    int(delay)
    for delay in os.environ.get("AUTH_LOGIN_LOCKOUT_DELAYS_SECONDS", "60,120,240,480,900").split(
        ","
    )
    if delay.strip()
)
AUTH_REAUTH_MAX_AGE_SECONDS = min(
    max(int(os.environ.get("AUTH_REAUTH_MAX_AGE_SECONDS", "300")), 1),
    300,
)

# Provisional EP-6 attention thresholds from the specification; both remain
# configurable by the Admin from the application after the operator decision.
DASHBOARD_DELAY_THRESHOLD_MINUTES = _positive_integer_setting(
    "DASHBOARD_DELAY_THRESHOLD_MINUTES", 240
)
DASHBOARD_UNREPORTED_AFTER_HOURS = _positive_integer_setting("DASHBOARD_UNREPORTED_AFTER_HOURS", 48)

# Only these direct peers may set X-Forwarded-Proto for Django's HTTPS detection.
SECURE_TRUSTED_PROXY_IPS = _ip_address_list_setting("SECURE_TRUSTED_PROXY_IPS")

# EP-8 uses dashboard thresholds for delayed declarations and module attention.
# The end-of-day reminder is fixed by decision at 18:00 Abidjan time.
ALERT_EMAIL_ENABLED = _boolean_setting("ALERT_EMAIL_ENABLED", False)
ALERT_EMAIL_MAX_ATTEMPTS = _positive_integer_setting("ALERT_EMAIL_MAX_ATTEMPTS", 3)
ALERT_REPORT_NO_MAKEUP_AFTER_DAYS = _positive_integer_setting(
    "ALERT_REPORT_NO_MAKEUP_AFTER_DAYS", 7
)
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
).strip()
EMAIL_HOST = os.environ.get("EMAIL_HOST", "").strip()
EMAIL_PORT = _positive_integer_setting("EMAIL_PORT", 587)
EMAIL_USE_TLS = _boolean_setting("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = _boolean_setting("EMAIL_USE_SSL", False)
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled.")
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "").strip()
EMAIL_TIMEOUT = _positive_integer_setting("EMAIL_TIMEOUT", 10)
PASSWORD_RESET_TIMEOUT = _positive_integer_setting("PASSWORD_RESET_TIMEOUT", 1800)
PASSWORD_RESET_URL = os.environ.get(
    "PASSWORD_RESET_URL", "http://localhost:3000/auth/split/reset-password"
).strip()
if not PASSWORD_RESET_URL.startswith(("http://", "https://")):
    raise ImproperlyConfigured("PASSWORD_RESET_URL must be an absolute HTTP(S) URL.")
if ALERT_EMAIL_ENABLED and (not EMAIL_HOST or not DEFAULT_FROM_EMAIL):
    raise ImproperlyConfigured(
        "ALERT_EMAIL_ENABLED requires EMAIL_HOST and DEFAULT_FROM_EMAIL to be configured."
    )

# Report files are stored outside the application/web roots and are served
# only through authenticated, scope-checked API responses. D8 archival keeps
# them without a deletion deadline.
REPORTS_ROOT = Path(os.environ.get("REPORTS_ROOT", "/var/lib/pedago-private/reports")).expanduser()
if not REPORTS_ROOT.is_absolute():
    raise ImproperlyConfigured("REPORTS_ROOT must be an absolute private directory.")
REPORTS_ROOT = REPORTS_ROOT.resolve()
_project_root = Path(os.environ.get("PROJECT_ROOT", BASE_DIR.parent)).expanduser().resolve()
if REPORTS_ROOT == _project_root or _project_root in REPORTS_ROOT.parents:
    raise ImproperlyConfigured("REPORTS_ROOT must be outside the application and web roots.")
ASSISTANT_TRUSTED_PROXY_IPS = _ip_address_list_setting("ASSISTANT_TRUSTED_PROXY_IPS")

SESSION_COOKIE_AGE = AUTH_SESSION_ABSOLUTE_TIMEOUT_SECONDS
SESSION_SAVE_EVERY_REQUEST = True

REDIS_CACHE_URL = os.environ.get("REDIS_CACHE_URL", "redis://localhost:6379/2")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_CACHE_URL,
        "TIMEOUT": None,
    }
}

LANGUAGE_CODE = "fr-CI"
TIME_ZONE = "Africa/Abidjan"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.accounts.api.authentication.ApiSessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "api.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "100/hour",
        "user": "1000/hour",
        "auth_login": os.environ.get("AUTH_LOGIN_THROTTLE_RATE", "10/hour"),
        "auth_reauth": os.environ.get("AUTH_REAUTH_THROTTLE_RATE", "30/hour"),
        "auth_password_reset": os.environ.get("AUTH_PASSWORD_RESET_THROTTLE_RATE", "5/hour"),
        "auth_password_change": os.environ.get("AUTH_PASSWORD_CHANGE_THROTTLE_RATE", "10/hour"),
        "referentiel_read": os.environ.get("REFERENTIEL_READ_THROTTLE_RATE", "1000/hour"),
        "referentiel_write": os.environ.get("REFERENTIEL_WRITE_THROTTLE_RATE", "60/hour"),
        "referentiel_teacher_candidate": os.environ.get(
            "REFERENTIEL_TEACHER_CANDIDATE_THROTTLE_RATE", "20/hour"
        ),
        "referentiel_ip": os.environ.get("REFERENTIEL_IP_THROTTLE_RATE", "200/hour"),
        "planning_read": os.environ.get("PLANNING_READ_THROTTLE_RATE", "1000/hour"),
        "planning_validate": os.environ.get("PLANNING_VALIDATE_THROTTLE_RATE", "30/hour"),
        "planning_ip": os.environ.get("PLANNING_IP_THROTTLE_RATE", "300/hour"),
        "suivi_read": os.environ.get("SUIVI_READ_THROTTLE_RATE", "1000/hour"),
        "suivi_sign": os.environ.get("SUIVI_SIGN_THROTTLE_RATE", "30/hour"),
        "suivi_rectify": os.environ.get("SUIVI_RECTIFY_THROTTLE_RATE", "30/hour"),
        "suivi_director": os.environ.get("SUIVI_DIRECTOR_THROTTLE_RATE", "60/hour"),
        "suivi_ip": os.environ.get("SUIVI_IP_THROTTLE_RATE", "300/hour"),
        "progression_read": os.environ.get("PROGRESSION_READ_THROTTLE_RATE", "1000/hour"),
        "progression_write": os.environ.get("PROGRESSION_WRITE_THROTTLE_RATE", "30/hour"),
        "progression_ip": os.environ.get("PROGRESSION_IP_THROTTLE_RATE", "300/hour"),
        "reports_create": os.environ.get("REPORTS_CREATE_THROTTLE_RATE", "20/hour"),
        "reports_read": os.environ.get("REPORTS_READ_THROTTLE_RATE", "300/hour"),
        "reports_ip": os.environ.get("REPORTS_IP_THROTTLE_RATE", "300/hour"),
        # Reads and conversation creation must not consume the paid LLM message
        # budget; the three scopes are independent to avoid locking the chat
        # after normal page navigation.
        "assistant_conversation_create": os.environ.get(
            "ASSISTANT_CONVERSATION_CREATE_THROTTLE_RATE", "30/hour"
        ),
        "assistant_conversation_read": os.environ.get(
            "ASSISTANT_CONVERSATION_READ_THROTTLE_RATE", "600/hour"
        ),
        "assistant_message_create": os.environ.get(
            "ASSISTANT_MESSAGE_CREATE_THROTTLE_RATE", "30/hour"
        ),
        "assistant_ip": os.environ.get("ASSISTANT_IP_THROTTLE_RATE", "100/hour"),
        "alerts_read": os.environ.get("ALERTS_READ_THROTTLE_RATE", "1000/hour"),
        "alerts_write": os.environ.get("ALERTS_WRITE_THROTTLE_RATE", "60/hour"),
        "alerts_ip": os.environ.get("ALERTS_IP_THROTTLE_RATE", "200/hour"),
        "admin_audit_read": os.environ.get("ADMIN_AUDIT_READ_THROTTLE_RATE", "300/hour"),
        "imports_read": os.environ.get("IMPORTS_READ_THROTTLE_RATE", "1000/hour"),
        "imports_upload": os.environ.get("IMPORTS_UPLOAD_THROTTLE_RATE", "10/hour"),
        "imports_write": os.environ.get("IMPORTS_WRITE_THROTTLE_RATE", "60/hour"),
        "imports_download": os.environ.get("IMPORTS_DOWNLOAD_THROTTLE_RATE", "60/hour"),
        "imports_ip": os.environ.get("IMPORTS_IP_THROTTLE_RATE", "100/hour"),
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "PÉDAGO PILOT API",
    "DESCRIPTION": "API REST de suivi pédagogique.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "EnseignantStatutEnum": "apps.referentiel.models.Enseignant.Statut",
        "ModuleStatutEnum": "apps.referentiel.models.Module.Statut",
        "DeclarationStatutEnum": "apps.suivi.models.Declaration.Statut",
    },
}

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

CSP_DEFAULT_SRC = ("'self'",)
CSP_SCRIPT_SRC = ("'self'",)
CSP_STYLE_SRC = ("'self'",)
CSP_IMG_SRC = ("'self'", "data:")
CSP_FONT_SRC = ("'self'",)
CSP_CONNECT_SRC = ("'self'",)
CSP_FRAME_ANCESTORS = ("'none'",)

CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]
