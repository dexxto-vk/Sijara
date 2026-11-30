"""URL patterns for SIJARA auth, privileged MFA, Puskesmas portal, Admin approvals, and 4 Guru read-only modules."""
from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from apps.accounts import views

app_name = "accounts"

urlpatterns = [
    path("masuk/", views.login_view, name="login"),
    path("daftar/", views.register_view, name="register"),
    path("keluar/", views.logout_view, name="logout"),
    path("menunggu-persetujuan/", views.pending_approval_view, name="pending_approval"),
    path("profil/", views.profile_view, name="profile"),
    path("akses-ditolak/", views.access_denied_view, name="access_denied"),
    # Privileged MFA (ADMIN & PJ_KESWA)
    path("mfa/daftar/", views.mfa_enroll_view, name="mfa_enroll"),
    path("mfa/verifikasi/", views.mfa_verify_view, name="mfa_verify"),
    path("mfa/reset/<uuid:user_id>/", views.mfa_admin_reset_view, name="mfa_admin_reset"),
    path(
        "lupa-kata-sandi/",
        auth_views.PasswordResetView.as_view(
            template_name="accounts/password_reset_form.html",
            success_url=reverse_lazy("accounts:password_reset_done"),
        ),
        name="password_reset",
    ),
    path(
        "lupa-kata-sandi/terkirim/",
        auth_views.PasswordResetDoneView.as_view(template_name="accounts/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "reset-kata-sandi/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset-kata-sandi/selesai/",
        auth_views.PasswordResetCompleteView.as_view(template_name="accounts/password_reset_complete.html"),
        name="password_reset_complete",
    ),
    path("arahkan/", views.post_login_redirect, name="post_login_redirect"),
    path("dashboard/", views.puskesmas_dashboard, name="puskesmas_dashboard"),
    path("admin/persetujuan/", views.admin_approvals, name="admin_approvals"),
    path("audit/", views.audit_log_view, name="audit_log"),
    # Portal Guru: 4 menu read-only
    path("guru/dashboard/", views.guru_dashboard, name="guru_dashboard"),
    path("guru/hasil-skrining/", views.guru_hasil_skrining, name="guru_hasil"),
    path("guru/indikator-risiko/", views.guru_indikator_risiko, name="guru_risiko"),
    path("guru/dokumentasi/", views.guru_dokumentasi, name="guru_dokumentasi"),
]
