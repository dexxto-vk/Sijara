"""Centralized security helpers for SIJARA P07: safe redirects, path traversal guard, magic-byte validation, and shared-cache rate limiting."""
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils.http import url_has_allowed_host_and_scheme

IMPORT_ALLOWED_EXTS = {".csv", ".xlsx"}
FORBIDDEN_UPLOAD_EXTS = {
    ".exe", ".bat", ".cmd", ".sh", ".ps1", ".js", ".mjs", ".py", ".php",
    ".html", ".htm", ".svg", ".dll", ".msi", ".apk", ".jar", ".phtml",
}


def validate_safe_redirect_url(request, candidate_url: str | None, default_url: str) -> str:
    """Prevent open redirects by allowing only relative or same-host URLs."""
    if not candidate_url:
        return default_url
    cleaned = candidate_url.strip()
    if cleaned.startswith("//") or cleaned.startswith("\\"):
        return default_url
    allowed_hosts = {request.get_host()}
    if url_has_allowed_host_and_scheme(
        url=cleaned,
        allowed_hosts=allowed_hosts,
        require_https=request.is_secure(),
    ):
        return cleaned
    return default_url


def resolve_safe_private_path(relative_or_absolute_path: str | Path, base_root: Path | None = None) -> Path:
    """Resolve a file path strictly inside PRIVATE_STORAGE_ROOT (blocks path traversal)."""
    root = (base_root or Path(settings.PRIVATE_STORAGE_ROOT)).resolve()
    raw = str(relative_or_absolute_path or "").strip()
    if not raw or "\x00" in raw:
        raise ValidationError("Jalur berkas tidak valid.")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValidationError("Akses jalur di luar penyimpanan privat ditolak.") from exc
    return resolved


def validate_import_magic_bytes(*, file_bytes: bytes, filename: str) -> str:
    """Verify CSV/XLSX import file extension and magic bytes to prevent spoofed uploads."""
    if not file_bytes:
        raise ValidationError("Berkas impor kosong.")
    clean_name = Path(filename or "").name
    ext = Path(clean_name).suffix.lower()
    if ext in FORBIDDEN_UPLOAD_EXTS or ext not in IMPORT_ALLOWED_EXTS:
        raise ValidationError("Tipe berkas impor tidak diizinkan. Gunakan hanya CSV atau XLSX.")
    if ext == ".xlsx":
        # XLSX is a ZIP archive starting with PK\x03\x04 (or PK\x05\x06 for empty zip)
        if not (file_bytes.startswith(b"PK\x03\x04") or file_bytes.startswith(b"PK\x05\x06")):
            raise ValidationError("Signature berkas XLSX tidak valid (berkas rusak atau disamarkan).")
        return ".xlsx"
    # CSV must not be a binary executable, PDF, or ZIP disguised as CSV
    binary_sigs = (b"MZ", b"\x7fELF", b"%PDF-", b"PK\x03\x04", b"\x89PNG", b"\xff\xd8\xff")
    if any(file_bytes.startswith(sig) for sig in binary_sigs) or b"\x00" in file_bytes[:4096]:
        raise ValidationError("Berkas CSV mengandung signature biner yang tidak valid.")
    return ".csv"


def is_rate_limited(namespace: str, identifier: str, *, max_attempts: int) -> bool:
    key = f"sijara:rl:{namespace}:{identifier}"
    return (cache.get(key) or 0) >= max_attempts


def record_rate_limit_hit(namespace: str, identifier: str, *, window_seconds: int) -> int:
    key = f"sijara:rl:{namespace}:{identifier}"
    if cache.add(key, 1, timeout=window_seconds):
        return 1
    try:
        return int(cache.incr(key))
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
        return 1


def reset_rate_limit(namespace: str, identifier: str) -> None:
    cache.delete(f"sijara:rl:{namespace}:{identifier}")
