"""URL patterns for participants & targets."""
from django.urls import path
from apps.participants import views

app_name = "participants"

urlpatterns = [
    path("", views.participant_list, name="list"),
    path("sasaran/", views.target_list, name="targets"),
]
