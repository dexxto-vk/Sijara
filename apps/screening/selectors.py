"""Role-scoped query selectors for screening results, dashboard aggregation (no double counting), and strictly sanitized Teacher Portal views."""
from django.db.models import Count, Q

from apps.participants.models import ScreeningRecord
from apps.schools.selectors import authorized_school_ids
from apps.screening.models import AlgorithmVersion, RiskIndicator, ScreeningResult

TEACHER_GENERALIZED_RISK_STATUS = "Perlu evaluasi / tindak lanjut Puskesmas."
SIMULATION_WARNING_TEXT = "Menunggu sign-off klinis PJ Keswa sebelum pemakaian data nyata."


def has_simulation_active_algorithm() -> bool:
    return AlgorithmVersion.objects.filter(
        status=AlgorithmVersion.Status.ACTIVE_SIMULATION
    ).exists() and not AlgorithmVersion.objects.filter(
        status=AlgorithmVersion.Status.ACTIVE_PRODUCTION
    ).exists()


def visible_screening_results(user, *, school_id: str = "", period_id: str = "", completion: str = ""):
    """QuerySet of latest ScreeningResult strictly scoped by user role."""
    qs = ScreeningResult.objects.filter(is_latest=True).select_related(
        "screening", "screening__participant", "screening__school", "screening__period", "algorithm_version"
    ).prefetch_related("risk_indicators")
    if not user.is_puskesmas_staff:
        qs = qs.filter(screening__school_id__in=authorized_school_ids(user))
    if school_id:
        qs = qs.filter(screening__school_id=school_id)
    if period_id:
        qs = qs.filter(screening__period_id=period_id)
    if completion:
        qs = qs.filter(completion_status=completion)
    return qs


def visible_teacher_results_sanitized(user, *, query: str = "") -> list[dict]:
    """
    Strictly sanitized projection for Portal Guru.
    NEVER includes NIK, address, raw_responses, Q7-Q11 codes, risk_category, or clinical notes.
    """
    school_ids = authorized_school_ids(user)
    qs = (
        ScreeningResult.objects.filter(is_latest=True, screening__school_id__in=school_ids)
        .select_related("screening", "screening__participant", "screening__school", "screening__period")
        .prefetch_related("screening__participant__enrollments", "risk_indicators")
    )
    if query:
        qs = qs.filter(screening__participant__full_name__icontains=query.strip())

    safe_rows = []
    for res in qs:
        p = res.screening.participant
        enr = next((e for e in p.enrollments.all() if e.is_current), None)
        has_any_risk = (
            bool(res.risk_indicators.all())
            or res.anxiety_category in {ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT}
            or res.depression_category in {ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT}
        )
        # Never expose per-student anxiety/depression severity labels to Portal Guru:
        # doing so would bypass dashboard n<5 small-cell suppression AND leak Q7-Q11 flags
        # by subtraction on Normal/Normal students who need Puskesmas coordination.
        safe_rows.append({
            "participant_name": p.full_name,
            "school_name": res.screening.school.name,
            "grade": enr.grade if enr else None,
            "screening_date": res.screening.screening_date,
            "period_label": res.screening.period.label,
            "completion_label": res.get_completion_status_display(),
            "generalized_risk_status": TEACHER_GENERALIZED_RISK_STATUS if has_any_risk else "Terpantau",
            "needs_attention": has_any_risk,
        })
    return safe_rows


def get_dashboard_scoring_stats(*, user, school_id: str = "", period_id: str = "") -> dict:
    """Real database aggregation distinguishing total screenings vs unique participants (anti-double-counting)."""
    scr_qs = ScreeningRecord.objects.all()
    if not user.is_puskesmas_staff:
        scr_qs = scr_qs.filter(school_id__in=authorized_school_ids(user))
    if school_id:
        scr_qs = scr_qs.filter(school_id=school_id)
    if period_id:
        scr_qs = scr_qs.filter(period_id=period_id)

    total_screenings = scr_qs.count()
    unique_participants = scr_qs.values("participant_id").distinct().count()

    res_qs = visible_screening_results(user, school_id=school_id, period_id=period_id)
    complete_count = res_qs.filter(completion_status=ScreeningResult.CompletionStatus.COMPLETE).count()
    incomplete_count = res_qs.filter(
        completion_status__in=[ScreeningResult.CompletionStatus.INCOMPLETE, ScreeningResult.CompletionStatus.INVALID]
    ).count()
    review_count = res_qs.filter(
        Q(completion_status__in=[ScreeningResult.CompletionStatus.INCOMPLETE, ScreeningResult.CompletionStatus.INVALID, ScreeningResult.CompletionStatus.PENDING_REVIEW])
        | Q(anxiety_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
        | Q(depression_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
        | Q(risk_indicators__isnull=False)
    ).distinct().count()

    def dist(field_name):
        return {
            "NORMAL": res_qs.filter(**{field_name: ScreeningResult.Category.NORMAL}).count(),
            "RINGAN": res_qs.filter(**{field_name: ScreeningResult.Category.RINGAN}).count(),
            "BERAT": res_qs.filter(**{field_name: ScreeningResult.Category.BERAT}).count(),
            "INCOMPLETE": res_qs.filter(**{field_name: ScreeningResult.Category.INCOMPLETE}).count(),
        }

    # Detailed risk count only for healthcare staff; generalized count for teacher
    if user.is_puskesmas_staff:
        risk_count = RiskIndicator.objects.filter(result__in=res_qs).count()
    else:
        risk_count = res_qs.filter(
            Q(risk_indicators__isnull=False)
            | Q(anxiety_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
            | Q(depression_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
        ).distinct().count()

    by_school = []
    if user.is_puskesmas_staff:
        by_school = list(
            scr_qs.values("school__name")
            .annotate(total_records=Count("id"), unique_students=Count("participant_id", distinct=True))
            .order_by("school__name")
        )

    return {
        "total_screenings": total_screenings,
        "unique_participants": unique_participants,
        "complete_count": complete_count,
        "incomplete_count": incomplete_count,
        "review_count": review_count,
        "anxiety_dist": dist("anxiety_category"),
        "depression_dist": dist("depression_category"),
        "risk_count": risk_count,
        "by_school": by_school,
    }
