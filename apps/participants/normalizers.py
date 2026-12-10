"""Normalization utilities for NIK, grades (1-12 without subclass), names, dd/mm/yyyy dates, and BNBA age fallback."""
import datetime
import re

ROMAN_GRADE_MAP = {
    "XII": 12,
    "XI": 11,
    "X": 10,
    "IX": 9,
    "VIII": 8,
    "VII": 7,
    "VI": 6,
    "V": 5,
    "IV": 4,
    "III": 3,
    "II": 2,
    "I": 1,
}

EMPTY_MARKERS = {"", "-", "--", "tidak ada", "tidak", "none", "null", "n/a", "na", "kosong"}


def normalize_name(raw: str | None) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (raw or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_nik(raw: str | None) -> tuple[str | None, str | None]:
    """Return (clean_16_digit_nik_or_None, error_message_or_None). Empty/'-' is valid None."""
    if raw is None:
        return None, None
    s = str(raw).strip()
    if s.lower() in EMPTY_MARKERS:
        return None, None
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    digits = re.sub(r"[\s\-]", "", s)
    if not digits.isdigit() or len(digits) != 16:
        return None, f"Format NIK tidak sesuai ({s}): harus 16 digit angka."
    return digits, None


def normalize_grade(raw: str | int | float | None) -> int | None:
    """Extract canonical integer grade 1..12 without subclass (e.g. 'VIII-A' -> 8, '11.0' -> 11)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = int(round(raw))
        return val if 1 <= val <= 12 else None
    s = str(raw).strip().upper()
    if not s or s.lower() in EMPTY_MARKERS:
        return None
    num_match = re.search(r"\b(1[0-2]|[1-9])(?:\.0+)?(?=[A-Z\s\-]|$)", s)
    if num_match:
        return int(num_match.group(1))
    for roman, num in ROMAN_GRADE_MAP.items():
        if re.search(rf"(?:^|\b|KELAS\s*){roman}(?:\b|[\-\sA-Z]|$)", s):
            return num
    return None


def parse_flexible_date(raw) -> tuple[datetime.date | None, str | None]:
    """Parse date prioritizing dd/mm/yyyy, dd-mm-yyyy, yyyy-mm-dd. Returns (date_or_None, err_or_None)."""
    if raw is None:
        return None, None
    if isinstance(raw, datetime.datetime):
        return raw.date(), None
    if isinstance(raw, datetime.date):
        return raw, None
    s = str(raw).strip()
    if not s or s.lower() in EMPTY_MARKERS:
        return None, None
    # Strip time portion if ISO timestamp like "2026-11-24 09:35:07"
    date_part = s.split(" ")[0].split("T")[0]
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.datetime.strptime(date_part, fmt).date(), None
        except ValueError:
            continue
    return None, f"Format tanggal tidak valid ({s}): gunakan dd/mm/yyyy."


def compute_age_and_bnba_range(dob: datetime.date | None, ref_date: datetime.date | None, school, explicit_age: int | None = None) -> dict:
    """Compute age; if DOB missing or age == 0 / < 5, fallback to school level range (7-14 or 15-18)."""
    today = ref_date or datetime.date.today()
    if dob is not None:
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        if 5 <= age <= 25:
            return {
                "age": age,
                "bnba_age_range": "7-14" if age <= 14 else "15-18",
                "age_estimated": False,
                "warning": None,
            }
        fallback_range = school.default_bnba_age_range() if school else "15-18"
        return {
            "age": None,
            "bnba_age_range": fallback_range,
            "age_estimated": True,
            "warning": f"Usia terbaca {age} tahun; dipetakan otomatis ke rentang {fallback_range} berdasarkan jenjang sekolah.",
        }
    if explicit_age is not None and 5 <= explicit_age <= 25:
        return {
            "age": explicit_age,
            "bnba_age_range": "7-14" if explicit_age <= 14 else "15-18",
            "age_estimated": False,
            "warning": None,
        }
    fallback_range = school.default_bnba_age_range() if school else "15-18"
    return {
        "age": None,
        "bnba_age_range": fallback_range,
        "age_estimated": True,
        "warning": f"Tanggal lahir kosong; dipetakan ke rentang {fallback_range} berdasarkan jenjang sekolah.",
    }


def compute_exact_age_years(dob: datetime.date, ref_date: datetime.date) -> int:
    """Compute completed integer years on ref_date (handles exact birthdays and Feb 29 leap-year DOB)."""
    return ref_date.year - dob.year - ((ref_date.month, ref_date.day) < (dob.month, dob.day))


_RESPONDENT_SELF_EXACT = {
    "self",
    "mandiri",
    "pengisian mandiri",
    "anak",
    "remaja",
    "anak/remaja",
    "anak / remaja",
    "siswa",
    "peserta",
}
_RESPONDENT_PARENT_GUARDIAN_EXACT = {
    "parent_guardian",
    "orang tua",
    "orangtua",
    "orang tua/wali",
    "orang tua / wali",
    "orangtua/wali",
    "wali",
    "wali murid",
    "ibu",
    "ayah",
    "ibu kandung",
    "ayah kandung",
    "parent",
    "guardian",
    "parent/guardian",
}
_RESPONDENT_CAREGIVER_EXACT = {
    "caregiver",
    "pengasuh",
}


def parse_respondent_type_strict(raw_value: str | None) -> tuple[str, str | None]:
    """
    P09-04: Exact allowlist parser for respondent_type (NEVER uses substring matching like 'wali' in 'wali kelas').
    Returns (RespondentType value, warning_or_None). Missing or unrecognized values ALWAYS return UNSPECIFIED.
    """
    s = re.sub(r"\s+", " ", (raw_value or "").strip().lower())
    if not s or s in EMPTY_MARKERS:
        return "UNSPECIFIED", "Jenis responden kosong; ditahan untuk verifikasi petugas."
    if s in _RESPONDENT_SELF_EXACT:
        return "SELF", None
    if s in _RESPONDENT_PARENT_GUARDIAN_EXACT:
        return "PARENT_GUARDIAN", None
    if s in _RESPONDENT_CAREGIVER_EXACT:
        return "CAREGIVER", None
    return (
        "UNSPECIFIED",
        f"Jenis responden '{(raw_value or '').strip()}' tidak termasuk daftar nilai sah; ditahan untuk verifikasi petugas.",
    )


def evaluate_clinical_age_eligibility(
    *,
    dob: datetime.date | None,
    screening_date: datetime.date | None,
    min_age: int = 7,
    max_age: int = 18,
    explicit_age: int | None = None,
    respondent_type: str | None = None,
    enforce_respondent_mechanism: bool = True,
) -> dict:
    """
    Strict clinical age & bidirectional respondent-mechanism eligibility evaluation aligned with
    Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja (Kemenkes RI 2026, hal. 5, 7, 8, 11) & P09-04:
      - Ages 7-9: ONLY proxy filling by parent/guardian (or caregiver subject to institutional validation);
        SELF or UNSPECIFIED is rejected/held.
      - Ages 10-18: ONLY self-filled by child/adolescent (SELF);
        PARENT_GUARDIAN, CAREGIVER, or UNSPECIFIED is rejected/held for officer verification.
      - Ages < 7 or > 18: out of scope for MMYS V.1 (OUT_OF_AGE_RANGE).
    """
    if screening_date is None:
        return {
            "eligible": False,
            "age_years": None,
            "age_group": "UNKNOWN",
            "reason_code": "MISSING_SCREENING_DATE",
            "message": "Tanggal pelayanan skrining kosong; usia klinis tidak dapat diverifikasi.",
        }
    if dob is None:
        return {
            "eligible": False,
            "age_years": None,
            "age_group": "UNKNOWN",
            "reason_code": "MISSING_DOB",
            "message": "Tanggal lahir (DOB) peserta belum tersedia; skoring klinis ditahan sampai usia diverifikasi.",
        }
    if dob > screening_date:
        return {
            "eligible": False,
            "age_years": None,
            "age_group": "INVALID",
            "reason_code": "INVALID_DOB",
            "message": f"Tanggal lahir ({dob.isoformat()}) melebihi tanggal skrining ({screening_date.isoformat()}).",
        }
    age = compute_exact_age_years(dob, screening_date)
    if age < 0 or age > 120:
        return {
            "eligible": False,
            "age_years": age,
            "age_group": "INVALID",
            "reason_code": "INVALID_DOB",
            "message": f"Usia hasil perhitungan tidak valid ({age} tahun).",
        }
    if explicit_age is not None and abs(int(explicit_age) - age) > 1:
        return {
            "eligible": False,
            "age_years": age,
            "age_group": "CONFLICT",
            "reason_code": "CONFLICTING_AGE",
            "message": f"Konflik usia: tanggal lahir menunjukkan {age} tahun sedangkan usia tercatat {explicit_age} tahun.",
        }
    if age < min_age or age > max_age:
        return {
            "eligible": False,
            "age_years": age,
            "age_group": "OUT_OF_SCOPE",
            "reason_code": "OUT_OF_AGE_RANGE",
            "message": f"Usia peserta pada tanggal skrining adalah {age} tahun (di luar rentang instrumen {min_age}-{max_age} tahun).",
        }

    resp = (respondent_type or "").strip().upper()
    if 7 <= age <= 9:
        age_group = "CHILD_7_9_PROXY"
        if enforce_respondent_mechanism:
            if resp == "SELF":
                return {
                    "eligible": False,
                    "age_years": age,
                    "age_group": age_group,
                    "reason_code": "RESPONDENT_AGE_MISMATCH",
                    "message": (
                        f"Peserta usia {age} tahun (kelompok 7-9 tahun) tidak dapat diproses otomatis sebagai "
                        "responden mandiri; pengisian wajib diwakili orang tua/wali sesuai pedoman Kemenkes 2026."
                    ),
                }
            if resp in {"PARENT_GUARDIAN", "CAREGIVER"}:
                return {
                    "eligible": True,
                    "age_years": age,
                    "age_group": age_group,
                    "reason_code": "ELIGIBLE_PROXY_7_9",
                    "message": "",
                }
            return {
                "eligible": False,
                "age_years": age,
                "age_group": age_group,
                "reason_code": "RESPONDENT_VERIFICATION_REQUIRED",
                "message": (
                    f"Peserta usia {age} tahun (kelompok 7-9 tahun) belum memiliki jenis responden perwakilan "
                    "(orang tua/wali) yang terverifikasi; memerlukan pemeriksaan petugas."
                ),
            }
        return {
            "eligible": True,
            "age_years": age,
            "age_group": age_group,
            "reason_code": "ELIGIBLE_PROXY_7_9",
            "message": "",
        }

    age_group = "ADOLESCENT_10_18_SELF" if 10 <= age <= 18 else "OTHER"
    if enforce_respondent_mechanism:
        if resp in {"PARENT_GUARDIAN", "CAREGIVER"}:
            return {
                "eligible": False,
                "age_years": age,
                "age_group": age_group,
                "reason_code": "RESPONDENT_AGE_MISMATCH",
                "message": (
                    f"Peserta usia {age} tahun (kelompok 10-18 tahun) menggunakan mekanisme pengisian mandiri; "
                    "jenis responden perwakilan memerlukan verifikasi petugas."
                ),
            }
        if resp != "SELF":
            return {
                "eligible": False,
                "age_years": age,
                "age_group": age_group,
                "reason_code": "RESPONDENT_VERIFICATION_REQUIRED",
                "message": (
                    f"Jenis responden untuk peserta usia {age} tahun belum diverifikasi ({resp or 'KOSONG'}); "
                    "memerlukan pemeriksaan petugas."
                ),
            }
    return {
        "eligible": True,
        "age_years": age,
        "age_group": age_group,
        "reason_code": "ELIGIBLE",
        "message": "",
    }
