"""Smart Import Engine: multi-sheet detection, fuzzy column mapping + confidence, staging, 4-tier matching, safe rollback."""
import csv
import datetime
import difflib
import hashlib
import io
import os
import tempfile
import time
import openpyxl
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_audit
from apps.imports.models import ImportBatch, ImportMappingTemplate, ImportRow
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord, TargetMember, TargetSet
from apps.participants.normalizers import (
    compute_age_and_bnba_range,
    normalize_grade,
    normalize_nik,
    parse_flexible_date,
)
from apps.participants.services import (
    create_participant_with_enrollment,
    find_duplicate_match,
    record_screening_encounter,
    update_participant_profile,
)
from apps.schools.models import School, SchoolAlias, normalize_school_name

MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = (".xlsx", ".csv")
NON_RAW_SHEET_KEYWORDS = ("dashboard", "rekap", "cek capaian", "wajib baca", "log delete")

COLUMN_SYNONYMS = {
    "sijara_id": ["id sijara", "sijara_id", "sijara id", "participant id"],
    "full_name": ["nama", "nama lengkap", "nama peserta", "nama siswa", "nama pasien", "full name", "full_name", "d"],
    "nik": ["nik", "nomor induk kependudukan", "nomor identitas", "no ktp", "e"],
    "nisn": ["nisn", "nomor induk siswa"],
    "dob": ["tanggal lahir", "tgl lahir", "dob", "f"],
    "age_years": ["usia", "umur", "age"],
    "sex": ["jenis kelamin", "jk", "gender", "sex"],
    "school_name": ["sekolah", "nama sekolah", "asal sekolah", "school", "h"],
    "grade": ["kelas", "grade", "tingkat", "v"],
    "address_text": ["alamat", "alamat domisili", "domisili", "g"],
    "kelurahan": ["kelurahan", "desa", "nama desa kelurahan"],
    "kecamatan": ["kecamatan", "nama kecamatan"],
    "phone": ["no hp", "no wa", "telepon", "phone", "k"],
    "screening_date": ["tanggal skrining", "tanggal pemeriksaan", "tgl skrining", "timestamp", "c"],
    "q1": ["q1", "pertanyaan 1", "jawaban pertanyaan 1", "l"],
    "q2": ["q2", "pertanyaan 2", "m"],
    "q3": ["q3", "pertanyaan 3", "n"],
    "q4": ["q4", "pertanyaan 4", "o"],
    "q5": ["q5", "pertanyaan 5", "p"],
    "q6": ["q6", "pertanyaan 6", "q"],
    "target_count": ["jumlah sasaran", "sasaran", "target", "target_count"],
}

REQUIRED_FIELDS_BY_DATASET = {
    "PARTICIPANTS": ["full_name", "school_name"],
    "SCREENING_RESULTS": ["full_name", "school_name"],
    "INDIVIDUAL_TARGETS": ["full_name", "school_name"],
    "AGGREGATE_TARGETS": ["school_name", "target_count"],
    "SCHOOLS": ["school_name"],
}


def sanitize_csv_cell(value) -> str:
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def validate_upload_file(file_bytes: bytes, file_name: str) -> None:
    lower = (file_name or "").lower()
    if not lower.endswith(ALLOWED_EXTENSIONS):
        raise ValidationError("Format berkas harus .xlsx atau .csv.")
    if not file_bytes:
        raise ValidationError("Berkas kosong.")
    if len(file_bytes) > MAX_IMPORT_BYTES:
        raise ValidationError("Ukuran berkas melebihi batas maksimal 10 MB.")
    if lower.endswith(".xlsx") and not file_bytes.startswith(b"PK"):
        raise ValidationError("Berkas .xlsx tidak valid atau rusak (header ZIP tidak ditemukan).")


def inspect_workbook_sheets(file_bytes: bytes, file_name: str) -> list[dict]:
    """Detect all worksheets and flag formula/dashboard sheets as non-raw suggestions."""
    validate_upload_file(file_bytes, file_name)
    if file_name.lower().endswith(".csv"):
        return [{"name": "CSV", "is_likely_raw": True, "note": "Berkas CSV"}]

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(file_bytes)
        wb = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
        sheets = []
        for name in wb.sheetnames:
            low = name.lower()
            is_non_raw = any(kw in low for kw in NON_RAW_SHEET_KEYWORDS)
            sheets.append({
                "name": name,
                "is_likely_raw": not is_non_raw,
                "note": "Sheet ringkasan/rekap (disarankan abaikan)" if is_non_raw else "Kandidat data mentah",
            })
        wb.close()
        return sheets
    except Exception as exc:
        raise ValidationError(f"Gagal membaca workbook Excel: {exc}") from exc
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def parse_tabular_file(
    file_bytes: bytes,
    file_name: str,
    *,
    sheet_name: str = "",
    has_header: bool = True,
    header_row: int = 1,
):
    validate_upload_file(file_bytes, file_name)
    lower = file_name.lower()
    if lower.endswith(".csv"):
        text = file_bytes.decode("utf-8-sig", errors="replace")
        raw_rows = list(csv.reader(io.StringIO(text)))
        sheets = ["CSV"]
        chosen_sheet = "CSV"
    else:
        fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(file_bytes)
            wb = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
            sheets = list(wb.sheetnames)
            chosen_sheet = sheet_name if sheet_name in sheets else sheets[0]
            ws = wb[chosen_sheet]
            raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            wb.close()
        except Exception as exc:
            raise ValidationError(f"Berkas Excel tidak dapat diproses: {exc}") from exc
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    if not raw_rows:
        raise ValidationError("Worksheet yang dipilih kosong.")

    max_cols = max((len(r) for r in raw_rows), default=0)
    if max_cols == 0:
        raise ValidationError("Tidak ada kolom yang terdeteksi.")

    if has_header:
        hdr_idx = max(0, min(header_row - 1, len(raw_rows) - 1))
        headers = [
            str(raw_rows[hdr_idx][c]).strip()
            if c < len(raw_rows[hdr_idx]) and raw_rows[hdr_idx][c] is not None and str(raw_rows[hdr_idx][c]).strip()
            else openpyxl.utils.get_column_letter(c + 1)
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
                val = val.strftime("%d/%m/%Y")
            row_dict[col_name] = "" if val is None else str(val).strip()
        parsed.append((idx, row_dict))

    return headers, parsed, sheets, chosen_sheet


def suggest_column_mapping(headers: list[str]) -> tuple[dict[str, str], dict[str, int]]:
    """Return (mapping {target: source_col}, confidence {target: 0..100}) using exact + fuzzy matching."""
    mapping = {}
    confidence = {}
    lower_headers = {h.lower().strip(): h for h in headers}

    for target, aliases in COLUMN_SYNONYMS.items():
        matched_col = None
        score = 0
        for alias in aliases:
            if alias in lower_headers:
                matched_col = lower_headers[alias]
                score = 100
                break
        if not matched_col:
            # Fuzzy matching across non-single-letter aliases
            long_aliases = [a for a in aliases if len(a) > 2]
            best_ratio = 0.0
            for h_low, h_orig in lower_headers.items():
                if len(h_low) <= 2:
                    continue
                for alias in long_aliases:
                    ratio = difflib.SequenceMatcher(None, h_low, alias).ratio()
                    if ratio > best_ratio:
                        best_ratio = ratio
                        matched_col = h_orig
            if best_ratio >= 0.72:
                score = int(round(best_ratio * 100))
            else:
                matched_col = None
        if matched_col:
            mapping[target] = matched_col
            confidence[target] = score
    return mapping, confidence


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


@transaction.atomic
def stage_import_batch(
    *,
    actor,
    file_bytes: bytes,
    file_name: str,
    dataset_type: str = ImportBatch.DatasetType.PARTICIPANTS,
    instrument_code: str = "MMYS_10_18",
    period: ReportingPeriod | None = None,
    sheet_name: str = "",
    has_header: bool = True,
    header_row: int = 1,
    column_map: dict[str, str] | None = None,
) -> ImportBatch:
    t0 = time.monotonic()
    sheets_meta = inspect_workbook_sheets(file_bytes, file_name)
    headers, rows, _, chosen_sheet = parse_tabular_file(
        file_bytes, file_name, sheet_name=sheet_name, has_header=has_header, header_row=header_row
    )
    suggested_map, conf_map = suggest_column_mapping(headers)
    effective_map = column_map if column_map is not None else suggested_map
    file_hash = hashlib.sha256(file_bytes).hexdigest()

    # Check if exact same file was already committed previously
    already_imported = ImportBatch.objects.filter(
        file_hash=file_hash, status=ImportBatch.Status.COMMITTED
    ).exists()

    batch = ImportBatch.objects.create(
        dataset_type=dataset_type,
        instrument_code=instrument_code,
        period=period,
        file_name=file_name,
        file_hash=file_hash,
        sheet_name=chosen_sheet,
        available_sheets=sheets_meta,
        has_header=has_header,
        header_row=header_row,
        detected_headers=headers,
        column_map=effective_map,
        mapping_confidence=conf_map,
        status=ImportBatch.Status.VALIDATED,
        uploaded_by=actor,
    )

    _populate_batch_rows(batch, rows, effective_map, already_imported=already_imported)
    batch.processing_ms = int((time.monotonic() - t0) * 1000)
    batch.save(update_fields=["processing_ms"])

    record_audit(
        actor=actor,
        action="import.staged",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Staging {batch.batch_code} ({batch.file_name}): {batch.valid_rows} valid, {batch.review_rows} review, {batch.error_rows} error",
    )
    return batch


def _populate_batch_rows(batch: ImportBatch, rows: list[tuple[int, dict]], effective_map: dict, *, already_imported: bool = False):
    batch.rows.all().delete()
    valid_c = warn_c = review_c = error_c = 0
    seen_niks = set()

    for row_num, raw in rows:
        def pick(field):
            col = effective_map.get(field)
            return raw.get(col, "").strip() if col else ""

        errors = []
        warnings = []
        if already_imported:
            warnings.append("Berkas identik pernah diimpor sebelumnya.")

        if batch.dataset_type == ImportBatch.DatasetType.AGGREGATE_TARGETS:
            school_raw = pick("school_name")
            cnt_raw = pick("target_count")
            school = resolve_school_by_name(school_raw)
            if not school:
                errors.append(f"Sekolah '{school_raw or '-'}' belum terdaftar.")
            if not cnt_raw.isdigit():
                errors.append("Jumlah sasaran harus angka.")
            normalized = {
                "school_id": str(school.id) if school else None,
                "school_name": school.name if school else school_raw,
                "grade": normalize_grade(pick("grade")),
                "target_count": int(cnt_raw) if cnt_raw.isdigit() else None,
            }
            state = ImportRow.State.ERROR if errors else ImportRow.State.VALID
            msg = " ".join(errors) if errors else "Siap disimpan."
            if errors:
                error_c += 1
            else:
                valid_c += 1
            ImportRow.objects.create(
                batch=batch,
                row_number=row_num,
                raw_data=raw,
                normalized_data=normalized,
                match_level=ImportRow.MatchLevel.NEW,
                state=state,
                message=msg,
                warning=" ".join(warnings),
            )
            continue

        full_name = pick("full_name")
        school_raw = pick("school_name")
        sijara_id = pick("sijara_id")
        nik_plain, nik_err = normalize_nik(pick("nik"))
        grade = normalize_grade(pick("grade"))
        dob, dob_err = parse_flexible_date(pick("dob"))
        scr_date, scr_date_err = parse_flexible_date(pick("screening_date"))
        age_raw = pick("age_years")
        explicit_age = int(float(age_raw)) if age_raw and age_raw.replace(".", "", 1).isdigit() else None
        school = resolve_school_by_name(school_raw)

        if not full_name:
            errors.append("Nama peserta belum tersedia.")
        if not school:
            errors.append(f"Sekolah '{school_raw or '-'}' belum terdaftar.")
        if nik_err:
            errors.append(nik_err)
        if dob_err:
            warnings.append(dob_err)
        if scr_date_err:
            errors.append(scr_date_err)

        age_info = compute_age_and_bnba_range(dob, scr_date or timezone.localdate(), school, explicit_age) if school else {}
        if age_info.get("warning"):
            warnings.append(age_info["warning"])

        raw_q = {q: pick(q) for q in ("q1", "q2", "q3", "q4", "q5", "q6") if pick(q)}

        normalized = {
            "sijara_id": sijara_id,
            "full_name": full_name,
            "nik_plain": nik_plain,
            "nisn": pick("nisn") or None,
            "dob": dob.isoformat() if dob else None,
            "age_years": age_info.get("age"),
            "sex": pick("sex")[:1].upper() if pick("sex")[:1].upper() in ("L", "P") else None,
            "school_id": str(school.id) if school else None,
            "school_name": school.name if school else school_raw,
            "grade": grade,
            "address_text": pick("address_text"),
            "kelurahan": pick("kelurahan"),
            "kecamatan": pick("kecamatan"),
            "phone": pick("phone"),
            "screening_date": (scr_date or timezone.localdate()).isoformat(),
            "bnba_age_range": age_info.get("bnba_age_range"),
            "age_estimated": age_info.get("age_estimated", False),
            "raw_responses": raw_q,
        }

        state = ImportRow.State.VALID
        match_level = ImportRow.MatchLevel.NEW
        msg = "Siap disimpan."
        cand = None

        if errors:
            state = ImportRow.State.ERROR
            msg = " ".join(errors)
            error_c += 1
        elif nik_plain and nik_plain in seen_niks and batch.dataset_type == ImportBatch.DatasetType.PARTICIPANTS:
            state = ImportRow.State.DUPLICATE_SKIPPED
            match_level = ImportRow.MatchLevel.EXACT_MATCH
            msg = "Duplikat NIK dalam berkas yang sama (dilewati)."
        else:
            if nik_plain:
                seen_niks.add(nik_plain)
            match_level, existing = find_duplicate_match(
                sijara_id=sijara_id,
                full_name=full_name,
                nik_plain=nik_plain,
                nisn=normalized["nisn"],
                dob=dob,
                school=school,
            )
            if match_level == "EXACT_MATCH":
                cand = existing
                if batch.dataset_type == ImportBatch.DatasetType.SCREENING_RESULTS:
                    # Legitimate repeat screening encounter for an exact-matched participant
                    state = ImportRow.State.VALID
                    msg = f"Peserta cocok pasti ({existing.sijara_id}); dicatat sebagai skrining baru."
                    valid_c += 1
                else:
                    state = ImportRow.State.DUPLICATE_SKIPPED
                    msg = f"NIK/ID cocok dengan {existing.sijara_id} (tidak dibuat duplikat)."
            elif match_level in ("HIGH_CONFIDENCE_POSSIBLE", "UNCERTAIN"):
                state = ImportRow.State.NEEDS_REVIEW
                cand = existing
                msg = f"Peserta kemungkinan sudah terdaftar ({existing.sijara_id} · {existing.full_name}); verifikasi diperlukan."
                review_c += 1
            else:
                valid_c += 1

        if warnings:
            warn_c += 1

        ImportRow.objects.create(
            batch=batch,
            row_number=row_num,
            raw_data=raw,
            normalized_data=normalized,
            match_level=match_level,
            state=state,
            message=msg,
            warning=" ".join(warnings),
            candidate_participant=cand,
        )

    batch.total_rows = len(rows)
    batch.valid_rows = valid_c
    batch.warning_rows = warn_c
    batch.review_rows = review_c
    batch.error_rows = error_c
    batch.status = ImportBatch.Status.NEEDS_REVIEW if review_c > 0 else ImportBatch.Status.VALIDATED
    batch.save()


@transaction.atomic
def update_batch_mapping(*, actor, batch: ImportBatch, column_map: dict[str, str], template_name: str = "") -> ImportBatch:
    if batch.status == ImportBatch.Status.COMMITTED:
        raise ValidationError("Batch yang sudah tersimpan tidak dapat diubah pemetaannya.")
    batch.column_map = column_map
    raw_rows = [(r.row_number, r.raw_data) for r in batch.rows.all()]
    already_imported = ImportBatch.objects.filter(
        file_hash=batch.file_hash, status=ImportBatch.Status.COMMITTED
    ).exclude(id=batch.id).exists()
    _populate_batch_rows(batch, raw_rows, column_map, already_imported=already_imported)
    if template_name:
        ImportMappingTemplate.objects.update_or_create(
            name=template_name.strip(),
            defaults={
                "dataset_type": batch.dataset_type,
                "has_header": batch.has_header,
                "header_row": batch.header_row,
                "column_map": column_map,
                "created_by": actor,
            },
        )
    record_audit(
        actor=actor,
        action="import.remapped",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Memperbarui pemetaan kolom {batch.batch_code}",
    )
    return batch


@transaction.atomic
def resolve_review_row(*, actor, row: ImportRow, decision: str) -> ImportRow:
    if decision not in {ImportRow.ReviewDecision.CREATE_NEW, ImportRow.ReviewDecision.MERGE_EXISTING, ImportRow.ReviewDecision.SKIP}:
        raise ValidationError("Keputusan rekonsiliasi tidak valid.")
    row.review_decision = decision
    row.save(update_fields=["review_decision"])

    batch = row.batch
    pending_reviews = batch.rows.filter(
        state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING
    ).count()
    if pending_reviews == 0 and batch.status == ImportBatch.Status.NEEDS_REVIEW:
        batch.status = ImportBatch.Status.VALIDATED
        batch.save(update_fields=["status"])
    return row


@transaction.atomic
def commit_import_batch(*, actor, batch: ImportBatch) -> int:
    if batch.status == ImportBatch.Status.COMMITTED:
        return 0
    unresolved = batch.rows.filter(
        state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING
    ).count()
    if unresolved > 0:
        raise ValidationError(f"Masih ada {unresolved} baris NEEDS_REVIEW yang belum diputuskan.")

    default_period = batch.period or ReportingPeriod.objects.filter(is_active=True).first()
    if not default_period:
        default_period, _ = ReportingPeriod.objects.get_or_create(
            code=f"{timezone.localdate().year}-Y",
            defaults={
                "year": timezone.localdate().year,
                "label": f"Tahun {timezone.localdate().year}",
                "start_date": datetime.date(timezone.localdate().year, 1, 1),
                "end_date": datetime.date(timezone.localdate().year, 12, 31),
            },
        )

    created_count = 0
    for row in batch.rows.all():
        nd = row.normalized_data

        if batch.dataset_type == ImportBatch.DatasetType.AGGREGATE_TARGETS and row.state == ImportRow.State.VALID:
            school = School.objects.get(id=nd["school_id"])
            TargetSet.objects.update_or_create(
                school=school,
                period=default_period,
                instrument_code=batch.instrument_code or "MMYS_10_18",
                grade=nd.get("grade"),
                defaults={
                    "mode": TargetSet.Mode.AGGREGATE,
                    "target_count": nd["target_count"],
                    "source_info": f"Import {batch.batch_code}",
                    "created_by": actor,
                },
            )
            row.state = ImportRow.State.COMMITTED
            row.save(update_fields=["state"])
            created_count += 1
            continue

        should_create_new = row.state == ImportRow.State.VALID and row.candidate_participant is None
        if row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.CREATE_NEW:
            should_create_new = True

        if should_create_new:
            school = School.objects.get(id=nd["school_id"])
            dob, _ = parse_flexible_date(nd.get("dob"))
            p = create_participant_with_enrollment(
                actor=actor,
                full_name=nd["full_name"],
                school=school,
                grade=nd.get("grade"),
                nik_plain=nd.get("nik_plain"),
                nisn=nd.get("nisn"),
                dob=dob,
                age_years=nd.get("age_years"),
                sex=nd.get("sex"),
                address_text=nd.get("address_text") or "",
                kelurahan=nd.get("kelurahan") or "",
                kecamatan=nd.get("kecamatan") or "",
                phone=nd.get("phone") or "",
                source_type=Participant.SourceType.IMPORT,
                source_batch_code=batch.batch_code,
            )
            row.created_participant = p
            target_participant = p
            created_count += 1
        elif (
            (row.state == ImportRow.State.VALID and row.candidate_participant is not None)
            or (row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.MERGE_EXISTING)
        ):
            target_participant = row.candidate_participant
            # Enrich missing NIK/address if provided later
            if nd.get("nik_plain") and target_participant.nik_status == Participant.NikStatus.TIDAK_ADA:
                update_participant_profile(
                    actor=actor,
                    participant=target_participant,
                    full_name=target_participant.full_name,
                    nik_plain=nd["nik_plain"],
                    nisn=target_participant.nisn or nd.get("nisn"),
                    dob=target_participant.dob,
                    age_years=target_participant.age_years or nd.get("age_years"),
                    sex=target_participant.sex or nd.get("sex"),
                    address_text=target_participant.address_text or nd.get("address_text") or "",
                    kelurahan=target_participant.kelurahan or nd.get("kelurahan") or "",
                    kecamatan=target_participant.kecamatan or nd.get("kecamatan") or "",
                    phone=target_participant.phone or nd.get("phone") or "",
                )
        elif row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.SKIP:
            row.state = ImportRow.State.DUPLICATE_SKIPPED
            row.save(update_fields=["state"])
            continue
        else:
            continue

        if batch.dataset_type == ImportBatch.DatasetType.SCREENING_RESULTS:
            school = School.objects.get(id=nd["school_id"])
            scr_date, _ = parse_flexible_date(nd.get("screening_date"))
            scr = record_screening_encounter(
                actor=actor,
                participant=target_participant,
                school=school,
                period=default_period,
                screening_date=scr_date or timezone.localdate(),
                instrument_code=batch.instrument_code or "MMYS_10_18",
                raw_responses=nd.get("raw_responses") or {},
                source=ScreeningRecord.Source.IMPORT,
                import_batch_code=batch.batch_code,
            )
            row.created_screening = scr
            if not row.created_participant:
                created_count += 1
        elif batch.dataset_type == ImportBatch.DatasetType.INDIVIDUAL_TARGETS:
            school = School.objects.get(id=nd["school_id"])
            tset, _ = TargetSet.objects.get_or_create(
                school=school,
                period=default_period,
                instrument_code=batch.instrument_code or "MMYS_10_18",
                grade=None,
                defaults={"mode": TargetSet.Mode.INDIVIDUAL, "created_by": actor},
            )
            TargetMember.objects.get_or_create(
                target_set=tset,
                participant=target_participant,
                defaults={"grade": nd.get("grade")},
            )

        row.state = ImportRow.State.COMMITTED
        row.save(update_fields=["created_participant", "created_screening", "state"])

    batch.status = ImportBatch.Status.COMMITTED
    batch.committed_at = timezone.now()
    batch.save(update_fields=["status", "committed_at"])
    record_audit(
        actor=actor,
        action="import.committed",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Commit {batch.batch_code}: {created_count} entitas tersimpan",
    )
    return created_count


@transaction.atomic
def cancel_import_batch(*, actor, batch: ImportBatch) -> ImportBatch:
    if batch.status == ImportBatch.Status.COMMITTED:
        raise ValidationError("Batch yang sudah tersimpan tidak dapat dibatalkan; gunakan Rollback.")
    batch.status = ImportBatch.Status.CANCELLED
    batch.save(update_fields=["status"])
    record_audit(
        actor=actor,
        action="import.cancelled",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Membatalkan staging {batch.batch_code}",
    )
    return batch


@transaction.atomic
def rollback_import_batch(*, actor, batch: ImportBatch, reason: str = "") -> int:
    """Transactional rollback; blocks destructive deletion if any record has dependent follow-up/clinical records."""
    if batch.status != ImportBatch.Status.COMMITTED:
        raise ValidationError("Hanya batch berstatus Tersimpan yang dapat di-rollback.")

    protected = batch.rows.filter(has_dependent_records=True).count()
    if protected > 0:
        raise ValidationError(
            f"Rollback diblokir: {protected} baris pada {batch.batch_code} sudah memiliki catatan tindak lanjut/klinis terkait."
        )

    reverted = 0
    for row in batch.rows.filter(state=ImportRow.State.COMMITTED):
        if row.created_screening_id:
            scr = row.created_screening
            row.created_screening = None
            row.save(update_fields=["created_screening"])
            scr.delete()
            reverted += 1
        if row.created_participant_id:
            participant = row.created_participant
            row.created_participant = None
            row.save(update_fields=["created_participant"])
            if not participant.screening_records.exists():
                participant.delete()
                reverted += 1
        row.state = ImportRow.State.ROLLED_BACK
        row.save(update_fields=["state"])

    batch.status = ImportBatch.Status.ROLLED_BACK
    batch.rollback_reason = (reason or "").strip() or "Koreksi batch oleh petugas"
    batch.rolled_back_by = actor
    batch.rolled_back_at = timezone.now()
    batch.save(update_fields=["status", "rollback_reason", "rolled_back_by", "rolled_back_at"])
    record_audit(
        actor=actor,
        action="import.rolled_back",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Rollback {batch.batch_code} ({reverted} record): {batch.rollback_reason}",
    )
    return reverted


def build_error_rows_csv(batch: ImportBatch) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ROW_NUMBER", "STATUS", "MATCH_LEVEL", "PESAN_ERROR", "PERINGATAN", "DATA_MENTAH"])
    for r in batch.rows.filter(state__in=[ImportRow.State.ERROR, ImportRow.State.DUPLICATE_SKIPPED]):
        writer.writerow([
            r.row_number,
            sanitize_csv_cell(r.state),
            sanitize_csv_cell(r.match_level),
            sanitize_csv_cell(r.message),
            sanitize_csv_cell(r.warning),
            sanitize_csv_cell(r.raw_data),
        ])
    return buf.getvalue()
