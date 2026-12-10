"""Bulk-preloaded staging engine: consent parsing, NIK masking, 4-tier duplicate lookup, mapping updates, and row review."""
import csv
import datetime
import hashlib
import io
import re
import time

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import record_audit
from apps.imports.models import ImportBatch, ImportMappingTemplate, ImportRow
from apps.imports.services.mapping import SchoolLookup, suggest_column_mapping
from apps.imports.services.parsers import inspect_workbook_sheets, parse_tabular_file, sanitize_csv_cell
from apps.participants.models import Enrollment, Participant, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import (
    compute_age_and_bnba_range,
    evaluate_clinical_age_eligibility,
    normalize_grade,
    normalize_name,
    normalize_nik,
    parse_flexible_date,
    parse_respondent_type_strict,
)
from apps.participants.security import all_nik_hashes, decrypt_nik, encrypt_nik, hash_nik, mask_nik
from apps.schools.models import School
from apps.screening.models import Instrument

_CONSENT_DECLINED_RE = re.compile(
    r"\b("
    r"(?:tidak|tak|nggak|enggak|gak|ga|ndak|bukan|jangan)\s+(?:bersedia|setuju|mau)"
    r"|menolak|tolak|declined|refused|no|tidak"
    r")\b"
)
_CONSENT_PENDING_RE = re.compile(
    r"\b(belum\s+bersedia|belum\s+setuju|belum\s+memutuskan|belum|menunggu|pending)\b"
)
# P09-01: Strictly allowlisted positive consent phrases ONLY (substring positive words inside sentences are NEVER accepted)
_CONSENT_OBTAINED_EXACT = {
    "ya",
    "iya",
    "yes",
    "bersedia",
    "setuju",
    "obtained",
    "agreed",
    "ya bersedia",
    "ya, bersedia",
    "ya setuju",
    "ya, setuju",
    "saya bersedia",
    "saya setuju",
    "bersedia mengikuti skrining",
    "setuju mengikuti skrining",
    "ya, saya bersedia",
    "ya, saya setuju",
    "ya, saya bersedia mengisi kuesioner",
    "ya, saya setuju mengisi kuesioner",
}
_CONSENT_OBTAINED_RE = re.compile(
    r"\b(bersedia|setuju|ya|iya|yes|obtained|agreed)\b"
)
_CONSENT_EMPTY_MARKERS = {"", "-", "--", "none", "null", "n/a", "na", "kosong"}
_RAW_NIK_16_RE = re.compile(r"^\d{16}$")
_QUESTION_COL_RE = re.compile(r"^(q\d+|pertanyaan\s*\d+)", re.IGNORECASE)


def parse_consent_with_diagnostics(raw_consent: str) -> tuple[str, str | None]:
    """
    Centralized strict consent parser (P09-01):
    - Accepts ONLY exact normalized phrases in _CONSENT_OBTAINED_EXACT as OBTAINED.
    - Maps 'belum bersedia', 'belum setuju', 'menunggu', 'pending' -> PENDING.
    - Maps clear refusals (including 'Saya tak bersedia', 'Saya nggak setuju', 'Tidak bersedia', 'Menolak') -> DECLINED.
    - Maps conflicting/ambiguous/hedged phrases ('Kurang setuju', 'Ya atau nanti', 'Ya / Tidak') and blanks -> UNKNOWN (held).
    """
    s = re.sub(r"\s+", " ", (raw_consent or "").strip().lower())
    if s in _CONSENT_EMPTY_MARKERS:
        return ScreeningRecord.ConsentStatus.UNKNOWN, None

    if _CONSENT_PENDING_RE.search(s):
        return (
            ScreeningRecord.ConsentStatus.PENDING,
            f"Status persetujuan belum diperoleh ('{raw_consent.strip()}'); ditahan sebagai PENDING.",
        )

    has_declined = bool(_CONSENT_DECLINED_RE.search(s))
    if has_declined:
        stripped_neg = re.sub(
            r"\b(?:tidak|tak|nggak|enggak|gak|ga|ndak|bukan|jangan)\s+(?:bersedia|setuju|mau)\b",
            "",
            s,
        )
        if _CONSENT_OBTAINED_RE.search(stripped_neg):
            return (
                ScreeningRecord.ConsentStatus.UNKNOWN,
                f"Nilai persetujuan bertentangan ('{raw_consent.strip()}'); ditahan untuk review petugas.",
            )
        return ScreeningRecord.ConsentStatus.DECLINED, None

    s_clean = s.rstrip(".! ")
    if s_clean in _CONSENT_OBTAINED_EXACT:
        return ScreeningRecord.ConsentStatus.OBTAINED, None

    return (
        ScreeningRecord.ConsentStatus.UNKNOWN,
        f"Nilai persetujuan tidak termasuk frasa positif yang disahkan ('{raw_consent.strip()}'); ditahan untuk review petugas.",
    )


def _parse_consent_from_row(raw_consent: str) -> str:
    status, _ = parse_consent_with_diagnostics(raw_consent)
    return status


def _redact_clinical_answers_from_raw(safe_raw: dict, effective_map: dict) -> dict:
    """When consent is DECLINED, remove clinical Q1-Q11 answers from staged raw_data so they are never persisted."""
    question_mapped_cols = {
        effective_map.get(f"q{i}") for i in range(1, 12) if effective_map.get(f"q{i}")
    }
    redacted = {}
    for col, val in safe_raw.items():
        if col in question_mapped_cols or _QUESTION_COL_RE.match(str(col).strip()):
            redacted[col] = "[REDACTED: CONSENT_DECLINED]" if str(val or "").strip() else ""
        else:
            redacted[col] = val
    return redacted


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


def _looks_like_data_row_not_header(headers: list[str], suggested_map: dict[str, str]) -> bool:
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


class _BatchParticipantMatcher:
    """Preloads candidate Participants for an entire batch in 1-2 bulk SQL queries instead of up to 5 queries per row."""

    def __init__(
        self,
        *,
        sijara_ids: set[str],
        nik_hashes: set[str],
        nisns: set[str],
        norm_names: set[str],
    ) -> None:
        self.by_sijara_id: dict[str, Participant] = {}
        self.by_nik_hash: dict[str, Participant] = {}
        self.by_nisn: dict[str, Participant] = {}
        self.by_name_dob: dict[tuple[str, datetime.date], Participant] = {}
        self.by_name_school: dict[tuple[str, object], Participant] = {}
        self.by_name: dict[str, Participant] = {}

        if not (sijara_ids or nik_hashes or nisns or norm_names):
            return

        q = Q()
        if sijara_ids:
            q |= Q(sijara_id__in=list(sijara_ids))
        if nik_hashes:
            q |= Q(nik_hash__in=list(nik_hashes))
        if nisns:
            q |= Q(nisn__in=list(nisns))
        if norm_names:
            q |= Q(normalized_name__in=list(norm_names))

        candidates = list(Participant.objects.filter(q))
        cand_ids = [p.id for p in candidates]
        school_ids_by_pid: dict[object, set] = {}
        if cand_ids and norm_names:
            for pid, sid in Enrollment.objects.filter(participant_id__in=cand_ids).values_list("participant_id", "school_id"):
                school_ids_by_pid.setdefault(pid, set()).add(sid)

        for p in candidates:
            if p.sijara_id:
                self.by_sijara_id.setdefault(p.sijara_id.upper(), p)
            if p.nik_hash:
                self.by_nik_hash.setdefault(p.nik_hash, p)
            if p.nisn:
                self.by_nisn.setdefault(p.nisn, p)
            if p.normalized_name:
                self.by_name.setdefault(p.normalized_name, p)
                if p.dob is not None:
                    self.by_name_dob.setdefault((p.normalized_name, p.dob), p)
                for sid in school_ids_by_pid.get(p.id, ()):
                    self.by_name_school.setdefault((p.normalized_name, sid), p)

    def match(
        self,
        *,
        sijara_id: str | None = None,
        full_name: str = "",
        nik_hashes_list: list[str] | None = None,
        nisn: str | None = None,
        dob: datetime.date | None = None,
        school: School | None = None,
    ) -> tuple[str, Participant | None]:
        if sijara_id:
            hit = self.by_sijara_id.get(sijara_id.strip().upper())
            if hit is not None:
                return "EXACT_MATCH", hit
        for nh in (nik_hashes_list or ()):
            hit = self.by_nik_hash.get(nh)
            if hit is not None:
                return "EXACT_MATCH", hit
        if nisn:
            hit = self.by_nisn.get(nisn.strip())
            if hit is not None:
                return "HIGH_CONFIDENCE_POSSIBLE", hit
        norm = normalize_name(full_name)
        if norm and dob is not None:
            hit = self.by_name_dob.get((norm, dob))
            if hit is not None:
                return "HIGH_CONFIDENCE_POSSIBLE", hit
        if norm:
            if school is not None:
                hit = self.by_name_school.get((norm, school.id))
                if hit is not None:
                    return "UNCERTAIN", hit
            hit = self.by_name.get(norm)
            if hit is not None:
                return "UNCERTAIN", hit
        return "NEW", None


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
        summary=(
            f"Staging {batch.batch_code} ({batch.file_name}): "
            f"{batch.valid_rows} valid, {batch.review_rows} review, {batch.error_rows} error"
        ),
    )
    return batch


@transaction.atomic
def stage_into_existing_batch(
    *,
    actor,
    batch: ImportBatch,
    file_bytes: bytes,
    sheet_name: str = "",
    has_header: bool | str = "auto",
    header_row: int = 1,
    column_map: dict[str, str] | None = None,
) -> ImportBatch:
    """Populate an existing STAGING_QUEUED ImportBatch asynchronously from the DB-backed import worker."""
    t0 = time.monotonic()
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    sheets_meta = inspect_workbook_sheets(file_bytes, batch.file_name)
    effective_has_header = True if has_header == "auto" else bool(has_header)
    headers, rows, _, chosen_sheet = parse_tabular_file(
        file_bytes, batch.file_name, sheet_name=sheet_name, has_header=effective_has_header, header_row=header_row
    )
    suggested_map, conf_map = suggest_column_mapping(headers)
    if has_header == "auto" and column_map is None and _looks_like_data_row_not_header(headers, suggested_map):
        headers_nh, rows_nh, _, chosen_sheet_nh = parse_tabular_file(
            file_bytes, batch.file_name, sheet_name=sheet_name, has_header=False, header_row=1
        )
        map_nh, conf_nh = suggest_column_mapping(headers_nh)
        if len(map_nh) > len(suggested_map):
            effective_has_header = False
            header_row = 1
            headers, rows, chosen_sheet = headers_nh, rows_nh, chosen_sheet_nh
            suggested_map, conf_map = map_nh, conf_nh
    effective_map = column_map if column_map is not None else suggested_map
    dup_batch = (
        ImportBatch.objects.filter(
            file_hash=batch.file_hash,
            dataset_type=batch.dataset_type,
            period=batch.period,
            sheet_name=chosen_sheet,
            instrument_code=batch.instrument_code,
            status=ImportBatch.Status.COMMITTED,
        )
        .exclude(pk=batch.pk)
        .first()
    )

    batch.sheet_name = chosen_sheet
    batch.available_sheets = sheets_meta
    batch.has_header = effective_has_header
    batch.header_row = header_row
    batch.detected_headers = headers
    batch.column_map = effective_map
    batch.mapping_confidence = conf_map
    batch.duplicate_of_batch_code = dup_batch.batch_code if dup_batch else ""
    batch.status = ImportBatch.Status.VALIDATED
    batch.save(
        update_fields=[
            "sheet_name",
            "available_sheets",
            "has_header",
            "header_row",
            "detected_headers",
            "column_map",
            "mapping_confidence",
            "duplicate_of_batch_code",
            "status",
        ]
    )
    _populate_batch_rows(batch, rows, effective_map, duplicate_batch_code=batch.duplicate_of_batch_code)
    batch.processing_ms = int((time.monotonic() - t0) * 1000)
    batch.save(update_fields=["processing_ms"])
    record_audit(
        actor=actor,
        action="import.staged_async",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=(
            f"Staging asinkron {batch.batch_code} ({batch.file_name}): "
            f"{batch.valid_rows} valid, {batch.review_rows} review, {batch.error_rows} error"
        ),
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
    seen_niks: set[str] = set()
    nik_col = effective_map.get("nik")
    mapped_source_cols = set(effective_map.values())
    school_lookup = SchoolLookup()
    rows_to_create: list[ImportRow] = []

    def _pick(raw_dict: dict, field: str) -> str:
        col = effective_map.get(field)
        return raw_dict.get(col, "").strip() if col else ""

    # Pre-scan participant keys once so duplicate lookup runs in 1-2 bulk SQL queries instead of O(N) queries
    participant_matcher: _BatchParticipantMatcher | None = None
    pre_nik_cache: dict[int, tuple[str | None, str | None]] = {}
    if batch.dataset_type not in {ImportBatch.DatasetType.SCHOOLS, ImportBatch.DatasetType.AGGREGATE_TARGETS}:
        q_sijara: set[str] = set()
        q_nik_hashes: set[str] = set()
        q_nisns: set[str] = set()
        q_names: set[str] = set()
        for row_num, raw in rows:
            sid = _pick(raw, "sijara_id")
            if sid:
                q_sijara.add(sid)
                q_sijara.add(sid.upper())
            raw_nik_val = _pick(raw, "nik")
            if raw_nik_val and "••••" in raw_nik_val and pre_encrypted_nik_by_row.get(row_num):
                nik_plain = decrypt_nik(pre_encrypted_nik_by_row[row_num])
                nik_err = None
            else:
                nik_plain, nik_err = normalize_nik(raw_nik_val)
            pre_nik_cache[row_num] = (nik_plain, nik_err)
            if nik_plain:
                for nh in all_nik_hashes(nik_plain):
                    q_nik_hashes.add(nh)
            nisn_v = _pick(raw, "nisn")
            if nisn_v:
                q_nisns.add(nisn_v)
            fn = _pick(raw, "full_name")
            if fn:
                norm_fn = normalize_name(fn)
                if norm_fn:
                    q_names.add(norm_fn)
        participant_matcher = _BatchParticipantMatcher(
            sijara_ids=q_sijara,
            nik_hashes=q_nik_hashes,
            nisns=q_nisns,
            norm_names=q_names,
        )

    today = timezone.localdate()
    instrument_obj = Instrument.objects.filter(code=batch.instrument_code or "MMYS_10_18").first()
    inst_min_age = instrument_obj.min_age if instrument_obj else 7
    inst_max_age = instrument_obj.max_age if instrument_obj else 18

    for row_num, raw in rows:
        safe_raw = _sanitize_raw_row_for_staging(raw, nik_col)
        errors = []
        warnings = []
        if duplicate_batch_code:
            warnings.append(f"Berkas identik sudah pernah disimpan pada {duplicate_batch_code}.")

        # --- DATASET 1: SCHOOLS ---
        if batch.dataset_type == ImportBatch.DatasetType.SCHOOLS:
            school_name = _pick(raw, "school_name")
            npsn = _pick(raw, "npsn") or None
            lvl_raw = (_pick(raw, "school_level") or "SMP").upper()
            level = lvl_raw if lvl_raw in {"SD", "SMP", "SMA", "SMK", "MA"} else "SMP"
            if npsn and (not npsn.isdigit() or len(npsn) < 6):
                errors.append(f"Format NPSN tidak valid ({npsn}).")
            if not school_name:
                errors.append("Nama sekolah belum tersedia.")

            existing_sch = school_lookup.resolve(school_name, npsn=npsn) if (school_name or npsn) else None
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
            rows_to_create.append(
                ImportRow(
                    batch=batch,
                    row_number=row_num,
                    raw_data=safe_raw,
                    normalized_data={
                        "existing_school_id": cand_id,
                        "school_name": school_name,
                        "npsn": npsn,
                        "level": level,
                        "address": _pick(raw, "address_text"),
                        "kelurahan": _pick(raw, "kelurahan"),
                        "kecamatan": _pick(raw, "kecamatan") or "Cilandak",
                        "pic_name": _pick(raw, "pic_name"),
                        "contact_info": _pick(raw, "contact_info"),
                    },
                    match_level=match_level,
                    state=state,
                    message=msg,
                    warning=" ".join(warnings),
                )
            )
            continue

        # --- DATASET 2: AGGREGATE TARGETS ---
        if batch.dataset_type == ImportBatch.DatasetType.AGGREGATE_TARGETS:
            school_raw = _pick(raw, "school_name")
            cnt_raw = _pick(raw, "target_count")
            school = school_lookup.resolve(school_raw)
            if not school:
                errors.append(f"Sekolah '{school_raw or '-'}' belum terdaftar.")
            if not cnt_raw.isdigit():
                errors.append("Jumlah sasaran harus angka.")
            normalized = {
                "school_id": str(school.id) if school else None,
                "school_name": school.name if school else school_raw,
                "grade": normalize_grade(_pick(raw, "grade")),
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
            rows_to_create.append(
                ImportRow(
                    batch=batch,
                    row_number=row_num,
                    raw_data=safe_raw,
                    normalized_data=normalized,
                    match_level=ImportRow.MatchLevel.NEW,
                    state=state,
                    message=msg,
                    warning=" ".join(warnings),
                )
            )
            continue

        # --- DATASETS 3, 4, 5: PARTICIPANTS, INDIVIDUAL_TARGETS, SCREENING_RESULTS ---
        full_name = _pick(raw, "full_name")
        school_raw = _pick(raw, "school_name")
        sijara_id = _pick(raw, "sijara_id")
        nik_plain, nik_err = pre_nik_cache.get(row_num, (None, None))
        grade = normalize_grade(_pick(raw, "grade"))
        dob, dob_err = parse_flexible_date(_pick(raw, "dob"))
        scr_date, scr_date_err = parse_flexible_date(_pick(raw, "screening_date"))
        age_raw = _pick(raw, "age_years")
        explicit_age = int(float(age_raw)) if age_raw and age_raw.replace(".", "", 1).isdigit() else None
        school = school_lookup.resolve(school_raw)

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

        age_info = compute_age_and_bnba_range(dob, scr_date or today, school, explicit_age) if school else {}
        if age_info.get("warning"):
            warnings.append(age_info["warning"])

        consent_status, consent_warning = parse_consent_with_diagnostics(_pick(raw, "consent"))
        if consent_warning:
            warnings.append(consent_warning)

        if consent_status == ScreeningRecord.ConsentStatus.DECLINED:
            # Section 4.5: NEVER retain Q1-Q11 clinical answers in raw_data or normalized_data when DECLINED
            raw_responses = {}
            safe_raw = _redact_clinical_answers_from_raw(safe_raw, effective_map)
        else:
            raw_responses = {}
            for qk in [f"q{i}" for i in range(1, 12)]:
                val = _pick(raw, qk)
                if val:
                    raw_responses[qk] = val
            for col_hdr, col_val in raw.items():
                if col_hdr in mapped_source_cols or not col_val:
                    continue
                if _QUESTION_COL_RE.match(col_hdr.strip()):
                    raw_responses[col_hdr] = col_val

        respondent_col_mapped = bool(effective_map.get("respondent_type"))
        respondent_raw = (_pick(raw, "respondent_type") or "").strip()
        if respondent_col_mapped or respondent_raw:
            parsed_respondent_type, resp_warn = parse_respondent_type_strict(respondent_raw)
            if resp_warn and batch.dataset_type == ImportBatch.DatasetType.SCREENING_RESULTS:
                warnings.append(resp_warn)
        else:
            # P09-04: NEVER infer SELF when respondent_type column is absent; always hold as UNSPECIFIED
            parsed_respondent_type = ScreeningRecord.RespondentType.UNSPECIFIED
            if batch.dataset_type == ImportBatch.DatasetType.SCREENING_RESULTS:
                warnings.append(
                    "Kolom jenis responden tidak ditemukan pada berkas impor; ditahan sebagai UNSPECIFIED untuk verifikasi petugas."
                )

        purpose_raw = (_pick(raw, "screening_purpose") or "").strip().lower()
        if any(k in purpose_raw for k in ("tindak lanjut", "evaluasi", "follow")):
            parsed_purpose = ScreeningRecord.ScreeningPurpose.FOLLOW_UP_RESCREENING
        elif any(k in purpose_raw for k in ("indikasi", "perubahan", "ulang")):
            parsed_purpose = ScreeningRecord.ScreeningPurpose.INDICATED_RESCREENING
        else:
            parsed_purpose = ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE

        if batch.dataset_type == ImportBatch.DatasetType.SCREENING_RESULTS:
            if consent_status == ScreeningRecord.ConsentStatus.UNKNOWN:
                warnings.append("Status persetujuan UNKNOWN; skoring klinis otomatis akan ditahan hingga diverifikasi.")
            elif consent_status == ScreeningRecord.ConsentStatus.OBTAINED:
                age_elig = evaluate_clinical_age_eligibility(
                    dob=dob,
                    screening_date=scr_date or today,
                    min_age=inst_min_age,
                    max_age=inst_max_age,
                    explicit_age=explicit_age,
                    respondent_type=parsed_respondent_type,
                )
                if not age_elig["eligible"]:
                    warnings.append(age_elig["message"])

        nik_hash_val = hash_nik(nik_plain) if nik_plain else None
        nik_hashes_list = all_nik_hashes(nik_plain) if nik_plain else []
        sex_raw = _pick(raw, "sex")

        normalized = {
            "sijara_id": sijara_id,
            "full_name": full_name,
            "nik_encrypted": encrypt_nik(nik_plain) if nik_plain else "",
            "nik_hash": nik_hash_val,
            "nik_masked": mask_nik(nik_plain) if nik_plain else "",
            "nisn": _pick(raw, "nisn") or None,
            "dob": dob.isoformat() if dob else None,
            "age_years": age_info.get("age"),
            "sex": sex_raw[:1].upper() if sex_raw[:1].upper() in ("L", "P") else None,
            "school_id": str(school.id) if school else None,
            "school_name": school.name if school else school_raw,
            "grade": grade,
            "address_text": _pick(raw, "address_text"),
            "kelurahan": _pick(raw, "kelurahan"),
            "kecamatan": _pick(raw, "kecamatan"),
            "phone": _pick(raw, "phone"),
            "screening_date": (scr_date or today).isoformat(),
            "bnba_age_range": age_info.get("bnba_age_range"),
            "age_estimated": age_info.get("age_estimated", False),
            "consent_status": consent_status,
            "respondent_type": parsed_respondent_type,
            "respondent_relationship": _pick(raw, "respondent_relationship"),
            "screening_purpose": parsed_purpose,
            "rescreening_reason": _pick(raw, "rescreening_reason"),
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
            if participant_matcher is None:
                raise ValidationError("Pencocok peserta batch tidak terinisialisasi.")
            match_level, existing = participant_matcher.match(
                sijara_id=sijara_id,
                full_name=full_name,
                nik_hashes_list=nik_hashes_list,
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

        rows_to_create.append(
            ImportRow(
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
        )

    if rows_to_create:
        ImportRow.objects.bulk_create(rows_to_create, batch_size=500)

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
        batch,
        raw_rows,
        column_map,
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
    if decision not in {
        ImportRow.ReviewDecision.CREATE_NEW,
        ImportRow.ReviewDecision.MERGE_EXISTING,
        ImportRow.ReviewDecision.SKIP,
    }:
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


def build_error_rows_csv(batch: ImportBatch) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ROW_NUMBER", "STATUS", "MATCH_LEVEL", "PESAN_ERROR", "PERINGATAN", "DATA_MENTAH"])
    for r in batch.rows.filter(state__in=[ImportRow.State.ERROR, ImportRow.State.DUPLICATE_SKIPPED]):
        writer.writerow(
            [
                r.row_number,
                sanitize_csv_cell(r.state),
                sanitize_csv_cell(r.match_level),
                sanitize_csv_cell(r.message),
                sanitize_csv_cell(r.warning),
                sanitize_csv_cell(r.raw_data),
            ]
        )
    return buf.getvalue()
