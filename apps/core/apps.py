"""Core app: shared utilities, context processors, and error handlers."""
from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = "Inti SIJARA"
