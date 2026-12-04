"""
Django settings for ahaarbonton project.
"""

import json
import math
import os
import secrets
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from django.contrib.messages import constants as messages
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


def _environment_flag(name, default=False, environ=None):
    environ = os.environ if environ is None else environ
    value = environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean value.")


def _security_configuration(environ=None):
    environ = os.environ if environ is None else environ
    debug = _environment_flag("DJANGO_DEBUG", default=False, environ=environ)
    secret_key = environ.get("DJANGO_SECRET_KEY")
    if not secret_key:
        if not debug:
            raise ImproperlyConfigured(
                "DJANGO_SECRET_KEY is required when DJANGO_DEBUG is disabled."
            )
        # Local-only fallback: random per process, so it cannot become a
        # production credential or a stable secret accidentally checked in.
        secret_key = secrets.token_urlsafe(50)

    configured_hosts = environ.get("DJANGO_ALLOWED_HOSTS")
    if configured_hosts is None:
        allowed_hosts = ["localhost", "127.0.0.1", "[::1]"]
    else:
        allowed_hosts = [
            host.strip()
            for host in configured_hosts.split(",")
            if host.strip()
        ]
        if not allowed_hosts:
            raise ImproperlyConfigured(
                "DJANGO_ALLOWED_HOSTS must not be empty."
            )
    return {
        "DEBUG": debug,
        "SECRET_KEY": secret_key,
        "ALLOWED_HOSTS": allowed_hosts,
    }


_security_settings = _security_configuration()
DEBUG = _security_settings["DEBUG"]
SECRET_KEY = _security_settings["SECRET_KEY"]
ALLOWED_HOSTS = _security_settings["ALLOWED_HOSTS"]


def _database_configuration(environ=None):
    """Build a database config without opening a connection."""
    environ = os.environ if environ is None else environ
    database_url = environ.get("DATABASE_URL")
    if database_url:
        try:
            parsed = urlparse(database_url)
            port = parsed.port
        except ValueError as error:
            raise ImproperlyConfigured(
                "DATABASE_URL contains an invalid hostname or port."
            ) from error
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise ImproperlyConfigured(
                "DATABASE_URL must use the postgres or postgresql scheme."
            )
        database_name = unquote(parsed.path.lstrip("/"))
        if not database_name or not parsed.hostname:
            raise ImproperlyConfigured(
                "DATABASE_URL must include a database name and hostname."
            )
        config = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": database_name,
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname,
            "PORT": str(port or ""),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
        sslmode = (parse_qs(parsed.query).get("sslmode") or [""])[0]
        if sslmode:
            config["OPTIONS"] = {"sslmode": sslmode}
        return config

    engine = environ.get("DB_ENGINE", "sqlite").strip().lower()
    if engine in {"postgres", "postgresql"}:
        required = ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_HOST")
        missing = [key for key in required if not environ.get(key)]
        if missing:
            raise ImproperlyConfigured(
                "Missing PostgreSQL settings: " + ", ".join(missing)
            )
        config = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": environ["POSTGRES_DB"],
            "USER": environ["POSTGRES_USER"],
            "PASSWORD": environ.get("POSTGRES_PASSWORD", ""),
            "HOST": environ["POSTGRES_HOST"],
            "PORT": environ.get("POSTGRES_PORT", ""),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
        sslmode = environ.get("POSTGRES_SSLMODE")
        if sslmode:
            config["OPTIONS"] = {"sslmode": sslmode}
        return config
    if engine != "sqlite":
        raise ImproperlyConfigured(
            "DB_ENGINE must be sqlite, postgres, or postgresql."
        )
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": environ.get("DJANGO_SQLITE_PATH", BASE_DIR / "db.sqlite3"),
    }


def _require_postgres_outside_debug(database_config, debug):
    if not debug and database_config["ENGINE"] == "django.db.backends.sqlite3":
        raise ImproperlyConfigured(
            "A PostgreSQL DATABASE_URL or explicit PostgreSQL environment "
            "configuration is required when DJANGO_DEBUG is disabled."
        )
    return database_config


def _ngo_matching_configuration(environ=None):
    environ = os.environ if environ is None else environ
    default_weights = {
        "distance": 30,
        "category": 25,
        "availability_capacity": 20,
        "expiry_urgency": 15,
        "quantity_compatibility": 10,
    }
    configured_weights = environ.get("NGO_MATCHING_WEIGHTS")
    if configured_weights:
        try:
            overrides = json.loads(configured_weights)
        except json.JSONDecodeError as error:
            raise ImproperlyConfigured(
                "NGO_MATCHING_WEIGHTS must be a JSON object."
            ) from error
        if not isinstance(overrides, dict) or set(overrides) - set(default_weights):
            raise ImproperlyConfigured(
                "NGO_MATCHING_WEIGHTS contains invalid matching factors."
            )
        weights = {**default_weights, **overrides}
    else:
        weights = default_weights

    if any(
        isinstance(weight, bool)
        or not isinstance(weight, (int, float))
        or not math.isfinite(weight)
        or weight < 0
        for weight in weights.values()
    ) or not math.isclose(sum(weights.values()), 100, abs_tol=0.000001):
        raise ImproperlyConfigured(
            "NGO_MATCHING_WEIGHTS must be non-negative and total 100."
        )

    def positive_float(name, default, maximum):
        try:
            value = float(environ.get(name, default))
        except (TypeError, ValueError) as error:
            raise ImproperlyConfigured(f"{name} must be a positive number.") from error
        if not math.isfinite(value) or value <= 0 or value > maximum:
            raise ImproperlyConfigured(f"{name} is outside its valid range.")
        return value

    try:
        buffer_minutes = int(environ.get("NGO_MATCHING_PICKUP_BUFFER_MINUTES", "15"))
    except (TypeError, ValueError) as error:
        raise ImproperlyConfigured(
            "NGO_MATCHING_PICKUP_BUFFER_MINUTES must be an integer."
        ) from error
    if not 0 <= buffer_minutes <= 1440:
        raise ImproperlyConfigured(
            "NGO_MATCHING_PICKUP_BUFFER_MINUTES must be between 0 and 1440."
        )

    return {
        "weights": weights,
        "max_distance_km": positive_float(
            "NGO_MATCHING_MAX_DISTANCE_KM",
            "50",
            20037.5,
        ),
        "travel_speed_kmh": positive_float(
            "NGO_MATCHING_TRAVEL_SPEED_KMH",
            "25",
            300,
        ),
        "pickup_buffer_minutes": buffer_minutes,
        "expiry_urgency_hours": positive_float(
            "NGO_MATCHING_EXPIRY_URGENCY_HOURS",
            "24",
            8760,
        ),
    }


DATABASES = {
    "default": _require_postgres_outside_debug(
        _database_configuration(),
        debug=DEBUG,
    ),
}

_ngo_matching_settings = _ngo_matching_configuration()
NGO_MATCHING_WEIGHTS = _ngo_matching_settings["weights"]
NGO_MATCHING_MAX_DISTANCE_KM = _ngo_matching_settings["max_distance_km"]
NGO_MATCHING_TRAVEL_SPEED_KMH = _ngo_matching_settings["travel_speed_kmh"]
NGO_MATCHING_PICKUP_BUFFER_MINUTES = _ngo_matching_settings[
    "pickup_buffer_minutes"
]
NGO_MATCHING_EXPIRY_URGENCY_HOURS = _ngo_matching_settings[
    "expiry_urgency_hours"
]

# Application definition
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "users",
    "Food",
    "delivery",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.PrivateResponseCacheControlMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "ahaar_bonton.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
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

WSGI_APPLICATION = "ahaar_bonton.wsgi.application"

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = "/static/"
STATICFILES_DIRS = [os.path.join(BASE_DIR, "static")]
STATIC_ROOT = os.path.join(BASE_DIR, "staticfiles")

# Media files
MEDIA_URL = "/media/"
MEDIA_ROOT = os.path.join(BASE_DIR, "media")

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Custom user model (to be created in the next phase)
AUTH_USER_MODEL = "core.CustomUser"

# Custom authentication backends (email/phone + default)
AUTHENTICATION_BACKENDS = [
    "users.backends.EmailOrPhoneBackend",
]

# Auth redirects
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/login/"

# Local notifications stay in memory instead of writing OTPs/message bodies to
# terminal logs. Production delivery is enabled only with explicit environment
# configuration.
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    (
        "django.core.mail.backends.locmem.EmailBackend"
        if DEBUG
        else "django.core.mail.backends.smtp.EmailBackend"
    ),
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
try:
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
except ValueError as error:
    raise ImproperlyConfigured("EMAIL_PORT must be an integer.") from error
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = _environment_flag("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = _environment_flag("EMAIL_USE_SSL", default=False)
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled.")
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL",
    "no-reply@annasetu.local" if DEBUG else "",
)

_default_csrf_origins = [
    "http://localhost",
    "http://localhost:8000",
    "http://localhost:18000",
    "http://127.0.0.1",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:18000",
    "http://10.0.2.2",
    "http://10.0.2.2:8000",
    "http://10.0.2.2:18000",
    "capacitor://localhost",
]
CSRF_TRUSTED_ORIGINS = _default_csrf_origins + [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# Django messages CSS tag mapping
MESSAGE_TAGS = {
    messages.INFO: "message-info",
    messages.SUCCESS: "message-success",
    messages.WARNING: "message-warning",
    messages.ERROR: "message-error",
}

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    if _environment_flag("DJANGO_SECURE", default=False):
        SECURE_SSL_REDIRECT = True
        SECURE_HSTS_SECONDS = 31536000
        SECURE_HSTS_INCLUDE_SUBDOMAINS = True
        SECURE_HSTS_PRELOAD = True
        X_FRAME_OPTIONS = "DENY"
        if _environment_flag("DJANGO_TRUST_PROXY_SSL_HEADER", default=False):
            SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
