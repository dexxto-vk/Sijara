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
