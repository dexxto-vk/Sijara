"""RFC 6238 TOTP MFA service for privileged accounts (ADMIN & PJ_KESWA) with AES-256-GCM secret encryption, pending-device isolation, per-user session_version revocation, single-use hashed recovery codes, replay prevention, and rate limiting."""
import base64
import datetime
import hashlib
import hmac
import os
import secrets
import time

import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import MFADevice, MFARecoveryCode, User
from apps.audit.services import record_audit
from apps.core.security import is_rate_limited, record_rate_limit_hit, reset_rate_limit
from config.settings.crypto_keys import resolve_previous_domain_keys

MFA_ENVELOPE_PREFIX = "SIJARA_MFA_V1"
MFA_MAX_ATTEMPTS = 5
MFA_LOCKOUT_SECONDS = 600
RECOVERY_CODE_COUNT = 8


def _derive_aes_key(raw_key: str) -> bytes:
    return hashlib.sha256(raw_key.encode("utf-8")).digest()


def _encrypt_totp_secret(plain_secret: str) -> tuple[str, str]:
    key_id = getattr(settings, "MFA_ENCRYPTION_KEY_ID", "mk1")
    key = _derive_aes_key(settings.MFA_ENCRYPTION_KEY)
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    ct = aesgcm.encrypt(nonce, plain_secret.encode("utf-8"), key_id.encode("utf-8"))
    b64 = base64.b64encode(nonce + ct).decode("ascii")
    return f"{MFA_ENVELOPE_PREFIX}:{key_id}:{b64}", key_id


def is_current_mfa_key_version(envelope: str) -> bool:
    if not envelope:
        return True
    key_id = getattr(settings, "MFA_ENCRYPTION_KEY_ID", "mk1")
    return envelope.startswith(f"{MFA_ENVELOPE_PREFIX}:{key_id}:")


def _decrypt_totp_secret(envelope: str) -> str:
    parts = (envelope or "").split(":", 2)
    if len(parts) != 3 or parts[0] != MFA_ENVELOPE_PREFIX:
        raise ValidationError("Format amplop enkripsi MFA tidak valid.")
    _, key_id, b64 = parts
    try:
        raw = base64.b64decode(b64.encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise ValidationError("Format base64 amplop MFA tidak valid.") from exc
    nonce, ct = raw[:12], raw[12:]

    candidate_keys = [settings.MFA_ENCRYPTION_KEY]
    env_snapshot = {
        "MFA_ENCRYPTION_KEY_PREVIOUS": str(getattr(settings, "MFA_ENCRYPTION_KEY_PREVIOUS", "") or ""),
        "SIJARA_MASTER_KEY_PREVIOUS": str(
            getattr(settings, "SIJARA_MASTER_KEY_PREVIOUS", "") or os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
        ),
    }
    for _, kval in resolve_previous_domain_keys(env_snapshot, "MFA_ENCRYPTION_KEY"):
        if kval not in candidate_keys:
            candidate_keys.append(kval)

    for candidate in candidate_keys:
        try:
            aesgcm = AESGCM(_derive_aes_key(candidate))
            pt = aesgcm.decrypt(nonce, ct, key_id.encode("utf-8"))
            return pt.decode("utf-8")
        except (InvalidTag, ValueError):
            continue
    raise ValidationError("Gagal mendekripsi rahasia MFA (kunci tidak cocok atau data rusak).")


@transaction.atomic
def rotate_mfa_device_key(device: MFADevice, *, dry_run: bool = False) -> bool:
    """Idempotently rotate an MFADevice secret envelope to the active MFA_ENCRYPTION_KEY_ID."""
    if not device.secret_encrypted or is_current_mfa_key_version(device.secret_encrypted):
        return False
    plain_secret = _decrypt_totp_secret(device.secret_encrypted)
    if dry_run:
        return True
    new_env, _ = _encrypt_totp_secret(plain_secret)
    if _decrypt_totp_secret(new_env) != plain_secret:
        raise ValidationError("Verifikasi pasca-rotasi rahasia MFA gagal.")
    device.secret_encrypted = new_env
    device.save(update_fields=["secret_encrypted", "updated_at"])
    return True


def is_privileged_user(user: User) -> bool:
    return bool(
        user
        and user.is_authenticated
        and user.is_approved
        and user.role in {User.Role.ADMIN, User.Role.PJ_KESWA}
    )


def _mfa_throttle_identifier(user: User) -> str:
    """Key MFA throttling strictly on user.id so rotating IPs/X-Forwarded-For can never bypass lockout."""
    return str(user.id)


def is_mfa_throttled(user: User, ip_addr: str = "") -> bool:
    return is_rate_limited("mfa_verify", _mfa_throttle_identifier(user), max_attempts=MFA_MAX_ATTEMPTS)


@transaction.atomic
def begin_mfa_enrollment(*, user: User, reuse_existing_pending: bool = False) -> dict:
    """
    Create or refresh a PENDING TOTP enrollment secret without ever modifying or deactivating
    an existing active confirmed MFA device until the new device is verified.
    When reuse_existing_pending=True (used by GET /mfa/daftar/), an existing recent pending secret
    (<= 30 min old) is returned without mutating DB state or invalidating a scanned QR code.
    Never logs TOTP secrets or provisioning URIs.
    """
    if not is_privileged_user(user):
        raise PermissionDenied("Pendaftaran MFA hanya berlaku untuk akun ADMIN dan PJ Keswa.")

    now = timezone.now()
    issuer = getattr(settings, "MFA_ISSUER_NAME", "SIJARA Puskesmas Cilandak")

    device = MFADevice.objects.select_for_update().filter(user=user).first()
    if (
        reuse_existing_pending
        and device is not None
        and device.pending_secret_encrypted
        and device.pending_created_at is not None
        and (now - device.pending_created_at) <= datetime.timedelta(minutes=30)
    ):
        plain_secret = _decrypt_totp_secret(device.pending_secret_encrypted)
        provisioning_uri = pyotp.TOTP(plain_secret).provisioning_uri(name=user.email, issuer_name=issuer)
        return {
            "device": device,
            "secret_display": plain_secret,
            "provisioning_uri": provisioning_uri,
        }

    plain_secret = pyotp.random_base32()
    enc_secret, key_id = _encrypt_totp_secret(plain_secret)

    if device is None:
        device = MFADevice.objects.create(
            user=user,
            secret_encrypted="",
            key_id=key_id,
            is_confirmed=False,
            pending_secret_encrypted=enc_secret,
            pending_key_id=key_id,
            pending_created_at=now,
        )
    else:
        # Preserve existing active secret_encrypted & is_confirmed untouched!
        device.pending_secret_encrypted = enc_secret
        device.pending_key_id = key_id
        device.pending_created_at = now
        device.save(update_fields=["pending_secret_encrypted", "pending_key_id", "pending_created_at", "updated_at"])

    totp = pyotp.TOTP(plain_secret)
    provisioning_uri = totp.provisioning_uri(name=user.email, issuer_name=issuer)

    record_audit(
        actor=user,
        action="mfa.enrollment_started",
        object_type="MFADevice",
        object_id=device.id,
        summary=f"Memulai pendaftaran MFA TOTP (pending) untuk {user.full_name}",
        metadata={"has_existing_active_device": device.is_confirmed},
    )
    return {
        "device": device,
        "secret_display": plain_secret,
        "provisioning_uri": provisioning_uri,
    }


def _generate_recovery_codes_for_user(user: User) -> list[str]:
    """Replace existing recovery codes with 8 fresh single-use hashed codes; returns plaintext once."""
    MFARecoveryCode.objects.filter(user=user).delete()
    plain_codes = []
    objs = []
    for _ in range(RECOVERY_CODE_COUNT):
        code = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        plain_codes.append(code)
        objs.append(MFARecoveryCode(user=user, code_hash=make_password(code)))
    MFARecoveryCode.objects.bulk_create(objs)
    return plain_codes


@transaction.atomic
def confirm_mfa_enrollment(*, user: User, otp_code: str, ip_addr: str = "127.0.0.1") -> list[str]:
    """
    Verify OTP against pending_secret_encrypted ONLY.
    On failure: existing active device remains completely intact.
    On success: promotes pending secret to active device, clears pending fields, and issues fresh recovery codes.
    """
    if not is_privileged_user(user):
        raise PermissionDenied("Hanya ADMIN dan PJ Keswa yang dapat mengonfirmasi MFA.")
    if is_mfa_throttled(user, ip_addr):
        raise ValidationError("Terlalu banyak percobaan MFA gagal. Coba lagi beberapa menit lagi.")

    device = MFADevice.objects.select_for_update().filter(user=user).first()
    if not device or not device.pending_secret_encrypted:
        raise ValidationError("Tidak ada pendaftaran MFA pending untuk dikonfirmasi.")

    cleaned = (otp_code or "").strip().replace(" ", "")
    plain_secret = _decrypt_totp_secret(device.pending_secret_encrypted)
    totp = pyotp.TOTP(plain_secret)
    now_ts = int(time.time())
    timestep = now_ts // totp.interval

    if not totp.verify(cleaned, valid_window=1):
        attempts = record_rate_limit_hit("mfa_verify", _mfa_throttle_identifier(user), window_seconds=MFA_LOCKOUT_SECONDS)
        record_audit(
            actor=user,
            action="mfa.verification_failed",
            object_type="MFADevice",
            object_id=device.id,
            summary="Konfirmasi pendaftaran MFA pending gagal (perangkat aktif lama dipertahankan)",
            metadata={"attempts": attempts, "stage": "enrollment"},
        )
        raise ValidationError("Kode OTP tidak valid.")

    reset_rate_limit("mfa_verify", _mfa_throttle_identifier(user))
    was_rotation = device.is_confirmed
    device.secret_encrypted = device.pending_secret_encrypted
    device.key_id = device.pending_key_id or device.key_id
    device.pending_secret_encrypted = ""
    device.pending_key_id = ""
    device.pending_created_at = None
    device.is_confirmed = True
    device.enrolled_at = timezone.now()
    device.last_verified_at = timezone.now()
    device.last_used_timestep = timestep
    device.save(
        update_fields=[
            "secret_encrypted",
            "key_id",
            "pending_secret_encrypted",
            "pending_key_id",
            "pending_created_at",
            "is_confirmed",
            "enrolled_at",
            "last_verified_at",
            "last_used_timestep",
            "updated_at",
        ]
    )

    recovery_codes = _generate_recovery_codes_for_user(user)
    record_audit(
        actor=user,
        action="mfa.enrolled",
        object_type="MFADevice",
        object_id=device.id,
        summary=f"MFA TOTP berhasil diaktifkan untuk {user.full_name}",
        metadata={
            "key_id": device.key_id,
            "recovery_codes_issued": len(recovery_codes),
            "replaced_previous_device": was_rotation,
        },
    )
    return recovery_codes


@transaction.atomic
def verify_mfa_token(*, user: User, token: str, ip_addr: str = "127.0.0.1") -> str:
    """
    Verify either a live RFC 6238 TOTP code (with strict replay protection) or a single-use recovery code.
    Returns 'totp' or 'recovery_code'. Never logs OTP or recovery code values.
    """
    if is_mfa_throttled(user, ip_addr):
        raise ValidationError("Terlalu banyak percobaan MFA gagal. Coba lagi beberapa menit lagi.")

    device = MFADevice.objects.select_for_update().filter(user=user, is_confirmed=True).first()
    if not device or not device.secret_encrypted:
        raise ValidationError("Perangkat MFA aktif tidak ditemukan.")

    cleaned = (token or "").strip().replace(" ", "").upper()
    if not cleaned:
        raise ValidationError("Kode verifikasi wajib diisi.")

    # 1. Try 6-digit TOTP with replay prevention
    if cleaned.isdigit() and len(cleaned) == 6:
        plain_secret = _decrypt_totp_secret(device.secret_encrypted)
        totp = pyotp.TOTP(plain_secret)
        now_ts = int(time.time())
        current_step = now_ts // totp.interval

        matched_step = None
        for offset in (-1, 0, 1):
            candidate_step = current_step + offset
            if hmac.compare_digest(totp.at(candidate_step * totp.interval), cleaned):
                matched_step = candidate_step
                break

        if matched_step is not None:
            if matched_step <= device.last_used_timestep:
                attempts = record_rate_limit_hit("mfa_verify", _mfa_throttle_identifier(user), window_seconds=MFA_LOCKOUT_SECONDS)
                record_audit(
                    actor=user,
                    action="mfa.verification_failed",
                    object_type="MFADevice",
                    object_id=device.id,
                    summary="Percobaan replay kode TOTP ditolak",
                    metadata={"attempts": attempts, "reason": "replay"},
                )
                raise ValidationError("Kode OTP sudah pernah digunakan. Tunggu kode 30 detik berikutnya.")

            now_dt = timezone.now()
            updated_rows = MFADevice.objects.filter(
                pk=device.pk,
                last_used_timestep__lt=matched_step,
            ).update(last_used_timestep=matched_step, last_verified_at=now_dt, updated_at=now_dt)
            if updated_rows != 1:
                raise ValidationError("Kode OTP sudah pernah digunakan. Tunggu kode 30 detik berikutnya.")
            device.last_used_timestep = matched_step
            device.last_verified_at = now_dt
            reset_rate_limit("mfa_verify", _mfa_throttle_identifier(user))
            record_audit(
                actor=user,
                action="mfa.verified",
                object_type="MFADevice",
                object_id=device.id,
                summary=f"Verifikasi MFA TOTP berhasil untuk {user.full_name}",
                metadata={"method": "totp"},
            )
            return "totp"

    # 2. Try single-use recovery code (locked with select_for_update + atomic conditional update)
    unused_codes = list(
        MFARecoveryCode.objects.select_for_update().filter(user=user, used_at__isnull=True).order_by("id")
    )
    for rc in unused_codes:
        if check_password(cleaned, rc.code_hash):
            now_dt = timezone.now()
            consumed = MFARecoveryCode.objects.filter(pk=rc.pk, used_at__isnull=True).update(used_at=now_dt)
            if consumed != 1:
                raise ValidationError("Kode OTP atau kode pemulihan tidak valid.")
            reset_rate_limit("mfa_verify", _mfa_throttle_identifier(user))
            MFADevice.objects.filter(pk=device.pk).update(last_verified_at=now_dt, updated_at=now_dt)
            device.last_verified_at = now_dt
            remaining = MFARecoveryCode.objects.filter(user=user, used_at__isnull=True).count()
            record_audit(
                actor=user,
                action="mfa.recovery_code_used",
                object_type="MFADevice",
                object_id=device.id,
                summary=f"Kode pemulihan MFA sekali pakai digunakan oleh {user.full_name}",
                metadata={"remaining_recovery_codes": remaining},
            )
            return "recovery_code"

    attempts = record_rate_limit_hit("mfa_verify", _mfa_throttle_identifier(user), window_seconds=MFA_LOCKOUT_SECONDS)
    record_audit(
        actor=user,
        action="mfa.verification_failed",
        object_type="MFADevice",
        object_id=device.id,
        summary="Verifikasi MFA gagal (kode tidak valid)",
        metadata={"attempts": attempts},
    )
    raise ValidationError("Kode OTP atau kode pemulihan tidak valid.")


@transaction.atomic
def admin_reset_user_mfa(*, admin_user: User, target_user: User, justification: str) -> None:
    """
    Controlled administrative MFA recovery:
    - Requires ADMIN role, non-self target, and written justification (>= 10 chars).
    - Revokes ONLY the target user's sessions via per-user session_version increment
      and mfa_session_invalidated_at (never touches other users' django_session rows).
    """
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat mereset MFA pengguna.")
    if admin_user.id == target_user.id:
        raise PermissionDenied("Administrator tidak dapat mereset MFA akunnya sendiri melalui prosedur ini.")
    if not (justification or "").strip() or len(justification.strip()) < 10:
        raise ValidationError("Justifikasi tertulis minimal 10 karakter wajib diisi untuk reset MFA.")

    target_user = User.objects.select_for_update().get(pk=target_user.pk)
    MFADevice.objects.select_for_update().filter(user=target_user).delete()
    MFARecoveryCode.objects.filter(user=target_user).delete()

    target_user.session_version = (target_user.session_version or 1) + 1
    target_user.mfa_session_invalidated_at = timezone.now()
    target_user.save(update_fields=["session_version", "mfa_session_invalidated_at", "updated_at"])

    record_audit(
        actor=admin_user,
        action="mfa.admin_reset",
        object_type="User",
        object_id=target_user.id,
        summary=f"Reset administratif MFA & pencabutan sesi untuk {target_user.full_name}",
        metadata={
            "justification": justification.strip(),
            "new_session_version": target_user.session_version,
        },
    )
