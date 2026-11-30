"""Historical export and manifest verification engine required prior to permanent deletion."""
import csv
import io
import json
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.imports.services import sanitize_csv_cell
from apps.retention.crypto import sha256_hex
from apps.retention.models import LifecycleEvent, LifecycleState, RetentionBatch, RetentionExport
from apps.retention.policies import evaluate_retention_eligibility
from apps.screening.models import ScreeningResult


@transaction.atomic
def create_retention_export(
    *,
    actor: User,
    batch: RetentionBatch,
    export_format: str = RetentionExport.Format.PACKAGE,
) -> RetentionExport:
    """Export eligible expired records with manifest and verify readability + SHA-256 before marking EXPORT_COMPLETED."""
    if not actor or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas berwenang yang dapat membuat export retensi historis.")

    elig = evaluate_retention_eligibility(reference_year=batch.reference_year)
    screenings = elig["expired_eligible_screenings"]
    results_map = {
        r.screening_id: r
        for r in ScreeningResult.objects.filter(
            is_latest=True, screening_id__in=[s.id for s in screenings]
        ).select_related("algorithm_version", "algorithm_version__instrument")
    }

    records_payload = []
    for s in screenings:
        res = results_map.get(s.id)
        records_payload.append({
            "screening_id": str(s.id),
            "screening_code": s.screening_code,
            "participant_id": str(s.participant_id),
            "sijara_id": s.participant.sijara_id,
            "school_id": str(s.school_id),
            "school_name": s.school.name,
            "period_label": s.period.label,
            "screening_date": s.screening_date.strftime("%d/%m/%Y") if s.screening_date else "",
            "instrument_code": s.instrument_code,
            "algorithm_version": (
                f"{res.algorithm_version.instrument.code} {res.algorithm_version.version_number}" if res else ""
            ),
            "anxiety_category": res.anxiety_category if res else "",
            "depression_category": res.depression_category if res else "",
            "completion_status": res.completion_status if res else "",
        })

    headers = [
        "screening_code", "sijara_id", "school_name", "period_label",
        "screening_date", "instrument_code", "algorithm_version",
        "anxiety_category", "depression_category", "completion_status",
    ]

    fmt = export_format.upper()
    if fmt == RetentionExport.Format.CSV:
        sbuf = io.StringIO()
        w = csv.writer(sbuf)
        w.writerow(headers)
        for rp in records_payload:
            w.writerow([sanitize_csv_cell(rp[h]) for h in headers])
        file_bytes = sbuf.getvalue().encode("utf-8-sig")
        ext = "csv"
    elif fmt == RetentionExport.Format.XLSX:
        wb = Workbook()
        try:
            ws = wb.active
            ws.title = f"Retensi_{batch.cutoff_year}"
            ws.append(headers)
            for rp in records_payload:
                ws.append([sanitize_csv_cell(rp[h]) for h in headers])
            out = io.BytesIO()
            wb.save(out)
            file_bytes = out.getvalue()
        finally:
            wb.close()
        ext = "xlsx"
    else:
        zbuf = io.BytesIO()
        data_json = json.dumps(records_payload, ensure_ascii=False, indent=2).encode("utf-8")
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("screenings_expired.json", data_json)
            zf.writestr(
                "manifest_inner.json",
                json.dumps(
                    {
                        "batch_code": batch.batch_code,
                        "cutoff_year": batch.cutoff_year,
                        "record_count": len(records_payload),
                        "data_sha256": sha256_hex(data_json),
                        "schema_version": "1.0",
                    },
                    indent=2,
                ).encode("utf-8"),
            )
        file_bytes = zbuf.getvalue()
        ext = "zip"

    digest = sha256_hex(file_bytes)
    rel_path = Path("retention_exports") / f"{batch.batch_code}_{fmt.lower()}.{ext}"
    abs_path = Path(settings.PRIVATE_STORAGE_ROOT) / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(file_bytes)

    manifest = {
        "batch_code": batch.batch_code,
        "dataset_description": f"Export retensi historis tahun kalender <= {batch.cutoff_year}",
        "reporting_period": f"Tahun <= {batch.cutoff_year}",
        "export_timestamp": timezone.now().isoformat(),
        "exporting_user": actor.full_name,
        "record_counts": {"screenings": len(records_payload)},
        "files": [rel_path.name],
        "sha256_checksums": {rel_path.name: digest},
        "schema_version": "1.0",
        "status": "PENDING_VERIFICATION",
    }

    exp = RetentionExport.objects.create(
        batch=batch,
        export_format=fmt,
        stored_relative_path=rel_path.as_posix(),
        file_sha256=digest,
        manifest=manifest,
        verified=False,
        created_by=actor,
    )

    if not verify_retention_export(exp):
        raise ValidationError("Verifikasi pembacaan atau checksum export retensi gagal.")

    exp.manifest["status"] = "VERIFIED"
    exp.manifest["export_id"] = exp.export_code
    exp.verified = True
    exp.verified_at = timezone.now()
    exp.save(update_fields=["manifest", "verified", "verified_at"])

    prev_state = batch.lifecycle_state
    batch.lifecycle_state = LifecycleState.EXPORT_COMPLETED
    batch.save(update_fields=["lifecycle_state", "updated_at"])

    LifecycleEvent.objects.create(
        batch=batch,
        event_type="retention.export_verified",
        object_type="RetentionExport",
        object_id=str(exp.id),
        previous_state=prev_state,
        new_state=LifecycleState.EXPORT_COMPLETED,
        summary=f"Export {exp.export_code} ({fmt}, {len(records_payload)} catatan) terverifikasi SHA-256",
        actor=actor,
    )
    record_audit(
        actor=actor,
        action="retention.export_completed",
        object_type="RetentionExport",
        object_id=exp.id,
        summary=f"Menyelesaikan dan memverifikasi export retensi {exp.export_code} untuk {batch.batch_code}",
    )
    return exp


def verify_retention_export(export_obj: RetentionExport) -> bool:
    """Re-read stored export file, check SHA-256 integrity, and confirm structural readability."""
    abs_path = Path(settings.PRIVATE_STORAGE_ROOT) / export_obj.stored_relative_path
    if not abs_path.exists():
        return False
    raw = abs_path.read_bytes()
    if sha256_hex(raw) != export_obj.file_sha256:
        return False
    if export_obj.export_format == RetentionExport.Format.PACKAGE:
        try:
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                inner = json.loads(zf.read("manifest_inner.json").decode("utf-8"))
                data_raw = zf.read("screenings_expired.json")
                if sha256_hex(data_raw) != inner.get("data_sha256"):
                    return False
        except Exception:
            return False
    return True
