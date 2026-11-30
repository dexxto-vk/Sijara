"""Lifecycle app: append-only audit trail (S1) and retention/archiving (S6)."""
from django.apps import AppConfig


class LifecycleConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.lifecycle"
    verbose_name = "Audit & Siklus Data"
