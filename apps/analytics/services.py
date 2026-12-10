"""Facade service module for apps.analytics."""
from apps.analytics.aggregations import (
    apply_teacher_cell_suppression,
    compare_reporting_periods,
    compute_case_analytics,
    compute_data_quality_metrics,
    compute_risk_analytics,
    compute_screening_analytics,
    compute_screening_coverage,
)
from apps.analytics.export_services import generate_report_run, read_report_run_file
from apps.analytics.report_builder import (
    build_report_rows,
    delete_report_template,
    duplicate_report_template,
    get_available_fields,
    save_report_template,
)
from apps.analytics.selectors import (
    SIMULATION_REPORT_LABEL,
    get_teacher_school_analytics,
    is_analytics_simulation_mode,
)


def get_longitudinal_screening_metrics(*, school_id=None, period_id=None) -> dict:
    """
    Distinct longitudinal screening & case metrics per Buku Saku Kemenkes 2026 (hal. 7-9):
      - unique_participants vs total_screening_events vs rescreening_events
      - participants_needing_followup, active_cases, completed_cases
      - age_group_breakdown (7-9 proxy vs 10-18 self)
    """
    from django.db.models import Q

    from apps.cases.models import FollowUpCase
    from apps.participants.models import ScreeningRecord
    from apps.screening.models import ScreeningResult

    # P09-01: Exclude DECLINED consent from screened participant & encounter counts.
    scr_qs = ScreeningRecord.objects.exclude(
        consent_status=ScreeningRecord.ConsentStatus.DECLINED
    ).select_related("participant")
    if school_id:
        scr_qs = scr_qs.filter(school_id=school_id)
    if period_id:
        scr_qs = scr_qs.filter(period_id=period_id)

    total_events = scr_qs.count()
    unique_participants = scr_qs.values("participant_id").distinct().count()
    rescreening_events = scr_qs.exclude(
        screening_purpose=ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE
    ).count()
    # Also count additional encounters beyond 1 per participant as repeat screenings
    repeat_encounters = max(0, total_events - unique_participants)

    proxy_7_9_count = scr_qs.filter(
        respondent_type__in=[
            ScreeningRecord.RespondentType.PARENT_GUARDIAN,
            ScreeningRecord.RespondentType.CAREGIVER,
        ]
    ).count()
    self_10_18_count = scr_qs.filter(
        respondent_type=ScreeningRecord.RespondentType.SELF
    ).count()

    needing_followup_participants = (
        ScreeningResult.objects.filter(screening__in=scr_qs, is_latest=True)
        .filter(
            Q(anxiety_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
            | Q(depression_category__in=[ScreeningResult.Category.RINGAN, ScreeningResult.Category.BERAT])
            | Q(risk_indicators__isnull=False)
        )
        .values("screening__participant_id")
        .distinct()
        .count()
    )

    case_qs = FollowUpCase.objects.all()
    if school_id:
        case_qs = case_qs.filter(school_id=school_id)
    if period_id:
        case_qs = case_qs.filter(reporting_period_id=period_id)
    closed_states = {
        FollowUpCase.Status.COMPLETED,
        FollowUpCase.Status.CLOSED,
        FollowUpCase.Status.CANCELLED,
    }
    completed_cases = case_qs.filter(status__in=closed_states).count()
    active_cases = case_qs.exclude(status__in=closed_states).count()

    return {
        "unique_participants": unique_participants,
        "total_screening_events": total_events,
        "rescreening_events": max(rescreening_events, repeat_encounters),
        "participants_needing_followup": needing_followup_participants,
        "active_cases": active_cases,
        "completed_cases": completed_cases,
        "age_group_breakdown": {
            "child_7_9_proxy": proxy_7_9_count,
            "adolescent_10_18_self": self_10_18_count,
        },
    }


__all__ = [
    "SIMULATION_REPORT_LABEL",
    "apply_teacher_cell_suppression",
    "build_report_rows",
    "compare_reporting_periods",
    "compute_case_analytics",
    "compute_data_quality_metrics",
    "compute_risk_analytics",
    "compute_screening_analytics",
    "compute_screening_coverage",
    "delete_report_template",
    "duplicate_report_template",
    "generate_report_run",
    "get_available_fields",
    "get_longitudinal_screening_metrics",
    "get_teacher_school_analytics",
    "is_analytics_simulation_mode",
    "read_report_run_file",
    "save_report_template",
]
