"""Smart Import Engine: Excel (read_only+data_only) & CSV parsing, alias resolution, NEEDS_REVIEW, safe rollback, and safe CSV export."""
import csv
import datetime
import hashlib
import io
import openpyxl
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from apps.imports.models import ImportBatch, ImportRow
from apps.lifecycle.services import record_audit
from apps.participants.models import Enrollment, Participant
from apps.participants.normalizers import compute_age_and_bnba_range, normalize_grade, normalize_nik
from apps.participants.services import create_participant_with_enrollment, find_duplicate_match
from apps.schools.models import School, SchoolAlias, normalize_school_name

COLUMN_SYNONYMS = {
    "full_name": ["nama", "nama lengkap", "nama siswa", "nama pasien", "full_name", "d"],
    "nik": ["nik", "nomor identitas", "no ktp", "e"],
    "nisn": ["nisn"],
    "dob": ["tanggal lahir", "tgl lahir", "dob", "f"],
    "sex": ["jenis kelamin", "jk", "gender", "sex"],
    "school_name": ["sekolah", "nama sekolah", "asal sekolah", "school", "h"],
    "grade": ["kelas", "grade", "tingkat", "v"],
    "address_text": ["alamat", "alamat domisili", "domisili", "g"],
    "phone": ["no hp", "no wa", "telepon", "phone", "k"],
}


def sanitize_csv_cell(value) -> str:
    """Prevent CSV/Excel formula injection on exported text cells."""
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def parse_tabular_file(file_bytes: bytes, file_name: str, *, sheet_name: str = "", has_header: bool = True, header_row: int = 1):
    """Parse CSV or XLSX (read_only=True, data_only=True) into (headers, list_of_row_dicts, available_sheets)."""
    lower = file_name.lower()
    if lower.endswith(".csv"):
        text = file_bytes.decode("utf-8-sig", errors="replace")
        raw_rows = list(csv.reader(io.StringIO(text)))
        sheets = ["CSV"]
        chosen_sheet = "CSV"
    elif lower.endswith(".xlsx"):
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        sheets = list(wb.sheetnames)
        chosen_sheet = sheet_name if sheet_name in sheets else sheets[0]
        ws = wb[chosen_sheet]
        raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
    else:
        raise ValidationError("Format berkas harus .xlsx atau .csv.")

    if not raw_rows:
        raise ValidationError("Berkas kosong.")

    max_cols = max(len(r) for r in raw_rows)
    if has_header:
        hdr_idx = max(0, header_row - 1)
        headers = [
            str(raw_rows[hdr_idx][c]).strip() if c < len(raw_rows[hdr_idx]) and raw_rows[hdr_idx][c] is not None else openpyxl.utils.get_column_letter(c + 1)
            for c in range(max_cols)
        ]
        data_start = hdr_idx + 1
    else:
        headers = [openpyxl.utils.get_column_letter(c + 1) for c in range(max_cols)]
        data_start = 0

    parsed = []
    for idx, row in enumerate(raw_rows[data_start:], start=data_start + 1):
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue
        row_dict = {}
        for c, col_name in enumerate(headers):
            val = row[c] if c < len(row) else None
            if isinstance(val, (datetime.datetime, datetime.date)):
                val = val.strftime("%Y-%m-%d")
            row_dict[col_name] = "" if val is None else str(val).strip()
        parsed.append((idx, row_dict))

    return headers, parsed, sheets, chosen_sheet


def guess_column_map(headers: list[str]) -> dict[str, str]:
    """Return {target_field: source_header} using synonym dictionary."""
    mapping = {}
    lower_headers = {h.lower().strip(): h for h in headers}
    for target, aliases in COLUMN_SYNONYMS.items():
        for alias in aliases:
            if alias in lower_headers:
                mapping[target] = lower_headers[alias]
                break
    return mapping


def resolve_school_by_name(raw_school: str) -> School | None:
    norm = normalize_school_name(raw_school)
    if not norm:
        return None
    alias = SchoolAlias.objects.filter(normalized_alias=norm).select_related("school").first()
    if alias:
        return alias.school
    for school in School.objects.filter(active=True):
        if normalize_school_name(school.name) == norm:
            return school
    return None


def _parse_dob(raw: str) -> datetime.date | None:
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            continue
    return None


@transaction.atomic
def stage_import_batch(
    *,
    actor,
    file_bytes: bytes,
    file_name: str,
    sheet_name: str = "",
    has_header: bool = True,
    header_row: int = 1,
    column_map: dict[str, str] | None = None,
) -> ImportBatch:
    headers, rows, _, chosen_sheet = parse_tabular_file(
        file_bytes, file_name, sheet_name=sheet_name, has_header=has_header, header_row=header_row
    )
    effective_map = column_map if column_map else guess_column_map(headers)
    file_hash = hashlib.sha256(file_bytes).hexdigest()

    batch = ImportBatch.objects.create(
        file_name=file_name,
        file_hash=file_hash,
        sheet_name=chosen_sheet,
        has_header=has_header,
        header_row=header_row,
        column_map=effective_map,
        status=ImportBatch.Status.VALIDATED,
        uploaded_by=actor,
    )

    valid_c = review_c = error_c = 0
    seen_niks = set()

    for row_num, raw in rows:
        def pick(field):
            col = effective_map.get(field)
            return raw.get(col, "").strip() if col else ""

        full_name = pick("full_name")
        school_raw = pick("school_name")
        nik_plain, nik_err = normalize_nik(pick("nik"))
        grade = normalize_grade(pick("grade"))
        dob = _parse_dob(pick("dob"))
        school = resolve_school_by_name(school_raw)

        errors = []
        warnings = []
        if not full_name:
            errors.append("Nama lengkap kosong.")
        if not school:
            errors.append(f"Sekolah '{school_raw or '-'}' tidak ditemukan di master/alias.")
        if nik_err:
            errors.append(nik_err)

        age_info = compute_age_and_bnba_range(dob, timezone.localdate(), school) if school else {}
        if age_info.get("warning"):
            warnings.append(age_info["warning"])

        normalized = {
            "full_name": full_name,
            "nik_plain": nik_plain,
            "nisn": pick("nisn") or None,
            "dob": dob.isoformat() if dob else None,
            "sex": pick("sex")[:1].upper() if pick("sex")[:1].upper() in ("L", "P") else None,
            "school_id": str(school.id) if school else None,
            "school_name": school.name if school else school_raw,
            "grade": grade,
            "address_text": pick("address_text"),
            "phone": pick("phone"),
            "bnba_age_range": age_info.get("bnba_age_range"),
            "age_estimated": age_info.get("age_estimated", False),
        }

        state = ImportRow.State.VALID
        msg = "Siap disimpan."
        cand = None

        if errors:
            state = ImportRow.State.ERROR
            msg = " ".join(errors)
            error_c += 1
        elif nik_plain and nik_plain in seen_niks:
            state = ImportRow.State.DUPLICATE_SKIPPED
            msg = "Duplikat NIK dalam berkas yang sama (dilewati)."
        else:
            if nik_plain:
                seen_niks.add(nik_plain)
            match_type, existing = find_duplicate_match(
                full_name=full_name, nik_plain=nik_plain, nisn=normalized["nisn"], dob=dob, school=school
            )
            if match_type == "EXACT_NIK":
                state = ImportRow.State.DUPLICATE_SKIPPED
                cand = existing
                msg = f"NIK cocok dengan peserta {existing.sijara_id} (tidak dibuat duplikat)."
            elif match_type == "CANDIDATE_REVIEW":
                state = ImportRow.State.NEEDS_REVIEW
                cand = existing
                msg = f"Mirip peserta {existing.sijara_id} ({existing.full_name}); pilih Gabung, Baru, atau Lewati."
                review_c += 1
            else:
                valid_c += 1

        ImportRow.objects.create(
            batch=batch,
            row_number=row_num,
            raw_data=raw,
            normalized_data=normalized,
            state=state,
            message=msg,
            warning=" ".join(warnings),
            candidate_participant=cand,
        )

    batch.total_rows = len(rows)
    batch.valid_rows = valid_c
    batch.review_rows = review_c
    batch.error_rows = error_c
    batch.status = ImportBatch.Status.NEEDS_REVIEW if review_c > 0 else ImportBatch.Status.VALIDATED
    batch.save()

    record_audit(
        actor=actor,
        action="import.staged",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Staging {batch.batch_code} ({batch.file_name}): {valid_c} valid, {review_c} review, {error_c} error",
    )
    return batch


@transaction.atomic
def resolve_review_row(*, actor, row: ImportRow, decision: str) -> ImportRow:
    if decision not in {ImportRow.ReviewDecision.CREATE_NEW, ImportRow.ReviewDecision.MERGE_EXISTING, ImportRow.ReviewDecision.SKIP}:
        raise ValidationError("Keputusan rekonsiliasi tidak valid.")
    row.review_decision = decision
    row.save(update_fields=["review_decision"])

    batch = row.batch
    pending_reviews = batch.rows.filter(state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING).count()
    if pending_reviews == 0 and batch.status == ImportBatch.Status.NEEDS_REVIEW:
        batch.status = ImportBatch.Status.VALIDATED
        batch.save(update_fields=["status"])
    return row


@transaction.atomic
def commit_import_batch(*, actor, batch: ImportBatch) -> int:
    if batch.status == ImportBatch.Status.COMMITTED:
        return 0
    unresolved = batch.rows.filter(state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING).count()
    if unresolved > 0:
        raise ValidationError(f"Masih ada {unresolved} baris NEEDS_REVIEW yang belum diputuskan.")

    created_count = 0
    for row in batch.rows.all():
        nd = row.normalized_data
        if row.state == ImportRow.State.VALID or (
            row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.CREATE_NEW
        ):
            school = School.objects.get(id=nd["school_id"])
            dob = _parse_dob(nd.get("dob") or "")
            p = create_participant_with_enrollment(
                actor=actor,
                full_name=nd["full_name"],
                school=school,
                grade=nd.get("grade"),
                nik_plain=nd.get("nik_plain"),
                nisn=nd.get("nisn"),
                dob=dob,
                sex=nd.get("sex"),
                address_text=nd.get("address_text") or "",
                phone=nd.get("phone") or "",
                source_batch_code=batch.batch_code,
            )
            row.created_participant = p
            row.state = ImportRow.State.COMMITTED
            row.save(update_fields=["created_participant", "state"])
            created_count += 1
        elif row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.MERGE_EXISTING:
            row.state = ImportRow.State.COMMITTED
            row.message = f"Digabungkan ke {row.candidate_participant.sijara_id}."
            row.save(update_fields=["state", "message"])
        elif row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.SKIP:
            row.state = ImportRow.State.DUPLICATE_SKIPPED
            row.save(update_fields=["state"])

    batch.status = ImportBatch.Status.COMMITTED
    batch.committed_at = timezone.now()
    batch.save(update_fields=["status", "committed_at"])
    record_audit(
        actor=actor,
        action="import.committed",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Commit {batch.batch_code}: {created_count} peserta baru tersimpan",
    )
    return created_count


@transaction.atomic
def rollback_import_batch(*, actor, batch: ImportBatch) -> int:
    """Transactional rollback; blocks destructive deletion if any record has dependent follow-up/clinical records."""
    if batch.status != ImportBatch.Status.COMMITTED:
        raise ValidationError("Hanya batch berstatus Tersimpan yang dapat di-rollback.")

    protected = batch.rows.filter(has_dependent_records=True).count()
    if protected > 0:
        raise ValidationError(
            f"Rollback diblokir: {protected} baris pada {batch.batch_code} sudah memiliki catatan tindak lanjut/klinis terkait."
        )

    reverted = 0
    for row in batch.rows.filter(state=ImportRow.State.COMMITTED, created_participant__isnull=False):
        participant = row.created_participant
        row.created_participant = None
        row.state = ImportRow.State.ROLLED_BACK
        row.save(update_fields=["created_participant", "state"])
        participant.delete()
        reverted += 1

    batch.status = ImportBatch.Status.ROLLED_BACK
    batch.rolled_back_at = timezone.now()
    batch.save(update_fields=["status", "rolled_back_at"])
    record_audit(
        actor=actor,
        action="import.rolled_back",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Rollback {batch.batch_code}: {reverted} peserta dibatalkan",
    )
    return reverted


def build_error_rows_csv(batch: ImportBatch) -> str:
    """Export rejected/error rows with formula-injection protection."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ROW_NUMBER", "STATUS", "PESAN_ERROR", "PERINGATAN", "DATA_MENTAH"])
    for r in batch.rows.filter(state__in=[ImportRow.State.ERROR, ImportRow.State.DUPLICATE_SKIPPED]):
        writer.writerow([
            r.row_number,
            sanitize_csv_cell(r.state),
            sanitize_csv_cell(r.message),
            sanitize_csv_cell(r.warning),
            sanitize_csv_cell(r.raw_data),
        ])
    return buf.getvalue()
