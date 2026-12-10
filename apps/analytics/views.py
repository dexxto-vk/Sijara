"""Views for Puskesmas Master Analytics Dashboard, Coverage, Risk & Case Analytics, Data Quality, Custom Report Builder, Export Center, and Private Downloads."""
import io

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.analytics.aggregations import (
    compare_reporting_periods,
    compute_case_analytics,
    compute_data_quality_metrics,
    compute_risk_analytics,
    compute_screening_analytics,
    compute_screening_coverage,
)
from apps.analytics.export_services import generate_report_run, read_report_run_file
from apps.analytics.models import DatasetType, DenominatorSource, ReportRun, ReportTemplate
from apps.analytics.permissions import can_export_sensitive_analytics
from apps.analytics.report_builder import (
    build_report_rows,
    delete_report_template,
    duplicate_report_template,
    get_available_fields,
    save_report_template,
)
from apps.analytics.selectors import SIMULATION_REPORT_LABEL, is_analytics_simulation_mode
from apps.analytics.services import get_longitudinal_screening_metrics
from apps.participants.models import Participant, ReportingPeriod
from apps.participants.normalizers import parse_flexible_date
from apps.schools.models import School
from apps.screening.models import Instrument

STAFF_ROLES = (User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)


def _common_sim_context() -> dict:
    sim = is_analytics_simulation_mode()
    return {
        "is_simulation_mode": sim,
        "simulation_report_label": SIMULATION_REPORT_LABEL if sim else "",
    }


@require_roles(*STAFF_ROLES)
def master_dashboard_view(request):
    school_id = request.GET.get("school", "")
    kelurahan = request.GET.get("kelurahan", "")
    period_id = request.GET.get("period", "")
    instrument_code = request.GET.get("instrument", "")
    year = request.GET.get("year", "")
    denom = request.GET.get("denominator_source") or DenominatorSource.AUTO_INDIVIDUAL_FIRST

    cov = compute_screening_coverage(
        user=request.user,
        denominator_source=denom,
        school_id=school_id,
        kelurahan=kelurahan,
        period_id=period_id,
        instrument_code=instrument_code,
        year=year,
    )
    scr = compute_screening_analytics(
        user=request.user,
        school_id=school_id,
        kelurahan=kelurahan,
        period_id=period_id,
        instrument_code=instrument_code,
        year=year,
    )
    cases = compute_case_analytics(user=request.user, school_id=school_id, period_id=period_id)
    risk = compute_risk_analytics(user=request.user, school_id=school_id, period_id=period_id)
    dq = compute_data_quality_metrics(user=request.user)
    longitudinal = get_longitudinal_screening_metrics(school_id=school_id or None, period_id=period_id or None)

    period_label = "Semua Periode"
    if period_id:
        pr = ReportingPeriod.objects.filter(id=period_id).first()
        if pr:
            period_label = pr.label

    chart_payload = {
        "coverage_labels": [r["school_name"] for r in cov["by_school"][:12]],
        "coverage_values": [r["coverage_pct"] if r["coverage_pct"] is not None else 0 for r in cov["by_school"][:12]],
        "trend_labels": [r["month"] for r in cov["monthly_trends"]],
        "trend_unique": [r["unique_screened"] for r in cov["monthly_trends"]],
        "trend_encounters": [r["encounters"] for r in cov["monthly_trends"]],
        "anxiety_values": [scr["anxiety"]["NORMAL"], scr["anxiety"]["RINGAN"], scr["anxiety"]["BERAT"]],
        "depression_values": [scr["depression"]["NORMAL"], scr["depression"]["RINGAN"], scr["depression"]["BERAT"]],
    }

    return render(
        request,
        "analytics/master_dashboard.html",
        {
            **_common_sim_context(),
            "schools_count": School.objects.filter(active=True).count(),
            "participants_count": Participant.objects.count(),
            "cov": cov,
            "scr": scr,
            "cases": cases,
            "risk": risk,
            "dq": dq,
            "longitudinal": longitudinal,
            "period_label": period_label,
            "chart_payload": chart_payload,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "instruments": Instrument.objects.all(),
            "denominator_choices": DenominatorSource.choices,
            "selected_school": school_id,
            "selected_kelurahan": kelurahan,
            "selected_period": period_id,
            "selected_instrument": instrument_code,
            "selected_year": year,
            "selected_denom": denom,
            "active_nav": "analytics_master",
        },
    )


@require_roles(*STAFF_ROLES)
def coverage_dashboard_view(request):
    denom = request.GET.get("denominator_source") or DenominatorSource.AUTO_INDIVIDUAL_FIRST
    school_id = request.GET.get("school", "")
    kelurahan = request.GET.get("kelurahan", "")
    period_id = request.GET.get("period", "")
    instrument_code = request.GET.get("instrument", "")
    grade = request.GET.get("grade", "")
    date_from, _ = parse_flexible_date(request.GET.get("date_from"))
    date_to, _ = parse_flexible_date(request.GET.get("date_to"))

    cov = compute_screening_coverage(
        user=request.user,
        denominator_source=denom,
        school_id=school_id,
        kelurahan=kelurahan,
        period_id=period_id,
        instrument_code=instrument_code,
        grade=grade,
        date_from=date_from,
        date_to=date_to,
    )

    comparison = None
    pa_id = request.GET.get("compare_a", "")
    pb_id = request.GET.get("compare_b", "")
    if pa_id and pb_id:
        pa = ReportingPeriod.objects.filter(id=pa_id).first()
        pb = ReportingPeriod.objects.filter(id=pb_id).first()
        if pa and pb:
            comparison = compare_reporting_periods(user=request.user, period_a=pa, period_b=pb, denominator_source=denom)

    return render(
        request,
        "analytics/coverage.html",
        {
            **_common_sim_context(),
            "cov": cov,
            "comparison": comparison,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "instruments": Instrument.objects.all(),
            "denominator_choices": DenominatorSource.choices,
            "selected_denom": denom,
            "selected_school": school_id,
            "selected_kelurahan": kelurahan,
            "selected_period": period_id,
            "selected_instrument": instrument_code,
            "selected_grade": grade,
            "compare_a": pa_id,
            "compare_b": pb_id,
            "active_nav": "analytics_coverage",
        },
    )


@require_roles(*STAFF_ROLES)
def risk_and_case_analytics_view(request):
    school_id = request.GET.get("school", "")
    period_id = request.GET.get("period", "")
    risk = compute_risk_analytics(user=request.user, school_id=school_id, period_id=period_id)
    cases = compute_case_analytics(user=request.user, school_id=school_id, period_id=period_id)
    return render(
        request,
        "analytics/risk_cases.html",
        {
            **_common_sim_context(),
            "risk": risk,
            "cases": cases,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "selected_school": school_id,
            "selected_period": period_id,
            "active_nav": "analytics_risk_cases",
        },
    )


@require_roles(*STAFF_ROLES)
def data_quality_view(request):
    dq = compute_data_quality_metrics(user=request.user)
    return render(
        request,
        "analytics/data_quality.html",
        {
            **_common_sim_context(),
            "dq": dq,
            "active_nav": "analytics_dq",
        },
    )


@require_roles(*STAFF_ROLES)
def report_builder_view(request):
    dataset_type = request.POST.get("dataset_type") or request.GET.get("dataset_type") or DatasetType.SCREENING_RESULTS
    instrument_code = request.POST.get("instrument_code") or request.GET.get("instrument_code") or "MMYS_10_18"
    avail_fields = get_available_fields(user=request.user, dataset_type=dataset_type, instrument_code=instrument_code)
    can_sensitive = can_export_sensitive_analytics(request.user)
    preview = None

    if request.method == "POST":
        action = request.POST.get("action")
        cols = request.POST.getlist("columns")
        filters = {
            "school": request.POST.get("school", ""),
            "kelurahan": request.POST.get("kelurahan", ""),
            "period": request.POST.get("period", ""),
            "grade": request.POST.get("grade", ""),
            "status": request.POST.get("status", ""),
            "date_from": request.POST.get("date_from", ""),
            "date_to": request.POST.get("date_to", ""),
        }
        denom = request.POST.get("denominator_source") or DenominatorSource.AUTO_INDIVIDUAL_FIRST
        include_sensitive = request.POST.get("include_sensitive") == "yes"
        justification = request.POST.get("justification", "")

        try:
            if action == "preview":
                preview = build_report_rows(
                    user=request.user,
                    dataset_type=dataset_type,
                    selected_columns=cols or None,
                    filters=filters,
                    instrument_code=instrument_code,
                    include_sensitive=include_sensitive,
                    limit=25,
                )
            elif action == "save_template":
                tpl = save_report_template(
                    user=request.user,
                    name=request.POST.get("template_name", ""),
                    dataset_type=dataset_type,
                    selected_columns=cols or list(avail_fields.keys())[:5],
                    filters=filters,
                    denominator_source=denom,
                    instrument_code=instrument_code,
                    is_shared=request.POST.get("is_shared") == "yes",
                )
                messages.success(request, f"Template laporan '{tpl.name}' berhasil disimpan.")
                return redirect("analytics:report_builder")
            elif action == "generate_export":
                run = generate_report_run(
                    actor=request.user,
                    report_name=request.POST.get("report_name") or f"Laporan {dataset_type}",
                    dataset_type=dataset_type,
                    export_format=request.POST.get("export_format", "CSV"),
                    selected_columns=cols or None,
                    filters=filters,
                    denominator_source=denom,
                    instrument_code=instrument_code,
                    include_sensitive=include_sensitive,
                    justification=justification,
                )
                messages.success(request, f"Laporan {run.report_code} selesai dibuat ({run.record_count} baris).")
                return redirect("analytics:report_center")
            elif action == "duplicate_template":
                tpl = get_object_or_404(ReportTemplate, id=request.POST.get("template_id"))
                dup = duplicate_report_template(user=request.user, template=tpl)
                messages.success(request, f"Template '{dup.name}' berhasil diduplikasi.")
                return redirect("analytics:report_builder")
            elif action == "delete_template":
                tpl = get_object_or_404(ReportTemplate, id=request.POST.get("template_id"))
                delete_report_template(user=request.user, template=tpl)
                messages.info(request, "Template laporan dihapus.")
                return redirect("analytics:report_builder")
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)

    templates = ReportTemplate.objects.filter(Q(created_by=request.user) | Q(is_shared=True)).select_related("created_by")
    return render(
        request,
        "analytics/report_builder.html",
        {
            **_common_sim_context(),
            "dataset_choices": DatasetType.choices,
            "selected_dataset": dataset_type,
            "selected_instrument": instrument_code,
            "avail_fields": avail_fields,
            "can_sensitive": can_sensitive,
            "denominator_choices": DenominatorSource.choices,
            "format_choices": ReportRun.ExportFormat.choices,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "instruments": Instrument.objects.all(),
            "templates": templates,
            "preview": preview,
            "active_nav": "analytics_builder",
        },
    )


@require_roles(*STAFF_ROLES)
def report_center_view(request):
    qs = ReportRun.objects.select_related("generated_by").all()
    if request.user.role == User.Role.NAKES:
        qs = qs.filter(generated_by=request.user, include_sensitive=False)
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "analytics/report_center.html",
        {
            **_common_sim_context(),
            "page_obj": page_obj,
            "active_nav": "analytics_reports",
        },
    )


@login_required
def download_report_run_view(request, report_id):
    """Private authorization-controlled download endpoint (/analitik/laporan/<id>/unduh/)."""
    run = get_object_or_404(ReportRun, id=report_id)
    payload, content_type, filename = read_report_run_file(user=request.user, report_run=run)
    resp = FileResponse(
        io.BytesIO(payload),
        as_attachment=True,
        filename=filename,
        content_type=content_type,
    )
    resp["X-Content-Type-Options"] = "nosniff"
    return resp
