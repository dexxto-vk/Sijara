"""URL configuration for In-App Notification Center."""
from django.urls import path

from apps.notifications import views

app_name = "notifications"

urlpatterns = [
    path("", views.notification_center, name="center"),
]
