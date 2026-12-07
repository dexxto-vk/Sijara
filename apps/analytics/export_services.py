"""Reproducible Report Export Center (CSV, XLSX, PDF) storing immutable ReportRun snapshots in PRIVATE_STORAGE_ROOT."""
import csv
import hashlib
import io
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

from apps.accounts.models import User
from apps.analytics.models import DenominatorSource, ReportRun
from apps.analytics.permissions import can_download_report_run, validate_fields_for_role
from apps.analytics.report_builder import build_report_rows
from apps.analytics.selectors import SIMULATION_REPORT_LABEL, is_analytics_simulation_mode
from apps.audit.services import record_audit
from apps.core.security import resolve_safe_private_path


def _render_csv(headers: list[str], rows: list[list[str]], *, sim_banner: str, report_code: str, period_label: str) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    if sim_banner:
        writer.writerow([sim_banner])
    writer.writerow([f"Report ID: {report_code}", f"Periode: {period_label}", f"Total Baris: {len(rows)}"])
    writer.writerow(headers)
    for r in rows:
        writer.writerow(r)
    return buf.getvalue().encode("utf-8-sig")


def _render_xlsx(headers: list[str], rows: list[list[str]], *, sim_banner: str, report_code: str, period_label: str) -> bytes:
    wb = Workbook()
    try:
        ws = wb.active
        ws.title = "Laporan SIJARA"
        if sim_banner:
            ws.append([sim_banner])
        ws.append([f"Report ID: {report_code}", f"Periode: {period_label}", f"Total Baris: {len(rows)}"])
        ws.append(headers)
        for r in rows:
            ws.append(r)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()
    finally:
        wb.close()


def _render_pdf(
    headers: list[str],
    rows: list[list[str]],
    *,
    report_name: str,
    sim_banner: str,
    report_code: str,
    period_label: str,
    denom_source: str,
    algo_versions: list[str],
) -> bytes:
    buf = io.BytesIO()
    page_size = landscape(A4)
    c = canvas.Canvas(buf, pagesize=page_size)
    width, height = page_size
    y = height - 42

    if sim_banner:
        c.setFont("Helvetica-Bold", 11)
        c.drawString(36, y, sim_banner)
        y -= 18

    c.setFont("Helvetica-Bold", 13)
    c.drawString(36, y, f"SIJARA — {report_name[:85]}")
    y -= 16
    c.setFont("Helvetica", 9)
    c.drawString(
        36,
        y,
        f"ID: {report_code} | Periode: {period_label} | Sumber Sasaran: {denom_source} | "
        f"Algoritma: {', '.join(algo_versions) if algo_versions else '-'} | Baris: {len(rows)} | "
        f"Dibuat: {timezone.localtime().strftime('%d/%m/%Y %H:%M')}",
    )
    y -= 20

    col_count = max(min(len(headers), 10), 1)
    col_w = min((width - 72) / col_count, 135)

    def draw_header_row(curr_y):
        c.setFont("Helvetica-Bold", 8)
        for idx, h in enumerate(headers[:10]):
            c.drawString(36 + idx * col_w, curr_y, str(h)[:22])
        return curr_y - 14

    y = draw_header_row(y)
    c.setFont("Helvetica", 8)
    for r in rows:
        if y < 48:
            c.showPage()
            y = height - 42
            if sim_banner:
                c.setFont("Helvetica-Bold", 10)
                c.drawString(36, y, sim_banner)
                y -= 16
            y = draw_header_row(y)
            c.setFont("Helvetica", 8)
        for idx, val in enumerate(r[:10]):
            c.drawString(36 + idx * col_w, y, str(val)[:24])
        y -= 12

    if len(headers) > 10:
        if y < 48:
            c.showPage()
            y = height - 42
        c.setFont("Helvetica-Oblique", 8)
        c.drawString(
            36,
            y - 6,
            f"Catatan: PDF menampilkan 10 kolom pertama (+{len(headers) - 10} kolom lainnya). Gunakan CSV/XLSX untuk seluruh kolom.",
        )

    c.save()
    return buf.getvalue()


@transaction.atomic
def generate_report_run(
    *,
    actor: User,
    report_name: str,
    dataset_type: str,
    export_format: str = ReportRun.ExportFormat.CSV,
    selected_columns: list[str] | None = None,
    filters: dict | None = None,
    denominator_source: str = DenominatorSource.AUTO_INDIVIDUAL_FIRST,
    instrument_code: str = "",
    include_sensitive: bool = False,
    justification: str = "",
) -> ReportRun:
    """Build report data, write private file snapshot, create permanent immutable ReportRun, and log audit."""
    fmt = (export_format or "CSV").upper().strip()
    if fmt not in ReportRun.ExportFormat.values:
        raise ValidationError("Format laporan harus CSV, XLSX, atau PDF.")

    if include_sensitive:
        validate_fields_for_role(actor, selected_columns or [], include_sensitive=True)
        if not (justification or "").strip():
            raise ValidationError("Justifikasi tertulis wajib diisi untuk laporan dengan kolom sensitif.")

    built = build_report_rows(
        user=actor,
        dataset_type=dataset_type,
        selected_columns=selected_columns,
        filters=filters,
        instrument_code=instrument_code,
        include_sensitive=include_sensitive,
    )

    sim_mode = is_analytics_simulation_mode()
    sim_banner = SIMULATION_REPORT_LABEL if sim_mode else ""

    run = ReportRun(
        report_name=(report_name or f"Laporan {dataset_type}").strip()[:180],
        dataset_type=dataset_type,
        filters=filters or {},
        selected_columns=built["columns"],
        reporting_period_label=built["reporting_period_label"],
        denominator_source=denominator_source,
        instrument_code=instrument_code,
        algorithm_versions=built["algorithm_versions"],
        record_count=built["record_count"],
        export_format=fmt,
        include_sensitive=include_sensitive,
        justification=(justification or "").strip() if include_sensitive else "",
        is_simulation_data=sim_mode,
        status=ReportRun.Status.FAILED,  # Temporary until file written, then finalized as GENERATED
        generated_by=actor,
    )
    run.save()  # Allocates concurrency-safe RPT-00001

    if fmt == ReportRun.ExportFormat.CSV:
        payload = _render_csv(
            built["headers"], built["rows"], sim_banner=sim_banner,
            report_code=run.report_code, period_label=run.reporting_period_label,
        )
        ext = "csv"
    elif fmt == ReportRun.ExportFormat.XLSX:
        payload = _render_xlsx(
            built["headers"], built["rows"], sim_banner=sim_banner,
            report_code=run.report_code, period_label=run.reporting_period_label,
        )
        ext = "xlsx"
    else:
        payload = _render_pdf(
            built["headers"], built["rows"],
            report_name=run.report_name, sim_banner=sim_banner,
            report_code=run.report_code, period_label=run.reporting_period_label,
            denom_source=run.get_denominator_source_display(),
            algo_versions=run.algorithm_versions,
        )
        ext = "pdf"

    rel_path = Path("reports") / f"{run.report_code}.{ext}"
    abs_path = Path(settings.PRIVATE_STORAGE_ROOT) / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(payload)

    run.stored_relative_path = rel_path.as_posix()
    run.file_checksum = hashlib.sha256(payload).hexdigest()
    run.status = ReportRun.Status.GENERATED
    run.save()

    record_audit(
        actor=actor,
        action="analytics.report_generated_sensitive" if include_sensitive else "analytics.report_generated",
        object_type="ReportRun",
        object_id=run.id,
        summary=(
            f"Membuat laporan {run.report_code} ({fmt}, {run.record_count} baris, "
            f"{'SENSITIF' if include_sensitive else 'STANDAR'})"
        ),
        metadata={
            "report_code": run.report_code,
            "dataset_type": dataset_type,
            "format": fmt,
            "include_sensitive": include_sensitive,
            "justification": run.justification,
            "checksum": run.file_checksum,
        },
    )
    return run


def read_report_run_file(*, user: User, report_run: ReportRun) -> tuple[bytes, str, str]:
    if not can_download_report_run(user, report_run):
        raise PermissionDenied("Anda tidak memiliki izin mengunduh laporan ini.")

    target = resolve_safe_private_path(report_run.stored_relative_path)
    if not target.exists():
        raise ValidationError("Berkas laporan tidak ditemukan di penyimpanan privat.")

    payload = target.read_bytes()
    report_run.record_download()

    mime_map = {
        ReportRun.ExportFormat.CSV: "text/csv; charset=utf-8",
        ReportRun.ExportFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ReportRun.ExportFormat.PDF: "application/pdf",
    }
    ext = report_run.export_format.lower()
    record_audit(
        actor=user,
        action="analytics.report_downloaded",
        object_type="ReportRun",
        object_id=report_run.id,
        summary=f"Mengunduh laporan privat {report_run.report_code} ({report_run.export_format})",
    )
    return payload, mime_map[report_run.export_format], f"{report_run.report_code}.{ext}"
