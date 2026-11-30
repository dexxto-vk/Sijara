"""Schools app: master schools, spelling aliases, and multi-teacher memberships."""
from django.apps import AppConfig


class SchoolsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.schools"
    verbose_name = "Sekolah & Keanggotaan"
