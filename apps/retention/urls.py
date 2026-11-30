"""URL configuration for Data Retention, Encrypted Archive Manager, and Governance Policy."""
from django.urls import path

from apps.retention import views

app_name = "retention"

urlpatterns = [
    path("dashboard/", views.retention_dashboard_view, name="dashboard"),
    path("arsip/", views.archive_manager_view, name="archives"),
    path("arsip/<uuid:archive_id>/unduh/", views.download_archive_view, name="download_archive"),
    path("kebijakan/", views.retention_policy_view, name="policy"),
]
