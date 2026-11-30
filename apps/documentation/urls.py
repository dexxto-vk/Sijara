"""URL configuration for Follow-up Documentation & Private Documents."""
from django.urls import path

from apps.documentation import views

app_name = "documentation"

urlpatterns = [
    path("", views.document_management_view, name="list"),
    path("kasus/<uuid:case_id>/tindak-lanjut/", views.case_followups_view, name="case_followups"),
    path("<uuid:doc_id>/unduh/", views.download_document_view, name="download"),
]
