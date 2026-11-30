"""Application-level NIK encryption and HMAC-SHA256 hashing (no plaintext NIK in DB indexes)."""
import base64
import hashlib
import hmac
import secrets
from django.conf import settings


def _derive_key(purpose: bytes) -> bytes:
    secret = settings.SECRET_KEY.encode("utf-8")
    return hmac.new(secret, purpose, hashlib.sha256).digest()


def hash_nik(nik: str | None) -> str | None:
    """Deterministic HMAC-SHA256 hash of a verified 16-digit NIK for unique constraints & matching."""
    if not nik:
        return None
    key = _derive_key(b"sijara:nik-hash:v1")
    return hmac.new(key, nik.encode("utf-8"), hashlib.sha256).hexdigest()


def encrypt_nik(nik: str | None) -> str:
    """Encrypt NIK with random nonce + HMAC authentication tag (base64 encoded)."""
    if not nik:
        return ""
    enc_key = _derive_key(b"sijara:nik-enc:v1")
    mac_key = _derive_key(b"sijara:nik-mac:v1")
    nonce = secrets.token_bytes(16)
    plain = nik.encode("utf-8")
    keystream = hashlib.sha256(enc_key + nonce).digest()
    cipher = bytes(b ^ keystream[i % len(keystream)] for i, b in enumerate(plain))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")


def decrypt_nik(token: str | None) -> str:
    """Decrypt and verify integrity of an encrypted NIK token."""
    if not token:
        return ""
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
    enc_key = _derive_key(b"sijara:nik-enc:v1")
    mac_key = _derive_key(b"sijara:nik-mac:v1")
    expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Integritas token NIK tidak valid.")
    keystream = hashlib.sha256(enc_key + nonce).digest()
    plain = bytes(b ^ keystream[i % len(keystream)] for i, b in enumerate(cipher))
    return plain.decode("utf-8")
