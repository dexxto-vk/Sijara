"""Views for Retention Dashboard, Archive Manager & Search, Private Archive Download, and Admin Policy/LegalHold Console."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.analytics.selectors import SIMULATION_REPORT_LABEL, is_analytics_simulation_mode
from apps.retention.archive_services import (
    archive_unresolved_case,
    export_archive_for_download,
    restore_archived_case,
    rotate_archive_record_key,
)
from apps.retention.export_services import create_retention_export
from apps.retention.models import ArchiveRecord, LegalHold, LifecycleEvent, RetentionBatch, RetentionExport
from apps.retention.policies import (
    evaluate_retention_eligibility,
    get_active_retention_policy,
    place_legal_hold,
    update_retention_policy,
)
from apps.retention.purge_services import (
    create_retention_batch,
    execute_authorized_purge,
    generate_purge_preview,
    purge_expired_report_run_files,
)
from apps.retention.selectors import get_retention_dashboard_stats, search_archives
from apps.schools.models import School

STAFF_ROLES = (User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
RETENTION_MONITOR_ROLES = (User.Role.ADMIN, User.Role.PJ_KESWA)
ARCHIVE_WRITE_ROLES = {User.Role.ADMIN, User.Role.PJ_KESWA}


@require_roles(*RETENTION_MONITOR_ROLES)
def retention_dashboard_view(request):
    """
    Retention & Lifecycle Governance Dashboard.
    - ADMIN: full batch, export, purge preview, authorized purge, archive, and ReportRun cleanup controls.
    - PJ_KESWA: retention monitoring + archive unresolved case controls.
    - NAKES & GURU: strictly HTTP 403 Forbidden (NAKES only has read-only archive search/review).
    """
    if request.method == "POST":
        action = request.POST.get("action")
        # Strict RBAC enforcement BEFORE try/except so PermissionDenied always returns HTTP 403
        if action in {"create_batch", "run_export", "purge_preview", "execute_purge", "purge_expired_reports"}:
            if not request.user.is_admin_role:
                raise PermissionDenied("Hanya Administrator yang berwenang menjalankan aksi tata kelola retensi ini.")
        elif action == "archive_unresolved":
            if request.user.role not in ARCHIVE_WRITE_ROLES:
                raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang mengarsipkan kasus.")
        else:
            raise PermissionDenied("Aksi retensi tidak valid atau tidak diizinkan.")

        try:
            if action == "create_batch":
                ref_year = int(request.POST.get("reference_year") or 0) or None
                is_dry = request.POST.get("is_dry_run") == "yes"
                b = create_retention_batch(admin_user=request.user, reference_year=ref_year, is_dry_run=is_dry)
                messages.success(request, f"Batch retensi {b.batch_code} dibuat (tahun <= {b.cutoff_year}).")
            elif action == "archive_unresolved":
                b = get_object_or_404(RetentionBatch, id=request.POST.get("batch_id"))
                elig = evaluate_retention_eligibility(reference_year=b.reference_year)
                cnt = 0
                for c in elig["unresolved_cases_to_archive"]:
                    archive_unresolved_case(actor=request.user, case=c, batch=b)
                    cnt += 1
                messages.success(request, f"{cnt} kasus belum selesai (unresolved) berhasil diarsipkan terenkripsi.")
            elif action == "run_export":
                b = get_object_or_404(RetentionBatch, id=request.POST.get("batch_id"))
                fmt = request.POST.get("export_format") or RetentionExport.Format.PACKAGE
                exp = create_retention_export(actor=request.user, batch=b, export_format=fmt)
                messages.success(request, f"Export {exp.export_code} selesai & terverifikasi SHA-256.")
            elif action == "purge_preview":
                b = get_object_or_404(RetentionBatch, id=request.POST.get("batch_id"))
                res = generate_purge_preview(admin_user=request.user, batch=b)
                messages.info(request, f"Purge Preview dibuat ({len(res['snapshot']['screening_ids'])} kandidat, fp={res['fingerprint'][:12]}).")
            elif action == "execute_purge":
                b = get_object_or_404(RetentionBatch, id=request.POST.get("batch_id"))
                dry = request.POST.get("dry_run") == "yes"
                just = request.POST.get("justification", "")
                res = execute_authorized_purge(admin_user=request.user, batch=b, justification=just, dry_run=dry)
                if dry:
                    messages.info(request, f"Dry-run selesai: {res['would_delete_screenings']} kandidat siap hapus (tidak ada data diubah).")
                else:
                    messages.warning(request, f"Purge selesai: {res['deleted_screenings']} skrining dihapus permanen (manifest {res['deletion_manifest_code']}).")
            elif action == "purge_expired_reports":
                res = purge_expired_report_run_files(actor=request.user)
                messages.info(
                    request,
                    f"{res['purged_report_files']} berkas ReportRun kedaluwarsa dihapus aman "
                    f"(metadata tetap utuh; deletion ledger: {res['deletion_ledger_status']}).",
                )
        except (ValidationError, ValueError) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("retention:dashboard")

    stats = get_retention_dashboard_stats(user=request.user)
    batches = RetentionBatch.objects.select_related("created_by", "purge_authorized_by").all()[:20]
    events = LifecycleEvent.objects.select_related("actor", "batch").all()[:25]
    return render(
        request,
        "retention/dashboard.html",
        {
            "stats": stats,
            "batches": batches,
            "events": events,
            "simulation_report_label": SIMULATION_REPORT_LABEL if is_analytics_simulation_mode() else "",
            "active_nav": "retention_dashboard",
        },
    )


@require_roles(*STAFF_ROLES)
def archive_manager_view(request):
    """
    Archive Search & Review Manager.
    - NAKES: strictly read-only search/review (all POST mutations return HTTP 403).
    - PJ_KESWA: search/review + controlled restoration.
    - ADMIN: search/review + controlled restoration + archive key rotation.
    - GURU: strictly HTTP 403.
    """
    can_restore = request.user.role in ARCHIVE_WRITE_ROLES
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "restore":
            if not can_restore:
                raise PermissionDenied("NAKES hanya memiliki akses baca (read-only) pada arsip historis.")
        elif action == "rotate_key":
            if not request.user.is_admin_role:
                raise PermissionDenied("Hanya Administrator yang berwenang melakukan rotasi kunci enkripsi arsip.")
        else:
            raise PermissionDenied("Aksi arsip tidak valid atau tidak diizinkan.")

        arc = get_object_or_404(ArchiveRecord, id=request.POST.get("archive_id"))
        try:
            if action == "restore":
                reason = request.POST.get("restoration_reason", "")
                case = restore_archived_case(actor=request.user, archive_record=arc, reason=reason)
                messages.success(request, f"Arsip {arc.archive_code} direstorasi ke kasus asli {case.case_code}.")
            elif action == "rotate_key":
                rotate_archive_record_key(admin_user=request.user, archive_record=arc)
                messages.success(request, f"Kunci enkripsi arsip {arc.archive_code} berhasil dirotasi.")
        except ValidationError as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("retention:archives")

    qs = search_archives(
        user=request.user,
        query=request.GET.get("q", ""),
        school_id=request.GET.get("school", ""),
        calendar_year=request.GET.get("year", ""),
        restored=request.GET.get("restored", ""),
    )
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "retention/archives.html",
        {
            "page_obj": page_obj,
            "schools": School.objects.filter(active=True),
            "can_restore": can_restore,
            "q": request.GET.get("q", ""),
            "selected_school": request.GET.get("school", ""),
            "selected_year": request.GET.get("year", ""),
            "simulation_report_label": SIMULATION_REPORT_LABEL if is_analytics_simulation_mode() else "",
            "active_nav": "retention_archives",
        },
    )


@login_required
def download_archive_view(request, archive_id):
    """
    Least-privilege private archive download endpoint (ADMIN & PJ_KESWA only; NAKES & GURU blocked with 403).
    Requires POST with explicit written justification and records AuditLog + LifecycleEvent.
    """
    arc = get_object_or_404(ArchiveRecord, id=archive_id)
    if not request.user.is_approved or request.user.role not in {User.Role.ADMIN, User.Role.PJ_KESWA}:
        export_archive_for_download(user=request.user, archive_record=arc, justification="")
    if request.method != "POST":
        messages.error(request, "Unduhan paket arsip klinis wajib melalui formulir POST dengan justifikasi tertulis.")
        return redirect("retention:archives")
    justification = (request.POST.get("download_justification") or request.POST.get("justification") or "").strip()
    try:
        zip_bytes = export_archive_for_download(
            user=request.user,
            archive_record=arc,
            justification=justification,
        )
    except ValidationError as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        messages.error(request, msg)
        return redirect("retention:archives")

    resp = HttpResponse(zip_bytes, content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="{arc.archive_code}.zip"'
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "no-store, private"
    return resp


@require_roles(User.Role.ADMIN)
def retention_policy_view(request):
    policy = get_active_retention_policy()
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "update_policy":
                update_retention_policy(
                    admin_user=request.user,
                    operational_years_retained=int(request.POST.get("operational_years_retained", policy.operational_years_retained)),
                    sensitive_report_retention_days=int(request.POST.get("sensitive_report_retention_days", policy.sensitive_report_retention_days)),
                    nonsensitive_report_retention_days=int(request.POST.get("nonsensitive_report_retention_days", policy.nonsensitive_report_retention_days)),
                    backup_retention_days=int(request.POST.get("backup_retention_days", policy.backup_retention_days)),
                    production_purge_approved=(request.POST.get("production_purge_approved") == "yes"),
                    approval_note=request.POST.get("approval_note", ""),
                )
                messages.success(request, "Kebijakan retensi data diperbarui.")
            elif action == "place_hold":
                h = place_legal_hold(
                    admin_user=request.user,
                    target_type=request.POST.get("target_type", LegalHold.TargetType.SCREENING),
                    target_id=request.POST.get("target_id", ""),
                    reason=request.POST.get("reason", ""),
                )
                messages.success(request, f"Legal/Administrative Hold {h.hold_code} diaktifkan.")
        except (ValidationError, ValueError) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("retention:policy")

    holds = LegalHold.objects.select_related("placed_by").all()[:30]
    return render(
        request,
        "retention/policy.html",
        {
            "policy": policy,
            "holds": holds,
            "target_types": LegalHold.TargetType.choices,
            "simulation_report_label": SIMULATION_REPORT_LABEL if is_analytics_simulation_mode() else "",
            "active_nav": "retention_policy",
        },
    )
