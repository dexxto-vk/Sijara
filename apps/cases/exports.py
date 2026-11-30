"""Controlled Case Export engine (CSV & XLSX) with RBAC, sensitive justification, temp private storage, formula injection protection, and audit logging."""
import csv
import io
import os
import uuid
from pathlib import Path
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from openpyxl import Workbook
from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.imports.services import sanitize_csv_cell

STANDARD_COLUMNS = {
    "case_code": "ID Kasus",
    "sijara_id": "ID SIJARA",
    "participant_name": "Nama Peserta",
    "school_name": "Sekolah",
    "reporting_period": "Periode Pelaporan",
    "case_created_date": "Tanggal Kasus",
    "case_category": "Kategori Kasus",
    "status": "Status Kasus",
    "priority": "Prioritas Operasional",
    "assigned_staff": "Staf Penanggung Jawab",
    "last_follow_up_date": "Tindak Lanjut Terakhir",
    "next_follow_up_date": "Jadwal Tindak Lanjut Berikutnya",
    "resolution_date": "Tanggal Penyelesaian",
}

SENSITIVE_COLUMNS = {
    "nik": "NIK (Dekripsi Resmi)",
    "q7_q11_summary": "Ringkasan Indikator Risiko Q7-Q11",
    "safety_assessment_flag": "Penanda Asesmen Keselamatan (Q8-Q10)",
    "closure_reason": "Alasan Penutupan / Catatan Klinis",
}


def _extract_row_dict(case, cols: list[str], *, include_sensitive: bool) -> dict[str, str]:
    row = {}
    for col in cols:
        if col == "case_code":
            val = case.case_code
        elif col == "sijara_id":
            val = case.participant.sijara_id
        elif col == "participant_name":
            val = case.participant.full_name
        elif col == "school_name":
            val = case.school.name
        elif col == "reporting_period":
            val = case.reporting_period.label
        elif col == "case_created_date":
            val = case.case_created_date.strftime("%d/%m/%Y") if case.case_created_date else ""
        elif col == "case_category":
            val = case.get_case_category_display()
        elif col == "status":
            val = case.get_status_display()
        elif col == "priority":
            val = case.get_priority_display()
        elif col == "assigned_staff":
            val = case.assigned_staff.full_name if case.assigned_staff else "Belum ditugaskan"
        elif col == "last_follow_up_date":
            val = case.last_follow_up_date.strftime("%d/%m/%Y") if case.last_follow_up_date else ""
        elif col == "next_follow_up_date":
            val = case.next_follow_up_date.strftime("%d/%m/%Y") if case.next_follow_up_date else ""
        elif col == "resolution_date":
            val = case.resolution_date.strftime("%d/%m/%Y") if case.resolution_date else ""
        elif include_sensitive and col == "nik":
            val = case.participant.get_nik() or ""
        elif include_sensitive and col == "q7_q11_summary":
            codes = sorted(case.linked_risk_indicators.values_list("question_code", flat=True))
            val = ", ".join(c.upper() for c in codes) if codes else "Tidak ada"
        elif include_sensitive and col == "safety_assessment_flag":
            val = "Ya" if case.safety_assessment_flag else "Tidak"
        elif include_sensitive and col == "closure_reason":
            val = case.closure_reason or case.initial_notes or ""
        else:
            val = ""
        row[col] = sanitize_csv_cell(val)
    return row


def export_cases_dataset(
    *,
    actor: User,
    cases_qs,
    export_format: str = "csv",
    selected_columns: list[str] | None = None,
    include_sensitive: bool = False,
    justification: str = "",
    filters_applied: dict | None = None,
) -> tuple[bytes, str, str]:
    """
    Generate controlled CSV or XLSX export.
    - GURU: strictly blocked (PermissionDenied).
    - NAKES: standard operational columns only.
    - ADMIN & PJ_KESWA: may include sensitive columns with mandatory justification.
    - Sensitive exports are staged through temporary private storage and immediately cleaned up.
    """
    if not actor or not getattr(actor, "is_authenticated", False) or not actor.is_puskesmas_staff:
        raise PermissionDenied("Anda tidak berwenang mengekspor data kasus.")

    if include_sensitive:
        if actor.role not in {User.Role.ADMIN, User.Role.PJ_KESWA}:
            raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang dapat mengekspor kolom sensitif.")
        if not (justification or "").strip():
            raise ValidationError("Justifikasi tertulis wajib diisi untuk export kolom sensitif.")

    fmt = (export_format or "csv").lower().strip()
    if fmt not in {"csv", "xlsx"}:
        raise ValidationError("Format export hanya mendukung CSV atau XLSX.")

    allowed_cols = dict(STANDARD_COLUMNS)
    if include_sensitive:
        allowed_cols.update(SENSITIVE_COLUMNS)

    if selected_columns:
        cols = [c for c in selected_columns if c in allowed_cols]
    else:
        cols = list(STANDARD_COLUMNS.keys())
        if include_sensitive:
            cols.extend(SENSITIVE_COLUMNS.keys())

    if not cols:
        raise ValidationError("Minimal satu kolom export valid harus dipilih.")

    cases = list(cases_qs)
    headers = [allowed_cols[c] for c in cols]
    rows_data = [_extract_row_dict(c, cols, include_sensitive=include_sensitive) for c in cases]

    tmp_dir = Path(settings.PRIVATE_STORAGE_ROOT) / "tmp_exports"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = tmp_dir / f"sijara_export_{uuid.uuid4().hex}.{fmt}"

    try:
        if fmt == "csv":
            with tmp_file.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                for rd in rows_data:
                    writer.writerow([rd[c] for c in cols])
            content_type = "text/csv; charset=utf-8"
            ext = "csv"
        else:
            wb = Workbook()
            try:
                ws = wb.active
                ws.title = "Kasus SIJARA"
                ws.append(headers)
                for rd in rows_data:
                    ws.append([rd[c] for c in cols])
                wb.save(tmp_file)
            finally:
                wb.close()
            content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = "xlsx"

        payload = tmp_file.read_bytes()
    finally:
        if tmp_file.exists():
            os.remove(tmp_file)

    record_audit(
        actor=actor,
        action="cases.exported_sensitive" if include_sensitive else "cases.exported",
        object_type="FollowUpCaseExport",
        object_id=str(uuid.uuid4()),
        summary=(
            f"Export {fmt.upper()} {'SENSITIF' if include_sensitive else 'STANDAR'} "
            f"({len(cases)} kasus, {len(cols)} kolom)"
            + (f" | Justifikasi: {justification.strip()[:120]}" if include_sensitive else "")
        ),
        metadata={
            "export_type": fmt,
            "include_sensitive": include_sensitive,
            "columns": cols,
            "filters": filters_applied or {},
            "record_count": len(cases),
            "justification": justification.strip() if include_sensitive else "",
        },
    )
    filename = f"sijara_kasus_{'sensitif_' if include_sensitive else ''}{len(cases)}baris.{ext}"
    return payload, content_type, filename
