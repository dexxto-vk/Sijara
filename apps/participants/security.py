"""AES-256-GCM authenticated encryption, key versioning/rotation, masking, and keyed HMAC-SHA256 hashing for NIK."""
import base64
import hashlib
import hmac
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

from config.settings.crypto_keys import resolve_previous_domain_keys


def _derive_32_bytes(secret_material: str, context: bytes) -> bytes:
    return hmac.new(secret_material.encode("utf-8"), context, hashlib.sha256).digest()


def _current_aes_key() -> tuple[str, bytes]:
    key_id = getattr(settings, "NIK_ENCRYPTION_KEY_ID", "k1") or "k1"
    raw = getattr(settings, "NIK_ENCRYPTION_KEY", "") or settings.SECRET_KEY
    return key_id, _derive_32_bytes(raw, b"sijara:nik-aes256gcm:v2")


def _previous_aes_keys() -> list[bytes]:
    env_snapshot = {
        "NIK_ENCRYPTION_KEY_PREVIOUS": str(getattr(settings, "NIK_ENCRYPTION_KEY_PREVIOUS", "") or ""),
        "SIJARA_MASTER_KEY_PREVIOUS": str(
            getattr(settings, "SIJARA_MASTER_KEY_PREVIOUS", "") or os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
        ),
    }
    return [
        _derive_32_bytes(kval, b"sijara:nik-aes256gcm:v2")
        for _, kval in resolve_previous_domain_keys(env_snapshot, "NIK_ENCRYPTION_KEY")
    ]


def _previous_hash_peppers() -> list[str]:
    env_snapshot = {
        "NIK_HASH_PEPPER_PREVIOUS": str(getattr(settings, "NIK_HASH_PEPPER_PREVIOUS", "") or ""),
        "SIJARA_MASTER_KEY_PREVIOUS": str(
            getattr(settings, "SIJARA_MASTER_KEY_PREVIOUS", "") or os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
        ),
    }
    return [kval for _, kval in resolve_previous_domain_keys(env_snapshot, "NIK_HASH_PEPPER")]


def mask_nik(nik: str | None) -> str:
    """Return safe masked NIK for staging/UI/logs (e.g. 3174••••••••0001)."""
    if not nik or len(nik) < 8:
        return ""
    return f"{nik[:4]}••••••••{nik[-4:]}"


def hash_nik(nik: str | None) -> str | None:
    """Deterministic keyed HMAC-SHA256 hash using dedicated NIK_HASH_PEPPER."""
    if not nik:
        return None
    pepper = getattr(settings, "NIK_HASH_PEPPER", "") or settings.SECRET_KEY
    key = _derive_32_bytes(pepper, b"sijara:nik-hash-pepper:v2")
    return hmac.new(key, nik.encode("utf-8"), hashlib.sha256).hexdigest()


def _legacy_hash_nik(nik: str | None) -> str | None:
    """Legacy v0.3.0 hash helper for safe migration/lookup compatibility."""
    if not nik:
        return None
    key = hmac.new(settings.SECRET_KEY.encode("utf-8"), b"sijara:nik-hash:v1", hashlib.sha256).digest()
    return hmac.new(key, nik.encode("utf-8"), hashlib.sha256).hexdigest()


def all_nik_hashes(nik: str | None) -> list[str]:
    """
    Return all valid lookup hashes for `nik` across active NIK_HASH_PEPPER,
    NIK_HASH_PEPPER_PREVIOUS / SIJARA_MASTER_KEY_PREVIOUS, and legacy v0.3.0 hash.
    Prevents duplicate participants or broken NIK searches during pepper/master key rotation.
    """
    if not nik:
        return []
    hashes: list[str] = []
    cur = hash_nik(nik)
    if cur:
        hashes.append(cur)
    for prev_pepper in _previous_hash_peppers():
        key = _derive_32_bytes(prev_pepper, b"sijara:nik-hash-pepper:v2")
        h = hmac.new(key, nik.encode("utf-8"), hashlib.sha256).hexdigest()
        if h not in hashes:
            hashes.append(h)
    leg = _legacy_hash_nik(nik)
    if leg and leg not in hashes:
        hashes.append(leg)
    return hashes


def encrypt_nik(nik: str | None) -> str:
    """Encrypt NIK using standard AES-256-GCM with versioned key tag."""
    if not nik:
        return ""
    key_id, key = _current_aes_key()
    nonce = secrets.token_bytes(12)
    aesgcm = AESGCM(key)
    ct = aesgcm.encrypt(nonce, nik.encode("utf-8"), key_id.encode("utf-8"))
    payload = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
    return f"v2:{key_id}:{payload}"


def _decrypt_legacy_v0(token: str) -> str:
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(raw) < 33:
        raise ValueError("Token NIK tidak valid.")
    nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
    enc_key = hmac.new(settings.SECRET_KEY.encode("utf-8"), b"sijara:nik-enc:v1", hashlib.sha256).digest()
    mac_key = hmac.new(settings.SECRET_KEY.encode("utf-8"), b"sijara:nik-mac:v1", hashlib.sha256).digest()
    expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Integritas token NIK tidak valid.")
    keystream = hashlib.sha256(enc_key + nonce).digest()
    return bytes(b ^ keystream[i % len(keystream)] for i, b in enumerate(cipher)).decode("utf-8")


def decrypt_nik(token: str | None) -> str:
    """Decrypt AES-256-GCM token (supports current key, previous rotated keys, and legacy v0 migration)."""
    if not token:
        return ""
    if not token.startswith("v2:"):
        try:
            return _decrypt_legacy_v0(token)
        except Exception as exc:
            raise ValueError("Token NIK tidak valid atau rusak.") from exc

    parts = token.split(":", 2)
    if len(parts) != 3:
        raise ValueError("Format versi token NIK tidak valid.")
    _, key_id, payload = parts
    try:
        raw = base64.urlsafe_b64decode(payload.encode("ascii"))
        nonce, ct = raw[:12], raw[12:]
    except Exception as exc:
        raise ValueError("Payload token NIK rusak.") from exc

    _, cur_key = _current_aes_key()
    candidates = [cur_key] + _previous_aes_keys()
    for candidate_key in candidates:
        try:
            plain = AESGCM(candidate_key).decrypt(nonce, ct, key_id.encode("utf-8"))
            return plain.decode("utf-8")
        except InvalidTag:
            continue
    raise ValueError("Kunci dekripsi NIK tidak cocok atau ciphertext dimodifikasi.")


def is_current_key_version(token: str | None) -> bool:
    if not token:
        return True
    key_id, _ = _current_aes_key()
    return token.startswith(f"v2:{key_id}:")
