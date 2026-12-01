"""Local development settings (synthetic data only, MFA optional)."""
import os

from .base import *  # noqa: F401, F403

SIJARA_ENVIRONMENT = "LOCAL"
DEBUG = True
REQUIRE_PRIVILEGED_MFA = os.environ.get("REQUIRE_PRIVILEGED_MFA", "False").lower() == "true"
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
