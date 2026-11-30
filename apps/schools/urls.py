"""URL patterns for schools app."""
from django.urls import path

from apps.schools import views

app_name = "schools"

urlpatterns = [
    path("", views.school_list, name="list"),
]
