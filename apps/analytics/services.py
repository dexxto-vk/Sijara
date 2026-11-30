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
    "get_teacher_school_analytics",
    "is_analytics_simulation_mode",
    "read_report_run_file",
    "save_report_template",
]
