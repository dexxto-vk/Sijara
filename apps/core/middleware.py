"""Security headers (strict CSP with per-request nonce) and privileged MFA enforcement middleware."""
import secrets

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

MFA_EXEMPT_PREFIXES = (
    "/mfa/",
    "/keluar/",
    "/masuk/",
    "/daftar/",
    "/menunggu-persetujuan/",
    "/lupa-kata-sandi/",
    "/reset-kata-sandi/",
    "/healthz/",
    "/static/",
)


class SecurityHeadersAndCSPMiddleware:
    """Attach a per-request CSP nonce and strict security headers with zero external CDN origins."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        nonce = secrets.token_urlsafe(16)
        request.csp_nonce = nonce
        response = self.get_response(request)

        csp_directives = [
            "default-src 'self'",
            f"script-src 'self' 'nonce-{nonce}'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data:",
            "font-src 'self' data:",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
        response.setdefault("Content-Security-Policy", "; ".join(csp_directives))
        response.setdefault("X-Content-Type-Options", "nosniff")
        response.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        return response


class PrivilegedMFAEnforcementMiddleware:
    """
    Enforce TOTP MFA for authenticated ADMIN and PJ_KESWA users across ALL endpoints
    whenever settings.REQUIRE_PRIVILEGED_MFA is True (no alternate-endpoint bypasses).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, "REQUIRE_PRIVILEGED_MFA", False):
            return self.get_response(request)

        user = getattr(request, "user", None)
        if not user or not user.is_authenticated or not getattr(user, "is_approved", False):
            return self.get_response(request)

        if user.role not in {"ADMIN", "PJ_KESWA"}:
            return self.get_response(request)

        path = request.path or "/"
        if any(path.startswith(prefix) for prefix in MFA_EXEMPT_PREFIXES):
            return self.get_response(request)

        if request.session.get("mfa_verified_user_id") == str(user.id):
            return self.get_response(request)

        # Determine whether user needs initial enrollment or TOTP verification
        has_active_mfa = bool(
            getattr(user, "mfa_device", None) and user.mfa_device.is_confirmed
        ) if hasattr(user, "mfa_device") else False

        accept = request.headers.get("Accept", "")
        if "application/json" in accept or path.startswith("/api/"):
            return JsonResponse(
                {
                    "detail": "Verifikasi MFA wajib diselesaikan sebelum mengakses endpoint ini.",
                    "mfa_required": True,
                    "mfa_enrolled": has_active_mfa,
                },
                status=403,
            )

        target_name = "accounts:mfa_verify" if has_active_mfa else "accounts:mfa_enroll"
        return redirect(reverse(target_name))
