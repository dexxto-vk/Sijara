"""URL patterns for participants, school transfers, targets, and screening search."""
from django.urls import path

from apps.participants import views

app_name = "participants"

urlpatterns = [
    path("", views.participant_list, name="list"),
    path("cari-pilihan/", views.participant_picker_search, name="picker_search"),
    path("<uuid:participant_id>/", views.participant_detail, name="detail"),
    path("sasaran/", views.target_list, name="targets"),
    path("skrining/", views.screening_search_list, name="screenings"),
]
