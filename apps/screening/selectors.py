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
    """QuerySet of latest ScreeningResult strictly scoped by user role (excludes DECLINED consent from operational display)."""
    qs = ScreeningResult.objects.filter(
        is_latest=True,
        screening__consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
    ).select_related(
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


def authorized_teacher_case_ids(user) -> set:
    """
    P09-02: Return FollowUpCase IDs explicitly authorized for THIS specific teacher account:
      - Active SchoolSupportAuthorization where assigned_school_counselor == user (NEVER exposes to unassigned
        peers in the same school!), status in {AUTHORIZED, MONITORING}, and source screening consent != DECLINED.
      - OR explicit sanitized SchoolCopy / AUTHORIZED_SCHOOL_VIEW FollowUpRecord in the teacher's school
        whose source screening consent != DECLINED (and whose case is NOT exclusively assigned to a different counselor).
    """
    from apps.cases.models import SchoolSupportAuthorization
    from apps.documentation.models import CaseDocument, FollowUpRecord, Visibility

    school_ids = list(authorized_school_ids(user))
    if not school_ids:
        return set()

    not_declined_q = Q(case__source_screening__isnull=True) | ~Q(
        case__source_screening__consent_status=ScreeningRecord.ConsentStatus.DECLINED
    )

    # Active authorizations specifically assigned to THIS teacher
    my_auth_case_ids = set(
        SchoolSupportAuthorization.objects.filter(
            not_declined_q,
            school_id__in=school_ids,
            assigned_school_counselor=user,
            status__in=[
                SchoolSupportAuthorization.Status.AUTHORIZED,
                SchoolSupportAuthorization.Status.MONITORING,
            ],
        ).values_list("case_id", flat=True)
    )

    # Cases explicitly assigned to ANOTHER counselor (active OR returned/closed) OR previously assigned
    # to THIS user with an inactive/returned/revoked authorization (and no current active re-assignment)
    # are NOT visible via generic school docs/follow-ups, preventing both peer widening AND stale access
    # for the former counselor after return/revocation.
    other_assigned_case_ids = set(
        SchoolSupportAuthorization.objects.filter(
            school_id__in=school_ids,
            assigned_school_counselor__isnull=False,
        )
        .exclude(assigned_school_counselor=user)
        .values_list("case_id", flat=True)
    )
    inactive_self_auth_case_ids = set(
        SchoolSupportAuthorization.objects.filter(
            school_id__in=school_ids,
            assigned_school_counselor=user,
        )
        .exclude(
            status__in=[
                SchoolSupportAuthorization.Status.AUTHORIZED,
                SchoolSupportAuthorization.Status.MONITORING,
            ]
        )
        .exclude(case_id__in=my_auth_case_ids)
        .values_list("case_id", flat=True)
    )
    excluded_generic_case_ids = other_assigned_case_ids | inactive_self_auth_case_ids

    doc_case_ids = set(
        CaseDocument.objects.filter(
            not_declined_q,
            case__school_id__in=school_ids,
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            is_sanitized_school_copy=True,
            is_current=True,
        )
        .exclude(case_id__in=excluded_generic_case_ids)
        .values_list("case_id", flat=True)
    )
    fu_case_ids = set(
        FollowUpRecord.objects.filter(
            not_declined_q,
            case__school_id__in=school_ids,
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
        )
        .exclude(case_id__in=excluded_generic_case_ids)
        .values_list("case_id", flat=True)
    )
    return my_auth_case_ids | doc_case_ids | fu_case_ids


def authorized_teacher_screening_ids(user) -> set:
    """P09-02: Scope authorized teacher access strictly to the authorized case's source_screening (never entire history)."""
    from apps.cases.models import FollowUpCase

    case_ids = authorized_teacher_case_ids(user)
    if not case_ids:
        return set()
    return set(
        FollowUpCase.objects.filter(id__in=case_ids, source_screening__isnull=False).values_list(
            "source_screening_id", flat=True
        )
    )


def visible_teacher_results_sanitized(user, *, query: str = "") -> list[dict]:
    """
    Strictly sanitized projection for Portal Guru (P09-02):
    - Scoped per-case/per-screening AND per-assigned-counselor.
    - Unassigned teachers in the same school, teachers from other schools, revoked/returned authorizations,
      and DECLINED screenings receive ZERO rows.
    """
    school_ids = authorized_school_ids(user)
    allowed_sids = authorized_teacher_screening_ids(user)
    if not allowed_sids:
        return []
    qs = (
        ScreeningResult.objects.filter(
            is_latest=True,
            screening_id__in=allowed_sids,
            screening__school_id__in=school_ids,
            screening__consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        )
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
    # P09-01: Exclude DECLINED consent records from screened counts.
    scr_qs = ScreeningRecord.objects.exclude(consent_status=ScreeningRecord.ConsentStatus.DECLINED)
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
