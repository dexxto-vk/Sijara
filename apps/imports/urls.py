"""URL patterns for Smart Import Engine."""
from django.urls import path

from apps.imports import views

app_name = "imports"

urlpatterns = [
    path("", views.import_center, name="center"),
    path("<uuid:batch_id>/mapping/", views.import_mapping, name="mapping"),
    path("<uuid:batch_id>/status/", views.import_job_status, name="status"),
    path("<uuid:batch_id>/", views.import_detail, name="detail"),
    path("<uuid:batch_id>/gagal.csv", views.export_error_rows, name="error_csv"),
]
