"""Local development settings (synthetic data only, MFA optional)."""
from .base import *  # noqa: F401, F403

SIJARA_ENVIRONMENT = "LOCAL"
DEBUG = True
REQUIRE_PRIVILEGED_MFA = False
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
