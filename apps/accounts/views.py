"""Views for SIJARA auth, Admin Approval Center, and role-scoped dashboards with S3 scoring + S4 case management stats."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.accounts.forms import LoginForm, PublicRegistrationForm
from apps.accounts.mfa import (
    admin_reset_user_mfa,
    begin_mfa_enrollment,
    confirm_mfa_enrollment,
    is_mfa_throttled,
    is_privileged_user,
    verify_mfa_token,
)
from apps.accounts.models import MFADevice, User
from apps.accounts.permissions import require_roles
from apps.accounts.services import (
    approve_user,
    clear_failed_login,
    deactivate_user,
    is_login_throttled,
    record_failed_login,
    register_public_user,
    reject_user,
)
from apps.analytics.selectors import get_teacher_school_analytics
from apps.audit.services import AuditLog, record_audit
from apps.cases.selectors import get_case_dashboard_stats, visible_teacher_coordination_summary
from apps.core.security import validate_safe_redirect_url
from apps.participants.models import Enrollment, Participant, TargetMember, TargetSet
from apps.schools.models import School
from apps.schools.selectors import authorized_school_ids, visible_schools
from apps.screening.selectors import get_dashboard_scoring_stats, visible_teacher_results_sanitized


def _client_ip(request) -> str:
    """Return client IP safely without trusting client-spoofable X-Forwarded-For unless behind trusted proxies."""
    remote_addr = (request.META.get("REMOTE_ADDR") or "127.0.0.1").strip()
    trusted_proxies = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    if trusted_proxies <= 0:
        return remote_addr
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if not xff:
        return remote_addr
    chain = [part.strip() for part in xff.split(",") if part.strip()]
    if not chain:
        return remote_addr
    idx = max(0, len(chain) - trusted_proxies)
    return chain[idx]


def login_view(request):
    if request.user.is_authenticated and request.user.is_approved:
        return redirect("accounts:post_login_redirect")

    ip = _client_ip(request)
    email_post = (request.POST.get("email") or "").lower().strip()

    if request.method == "POST" and is_login_throttled(ip, email_post):
        messages.error(request, "Terlalu banyak percobaan login gagal. Coba lagi dalam beberapa menit.")
        return render(request, "accounts/login.html", {"form": LoginForm(request=request)}, status=429)

    form = LoginForm(request=request, data=request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            user = form.get_user()
            clear_failed_login(ip, user.email)
            login(request, user)
            request.session["user_session_version"] = user.session_version
            request.session["fresh_auth_ts"] = int(__import__("time").time())
            request.session.pop("mfa_verified_user_id", None)
            request.session.pop("mfa_verified_session_version", None)
            record_audit(
                actor=user,
                action="auth.login",
                object_type="User",
                object_id=user.id,
                summary=f"Login berhasil ({user.get_role_display()})",
            )
            if getattr(settings, "REQUIRE_PRIVILEGED_MFA", False) and is_privileged_user(user):
                has_mfa = MFADevice.objects.filter(user=user, is_confirmed=True).exists()
                return redirect("accounts:mfa_verify" if has_mfa else "accounts:mfa_enroll")
            next_url = request.POST.get("next") or request.GET.get("next")
            safe_next = validate_safe_redirect_url(request, next_url, reverse("accounts:post_login_redirect"))
            return redirect(safe_next)
        if form.is_pending_user:
            return redirect("accounts:pending_approval")
        record_failed_login(ip, email_post)

    return render(request, "accounts/login.html", {"form": form})


def register_view(request):
    if request.user.is_authenticated and request.user.is_approved:
        return redirect("accounts:post_login_redirect")

    form = PublicRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        register_public_user(
            email=cd["email"],
            full_name=cd["full_name"],
            password=cd["password1"],
            role=cd["role"],
            phone=cd["phone"],
            institution=cd.get("institution") or "",
            assigned_school=cd.get("assigned_school"),
        )
        return redirect("accounts:pending_approval")

    return render(request, "accounts/register.html", {"form": form})


def pending_approval_view(request):
    return render(request, "accounts/pending.html")


def access_denied_view(request, exception=None):
    return render(request, "errors/403.html", status=403)


@login_required
def profile_view(request):
    if not request.user.is_approved:
        raise PermissionDenied("Akun belum disetujui.")
    schools = visible_schools(request.user) if request.user.is_guru_role else None
    return render(
        request,
        "accounts/profile.html",
        {"assigned_schools": schools, "active_nav": "profile"},
    )


@login_required
def logout_view(request):
    if request.method == "POST":
        record_audit(
            actor=request.user,
            action="auth.logout",
            object_type="User",
            object_id=request.user.id,
            summary="Logout dari sistem",
        )
        logout(request)
    return redirect("accounts:login")


@login_required
def post_login_redirect(request):
    if not request.user.is_approved:
        logout(request)
        return redirect("accounts:pending_approval")
    if request.user.is_guru_role:
        return redirect("accounts:guru_dashboard")
    return redirect("accounts:puskesmas_dashboard")


def _sum_effective_targets(target_sets_qs) -> int:
    """Compute effective target total in 2 DB queries (eliminates N+1 per-TargetSet COUNT)."""
    agg_total = (
        target_sets_qs.filter(mode=TargetSet.Mode.AGGREGATE).aggregate(total=Sum("target_count"))["total"] or 0
    )
    indiv_total = TargetMember.objects.filter(
        target_set__in=target_sets_qs.filter(mode=TargetSet.Mode.INDIVIDUAL),
        eligibility_status=TargetMember.Eligibility.ELIGIBLE,
    ).count()
    return int(agg_total) + int(indiv_total)


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def puskesmas_dashboard(request):
    schools_count = visible_schools(request.user).count()
    participants_count = Participant.objects.count()
    total_targets = _sum_effective_targets(TargetSet.objects.all())
    pending_count = User.objects.filter(approval_status=User.ApprovalStatus.PENDING).count()
    recent_audits = AuditLog.objects.select_related("actor")[:10]
    scoring_stats = get_dashboard_scoring_stats(user=request.user)
    case_stats = get_case_dashboard_stats(user=request.user)
    coverage_pct = round((scoring_stats["unique_participants"] / total_targets) * 100, 1) if total_targets > 0 else 0.0
    return render(
        request,
        "portal_puskesmas/dashboard.html",
        {
            "schools_count": schools_count,
            "participants_count": participants_count,
            "total_targets": total_targets,
            "coverage_pct": coverage_pct,
            "scoring_stats": scoring_stats,
            "case_stats": case_stats,
            "pending_count": pending_count,
            "recent_audits": recent_audits,
            "active_nav": "dashboard",
        },
    )


@require_roles(User.Role.ADMIN)
def admin_approvals(request):
    if request.method == "POST":
        target_id = request.POST.get("user_id")
        decision = request.POST.get("decision")
        school_id = request.POST.get("school_id") or None
        target_user = get_object_or_404(User, id=target_id)
        try:
            if decision == "approve":
                school = get_object_or_404(School, id=school_id) if school_id else target_user.assigned_school
                approve_user(admin_user=request.user, target_user=target_user, school=school)
                messages.success(request, f"Akun {target_user.full_name} disetujui.")
            elif decision == "reject":
                reject_user(admin_user=request.user, target_user=target_user)
                messages.info(request, f"Pendaftaran {target_user.full_name} ditolak.")
            elif decision == "deactivate":
                deactivate_user(admin_user=request.user, target_user=target_user)
                messages.warning(request, f"Akun {target_user.full_name} dinonaktifkan.")
        except (PermissionDenied, ValidationError) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("accounts:admin_approvals")

    q = (request.GET.get("q") or "").strip()
    role_filter = (request.GET.get("role") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()

    users_qs = User.objects.select_related("verified_by", "assigned_school").prefetch_related("school_memberships__school")
    if q:
        users_qs = users_qs.filter(
            Q(full_name__icontains=q) | Q(email__icontains=q) | Q(institution__icontains=q)
        )
    if role_filter:
        users_qs = users_qs.filter(role=role_filter)
    if status_filter:
        users_qs = users_qs.filter(approval_status=status_filter)

    pending_users = users_qs.filter(approval_status=User.ApprovalStatus.PENDING)
    schools = School.objects.filter(active=True)

    return render(
        request,
        "portal_puskesmas/admin_approvals.html",
        {
            "pending_users": pending_users,
            "all_users": users_qs[:50],
            "schools": schools,
            "q": q,
            "role_filter": role_filter,
            "status_filter": status_filter,
            "role_choices": User.Role.choices,
            "status_choices": User.ApprovalStatus.choices,
            "active_nav": "approvals",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def audit_log_view(request):
    logs = AuditLog.objects.select_related("actor")[:60]
    return render(
        request,
        "portal_puskesmas/audit.html",
        {"logs": logs, "active_nav": "audit"},
    )


# =====================================================================
# PORTAL GURU: 4 MENU READ-ONLY KHUSUS SEKOLAH YANG DITUGASKAN
# =====================================================================
def _guru_school_metrics(user):
    school_ids = authorized_school_ids(user)
    schools = visible_schools(user)
    student_count = (
        Enrollment.objects.filter(school_id__in=school_ids, is_current=True)
        .values("participant_id")
        .distinct()
        .count()
    )
    target_total = _sum_effective_targets(TargetSet.objects.filter(school_id__in=school_ids))
    coordination = visible_teacher_coordination_summary(user=user)
    return schools, student_count, target_total, coordination


@require_roles(User.Role.GURU, read_only=True)
def guru_dashboard(request):
    schools, student_count, target_total, coordination = _guru_school_metrics(request.user)
    school_analytics = get_teacher_school_analytics(user=request.user)
    teacher_chart_data = {
        "anxiety": [
            school_analytics["anxiety_suppressed"]["NORMAL"]["chart_value"],
            school_analytics["anxiety_suppressed"]["RINGAN"]["chart_value"],
            school_analytics["anxiety_suppressed"]["BERAT"]["chart_value"],
        ],
        "depression": [
            school_analytics["depression_suppressed"]["NORMAL"]["chart_value"],
            school_analytics["depression_suppressed"]["RINGAN"]["chart_value"],
            school_analytics["depression_suppressed"]["BERAT"]["chart_value"],
        ],
    }
    return render(
        request,
        "portal_guru/module.html",
        {
            "schools": schools,
            "student_count": student_count,
            "target_total": target_total,
            "coordination": coordination,
            "school_analytics": school_analytics,
            "teacher_chart_data": teacher_chart_data,
            "module_title": "Dashboard Sekolah",
            "module_note": "Menampilkan metrik khusus sekolah Anda secara baca-saja dengan proteksi kelompok kecil (n < 5 disamarkan).",
            "active_nav": "guru_dashboard",
            "is_dashboard": True,
        },
    )


@require_roles(User.Role.GURU, read_only=True)
def guru_hasil_skrining(request):
    schools, student_count, target_total, coordination = _guru_school_metrics(request.user)
    q = (request.GET.get("q") or "").strip()
    all_safe_rows = visible_teacher_results_sanitized(request.user, query=q)
    page_obj = Paginator(all_safe_rows, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "portal_guru/module.html",
        {
            "schools": schools,
            "student_count": student_count,
            "target_total": target_total,
            "coordination": coordination,
            "safe_rows": page_obj.object_list,
            "page_obj": page_obj,
            "q": q,
            "module_title": "Hasil Skrining",
            "module_note": "Status kelengkapan dan koordinasi skrining khusus sekolah Anda tanpa NIK, kategori klinis individual, atau detail indikator risiko spesifik.",
            "active_nav": "guru_hasil",
            "view_mode": "hasil",
        },
    )


@require_roles(User.Role.GURU, read_only=True)
def guru_indikator_risiko(request):
    """
    Privacy-hardened teacher coordination view (Section 5.6 / P08-MED-05):
    - NEVER exposes unauthorized individual student identities from raw screening risk flags
      (prevents re-identification of n < 5 small-cell groups shown on the aggregate dashboard).
    - Shows aggregate suppressed coordination count (n < 5 masked) with generalized non-clinical status.
    - Individual student rows are restricted strictly to Puskesmas-authorized SchoolCopy documents
      or AUTHORIZED_SCHOOL_VIEW coordination follow-ups.
    """
    from django.db.models import Q

    from apps.cases.models import SchoolSupportAuthorization
    from apps.participants.models import ScreeningRecord
    from apps.schools.selectors import authorized_school_ids
    from apps.screening.models import ScreeningResult
    from apps.screening.selectors import TEACHER_GENERALIZED_RISK_STATUS

    schools, student_count, target_total, coordination = _guru_school_metrics(request.user)
    school_ids = authorized_school_ids(request.user)
    raw_attention_count = (
        ScreeningResult.objects.filter(
            is_latest=True,
            screening__school_id__in=school_ids,
            screening__consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        )
        .filter(
            Q(anxiety_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
            | Q(depression_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
            | Q(risk_indicators__isnull=False)
        )
        .distinct()
        .count()
    )
    suppressed_attention = {
        "display": "<5" if 0 < raw_attention_count < 5 else str(raw_attention_count),
        "suppressed": 0 < raw_attention_count < 5,
    }

    # P09-02: Individual rows strictly restricted to authorized_teacher_case_ids(request.user)
    # (enforces assigned_school_counselor == request.user, active status, AND excludes DECLINED consent!)
    from apps.screening.selectors import authorized_teacher_case_ids

    allowed_case_ids = authorized_teacher_case_ids(request.user)
    active_auths = list(
        SchoolSupportAuthorization.objects.filter(
            case_id__in=allowed_case_ids,
            school_id__in=school_ids,
            assigned_school_counselor=request.user,
            status__in=[
                SchoolSupportAuthorization.Status.AUTHORIZED,
                SchoolSupportAuthorization.Status.MONITORING,
            ],
        ).select_related("case", "case__participant", "school")
    )
    auth_by_case_id = {auth.case_id: auth for auth in active_auths}
    follow_ups_by_case_id: dict = {}
    for fu in coordination.get("school_follow_ups", []):
        if fu.case_id not in allowed_case_ids:
            continue
        follow_ups_by_case_id.setdefault(fu.case_id, []).append(fu)

    def _collect_case_follow_up_summaries(case_id) -> list[str]:
        summaries: list[str] = []
        for fu_item in follow_ups_by_case_id.get(case_id, []):
            txt = (fu_item.school_summary or "").strip()
            if txt and txt not in summaries:
                summaries.append(txt)
        return summaries

    authorized_entries = []
    seen_case_ids = set()
    for doc in coordination.get("approved_documents", []):
        if doc.case_id not in allowed_case_ids:
            continue
        seen_case_ids.add(doc.case_id)
        linked_auth = auth_by_case_id.get(doc.case_id)
        summary_parts = [
            p
            for p in (
                doc.description,
                linked_auth.sanitized_guidance_notes if linked_auth else "",
                *_collect_case_follow_up_summaries(doc.case_id),
            )
            if p
        ]
        authorized_entries.append(
            {
                "participant_name": doc.case.participant.full_name,
                "school_name": doc.case.school.name,
                "issued_at": doc.created_at,
                "summary": " · ".join(summary_parts) if summary_parts else TEACHER_GENERALIZED_RISK_STATUS,
                "document": doc,
                "support_authorization": linked_auth,
                "generalized_risk_status": TEACHER_GENERALIZED_RISK_STATUS,
            }
        )
    for auth in active_auths:
        if auth.case_id in seen_case_ids:
            continue
        seen_case_ids.add(auth.case_id)
        summary_parts = [
            p
            for p in (
                auth.sanitized_guidance_notes,
                *_collect_case_follow_up_summaries(auth.case_id),
            )
            if p
        ]
        authorized_entries.append(
            {
                "participant_name": auth.case.participant.full_name,
                "school_name": auth.school.name,
                "issued_at": auth.authorized_at or auth.created_at,
                "summary": " · ".join(summary_parts) if summary_parts else TEACHER_GENERALIZED_RISK_STATUS,
                "document": None,
                "support_authorization": auth,
                "generalized_risk_status": TEACHER_GENERALIZED_RISK_STATUS,
            }
        )
    for case_id, fu_list in follow_ups_by_case_id.items():
        if case_id in seen_case_ids:
            continue
        seen_case_ids.add(case_id)
        primary_fu = fu_list[0]
        fu_summaries = _collect_case_follow_up_summaries(case_id)
        authorized_entries.append(
            {
                "participant_name": primary_fu.case.participant.full_name,
                "school_name": primary_fu.case.school.name,
                "issued_at": primary_fu.activity_date,
                "summary": " · ".join(fu_summaries) if fu_summaries else TEACHER_GENERALIZED_RISK_STATUS,
                "document": None,
                "support_authorization": auth_by_case_id.get(case_id),
                "generalized_risk_status": TEACHER_GENERALIZED_RISK_STATUS,
            }
        )

    page_obj = Paginator(authorized_entries, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "portal_guru/module.html",
        {
            "schools": schools,
            "student_count": student_count,
            "target_total": target_total,
            "coordination": coordination,
            "attention_rows": page_obj.object_list,
            "attention_summary": suppressed_attention,
            "generalized_risk_status": TEACHER_GENERALIZED_RISK_STATUS,
            "page_obj": page_obj,
            "module_title": "Koordinasi & Indikator Risiko",
            "module_note": (
                "Ringkasan koordinasi sekolah dengan proteksi kelompok kecil (n < 5 disamarkan). "
                "Identitas individu siswa hanya ditampilkan apabila Puskesmas menerbitkan arahan resmi (SchoolCopy)."
            ),
            "active_nav": "guru_risiko",
            "view_mode": "risiko",
        },
    )


@require_roles(User.Role.GURU, read_only=True)
def guru_dokumentasi(request):
    schools, student_count, target_total, coordination = _guru_school_metrics(request.user)
    return render(
        request,
        "portal_guru/module.html",
        {
            "schools": schools,
            "student_count": student_count,
            "target_total": target_total,
            "coordination": coordination,
            "module_title": "Dokumentasi Tindak Lanjut",
            "module_note": "Hanya menampilkan salinan dokumen tersanitasi yang secara resmi diotorisasi Puskesmas untuk sekolah Anda.",
            "active_nav": "guru_dokumentasi",
            "view_mode": "dokumentasi",
        },
    )


# =====================================================================
# PRIVILEGED MFA VIEWS (ADMIN & PJ_KESWA)
# =====================================================================
@login_required
def mfa_enroll_view(request):
    if not is_privileged_user(request.user):
        raise PermissionDenied("Pendaftaran MFA hanya berlaku untuk akun ADMIN dan PJ Keswa.")

    # If user already has an active confirmed MFA device, require fresh auth AND MFA verification before re-enrollment!
    has_active = MFADevice.objects.filter(user=request.user, is_confirmed=True).exists()
    if has_active:
        mfa_verified = (
            request.session.get("mfa_verified_user_id") == str(request.user.id)
            and request.session.get("mfa_verified_session_version") == request.user.session_version
        )
        fresh_ts = request.session.get("fresh_auth_ts")
        is_fresh = bool(fresh_ts and (__import__("time").time() - int(fresh_ts)) <= 600)
        if getattr(settings, "REQUIRE_PRIVILEGED_MFA", False) and not mfa_verified:
            return redirect("accounts:mfa_verify")
        if not is_fresh:
            raise PermissionDenied("Autentikasi ulang diperlukan sebelum mendaftarkan ulang perangkat MFA aktif.")

    ip = _client_ip(request)
    if request.method == "POST":
        if is_mfa_throttled(request.user, ip):
            messages.error(request, "Terlalu banyak percobaan MFA gagal. Coba lagi beberapa menit lagi.")
            return render(request, "accounts/mfa_enroll.html", {}, status=429)
        otp_code = request.POST.get("otp_code", "")
        try:
            recovery_codes = confirm_mfa_enrollment(user=request.user, otp_code=otp_code, ip_addr=ip)
            request.session["user_session_version"] = request.user.session_version
            request.session["mfa_verified_user_id"] = str(request.user.id)
            request.session["mfa_verified_session_version"] = request.user.session_version
            messages.success(request, "MFA TOTP berhasil diaktifkan.")
            return render(request, "accounts/mfa_enroll.html", {"recovery_codes": recovery_codes})
        except ValidationError as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)

    data = begin_mfa_enrollment(user=request.user, reuse_existing_pending=True)
    return render(
        request,
        "accounts/mfa_enroll.html",
        {
            "secret_display": data["secret_display"],
            "provisioning_uri": data["provisioning_uri"],
            "has_existing_active": has_active,
        },
    )


@login_required
def mfa_verify_view(request):
    if not is_privileged_user(request.user):
        return redirect("accounts:post_login_redirect")
    if not MFADevice.objects.filter(user=request.user, is_confirmed=True).exists():
        return redirect("accounts:mfa_enroll")

    ip = _client_ip(request)
    if request.method == "POST":
        if is_mfa_throttled(request.user, ip):
            messages.error(request, "Terlalu banyak percobaan MFA gagal. Coba lagi beberapa menit lagi.")
            return render(request, "accounts/mfa_verify.html", {}, status=429)
        token = request.POST.get("token", "")
        try:
            verify_mfa_token(user=request.user, token=token, ip_addr=ip)
            request.session["user_session_version"] = request.user.session_version
            request.session["mfa_verified_user_id"] = str(request.user.id)
            request.session["mfa_verified_session_version"] = request.user.session_version
            return redirect("accounts:post_login_redirect")
        except ValidationError as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)

    return render(request, "accounts/mfa_verify.html")


@require_roles(User.Role.ADMIN)
def mfa_admin_reset_view(request, user_id):
    if request.method != "POST":
        raise PermissionDenied("Hanya metode POST yang diizinkan.")
    # Explicit defense-in-depth: require MFA-verified ADMIN session when REQUIRE_PRIVILEGED_MFA=True
    if getattr(settings, "REQUIRE_PRIVILEGED_MFA", False):
        mfa_ok = (
            request.session.get("mfa_verified_user_id") == str(request.user.id)
            and request.session.get("mfa_verified_session_version") == request.user.session_version
        )
        if not mfa_ok:
            raise PermissionDenied("Administrator wajib menyelesaikan verifikasi MFA sebelum mereset MFA pengguna lain.")
    target_user = get_object_or_404(User, id=user_id)
    justification = request.POST.get("justification", "")
    try:
        admin_reset_user_mfa(admin_user=request.user, target_user=target_user, justification=justification)
        messages.success(request, f"MFA untuk {target_user.full_name} berhasil direset dan sesi lama dicabut.")
    except (PermissionDenied, ValidationError) as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        messages.error(request, msg)
    return redirect("accounts:admin_approvals")
