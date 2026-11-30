"""Normalization utilities for NIK, school grades (1-12 without subclass), names, and BNBA age fallback."""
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
    # Strip Excel scientific/decimal artifact like '3174074203101005.0'
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    digits = re.sub(r"[\s\-]", "", s)
    if not digits.isdigit() or len(digits) != 16:
        return None, f"Format NIK tidak valid ({s}): harus 16 digit angka."
    return digits, None


def normalize_grade(raw: str | int | float | None) -> int | None:
    """Extract canonical integer grade 1..12 without subclass (e.g. 'VIII-A' -> 8, '11.0' -> 11, 'X IPA 1' -> 10)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = int(round(raw))
        return val if 1 <= val <= 12 else None
    s = str(raw).strip().upper()
    if not s or s.lower() in EMPTY_MARKERS:
        return None
    # Numeric match first (e.g. "11.0", "Kelas 8A", "10 IPA 1")
    num_match = re.search(r"\b(1[0-2]|[1-9])(?:\.0+)?(?=[A-Z\s\-]|$)", s)
    if num_match:
        return int(num_match.group(1))
    # Roman numeral match (check longest tokens first: XII before XI before X)
    for roman, num in ROMAN_GRADE_MAP.items():
        if re.search(rf"(?:^|\b|KELAS\s*){roman}(?:\b|[\-\sA-Z]|$)", s):
            return num
    return None


def compute_age_and_bnba_range(dob: datetime.date | None, ref_date: datetime.date | None, school) -> dict:
    """Compute age; if DOB missing or age == 0 / < 5 (e.g. DOB accidentally set to screening date), fallback to school level range."""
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
        # Invalid/zero age (e.g., DOB == screening date) -> fallback by school level
        fallback_range = school.default_bnba_age_range() if school else "15-18"
        return {
            "age": None,
            "bnba_age_range": fallback_range,
            "age_estimated": True,
            "warning": f"Usia terbaca {age} tahun; dipetakan otomatis ke rentang {fallback_range} berdasarkan jenjang sekolah.",
        }
    fallback_range = school.default_bnba_age_range() if school else "15-18"
    return {
        "age": None,
        "bnba_age_range": fallback_range,
        "age_estimated": True,
        "warning": f"Tanggal lahir kosong; dipetakan ke rentang {fallback_range} berdasarkan jenjang sekolah.",
    }
