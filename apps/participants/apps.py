"""Participants app: flexible identity, encrypted NIK, grade 1-12 enrollment, and screening targets."""
from django.apps import AppConfig


class ParticipantsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.participants"
    verbose_name = "Peserta & Sasaran"
