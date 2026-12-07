"""Security headers (strict CSP with per-request nonce), per-user session version invalidation, and exact-endpoint privileged MFA enforcement middleware."""
import secrets

from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

# Exact endpoint-level exemptions only (NEVER exempt broad '/mfa/' prefix so '/mfa/reset/<id>/' stays protected!)
MFA_EXEMPT_EXACT_PATHS = {
    "/mfa/daftar/",
    "/mfa/verifikasi/",
    "/keluar/",
    "/masuk/",
    "/daftar/",
    "/menunggu-persetujuan/",
    "/lupa-kata-sandi/",
    "/lupa-kata-sandi/terkirim/",
    "/reset-kata-sandi/selesai/",
    "/healthz/",
}

MFA_EXEMPT_SAFE_PREFIXES = (
    "/static/",
    "/reset-kata-sandi/",
)


def _is_mfa_exempt_path(path: str) -> bool:
    normalized = path or "/"
    if normalized in MFA_EXEMPT_EXACT_PATHS:
        return True
    return any(normalized.startswith(prefix) for prefix in MFA_EXEMPT_SAFE_PREFIXES)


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
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False) and not (request.path or "").startswith("/static/"):
            response.setdefault("Cache-Control", "no-store, private")
            response.setdefault("Pragma", "no-cache")
        return response


class PrivilegedMFAEnforcementMiddleware:
    """
    Enforce:
    1. Per-user session_version invalidation (revokes only the affected user's sessions after MFA reset).
    2. Exact-endpoint TOTP MFA enforcement for ADMIN & PJ_KESWA when REQUIRE_PRIVILEGED_MFA=True.
       Sensitive endpoints such as /mfa/reset/<user_id>/ are NEVER exempted.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path or "/"

        if not user or not user.is_authenticated:
            return self.get_response(request)

        # 1. Per-user session_version check (revokes stale/pre-reset sessions without touching other users)
        current_ver = getattr(user, "session_version", 1)
        sess_ver = request.session.get("user_session_version")
        is_privileged = user.role in {"ADMIN", "PJ_KESWA"}
        mfa_required = bool(getattr(settings, "REQUIRE_PRIVILEGED_MFA", False))

        # Stale session after reset (current_ver > 1 or invalidated_at set) or mismatched version -> force logout
        session_stale = (
            (sess_ver is not None and sess_ver != current_ver)
            or (sess_ver is None and (current_ver > 1 or getattr(user, "mfa_session_invalidated_at", None) is not None))
        )
        if session_stale and path not in {"/masuk/", "/keluar/", "/healthz/"}:
            logout(request)
            accept = request.headers.get("Accept", "")
            if "application/json" in accept or path.startswith("/api/"):
                return JsonResponse(
                    {"detail": "Sesi Anda telah dibatalkan. Silakan masuk kembali."},
                    status=401,
                )
            return redirect(reverse("accounts:login"))

        if not mfa_required or not getattr(user, "is_approved", False) or not is_privileged:
            return self.get_response(request)

        if _is_mfa_exempt_path(path):
            return self.get_response(request)

        # Require BOTH matching user ID AND matching current session_version in MFA verification state
        mfa_ok = (
            request.session.get("mfa_verified_user_id") == str(user.id)
            and request.session.get("mfa_verified_session_version") == current_ver
        )
        if mfa_ok:
            return self.get_response(request)

        has_active_mfa = (
            bool(getattr(user, "mfa_device", None) and user.mfa_device.is_confirmed)
            if hasattr(user, "mfa_device")
            else False
        )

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
