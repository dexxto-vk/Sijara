"""Selectors for Retention Dashboard and Archive Manager search with strict RBAC."""
from django.core.exceptions import PermissionDenied
from django.db.models import Q, QuerySet

from apps.retention.models import ArchiveRecord, LifecycleState, RetentionBatch, RetentionExport
from apps.retention.policies import evaluate_retention_eligibility, get_active_retention_policy


def search_archives(
    *,
    user,
    query: str = "",
    school_id: str = "",
    calendar_year: str = "",
    instrument_code: str = "",
    case_status: str = "",
    restored: str = "",
) -> QuerySet[ArchiveRecord]:
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Guru tidak memiliki akses ke Manajer Arsip klinis.")

    qs = ArchiveRecord.objects.select_related("school", "batch", "created_by", "restored_by").all()
    q = (query or "").strip()
    if q:
        qs = qs.filter(
            Q(archive_code__icontains=q)
            | Q(original_case_code__icontains=q)
            | Q(original_participant_sijara_id__icontains=q)
            | Q(school__name__icontains=q)
        )
    if school_id:
        qs = qs.filter(school_id=school_id)
    if calendar_year and str(calendar_year).isdigit():
        qs = qs.filter(calendar_year=int(calendar_year))
    if instrument_code:
        qs = qs.filter(instrument_code=instrument_code)
    if case_status:
        qs = qs.filter(original_case_status=case_status)
    if restored == "yes":
        qs = qs.filter(is_restored=True)
    elif restored == "no":
        qs = qs.filter(is_restored=False)
    return qs


def get_retention_dashboard_stats(*, user, reference_year: int | None = None) -> dict:
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengakses Dashboard Retensi Data.")

    pol = get_active_retention_policy()
    elig = evaluate_retention_eligibility(reference_year=reference_year, policy=pol)
    return {
        "policy": pol,
        "reference_year": elig["reference_year"],
        "previous_operational_year": elig["reference_year"] - 1,
        "cutoff_year": elig["cutoff_year"],
        "retained_screenings": elig["active_screenings_count"],
        "expired_eligible_screenings": len(elig["expired_eligible_screenings"]),
        "held_screenings": len(elig["held_screenings"]),
        "review_required_screenings": len(elig["review_required_screenings"]),
        "cases_requiring_archive": len(elig["unresolved_cases_to_archive"]),
        "archived_cases_total": ArchiveRecord.objects.filter(is_restored=False).count(),
        "completed_exports": RetentionExport.objects.filter(verified=True).count(),
        "batches_pending_purge": RetentionBatch.objects.filter(lifecycle_state=LifecycleState.PURGE_PENDING).count(),
        "batches_purged": RetentionBatch.objects.filter(lifecycle_state=LifecycleState.PURGED).count(),
        "expired_sensitive_reports": len(elig["expired_sensitive_reports"]),
        "expired_nonsensitive_reports": len(elig["expired_nonsensitive_reports"]),
    }
