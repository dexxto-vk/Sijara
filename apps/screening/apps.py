"""Screening app: configurable versioned clinical scoring engine (MMYS 10-18 active; PHQ-4/SRQ-20/EPDS future-ready)."""
from django.apps import AppConfig


class ScreeningConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.screening"
    verbose_name = "Mesin Skoring Klinis"
