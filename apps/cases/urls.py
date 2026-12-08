"""URL configuration for Case Management & Referral Tracking."""
from django.urls import path

from apps.cases import views

app_name = "cases"

urlpatterns = [
    path("", views.case_list, name="list"),
    path("dashboard/", views.case_dashboard, name="dashboard"),
    path("penugasan/", views.case_assignments, name="assignments"),
    path("rujukan/", views.referral_tracking, name="referrals"),
    path("cari/", views.case_search, name="search"),
    path("export/", views.case_export_view, name="export"),
    path("dari-skrining/<uuid:screening_id>/", views.create_case_from_screening_view, name="create_from_screening"),
    path("<uuid:case_id>/", views.case_detail, name="detail"),
    path("<uuid:case_id>/timeline/", views.case_timeline, name="timeline"),
    path("<uuid:case_id>/otorisasi-sekolah/", views.authorize_school_support_view, name="authorize_school_support"),
    path("otorisasi-sekolah/<uuid:auth_id>/rujuk-kembali/", views.return_school_support_view, name="return_school_support"),
]
