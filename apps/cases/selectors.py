"""Selectors for Case Search, Dashboard Aggregations, Unified Case Timeline, and Sanitized Teacher Views."""
import datetime

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, QuerySet
from django.db.models.functions import TruncMonth

from apps.cases.models import FollowUpCase
from apps.documentation.models import CaseDocument, FollowUpRecord, Visibility
from apps.participants.normalizers import normalize_name
from apps.schools.selectors import authorized_school_ids
from apps.screening.selectors import TEACHER_GENERALIZED_RISK_STATUS


def search_cases(
    *,
    user,
    query: str = "",
    school_id: str = "",
    period_id: str = "",
    school_year: str = "",
    status: str = "",
    priority: str = "",
    assigned_staff_id: str = "",
    unassigned_only: bool = False,
    referral_status: str = "",
    has_followup: str = "",
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    screening_date: datetime.date | None = None,
    month: str = "",
    quarter: str = "",
    semester: str = "",
    year: str = "",
) -> QuerySet[FollowUpCase]:
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengakses pencarian kasus klinis.")

    qs = FollowUpCase.objects.select_related(
        "participant",
        "school",
        "reporting_period",
        "assigned_staff",
        "source_screening",
        "source_result",
        "priority_assigned_by",
    ).prefetch_related("linked_risk_indicators", "referrals", "follow_ups")

    q = (query or "").strip()
    if q:
        norm = normalize_name(q)
        qs = qs.filter(
            Q(case_code__icontains=q)
            | Q(participant__sijara_id__icontains=q)
            | Q(participant__normalized_name__icontains=norm)
            | Q(participant__full_name__icontains=q)
            | Q(school__name__icontains=q)
        )
    if school_id:
        qs = qs.filter(school_id=school_id)
    if period_id:
        qs = qs.filter(reporting_period_id=period_id)
    if school_year:
        qs = qs.filter(participant__enrollments__school_year__icontains=school_year.strip())
    if status:
        qs = qs.filter(status=status)
    if priority:
        qs = qs.filter(priority=priority)
    if unassigned_only:
        qs = qs.filter(assigned_staff__isnull=True)
    elif assigned_staff_id:
        qs = qs.filter(assigned_staff_id=assigned_staff_id)
    if referral_status:
        qs = qs.filter(referrals__status=referral_status)
    if has_followup == "yes":
        qs = qs.filter(follow_ups__isnull=False)
    elif has_followup == "no":
        qs = qs.filter(follow_ups__isnull=True)
    if screening_date:
        qs = qs.filter(source_screening__screening_date=screening_date)
    if date_from:
        qs = qs.filter(case_created_date__gte=date_from)
    if date_to:
        qs = qs.filter(case_created_date__lte=date_to)
    if year and str(year).isdigit():
        qs = qs.filter(case_created_date__year=int(year))
    if month and str(month).isdigit():
        qs = qs.filter(case_created_date__month=int(month))
    if quarter and str(quarter).isdigit():
        q_num = int(quarter)
        m_start = (q_num - 1) * 3 + 1
        qs = qs.filter(case_created_date__month__gte=m_start, case_created_date__month__lte=m_start + 2)
    if semester and str(semester).isdigit():
        s_num = int(semester)
        if s_num == 1:
            qs = qs.filter(case_created_date__month__lte=6)
        elif s_num == 2:
            qs = qs.filter(case_created_date__month__gte=7)

    return qs.distinct()


def get_case_dashboard_stats(
    *,
    user,
    school_id: str = "",
    period_id: str = "",
    status: str = "",
    assigned_staff_id: str = "",
) -> dict:
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengakses metrik manajemen kasus.")

    qs = FollowUpCase.objects.filter(is_archived=False)
    if school_id:
        qs = qs.filter(school_id=school_id)
    if period_id:
        qs = qs.filter(reporting_period_id=period_id)
    if status:
        qs = qs.filter(status=status)
    if assigned_staff_id:
        qs = qs.filter(assigned_staff_id=assigned_staff_id)

    closed_statuses = [FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED, FollowUpCase.Status.CANCELLED]
    total_cases = qs.count()
    active_cases = qs.exclude(status__in=closed_statuses).count()
    unique_participants_in_cases = qs.values("participant_id").distinct().count()

    fu_qs = FollowUpRecord.objects.filter(case__in=qs)
    trends = list(
        fu_qs.annotate(month=TruncMonth("activity_date"))
        .values("month")
        .annotate(total=Count("id"))
        .order_by("month")
    )

    return {
        "total_cases": total_cases,
        "active_cases": active_cases,
        "unique_participants_in_cases": unique_participants_in_cases,
        "new_cases": qs.filter(status=FollowUpCase.Status.NEW).count(),
        "pending_review": qs.filter(status=FollowUpCase.Status.PENDING_REVIEW).count(),
        "under_assessment": qs.filter(status=FollowUpCase.Status.UNDER_ASSESSMENT).count(),
        "follow_up_in_progress": qs.filter(status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS).count(),
        "waiting_for_family": qs.filter(status=FollowUpCase.Status.WAITING_FOR_FAMILY).count(),
        "referred": qs.filter(status=FollowUpCase.Status.REFERRED).count(),
        "waiting_for_referral_result": qs.filter(status=FollowUpCase.Status.WAITING_FOR_REFERRAL_RESULT).count(),
        "completed": qs.filter(status__in=[FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED]).count(),
        "urgent_attention": qs.filter(
            Q(priority=FollowUpCase.Priority.URGENT) | Q(safety_assessment_flag=True)
        ).exclude(status__in=closed_statuses).count(),
        "unassigned": qs.filter(assigned_staff__isnull=True).exclude(status__in=closed_statuses).count(),
        "total_follow_ups": fu_qs.count(),
        "follow_up_trends": trends,
    }


def get_case_timeline(*, user, case: FollowUpCase) -> list[dict]:
    """Build a unified chronological timeline for authorized Puskesmas staff."""
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengakses timeline kasus klinis.")

    events = []
    if case.source_screening:
        events.append({
            "timestamp": case.source_screening.created_at,
            "kind": "SKRINING",
            "title": f"Skrining Sumber ({case.source_screening.screening_code})",
            "detail": (
                f"Tanggal {case.source_screening.screening_date.strftime('%d/%m/%Y')} · "
                f"Algoritma: {case.source_algorithm_version_label or '-'} · "
                f"Ansietas: {case.source_anxiety_category or '-'}, Depresi: {case.source_depression_category or '-'}"
            ),
            "actor": case.source_screening.created_by.full_name if case.source_screening.created_by else "Sistem",
        })

    events.append({
        "timestamp": case.created_at,
        "kind": "KASUS",
        "title": f"Kasus Dibuka ({case.case_code} — Episode #{case.episode_number})",
        "detail": case.initial_notes or case.get_case_category_display(),
        "actor": case.created_by.full_name if case.created_by else "Sistem",
    })

    if case.priority_assigned_at:
        events.append({
            "timestamp": case.priority_assigned_at,
            "kind": "PRIORITAS",
            "title": f"Penetapan Prioritas: {case.get_priority_display()}",
            "detail": case.priority_reason,
            "actor": case.priority_assigned_by.full_name if case.priority_assigned_by else "-",
        })

    for a in case.assignment_history.select_related("previous_staff", "new_staff", "assigned_by"):
        events.append({
            "timestamp": a.created_at,
            "kind": "PENUGASAN",
            "title": f"Penugasan Staf -> {a.new_staff.full_name if a.new_staff else 'Belum ditugaskan'}",
            "detail": a.notes or "Perubahan penanggung jawab kasus.",
            "actor": a.assigned_by.full_name if a.assigned_by else "-",
        })

    for tr in case.status_transitions.select_related("changed_by"):
        events.append({
            "timestamp": tr.created_at,
            "kind": "BUKA KEMBALI" if tr.is_reopen else "STATUS",
            "title": f"Status: {tr.get_previous_status_display()} -> {tr.get_new_status_display()}",
            "detail": tr.reason,
            "actor": tr.changed_by.full_name if tr.changed_by else "-",
        })

    for fu in case.follow_ups.select_related("responsible_staff", "created_by"):
        events.append({
            "timestamp": fu.created_at,
            "kind": "TINDAK LANJUT",
            "title": f"{fu.follow_up_code} — {fu.get_activity_type_display()} ({fu.activity_date.strftime('%d/%m/%Y')})",
            "detail": f"{fu.description}" + (f" | Hasil: {fu.outcome}" if fu.outcome else ""),
            "actor": fu.responsible_staff.full_name if fu.responsible_staff else "-",
        })

    for doc in case.documents.select_related("uploaded_by"):
        events.append({
            "timestamp": doc.created_at,
            "kind": "DOKUMEN",
            "title": f"Unggah Dokumen {doc.document_code} ({doc.original_filename})",
            "detail": f"Visibilitas: {doc.get_visibility_display()}" + (f" · {doc.description}" if doc.description else ""),
            "actor": doc.uploaded_by.full_name if doc.uploaded_by else "-",
        })

    for ref in case.referrals.select_related("responsible_staff", "created_by"):
        events.append({
            "timestamp": ref.created_at,
            "kind": "RUJUKAN",
            "title": f"Rujukan {ref.referral_code} ke {ref.destination_facility} ({ref.get_status_display()})",
            "detail": ref.referral_reason + (f" | Hasil: {ref.follow_up_result}" if ref.follow_up_result else ""),
            "actor": ref.responsible_staff.full_name if ref.responsible_staff else "-",
        })

    events.sort(key=lambda x: x["timestamp"], reverse=True)
    return events


def visible_teacher_coordination_summary(*, user) -> dict:
    """Strictly counselor/case-scoped, sanitized follow-up summary and approved school documents for Portal Guru."""
    from apps.screening.selectors import authorized_teacher_case_ids

    school_ids = authorized_school_ids(user)
    authorized_case_ids = authorized_teacher_case_ids(user)
    closed_statuses = [FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED, FollowUpCase.Status.CANCELLED]
    cases_qs = (
        FollowUpCase.objects.filter(id__in=authorized_case_ids, school_id__in=school_ids)
        .select_related("participant", "school")
    )
    active_cases_count = cases_qs.exclude(status__in=closed_statuses).count()

    safe_docs = list(
        CaseDocument.objects.filter(
            case_id__in=authorized_case_ids,
            case__school_id__in=school_ids,
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            is_sanitized_school_copy=True,
            is_current=True,
        ).select_related("case", "case__participant", "case__school", "visibility_authorized_by")
    )
    safe_follow_ups = list(
        FollowUpRecord.objects.filter(
            case_id__in=authorized_case_ids,
            case__school_id__in=school_ids,
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
        ).select_related("case", "case__participant", "case__school")
    )

    safe_cases = []
    for c in cases_qs.exclude(status__in=closed_statuses):
        safe_cases.append({
            "participant_name": c.participant.full_name,
            "school_name": c.school.name,
            "generalized_status": TEACHER_GENERALIZED_RISK_STATUS,
            "last_update": c.updated_at,
        })

    return {
        "active_coordination_count": active_cases_count,
        "approved_documents_count": len(safe_docs),
        "safe_cases": safe_cases,
        "approved_documents": safe_docs,
        "school_follow_ups": safe_follow_ups,
    }
