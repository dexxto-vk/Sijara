"""Selectors for Teacher School-Level Analytics (with backend n<5 + complementary + total suppression) and Simulation Mode detection."""
from apps.analytics.aggregations import (
    SUPPRESSED_LABEL,
    apply_teacher_cell_suppression,
    compute_screening_analytics,
    compute_screening_coverage,
    summarize_teacher_suppressed_total,
)
from apps.analytics.models import DenominatorSource
from apps.cases.selectors import visible_teacher_coordination_summary
from apps.screening.selectors import has_simulation_active_algorithm

SIMULATION_REPORT_LABEL = "DATA SIMULASI — BUKAN DATA OPERASIONAL."


def is_analytics_simulation_mode() -> bool:
    return has_simulation_active_algorithm()


def _suppress_small_scalar(count: int) -> str:
    return SUPPRESSED_LABEL if (0 < count < 5) else str(count)


def get_teacher_school_analytics(*, user, period_id: str = "", denominator_source: str = DenominatorSource.AUTO_INDIVIDUAL_FIRST) -> dict:
    """
    Strictly school-scoped analytics for Portal Guru with backend n<5 + complementary + total suppression
    applied to anxiety, depression, follow-up, and summary aggregates BEFORE reaching templates/charts.
    """
    cov = compute_screening_coverage(
        user=user,
        denominator_source=denominator_source,
        period_id=period_id,
    )
    scr = compute_screening_analytics(user=user, period_id=period_id)
    coord = visible_teacher_coordination_summary(user=user)

    anxiety_counts = {
        "NORMAL": scr["anxiety"]["NORMAL"],
        "RINGAN": scr["anxiety"]["RINGAN"],
        "BERAT": scr["anxiety"]["BERAT"],
    }
    depression_counts = {
        "NORMAL": scr["depression"]["NORMAL"],
        "RINGAN": scr["depression"]["RINGAN"],
        "BERAT": scr["depression"]["BERAT"],
    }

    anxiety_suppressed = apply_teacher_cell_suppression(anxiety_counts)
    depression_suppressed = apply_teacher_cell_suppression(depression_counts)
    anxiety_total = summarize_teacher_suppressed_total(anxiety_counts, anxiety_suppressed)
    depression_total = summarize_teacher_suppressed_total(depression_counts, depression_suppressed)

    active_coord = coord["active_coordination_count"]
    approved_docs = coord["approved_documents_count"]
    unique_scr = cov["total_unique_screened"]

    # Prevent reconstruction of single small-cell distribution via top-level screened card
    screened_suppressed = (0 < unique_scr < 5) or anxiety_total["suppressed"] or depression_total["suppressed"]
    screened_participants_display = SUPPRESSED_LABEL if screened_suppressed else str(unique_scr)
    coverage_pct_display = (
        "Disamarkan"
        if screened_suppressed
        else (f"{cov['overall_coverage_pct']}%" if cov["overall_coverage_pct"] is not None else "-")
    )

    return {
        "is_simulation": is_analytics_simulation_mode(),
        "simulation_label": SIMULATION_REPORT_LABEL if is_analytics_simulation_mode() else "",
        "coverage": cov,
        "anxiety_suppressed": anxiety_suppressed,
        "depression_suppressed": depression_suppressed,
        "anxiety_total": anxiety_total,
        "depression_total": depression_total,
        "screened_participants_display": screened_participants_display,
        "coverage_pct_display": coverage_pct_display,
        "active_coordination_display": _suppress_small_scalar(active_coord),
        "approved_documents_display": _suppress_small_scalar(approved_docs),
        "approved_documents_count": approved_docs,
        "interpretation_disclaimer": scr["interpretation_disclaimer"],
    }
