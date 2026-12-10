"""Root URL configuration for SIJARA."""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from apps.core.views import healthz_ready_view, healthz_view

handler403 = "apps.accounts.views.access_denied_view"

urlpatterns = [
    path("healthz/", healthz_view, name="healthz"),
    path("healthz/ready/", healthz_ready_view, name="healthz_ready"),
    path("", RedirectView.as_view(pattern_name="accounts:post_login_redirect", permanent=False)),
    path("", include("apps.accounts.urls")),
    path("sekolah/", include("apps.schools.urls")),
    path("peserta/", include("apps.participants.urls")),
    path("import/", include("apps.imports.urls")),
    path("skrining/", include("apps.screening.urls")),
    path("kasus/", include("apps.cases.urls")),
    path("dokumen/", include("apps.documentation.urls")),
    path("notifikasi/", include("apps.notifications.urls")),
    path("analitik/", include("apps.analytics.urls")),
    path("retensi/", include("apps.retention.urls")),
]

if getattr(settings, "ENABLE_DJANGO_ADMIN", False):
    urlpatterns.insert(1, path("django-admin/", admin.site.urls))
