"""Simulation environment settings (synthetic prototype, shared DB cache, MFA optional by default)."""
import os

from .base import *  # noqa: F401, F403

SIJARA_ENVIRONMENT = "SIMULATION"
DEBUG = False
REQUIRE_PRIVILEGED_MFA = os.environ.get("REQUIRE_PRIVILEGED_MFA", "False").lower() == "true"

# Shared multi-worker rate-limiting cache backed by PostgreSQL/DB (no LocMemCache across Gunicorn workers)
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "sijara_cache_table",
    }
}

SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "False").lower() == "true"
CSRF_COOKIE_SECURE = os.environ.get("CSRF_COOKIE_SECURE", "False").lower() == "true"
SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", "False").lower() == "true"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
