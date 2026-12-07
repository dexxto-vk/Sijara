"""Hardened Smart Import Engine: ZIP bomb protection, NIK staging minimization, school import, individual targets, idempotency, Q1-Q11 raw preservation, and atomic effect-tracked rollback."""
import csv
import datetime
import difflib
import hashlib
import io
import os
import re
import tempfile
import time
import zipfile

import openpyxl
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.imports.models import ImportBatch, ImportBatchEffect, ImportMappingTemplate, ImportRow
from apps.participants.models import (
    Enrollment,
    Participant,
    ReportingPeriod,
    ScreeningRecord,
    TargetMember,
    TargetSet,
)
from apps.participants.normalizers import (
    compute_age_and_bnba_range,
    normalize_grade,
    normalize_nik,
    parse_flexible_date,
)
from apps.participants.security import decrypt_nik, encrypt_nik, hash_nik, mask_nik
from apps.participants.services import (
    create_participant_with_enrollment,
    find_duplicate_match,
    record_screening_encounter,
    update_participant_profile,
)
from apps.schools.models import School, SchoolAlias, normalize_school_name

MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB compressed
MAX_UNCOMPRESSED_XLSX_BYTES = 50 * 1024 * 1024  # 50 MB ZIP bomb guard
MAX_WORKSHEETS = 20
MAX_ROWS = 50000
MAX_COLS = 150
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
    "npsn": ["npsn"],
    "school_level": ["jenjang", "jenjang pendidikan", "tingkat sekolah", "level"],
    "pic_name": ["pic", "penanggung jawab", "kontak sekolah"],
    "contact_info": ["kontak", "telepon sekolah"],
    "grade": ["kelas", "grade", "tingkat", "v"],
    "address_text": ["alamat", "alamat domisili", "domisili", "g"],
    "kelurahan": ["kelurahan", "desa", "nama desa kelurahan"],
    "kecamatan": ["kecamatan", "nama kecamatan"],
    "phone": ["no hp", "no wa", "telepon", "phone", "k"],
    "screening_date": ["tanggal skrining", "tanggal pemeriksaan", "tgl skrining", "timestamp", "c"],
    "consent": ["consent", "informed consent", "persetujuan", "bersedia", "b"],
    "q1": ["q1", "pertanyaan 1", "jawaban pertanyaan 1", "l"],
    "q2": ["q2", "pertanyaan 2", "m"],
    "q3": ["q3", "pertanyaan 3", "n"],
    "q4": ["q4", "pertanyaan 4", "o"],
    "q5": ["q5", "pertanyaan 5", "p"],
    "q6": ["q6", "pertanyaan 6", "q"],
    "q7": ["q7", "pertanyaan 7", "narkoba", "zat", "r"],
    "q8": ["q8", "pertanyaan 8", "ide bunuh diri", "s"],
    "q9": ["q9", "pertanyaan 9", "percobaan", "t"],
    "q10": ["q10", "pertanyaan 10", "menyakiti diri", "u"],
    "q11": ["q11", "pertanyaan 11", "halusinasi", "x"],
    "target_count": ["jumlah sasaran", "sasaran", "target", "target_count"],
}

KNOWN_NON_QUESTION_TARGETS = {
    "sijara_id", "full_name", "nik", "nisn", "dob", "age_years", "sex",
    "school_name", "npsn", "school_level", "pic_name", "contact_info",
    "grade", "address_text", "kelurahan", "kecamatan", "phone",
    "screening_date", "consent", "target_count",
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
    if lower.endswith(".xlsx"):
        if not file_bytes.startswith(b"PK"):
            raise ValidationError("Berkas .xlsx tidak valid atau rusak (header ZIP tidak ditemukan).")
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
                infos = zf.infolist()
                total_uncompressed = sum(info.file_size for info in infos)
                if total_uncompressed > MAX_UNCOMPRESSED_XLSX_BYTES:
                    raise ValidationError("Berkas .xlsx ditolak: ukuran ekstrak melebihi batas keamanan 50 MB (proteksi ZIP bomb).")
        except zipfile.BadZipFile as exc:
            raise ValidationError("Berkas .xlsx rusak atau tidak dapat dibaca sebagai arsip ZIP.") from exc


def inspect_workbook_sheets(file_bytes: bytes, file_name: str) -> list[dict]:
    validate_upload_file(file_bytes, file_name)
    if file_name.lower().endswith(".csv"):
        return [{"name": "CSV", "is_likely_raw": True, "note": "Berkas CSV"}]

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    wb = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(file_bytes)
        wb = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
        if len(wb.sheetnames) > MAX_WORKSHEETS:
            raise ValidationError(f"Jumlah worksheet ({len(wb.sheetnames)}) melebihi batas maksimal {MAX_WORKSHEETS}.")
        sheets = []
        for name in wb.sheetnames:
            low = name.lower()
            is_non_raw = any(kw in low for kw in NON_RAW_SHEET_KEYWORDS)
            sheets.append({
                "name": name,
                "is_likely_raw": not is_non_raw,
                "note": "Sheet ringkasan/rekap (disarankan abaikan)" if is_non_raw else "Kandidat data mentah",
            })
        return sheets
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"Gagal membaca workbook Excel: {exc}") from exc
    finally:
        if wb is not None:
            wb.close()
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _decode_csv_text(file_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return file_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValidationError("Encoding CSV tidak didukung; gunakan UTF-8.")


def parse_tabular_file(
    file_bytes: bytes,
    file_name: str,
    *,
    sheet_name: str = "",
    has_header: bool = True,
    header_row: int = 1,
):
    """Streaming-friendly parser enforcing sheet, header, row, and column limits."""
    validate_upload_file(file_bytes, file_name)
    if has_header and header_row < 1:
        raise ValidationError("Nomor baris header tidak valid (minimal 1).")

    lower = file_name.lower()
    if lower.endswith(".csv"):
        text = _decode_csv_text(file_bytes)
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        row_iter = csv.reader(io.StringIO(text), dialect=dialect)
        sheets = ["CSV"]
        chosen_sheet = "CSV"
        headers, parsed = _consume_row_stream(row_iter, has_header=has_header, header_row=header_row)
        return headers, parsed, sheets, chosen_sheet

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    wb = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(file_bytes)
        wb = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
        sheets = list(wb.sheetnames)
        if len(sheets) > MAX_WORKSHEETS:
            raise ValidationError(f"Jumlah worksheet melebihi batas maksimal {MAX_WORKSHEETS}.")
        if sheet_name:
            if sheet_name not in sheets:
                raise ValidationError(f"Worksheet '{sheet_name}' tidak ditemukan di workbook.")
            chosen_sheet = sheet_name
        else:
            chosen_sheet = sheets[0]
        ws = wb[chosen_sheet]
        row_iter = ws.iter_rows(values_only=True)
        headers, parsed = _consume_row_stream(row_iter, has_header=has_header, header_row=header_row)
        return headers, parsed, sheets, chosen_sheet
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"Berkas Excel tidak dapat diproses: {exc}") from exc
    finally:
        if wb is not None:
            wb.close()
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _consume_row_stream(row_iter, *, has_header: bool, header_row: int):
    headers = []
    parsed = []
    max_cols_seen = 0
    total_seen = 0

    for idx, raw_row in enumerate(row_iter, start=1):
        total_seen = idx
        if idx > MAX_ROWS:
            raise ValidationError(f"Jumlah baris melebihi batas maksimal {MAX_ROWS}.")
        row_list = list(raw_row)
        if len(row_list) > MAX_COLS:
            raise ValidationError(f"Jumlah kolom ({len(row_list)}) melebihi batas maksimal {MAX_COLS}.")
        max_cols_seen = max(max_cols_seen, len(row_list))

        if has_header:
            if idx < header_row:
                continue
            if idx == header_row:
                headers = [
                    str(cell).strip() if cell is not None and str(cell).strip() else openpyxl.utils.get_column_letter(c + 1)
                    for c, cell in enumerate(row_list)
                ]
                continue
        else:
            if idx == 1:
                headers = [openpyxl.utils.get_column_letter(c + 1) for c in range(len(row_list))]

        if len(row_list) > len(headers):
            for c in range(len(headers), len(row_list)):
                headers.append(openpyxl.utils.get_column_letter(c + 1))

        if all(cell is None or str(cell).strip() == "" for cell in row_list):
            continue

        row_dict = {}
        for c, col_name in enumerate(headers):
            val = row_list[c] if c < len(row_list) else None
            if isinstance(val, (datetime.datetime, datetime.date)):
                val = val.strftime("%d/%m/%Y")
            row_dict[col_name] = "" if val is None else str(val).strip()
        parsed.append((idx, row_dict))

    if total_seen == 0:
        raise ValidationError("Worksheet yang dipilih kosong.")
    if has_header and header_row > total_seen:
        raise ValidationError(f"Baris header {header_row} melebihi jumlah baris berkas ({total_seen}).")
    if not headers:
        raise ValidationError("Header kolom tidak ditemukan.")
    return headers, parsed


def suggest_column_mapping(headers: list[str]) -> tuple[dict[str, str], dict[str, int]]:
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


def resolve_school_by_name(raw_school: str, npsn: str | None = None) -> School | None:
    if npsn:
        by_npsn = School.objects.filter(npsn=npsn.strip()).first()
        if by_npsn:
            return by_npsn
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


_CONSENT_DECLINED_RE = re.compile(
    r"\b(tidak\s+bersedia|tidak\s+setuju|menolak|tolak|declined|refused|no|tidak)\b"
)
_CONSENT_OBTAINED_RE = re.compile(
    r"\b(bersedia|setuju|ya|iya|yes|obtained|agreed)\b"
)


def _parse_consent_from_row(raw_consent: str) -> str:
    s = (raw_consent or "").strip().lower()
    if not s:
        return ScreeningRecord.ConsentStatus.UNKNOWN
    # Check explicit refusal/negation BEFORE affirmative tokens (word-bounded to avoid matching 'saya' -> 'ya').
    if _CONSENT_DECLINED_RE.search(s):
        return ScreeningRecord.ConsentStatus.DECLINED
    if _CONSENT_OBTAINED_RE.search(s):
        return ScreeningRecord.ConsentStatus.OBTAINED
    return ScreeningRecord.ConsentStatus.UNKNOWN


_RAW_NIK_16_RE = re.compile(r"^\d{16}$")


def _sanitize_raw_row_for_staging(raw: dict, nik_col: str | None) -> dict:
    """Ensure NO plaintext 16-digit NIK is ever stored in ImportRow.raw_data (mapped or unmapped),
    while preserving non-NIK values if a column was mis-mapped so remapping never loses data."""
    sanitized = {}
    for col, val in raw.items():
        s = "" if val is None else str(val).strip()
        if col == nik_col:
            nik_clean, _ = normalize_nik(val)
            sanitized[col] = mask_nik(nik_clean) if nik_clean else s
        elif _RAW_NIK_16_RE.match(s):
            sanitized[col] = mask_nik(s)
        else:
            sanitized[col] = val
    return sanitized


@transaction.atomic
def _looks_like_data_row_not_header(headers: list[str], suggested_map: dict[str, str]) -> bool:
    import re
    if len(suggested_map) >= 3:
        return False
    ts_or_date = re.compile(r"^(20\d{2}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/20\d{2})")
    nik_re = re.compile(r"^\d{16}$")
    data_signals = 0
    yes_no_count = 0
    for cell in headers:
        s = (cell or "").strip()
        if not s:
            continue
        low = s.lower()
        if ts_or_date.match(s) or nik_re.match(s) or "bersedia mengisi kuesioner" in low:
            data_signals += 1
        if low in {"ya", "tidak", "iya", "tdk"}:
            yes_no_count += 1
    return data_signals >= 1 or yes_no_count >= 3


def stage_import_batch(
    *,
    actor,
    file_bytes: bytes,
    file_name: str,
    dataset_type: str = ImportBatch.DatasetType.PARTICIPANTS,
    instrument_code: str = "MMYS_10_18",
    period: ReportingPeriod | None = None,
    sheet_name: str = "",
    has_header: bool | str = "auto",
    header_row: int = 1,
    column_map: dict[str, str] | None = None,
) -> ImportBatch:
    t0 = time.monotonic()
    sheets_meta = inspect_workbook_sheets(file_bytes, file_name)
    effective_has_header = True if has_header == "auto" else bool(has_header)
    headers, rows, _, chosen_sheet = parse_tabular_file(
        file_bytes, file_name, sheet_name=sheet_name, has_header=effective_has_header, header_row=header_row
    )
    suggested_map, conf_map = suggest_column_mapping(headers)
    if has_header == "auto" and column_map is None and _looks_like_data_row_not_header(headers, suggested_map):
        headers_nh, rows_nh, _, chosen_sheet_nh = parse_tabular_file(
            file_bytes, file_name, sheet_name=sheet_name, has_header=False, header_row=1
        )
        map_nh, conf_nh = suggest_column_mapping(headers_nh)
        if len(map_nh) > len(suggested_map):
            effective_has_header = False
            header_row = 1
            headers, rows, chosen_sheet = headers_nh, rows_nh, chosen_sheet_nh
            suggested_map, conf_map = map_nh, conf_nh
    effective_map = column_map if column_map is not None else suggested_map
    file_hash = hashlib.sha256(file_bytes).hexdigest()

    dup_batch = ImportBatch.objects.filter(
        file_hash=file_hash,
        dataset_type=dataset_type,
        period=period,
        sheet_name=chosen_sheet,
        instrument_code=instrument_code,
        status=ImportBatch.Status.COMMITTED,
    ).first()

    batch = ImportBatch.objects.create(
        dataset_type=dataset_type,
        instrument_code=instrument_code,
        period=period,
        file_name=file_name,
        file_hash=file_hash,
        sheet_name=chosen_sheet,
        available_sheets=sheets_meta,
        has_header=effective_has_header,
        header_row=header_row,
        detected_headers=headers,
        column_map=effective_map,
        mapping_confidence=conf_map,
        duplicate_of_batch_code=dup_batch.batch_code if dup_batch else "",
        status=ImportBatch.Status.VALIDATED,
        uploaded_by=actor,
    )

    _populate_batch_rows(batch, rows, effective_map, duplicate_batch_code=batch.duplicate_of_batch_code)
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


def _populate_batch_rows(
    batch: ImportBatch,
    rows: list[tuple[int, dict]],
    effective_map: dict,
    *,
    duplicate_batch_code: str = "",
    pre_encrypted_nik_by_row: dict | None = None,
):
    pre_encrypted_nik_by_row = pre_encrypted_nik_by_row or {}
    batch.rows.all().delete()
    valid_c = warn_c = review_c = error_c = 0
    seen_niks = set()
    nik_col = effective_map.get("nik")

    # Preserve all mapped q* columns plus any unmapped question columns (e.g. Pertanyaan..., Q7..Q11)
    mapped_source_cols = set(effective_map.values())

    for row_num, raw in rows:
        safe_raw = _sanitize_raw_row_for_staging(raw, nik_col)

        def pick(field, _raw=raw):
            col = effective_map.get(field)
            return _raw.get(col, "").strip() if col else ""

        errors = []
        warnings = []
        if duplicate_batch_code:
            warnings.append(f"Berkas identik sudah pernah disimpan pada {duplicate_batch_code}.")

        # --- DATASET 1: SCHOOLS ---
        if batch.dataset_type == ImportBatch.DatasetType.SCHOOLS:
            school_name = pick("school_name")
            npsn = pick("npsn") or None
            lvl_raw = (pick("school_level") or "SMP").upper()
            level = lvl_raw if lvl_raw in {"SD", "SMP", "SMA", "SMK", "MA"} else "SMP"
            if npsn and (not npsn.isdigit() or len(npsn) < 6):
                errors.append(f"Format NPSN tidak valid ({npsn}).")
            if not school_name:
                errors.append("Nama sekolah belum tersedia.")

            existing_sch = resolve_school_by_name(school_name, npsn=npsn) if school_name or npsn else None
            cand_id = str(existing_sch.id) if existing_sch else None
            match_level = ImportRow.MatchLevel.NEW
            state = ImportRow.State.VALID
            msg = "Siap disimpan sebagai sekolah baru."

            if errors:
                state = ImportRow.State.ERROR
                msg = " ".join(errors)
                error_c += 1
            elif existing_sch:
                if npsn and existing_sch.npsn == npsn:
                    match_level = ImportRow.MatchLevel.EXACT_MATCH
                    msg = f"NPSN cocok dengan {existing_sch.name}; pembaruan terkontrol."
                    valid_c += 1
                else:
                    match_level = ImportRow.MatchLevel.UNCERTAIN
                    state = ImportRow.State.NEEDS_REVIEW
                    msg = f"Sekolah mirip dengan {existing_sch.name}; konfirmasi Gabung/Baru."
                    review_c += 1
            else:
                valid_c += 1

            if warnings:
                warn_c += 1
            ImportRow.objects.create(
                batch=batch,
                row_number=row_num,
                raw_data=safe_raw,
                normalized_data={
                    "existing_school_id": cand_id,
                    "school_name": school_name,
                    "npsn": npsn,
                    "level": level,
                    "address": pick("address_text"),
                    "kelurahan": pick("kelurahan"),
                    "kecamatan": pick("kecamatan") or "Cilandak",
                    "pic_name": pick("pic_name"),
                    "contact_info": pick("contact_info"),
                },
                match_level=match_level,
                state=state,
                message=msg,
                warning=" ".join(warnings),
            )
            continue

        # --- DATASET 2: AGGREGATE TARGETS ---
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
            if warnings:
                warn_c += 1
            ImportRow.objects.create(
                batch=batch,
                row_number=row_num,
                raw_data=safe_raw,
                normalized_data=normalized,
                match_level=ImportRow.MatchLevel.NEW,
                state=state,
                message=msg,
                warning=" ".join(warnings),
            )
            continue

        # --- DATASETS 3, 4, 5: PARTICIPANTS, INDIVIDUAL_TARGETS, SCREENING_RESULTS ---
        full_name = pick("full_name")
        school_raw = pick("school_name")
        sijara_id = pick("sijara_id")
        raw_nik_val = pick("nik")
        if raw_nik_val and "••••" in raw_nik_val and pre_encrypted_nik_by_row.get(row_num):
            nik_plain = decrypt_nik(pre_encrypted_nik_by_row[row_num])
            nik_err = None
        else:
            nik_plain, nik_err = normalize_nik(raw_nik_val)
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

        # Preserve ALL screening questions: q1..q11 + any unmapped question columns
        raw_responses = {}
        for qk in [f"q{i}" for i in range(1, 12)]:
            val = pick(qk)
            if val:
                raw_responses[qk] = val
        for col_hdr, col_val in raw.items():
            if col_hdr in mapped_source_cols or not col_val:
                continue
            if re.match(r"^(q\d+|pertanyaan\s*\d+)", col_hdr.strip().lower()):
                raw_responses[col_hdr] = col_val

        consent_status = _parse_consent_from_row(pick("consent"))

        # CRITICAL P02.1: Never store plaintext NIK in ImportRow.normalized_data!
        normalized = {
            "sijara_id": sijara_id,
            "full_name": full_name,
            "nik_encrypted": encrypt_nik(nik_plain) if nik_plain else "",
            "nik_hash": hash_nik(nik_plain) if nik_plain else None,
            "nik_masked": mask_nik(nik_plain) if nik_plain else "",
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
            "consent_status": consent_status,
            "raw_responses": raw_responses,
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
                    state = ImportRow.State.VALID
                    msg = f"Peserta cocok pasti ({existing.sijara_id}); dicatat sebagai skrining baru."
                    valid_c += 1
                elif batch.dataset_type == ImportBatch.DatasetType.INDIVIDUAL_TARGETS:
                    state = ImportRow.State.VALID
                    msg = f"Peserta cocok pasti ({existing.sijara_id}); ditambahkan ke sasaran individu."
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
            raw_data=safe_raw,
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
    if batch.is_closed:
        raise ValidationError("Pemetaan kolom tidak dapat diubah karena batch sudah ditutup.")
    batch.column_map = column_map
    all_existing = list(batch.rows.all())
    raw_rows = [(r.row_number, r.raw_data) for r in all_existing]
    pre_enc = {r.row_number: (r.normalized_data or {}).get("nik_encrypted", "") for r in all_existing}
    _populate_batch_rows(
        batch, raw_rows, column_map,
        duplicate_batch_code=batch.duplicate_of_batch_code,
        pre_encrypted_nik_by_row=pre_enc,
    )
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
    if row.batch.is_closed:
        raise ValidationError("Keputusan review tidak dapat diubah setelah batch ditutup.")
    if row.state != ImportRow.State.NEEDS_REVIEW:
        raise ValidationError("Hanya baris berstatus Perlu Review yang dapat diputuskan.")
    if decision not in {ImportRow.ReviewDecision.CREATE_NEW, ImportRow.ReviewDecision.MERGE_EXISTING, ImportRow.ReviewDecision.SKIP}:
        raise ValidationError("Keputusan rekonsiliasi tidak valid.")
    row.review_decision = decision
    row.save(update_fields=["review_decision"])

    record_audit(
        actor=actor,
        action="import.review_resolved",
        object_type="ImportRow",
        object_id=row.id,
        summary=f"Keputusan review baris #{row.row_number} ({row.batch.batch_code}): {decision}",
    )

    batch = row.batch
    pending_reviews = batch.rows.filter(
        state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING
    ).count()
    if pending_reviews == 0 and batch.status == ImportBatch.Status.NEEDS_REVIEW:
        batch.status = ImportBatch.Status.VALIDATED
        batch.save(update_fields=["status"])
    return row


@transaction.atomic
def commit_import_batch(
    *,
    actor,
    batch: ImportBatch,
    override_duplicate: bool = False,
    override_reason: str = "",
) -> int:
    # Strict State Machine
    if batch.status in {ImportBatch.Status.COMMITTED, ImportBatch.Status.CANCELLED, ImportBatch.Status.ROLLED_BACK, ImportBatch.Status.FAILED}:
        raise ValidationError(f"Batch berstatus {batch.get_status_display()} tidak dapat disimpan.")
    if batch.status != ImportBatch.Status.VALIDATED:
        raise ValidationError("Hanya batch berstatus Tervalidasi yang dapat disimpan.")

    unresolved = batch.rows.filter(
        state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING
    ).count()
    if unresolved > 0:
        raise ValidationError(f"Masih ada {unresolved} baris NEEDS_REVIEW yang belum diputuskan.")

    # Explicit Idempotency check
    if batch.duplicate_of_batch_code:
        if not override_duplicate or not (override_reason or "").strip():
            raise ValidationError(
                f"Berkas identik sudah tersimpan pada {batch.duplicate_of_batch_code}. Centang konfirmasi override dan isi alasan jika memang perlu impor ulang."
            )
        batch.duplicate_override_reason = override_reason.strip()
        record_audit(
            actor=actor,
            action="import.duplicate_override",
            object_type="ImportBatch",
            object_id=batch.id,
            summary=f"Override impor ulang identik {batch.batch_code} (duplikat {batch.duplicate_of_batch_code}): {batch.duplicate_override_reason}",
        )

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
    batch_participants_by_nik_hash: dict[str, Participant] = {}
    for row in batch.rows.all():
        nd = row.normalized_data

        # --- COMMIT SCHOOLS ---
        if batch.dataset_type == ImportBatch.DatasetType.SCHOOLS:
            if row.state == ImportRow.State.ERROR or (
                row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.SKIP
            ):
                if row.state == ImportRow.State.NEEDS_REVIEW:
                    row.state = ImportRow.State.DUPLICATE_SKIPPED
                    row.save(update_fields=["state"])
                continue

            if nd.get("existing_school_id") and (
                row.state == ImportRow.State.VALID or row.review_decision == ImportRow.ReviewDecision.MERGE_EXISTING
            ):
                sch = School.objects.get(id=nd["existing_school_id"])
                before = {
                    "address": sch.address,
                    "kelurahan": sch.kelurahan,
                    "kecamatan": sch.kecamatan,
                    "pic_name": sch.pic_name,
                    "contact_info": sch.contact_info,
                    "npsn": sch.npsn,
                }
                if nd.get("npsn") and not sch.npsn:
                    sch.npsn = nd["npsn"]
                if nd.get("address") and not sch.address:
                    sch.address = nd["address"]
                if nd.get("kelurahan") and not sch.kelurahan:
                    sch.kelurahan = nd["kelurahan"]
                if nd.get("pic_name") and not sch.pic_name:
                    sch.pic_name = nd["pic_name"]
                if nd.get("contact_info") and not sch.contact_info:
                    sch.contact_info = nd["contact_info"]
                sch.save()
                if nd.get("school_name") and normalize_school_name(nd["school_name"]) != normalize_school_name(sch.name):
                    SchoolAlias.objects.get_or_create(
                        normalized_alias=normalize_school_name(nd["school_name"]),
                        defaults={"school": sch, "alias_name": nd["school_name"]},
                    )
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.UPDATE_SCHOOL,
                    object_id=sch.id, before_snapshot=before,
                )
            else:
                sch = School.objects.create(
                    name=nd["school_name"],
                    npsn=nd.get("npsn"),
                    level=nd.get("level") or "SMP",
                    address=nd.get("address") or "",
                    kelurahan=nd.get("kelurahan") or "",
                    kecamatan=nd.get("kecamatan") or "Cilandak",
                    pic_name=nd.get("pic_name") or "",
                    contact_info=nd.get("contact_info") or "",
                )
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_SCHOOL, object_id=sch.id,
                )
            row.state = ImportRow.State.COMMITTED
            row.save(update_fields=["state"])
            created_count += 1
            continue

        # --- COMMIT AGGREGATE TARGETS ---
        if batch.dataset_type == ImportBatch.DatasetType.AGGREGATE_TARGETS and row.state == ImportRow.State.VALID:
            school = School.objects.get(id=nd["school_id"])
            existing_ts = TargetSet.objects.filter(
                school=school, period=default_period, instrument_code=batch.instrument_code or "MMYS_10_18", grade=nd.get("grade")
            ).first()
            if existing_ts:
                before = {
                    "target_count": existing_ts.target_count,
                    "source_info": existing_ts.source_info,
                    "mode": existing_ts.mode,
                }
                existing_ts.mode = TargetSet.Mode.AGGREGATE
                existing_ts.target_count = nd["target_count"]
                existing_ts.source_info = f"Import {batch.batch_code}"
                existing_ts.save()
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.UPDATE_TARGET_SET,
                    object_id=existing_ts.id, before_snapshot=before,
                )
            else:
                ts = TargetSet.objects.create(
                    school=school,
                    period=default_period,
                    instrument_code=batch.instrument_code or "MMYS_10_18",
                    grade=nd.get("grade"),
                    mode=TargetSet.Mode.AGGREGATE,
                    target_count=nd["target_count"],
                    source_info=f"Import {batch.batch_code}",
                    created_by=actor,
                )
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_TARGET_SET, object_id=ts.id,
                )
            row.state = ImportRow.State.COMMITTED
            row.save(update_fields=["state"])
            created_count += 1
            continue

        # --- COMMIT PARTICIPANTS / INDIVIDUAL_TARGETS / SCREENING_RESULTS ---
        should_create_new = row.state == ImportRow.State.VALID and row.candidate_participant is None
        if row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.CREATE_NEW:
            should_create_new = True

        nik_plain = decrypt_nik(nd["nik_encrypted"]) if nd.get("nik_encrypted") else None
        nik_hash_val = nd.get("nik_hash")

        if should_create_new:
            in_batch_existing = (
                batch_participants_by_nik_hash.get(nik_hash_val)
                if nik_hash_val
                else None
            )
            if in_batch_existing is None and nik_hash_val:
                in_batch_existing = Participant.objects.filter(nik_hash=nik_hash_val).first()

            if in_batch_existing is not None:
                target_participant = in_batch_existing
            else:
                school = School.objects.get(id=nd["school_id"])
                dob, _ = parse_flexible_date(nd.get("dob"))
                p = create_participant_with_enrollment(
                    actor=actor,
                    full_name=nd["full_name"],
                    school=school,
                    grade=nd.get("grade"),
                    nik_plain=nik_plain,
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
                if p.nik_hash:
                    batch_participants_by_nik_hash[p.nik_hash] = p
                row.created_participant = p
                target_participant = p
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_PARTICIPANT, object_id=p.id,
                )
                enr = p.current_enrollment
                if enr:
                    ImportBatchEffect.objects.create(
                        batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_ENROLLMENT, object_id=enr.id,
                    )
                created_count += 1
        elif (
            (row.state == ImportRow.State.VALID and row.candidate_participant is not None)
            or (row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.MERGE_EXISTING)
        ):
            target_participant = row.candidate_participant
            needs_enrich = (
                (nik_plain and target_participant.nik_status == Participant.NikStatus.TIDAK_ADA)
                or (nd.get("address_text") and not target_participant.address_text)
            )
            if needs_enrich:
                before = {
                    "full_name": target_participant.full_name,
                    "nik_encrypted": target_participant.nik_encrypted,
                    "nik_hash": target_participant.nik_hash,
                    "nik_status": target_participant.nik_status,
                    "nisn": target_participant.nisn,
                    "address_text": target_participant.address_text,
                    "kelurahan": target_participant.kelurahan,
                    "kecamatan": target_participant.kecamatan,
                    "phone": target_participant.phone,
                }
                update_participant_profile(
                    actor=actor,
                    participant=target_participant,
                    full_name=target_participant.full_name,
                    nik_plain=nik_plain if target_participant.nik_status == Participant.NikStatus.TIDAK_ADA else None,
                    nisn=target_participant.nisn or nd.get("nisn"),
                    dob=target_participant.dob,
                    age_years=target_participant.age_years or nd.get("age_years"),
                    sex=target_participant.sex or nd.get("sex"),
                    address_text=target_participant.address_text or nd.get("address_text") or "",
                    kelurahan=target_participant.kelurahan or nd.get("kelurahan") or "",
                    kecamatan=target_participant.kecamatan or nd.get("kecamatan") or "",
                    phone=target_participant.phone or nd.get("phone") or "",
                )
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.UPDATE_PARTICIPANT,
                    object_id=target_participant.id, before_snapshot=before,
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
                consent_status=nd.get("consent_status") or ScreeningRecord.ConsentStatus.UNKNOWN,
                consent_source=f"Import {batch.batch_code}" if nd.get("consent_status") != ScreeningRecord.ConsentStatus.UNKNOWN else "",
                source=ScreeningRecord.Source.IMPORT,
                import_batch_code=batch.batch_code,
            )
            row.created_screening = scr
            ImportBatchEffect.objects.create(
                batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_SCREENING, object_id=scr.id,
            )
            if not row.created_participant:
                created_count += 1
        elif batch.dataset_type == ImportBatch.DatasetType.INDIVIDUAL_TARGETS:
            school = School.objects.get(id=nd["school_id"])
            ts, ts_created = TargetSet.objects.get_or_create(
                school=school,
                period=default_period,
                instrument_code=batch.instrument_code or "MMYS_10_18",
                grade=None,
                defaults={"mode": TargetSet.Mode.INDIVIDUAL, "created_by": actor, "source_info": f"Import {batch.batch_code}"},
            )
            if ts_created:
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_TARGET_SET, object_id=ts.id,
                )
            tm, tm_created = TargetMember.objects.get_or_create(
                target_set=ts,
                participant=target_participant,
                defaults={"grade": nd.get("grade")},
            )
            if tm_created:
                ImportBatchEffect.objects.create(
                    batch=batch, row=row, effect_type=ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER, object_id=tm.id,
                )
                if not row.created_participant:
                    created_count += 1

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
    if batch.is_closed:
        raise ValidationError(f"Batch berstatus {batch.get_status_display()} tidak dapat dibatalkan.")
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
    """Automatic dependency-checked atomic rollback using ImportBatchEffect."""
    if batch.status != ImportBatch.Status.COMMITTED:
        raise ValidationError("Hanya batch berstatus Tersimpan yang dapat di-rollback.")

    protected = batch.rows.filter(has_dependent_records=True).count()
    if protected > 0:
        raise ValidationError(
            f"Rollback diblokir: {protected} baris pada {batch.batch_code} sudah memiliki catatan tindak lanjut/klinis terkait."
        )

    from apps.cases.models import FollowUpCase
    from apps.screening.models import RiskIndicator, ScoringExecution, ScreeningResult

    effects = list(batch.effects.filter(reverted=False).order_by("-created_at"))
    batch_screening_ids = {e.object_id for e in effects if e.effect_type == ImportBatchEffect.EffectType.CREATE_SCREENING}
    batch_target_member_ids = {e.object_id for e in effects if e.effect_type == ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER}

    # Pre-check real DB dependencies before mutating anything
    if batch_screening_ids and FollowUpCase.objects.filter(source_screening_id__in=batch_screening_ids).exists():
        raise ValidationError(
            f"Rollback diblokir: catatan skrining pada {batch.batch_code} sudah memiliki kasus tindak lanjut (FollowUpCase) terkait."
        )

    for eff in effects:
        if eff.effect_type == ImportBatchEffect.EffectType.CREATE_PARTICIPANT:
            p = Participant.objects.filter(id=eff.object_id).first()
            if p:
                other_screenings = p.screening_records.exclude(id__in=batch_screening_ids).exists()
                other_targets = p.target_memberships.exclude(id__in=batch_target_member_ids).exists()
                has_cases = p.follow_up_cases.exists()
                if other_screenings or other_targets or has_cases:
                    raise ValidationError(
                        f"Rollback diblokir: peserta {p.sijara_id} sudah memiliki catatan skrining, kasus tindak lanjut, atau target sasaran lain di luar batch ini."
                    )

    reverted = 0
    # Reverse effects in strict dependency order: Screening -> TargetMember -> TargetSet -> Enrollment -> Participant -> School
    order_priority = {
        ImportBatchEffect.EffectType.CREATE_SCREENING: 1,
        ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER: 2,
        ImportBatchEffect.EffectType.CREATE_TARGET_SET: 3,
        ImportBatchEffect.EffectType.UPDATE_TARGET_SET: 4,
        ImportBatchEffect.EffectType.CREATE_ENROLLMENT: 5,
        ImportBatchEffect.EffectType.CREATE_PARTICIPANT: 6,
        ImportBatchEffect.EffectType.UPDATE_PARTICIPANT: 7,
        ImportBatchEffect.EffectType.CREATE_SCHOOL: 8,
        ImportBatchEffect.EffectType.UPDATE_SCHOOL: 9,
    }
    effects.sort(key=lambda e: order_priority.get(e.effect_type, 99))

    for eff in effects:
        snap = eff.before_snapshot or {}
        if eff.effect_type == ImportBatchEffect.EffectType.CREATE_SCREENING:
            ImportRow.objects.filter(created_screening_id=eff.object_id).update(created_screening=None)
            # Clean up PROTECT-ed child scoring artifacts before deleting ScreeningRecord
            RiskIndicator.objects.filter(screening_id=eff.object_id).delete()
            ScoringExecution.objects.filter(screening_id=eff.object_id).delete()
            ScreeningResult.objects.filter(screening_id=eff.object_id).delete()
            deleted, _ = ScreeningRecord.objects.filter(id=eff.object_id).delete()
            reverted += deleted
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER:
            deleted, _ = TargetMember.objects.filter(id=eff.object_id).delete()
            reverted += deleted
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_TARGET_SET:
            ts = TargetSet.objects.filter(id=eff.object_id).first()
            if ts and not ts.members.exists():
                ts.delete()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.UPDATE_TARGET_SET:
            ts = TargetSet.objects.filter(id=eff.object_id).first()
            if ts:
                ts.target_count = snap.get("target_count")
                ts.source_info = snap.get("source_info", "")
                ts.mode = snap.get("mode", ts.mode)
                ts.save()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_ENROLLMENT:
            deleted, _ = Enrollment.objects.filter(id=eff.object_id).delete()
            reverted += deleted
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_PARTICIPANT:
            ImportRow.objects.filter(created_participant_id=eff.object_id).update(created_participant=None)
            deleted, _ = Participant.objects.filter(id=eff.object_id).delete()
            reverted += deleted
        elif eff.effect_type == ImportBatchEffect.EffectType.UPDATE_PARTICIPANT:
            p = Participant.objects.filter(id=eff.object_id).first()
            if p:
                p.full_name = snap.get("full_name", p.full_name)
                p.nik_encrypted = snap.get("nik_encrypted", "")
                p.nik_hash = snap.get("nik_hash")
                p.nik_status = snap.get("nik_status", Participant.NikStatus.TIDAK_ADA)
                p.nisn = snap.get("nisn")
                p.address_text = snap.get("address_text", "")
                p.kelurahan = snap.get("kelurahan", "")
                p.kecamatan = snap.get("kecamatan", "")
                p.phone = snap.get("phone", "")
                p.save()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_SCHOOL:
            sch = School.objects.filter(id=eff.object_id).first()
            if sch and not sch.enrollments.exists() and not sch.screening_records.exists():
                sch.delete()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.UPDATE_SCHOOL:
            sch = School.objects.filter(id=eff.object_id).first()
            if sch:
                for k, v in snap.items():
                    setattr(sch, k, v)
                sch.save()
                reverted += 1
        eff.reverted = True
        eff.save(update_fields=["reverted"])

    batch.rows.filter(state=ImportRow.State.COMMITTED).update(state=ImportRow.State.ROLLED_BACK)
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
        summary=f"Rollback {batch.batch_code} ({reverted} efek dibatalkan): {batch.rollback_reason}",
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
