"""Django settings for Campus360 – Smart College Management and Academic Automation Platform."""
import hashlib
import importlib.util
import os
import tempfile
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env", override=False)

IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV") or os.environ.get("VERCEL_URL"))


def _env_str(name: str, default: str = "") -> str:
    """Read an environment variable safely, trimming outer whitespace and matching quotes."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env_str(name, "")
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


DEBUG = _env_bool("DJANGO_DEBUG", default=False)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if DEBUG:
        # Local development fallback only; production must always set DJANGO_SECRET_KEY.
        SECRET_KEY = "django-insecure-campus360-local-dev-only-set-env-key"
    elif IS_VERCEL:
        seed = os.environ.get("VERCEL_PROJECT_ID") or os.environ.get("VERCEL_URL") or "campus360-vercel"
        SECRET_KEY = hashlib.sha256(f"campus360-ephemeral:{seed}".encode("utf-8")).hexdigest()
    else:
        raise RuntimeError("DJANGO_SECRET_KEY environment variable must be set when DJANGO_DEBUG=False.")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if host.strip()
]
if IS_VERCEL:
    for vercel_host in (
        ".vercel.app",
        _env_str("VERCEL_URL"),
        _env_str("VERCEL_BRANCH_URL"),
        _env_str("VERCEL_PROJECT_PRODUCTION_URL"),
    ):
        if vercel_host and vercel_host not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(vercel_host)

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if origin.strip()
]
if IS_VERCEL:
    if "https://*.vercel.app" not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append("https://*.vercel.app")
    for vercel_host in (
        _env_str("VERCEL_URL"),
        _env_str("VERCEL_BRANCH_URL"),
        _env_str("VERCEL_PROJECT_PRODUCTION_URL"),
    ):
        if vercel_host and f"https://{vercel_host}" not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(f"https://{vercel_host}")

INSTALLED_APPS = [
    *(["daphne"] if importlib.util.find_spec("daphne") else []),
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party apps
    *(["channels"] if importlib.util.find_spec("channels") else []),
    "rest_framework",
    "drf_spectacular",
    # Campus360 modular domain applications
    "apps.accounts",
    "apps.academics",
    "apps.students",
    "apps.faculty",
    "apps.attendance",
    "apps.examinations",
    "apps.assignments",
    "apps.notifications",
    "apps.placements",
    "apps.fees",
    "apps.complaints",
    "apps.analytics",
    "apps.ai_assistant",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.accounts.middleware.OpenAccessMiddleware",
]

ROOT_URLCONF = "campus360.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.accounts.context_processors.campus360_navigation",
            ],
        },
    },
]

WSGI_APPLICATION = "campus360.wsgi.application"
if not IS_VERCEL and importlib.util.find_spec("channels"):
    ASGI_APPLICATION = "campus360.asgi.application"

# Database configuration (PostgreSQL primary; optional SQLite toggle; /tmp writable on Vercel)
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_default_db_backend = "sqlite" if IS_VERCEL and not DATABASE_URL else "postgresql"
DB_BACKEND = (os.environ.get("DB_BACKEND") or "").strip().lower() or _default_db_backend
if IS_VERCEL and not DATABASE_URL and DB_BACKEND == "postgresql" and os.environ.get("DB_HOST", "127.0.0.1") in {"", "127.0.0.1", "localhost"}:
    DB_BACKEND = "sqlite"

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            conn_health_checks=True,
        )
    }
elif DB_BACKEND == "sqlite":
    sqlite_path = (
        Path(tempfile.gettempdir()) / "campus360.sqlite3"
        if IS_VERCEL
        else (BASE_DIR / os.environ.get("SQLITE_NAME", "db.sqlite3"))
    )
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_path,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("DB_NAME", "campus360_db"),
            "USER": os.environ.get("DB_USER", "postgres"),
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
            "PORT": os.environ.get("DB_PORT", "5432"),
            "CONN_MAX_AGE": 600,
            "CONN_HEALTH_CHECKS": True,
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Asia/Kolkata")
USE_I18N = False
USE_TZ = True

# Feature Flags for safely disabled optional / legacy modules
CAMPUS360_FEATURES = {
    "ML_RISK_PREDICTION": False,
    "PARENT_PORTAL": False,
    "SIMULATED_PAYMENT_GATEWAY": False,
    "CERTIFICATE_GENERATOR": False,
    "MULTI_LANGUAGE": False,
    "OFFLINE_SYNC": False,
    "BROWSER_PUSH_NOTIFICATIONS": False,
    "SMS_NOTIFICATIONS": False,
}

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = True
WHITENOISE_MANIFEST_STRICT = False
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

MEDIA_URL = "/media/"
MEDIA_ROOT = (Path(tempfile.gettempdir()) / "campus360_media") if IS_VERCEL else (BASE_DIR / "media")
PRIVATE_STORAGE_ROOT = (Path(tempfile.gettempdir()) / "campus360_private") if IS_VERCEL else (BASE_DIR / "private_uploads")
MAX_ACADEMIC_UPLOAD_SIZE_BYTES = int(os.environ.get("MAX_ACADEMIC_UPLOAD_SIZE_BYTES", str(10 * 1024 * 1024)))
ALLOWED_MATERIAL_EXTENSIONS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".txt", ".csv", ".zip", ".png", ".jpg", ".jpeg"}
ALLOWED_SUBMISSION_EXTENSIONS = {".pdf", ".doc", ".docx", ".txt", ".csv", ".zip", ".png", ".jpg", ".jpeg"}
ALLOWED_AI_DOCUMENT_EXTENSIONS = {".pdf", ".txt", ".md"}

# Phase 8: Gemini AI & Assistant settings (server-side only; never exposed to templates/JS)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
GEMINI_TIMEOUT_SECONDS = float(os.environ.get("GEMINI_TIMEOUT_SECONDS", "15"))
AI_RATE_LIMIT_PER_MINUTE = int(os.environ.get("AI_RATE_LIMIT_PER_MINUTE", "20"))

# Firebase & Cloud Firestore Configuration (optional; Campus360 works with SQLite/PostgreSQL without it)
FIREBASE_ENABLED = _env_bool("FIREBASE_ENABLED", default=False)
FIREBASE_PROJECT_ID = _env_str("FIREBASE_PROJECT_ID")
FIREBASE_DATABASE_ID = _env_str("FIREBASE_DATABASE_ID", "(default)") or "(default)"
FIREBASE_CREDENTIALS_PATH = _env_str("GOOGLE_APPLICATION_CREDENTIALS")
FIRESTORE_EMULATOR_HOST = _env_str("FIRESTORE_EMULATOR_HOST")
FIREBASE_GOOGLE_AUTO_PROVISION = _env_bool("FIREBASE_GOOGLE_AUTO_PROVISION", default=False)
FIREBASE_WEB_CONFIG = {
    "apiKey": _env_str("FIREBASE_API_KEY"),
    "authDomain": _env_str("FIREBASE_AUTH_DOMAIN"),
    "projectId": FIREBASE_PROJECT_ID,
    "storageBucket": _env_str("FIREBASE_STORAGE_BUCKET"),
    "messagingSenderId": _env_str("FIREBASE_MESSAGING_SENDER_ID"),
    "appId": _env_str("FIREBASE_APP_ID"),
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Session & Auth Configuration (institutional authentication enabled by default)
OPEN_ACCESS_MODE = _env_bool("OPEN_ACCESS_MODE", default=False)
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:dashboard_redirect"
LOGOUT_REDIRECT_URL = "accounts:login"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_SAVE_EVERY_REQUEST = True
SESSION_REMEMBER_AGE_SECONDS = int(os.environ.get("SESSION_REMEMBER_AGE_SECONDS", "1209600"))
SESSION_COOKIE_AGE = SESSION_REMEMBER_AGE_SECONDS
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
LOGIN_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "8"))
LOGIN_LOCKOUT_SECONDS = int(os.environ.get("LOGIN_LOCKOUT_SECONDS", "300"))

X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "apps.accounts.views.csrf_failure_view"

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_SSL_REDIRECT = _env_bool("SECURE_SSL_REDIRECT", default=False)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True)
    SECURE_HSTS_PRELOAD = _env_bool("SECURE_HSTS_PRELOAD", default=False)

# Email settings
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = _env_bool("EMAIL_USE_TLS", default=True)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Campus360 <noreply@campus360.local>")

# Django REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.accounts.permissions.OpenAccessSessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Campus360 Smart College Management API",
    "DESCRIPTION": "Role-scoped REST API for institutional administration, academics, attendance, exams, fees, placements, and AI workflows.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[{levelname}] {asctime} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO" if not DEBUG else "WARNING",
    },
}

# Phase 9: Real-time Channels, Redis Caching, Celery & Beat Schedule
USE_REDIS = _env_bool("USE_REDIS", default=False)
REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0").strip()

if USE_REDIS and REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {"hosts": [REDIS_URL]},
        }
    }
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "TIMEOUT": 300,
        }
    }
else:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels.layers.InMemoryChannelLayer",
        }
    }
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "campus360-local-cache",
            "TIMEOUT": 300,
        }
    }

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/1")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2")
CELERY_TASK_ALWAYS_EAGER = _env_bool("CELERY_TASK_ALWAYS_EAGER", default=not USE_REDIS)
CELERY_TASK_EAGER_PROPAGATES = _env_bool("CELERY_TASK_EAGER_PROPAGATES", default=False)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "daily-fee-due-reminders": {
        "task": "apps.notifications.tasks.send_scheduled_fee_due_reminders_task",
        "schedule": 86400.0,
    },
    "hourly-assignment-deadline-reminders": {
        "task": "apps.notifications.tasks.send_scheduled_assignment_deadline_reminders_task",
        "schedule": 3600.0,
    },
    "daily-attendance-shortage-scan": {
        "task": "apps.notifications.tasks.send_scheduled_attendance_shortage_reminders_task",
        "schedule": 86400.0,
    },
}
