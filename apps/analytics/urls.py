"""URL configuration for Analytics, Dashboards, Report Builder, and Private Report Downloads."""
from django.urls import path

from apps.analytics import views

app_name = "analytics"

urlpatterns = [
    path("dashboard/", views.master_dashboard_view, name="master_dashboard"),
    path("cakupan/", views.coverage_dashboard_view, name="coverage"),
    path("risiko-kasus/", views.risk_and_case_analytics_view, name="risk_cases"),
    path("kualitas-data/", views.data_quality_view, name="data_quality"),
    path("laporan/builder/", views.report_builder_view, name="report_builder"),
    path("laporan/", views.report_center_view, name="report_center"),
    path("laporan/<uuid:report_id>/unduh/", views.download_report_run_view, name="download_report"),
]
