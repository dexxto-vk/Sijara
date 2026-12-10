"""Base settings for SIJARA modular monolith."""
import json
import os
from pathlib import Path

import dj_database_url

from config.version import SIJARA_VERSION  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SIJARA_ENVIRONMENT = os.environ.get("SIJARA_ENVIRONMENT", "LOCAL")

SECRET_KEY = os.environ.get(
    "SECRET_KEY",
    "django-insecure-sijara-local-dev-only-change-in-production",
)
DEBUG = False
ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if h.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # SIJARA modular apps
    "apps.core",
    "apps.audit",
    "apps.lifecycle",
    "apps.schools",
    "apps.accounts",
    "apps.participants",
    "apps.imports",
    "apps.screening",
    "apps.cases",
    "apps.documentation",
    "apps.notifications",
    "apps.analytics",
    "apps.retention",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.PrivilegedMFAEnforcementMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.SecurityHeadersAndCSPMiddleware",
]

ROOT_URLCONF = "config.urls"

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
                "apps.core.context_processors.shell_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DEFAULT_DB_URL = os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'db.sqlite3'}")
DATABASES = {
    "default": dj_database_url.parse(DEFAULT_DB_URL, conn_max_age=600),
}

AUTH_USER_MODEL = "accounts.User"

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "id"
TIME_ZONE = os.environ.get("TIME_ZONE", "Asia/Jakarta")
USE_I18N = True
USE_TZ = True

# WhiteNoise serves ONLY static assets; PRIVATE_STORAGE_ROOT is never exposed via static/media URLs
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

PRIVATE_STORAGE_ROOT = Path(os.environ.get("PRIVATE_STORAGE_ROOT", BASE_DIR / "private_storage"))
ARCHIVE_ROOT = Path(os.environ.get("ARCHIVE_ROOT", BASE_DIR / "archives"))

# External tamper-evident deletion ledger & independent checkpoint
# Strictly stored OUTSIDE PRIVATE_STORAGE_ROOT and outside DB backup snapshots (SIJARA v0.8.3)
DELETION_LEDGER_DIR = Path(os.environ.get("DELETION_LEDGER_DIR", BASE_DIR / "external_governance"))
DELETION_LEDGER_PATH = Path(
    os.environ.get("DELETION_LEDGER_PATH", DELETION_LEDGER_DIR / "deletion_ledger.jsonl")
)
DELETION_LEDGER_CHECKPOINT_PATH = Path(
    os.environ.get(
        "DELETION_LEDGER_CHECKPOINT_PATH",
        DELETION_LEDGER_DIR / "checkpoints" / "deletion_ledger.checkpoint.json",
    )
)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:post_login_redirect"
LOGOUT_REDIRECT_URL = "accounts:login"

# Session & cookie hardening
TRUSTED_PROXY_COUNT = int(os.environ.get("TRUSTED_PROXY_COUNT", "0"))
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.environ.get("SESSION_COOKIE_AGE", "28800"))  # 8 hours
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_SAVE_EVERY_REQUEST = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "sijara-cache",
    }
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "[{asctime}] {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
}

# Cryptographic key separation (4 independent secrets or 5+ distinct explicit keys in staging/production)
SIJARA_MASTER_KEY = os.environ.get("SIJARA_MASTER_KEY", "")
SIJARA_MASTER_KEY_PREVIOUS = os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
NIK_ENCRYPTION_KEY = os.environ.get("NIK_ENCRYPTION_KEY", SECRET_KEY)
NIK_ENCRYPTION_KEY_ID = os.environ.get("NIK_ENCRYPTION_KEY_ID", "k1")
NIK_ENCRYPTION_KEY_PREVIOUS = os.environ.get("NIK_ENCRYPTION_KEY_PREVIOUS", "")
NIK_HASH_PEPPER = os.environ.get("NIK_HASH_PEPPER", SECRET_KEY)
NIK_HASH_PEPPER_PREVIOUS = os.environ.get("NIK_HASH_PEPPER_PREVIOUS", "")

ARCHIVE_ENCRYPTION_KEY = os.environ.get("ARCHIVE_ENCRYPTION_KEY", f"{SECRET_KEY}:archive-dev-separate")
ARCHIVE_ENCRYPTION_KEY_ID = os.environ.get("ARCHIVE_ENCRYPTION_KEY_ID", "ak1")
ARCHIVE_ENCRYPTION_KEY_PREVIOUS = os.environ.get("ARCHIVE_ENCRYPTION_KEY_PREVIOUS", "")

# Privileged MFA (ADMIN & PJ_KESWA)
REQUIRE_PRIVILEGED_MFA = os.environ.get("REQUIRE_PRIVILEGED_MFA", "False").lower() == "true"
MFA_ENCRYPTION_KEY = os.environ.get("MFA_ENCRYPTION_KEY", f"{SECRET_KEY}:mfa-dev-separate")
MFA_ENCRYPTION_KEY_ID = os.environ.get("MFA_ENCRYPTION_KEY_ID", "mk1")
MFA_ENCRYPTION_KEY_PREVIOUS = os.environ.get("MFA_ENCRYPTION_KEY_PREVIOUS", "")
MFA_ISSUER_NAME = os.environ.get("MFA_ISSUER_NAME", "SIJARA Puskesmas Cilandak")

# Encrypted Backup at Rest (SIJARA_BKP_V1)
BACKUP_ENCRYPTION_KEY = os.environ.get("BACKUP_ENCRYPTION_KEY", f"{SECRET_KEY}:backup-dev-separate")
BACKUP_ENCRYPTION_KEY_ID = os.environ.get("BACKUP_ENCRYPTION_KEY_ID", "bk1")
BACKUP_ENCRYPTION_KEY_PREVIOUS = os.environ.get("BACKUP_ENCRYPTION_KEY_PREVIOUS", "")

# External Tamper-Evident Deletion Ledger HMAC-SHA256 Key (5th distinct key)
DELETION_LEDGER_HMAC_KEY = os.environ.get("DELETION_LEDGER_HMAC_KEY", f"{SECRET_KEY}:ledger-dev-separate")
DELETION_LEDGER_HMAC_KEY_ID = os.environ.get("DELETION_LEDGER_HMAC_KEY_ID", "lk1")
DELETION_LEDGER_HMAC_KEY_PREVIOUS = os.environ.get("DELETION_LEDGER_HMAC_KEY_PREVIOUS", "")

# Async Import Worker thresholds (commits >500 rows & uploads >1MB run in DB-backed worker)
IMPORT_ASYNC_ROW_THRESHOLD = int(os.environ.get("IMPORT_ASYNC_ROW_THRESHOLD", "500"))
IMPORT_ASYNC_STAGING_BYTES = int(os.environ.get("IMPORT_ASYNC_STAGING_BYTES", str(1024 * 1024)))
ENABLE_DJANGO_ADMIN = os.environ.get("ENABLE_DJANGO_ADMIN", "True").lower() == "true"
HEALTH_DIAGNOSTICS_TOKEN = os.environ.get("HEALTH_DIAGNOSTICS_TOKEN", "")

# Explicit Benchmark Database Allowlist (NEVER rely on DB name substrings alone)
_DEFAULT_BENCHMARK_ALLOWLIST = [
    {"engine": "postgresql", "host": "127.0.0.1", "name": "sijara_bench_isolated"},
    {"engine": "postgresql", "host": "localhost", "name": "sijara_bench_isolated"},
    {"engine": "postgresql", "host": "127.0.0.1", "name": "sijara_ci_bench"},
    {"engine": "sqlite", "host": "", "name": ":memory:"},
]
_ENV_BENCH_ALLOWLIST = os.environ.get("BENCHMARK_ALLOWED_DATABASES", "").strip()
BENCHMARK_ALLOWED_DATABASES = (
    json.loads(_ENV_BENCH_ALLOWLIST) if _ENV_BENCH_ALLOWLIST else _DEFAULT_BENCHMARK_ALLOWLIST
)
