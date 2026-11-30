"""Selectors for Teacher School-Level Analytics (with backend n<5 + complementary suppression) and Simulation Mode detection."""
from apps.analytics.aggregations import (
    apply_teacher_cell_suppression,
    compute_screening_coverage,
    compute_screening_analytics,
)
from apps.analytics.models import DenominatorSource
from apps.cases.selectors import visible_teacher_coordination_summary
from apps.screening.selectors import has_simulation_active_algorithm

SIMULATION_REPORT_LABEL = "DATA SIMULASI — BUKAN DATA OPERASIONAL."


def is_analytics_simulation_mode() -> bool:
    return has_simulation_active_algorithm()


def get_teacher_school_analytics(*, user, period_id: str = "", denominator_source: str = DenominatorSource.AUTO_INDIVIDUAL_FIRST) -> dict:
    """
    Strictly school-scoped analytics for Portal Guru with backend n<5 + complementary suppression
    applied to anxiety, depression, and follow-up aggregates BEFORE reaching templates/charts.
    """
    cov = compute_screening_coverage(
        user=user,
        denominator_source=denominator_source,
        period_id=period_id,
    )
    scr = compute_screening_analytics(user=user, period_id=period_id)
    coord = visible_teacher_coordination_summary(user=user)

    anxiety_suppressed = apply_teacher_cell_suppression({
        "NORMAL": scr["anxiety"]["NORMAL"],
        "RINGAN": scr["anxiety"]["RINGAN"],
        "BERAT": scr["anxiety"]["BERAT"],
    })
    depression_suppressed = apply_teacher_cell_suppression({
        "NORMAL": scr["depression"]["NORMAL"],
        "RINGAN": scr["depression"]["RINGAN"],
        "BERAT": scr["depression"]["BERAT"],
    })

    active_coord = coord["active_coordination_count"]
    coord_display = "<5 (disamarkan demi privasi)" if (0 < active_coord < 5) else str(active_coord)

    return {
        "is_simulation": is_analytics_simulation_mode(),
        "simulation_label": SIMULATION_REPORT_LABEL if is_analytics_simulation_mode() else "",
        "coverage": cov,
        "anxiety_suppressed": anxiety_suppressed,
        "depression_suppressed": depression_suppressed,
        "active_coordination_display": coord_display,
        "approved_documents_count": coord["approved_documents_count"],
        "interpretation_disclaimer": scr["interpretation_disclaimer"],
    }
