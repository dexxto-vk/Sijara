"""Dedicated AES-256-GCM encryption-at-rest for SIJARA archive packages (strictly separate from NIK encryption keys)."""
import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ValidationError

from config.settings.crypto_keys import resolve_previous_domain_keys

ENVELOPE_HEADER = b"SIJARA_ARC_V1\n"


def _derive_aes256_key(raw_key: str) -> bytes:
    if not raw_key:
        raise ValidationError("ARCHIVE_ENCRYPTION_KEY tidak dikonfigurasi.")
    return hashlib.sha256(raw_key.encode("utf-8")).digest()


def _get_active_key_pair() -> tuple[str, bytes]:
    key_id = getattr(settings, "ARCHIVE_ENCRYPTION_KEY_ID", "ak1") or "ak1"
    raw = getattr(settings, "ARCHIVE_ENCRYPTION_KEY", "")
    if not raw:
        raise ValidationError("ARCHIVE_ENCRYPTION_KEY belum diatur pada konfigurasi lingkungan.")
    return key_id, _derive_aes256_key(raw)


def _get_all_decryption_keys() -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    active_id, active_key = _get_active_key_pair()
    keys[active_id] = active_key

    prev_raw = getattr(settings, "ARCHIVE_ENCRYPTION_KEY_PREVIOUS", "") or ""
    for idx, item in enumerate(prev_raw.split(","), start=1):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            kid, kval = item.split(":", 1)
            keys[kid.strip()] = _derive_aes256_key(kval.strip())
        else:
            keys[f"prev{idx}"] = _derive_aes256_key(item)

    env_snapshot = {
        "ARCHIVE_ENCRYPTION_KEY_PREVIOUS": str(prev_raw),
        "SIJARA_MASTER_KEY_PREVIOUS": str(
            getattr(settings, "SIJARA_MASTER_KEY_PREVIOUS", "") or os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
        ),
    }
    for idx, (kid, kval) in enumerate(
        resolve_previous_domain_keys(env_snapshot, "ARCHIVE_ENCRYPTION_KEY"), start=1
    ):
        target_id = kid or f"mprev{idx}"
        if target_id not in keys:
            keys[target_id] = _derive_aes256_key(kval)
    return keys


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encrypt_archive_bytes(plaintext: bytes, *, aad: bytes = b"") -> tuple[bytes, str, str]:
    """
    Encrypt raw archive package bytes with AES-256-GCM.
    Returns (envelope_bytes, key_id, encrypted_sha256).
    """
    key_id, key = _get_active_key_pair()
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    ct = aesgcm.encrypt(nonce, plaintext, aad or key_id.encode("utf-8"))
    meta_line = f"{key_id}:{base64.b64encode(nonce).decode('ascii')}\n".encode("ascii")
    envelope = ENVELOPE_HEADER + meta_line + ct
    return envelope, key_id, sha256_hex(envelope)


def decrypt_archive_bytes(
    envelope: bytes,
    *,
    expected_encrypted_sha256: str = "",
    aad: bytes = b"",
) -> tuple[bytes, str]:
    """
    Verify outer SHA-256 checksum (if provided), parse versioned envelope, and decrypt with AES-GCM tag verification.
    Returns (plaintext_bytes, key_id).
    """
    if expected_encrypted_sha256 and sha256_hex(envelope) != expected_encrypted_sha256:
        raise ValidationError("Verifikasi integritas SHA-256 arsip terenkripsi gagal (berkas rusak atau dimodifikasi).")
    if not envelope.startswith(ENVELOPE_HEADER):
        raise ValidationError("Format amplop arsip terenkripsi tidak dikenali.")

    rest = envelope[len(ENVELOPE_HEADER):]
    nl_idx = rest.find(b"\n")
    if nl_idx == -1:
        raise ValidationError("Header metadata amplop arsip terenkripsi rusak.")
    meta_line = rest[:nl_idx].decode("ascii")
    ct = rest[nl_idx + 1:]

    if ":" not in meta_line:
        raise ValidationError("Format key_id/nonce pada amplop arsip tidak valid.")
    key_id, nonce_b64 = meta_line.split(":", 1)
    try:
        nonce = base64.b64decode(nonce_b64.encode("ascii"))
    except Exception as exc:
        raise ValidationError(f"Nonce arsip tidak valid: {exc}") from exc

    keys = _get_all_decryption_keys()
    candidate_keys = []
    if key_id in keys:
        candidate_keys.append(keys[key_id])
    for kid, kbytes in keys.items():
        if kid != key_id:
            candidate_keys.append(kbytes)

    for kbytes in candidate_keys:
        try:
            pt = AESGCM(kbytes).decrypt(nonce, ct, aad or key_id.encode("utf-8"))
            return pt, key_id
        except InvalidTag:
            continue

    raise ValidationError("Dekripsi arsip gagal: tag autentikasi AES-GCM tidak valid atau kunci tidak cocok.")


def rotate_archive_envelope(envelope: bytes, *, expected_encrypted_sha256: str = "") -> tuple[bytes, str, str]:
    """Decrypt with current/previous archive key and re-encrypt under the active ARCHIVE_ENCRYPTION_KEY_ID."""
    plaintext, _ = decrypt_archive_bytes(envelope, expected_encrypted_sha256=expected_encrypted_sha256)
    return encrypt_archive_bytes(plaintext)
