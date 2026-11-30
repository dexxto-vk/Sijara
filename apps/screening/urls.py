"""URL patterns for Clinical Scoring Engine."""
from django.urls import path

from apps.screening import views

app_name = "screening"

urlpatterns = [
    path("algoritma/", views.algorithm_management, name="algorithms"),
    path("hasil/", views.scoring_results_list, name="results"),
]
