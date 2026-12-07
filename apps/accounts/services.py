"""Service layer for registration, login throttling, Admin approval/rejection/deactivation, and RBAC governance."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.core.security import is_rate_limited, record_rate_limit_hit, reset_rate_limit
from apps.schools.models import School, SchoolMembership

LOGIN_MAX_ATTEMPTS = 5
LOGIN_ACCOUNT_MAX_ATTEMPTS = 10
LOGIN_LOCKOUT_SECONDS = 600


def _throttle_pair_id(ip_addr: str, email: str) -> str:
    return f"{ip_addr}:{(email or '').lower().strip()}"


def _throttle_account_id(email: str) -> str:
    return (email or "").lower().strip()


def is_login_throttled(ip_addr: str, email: str) -> bool:
    pair_blocked = is_rate_limited("login_fail", _throttle_pair_id(ip_addr, email), max_attempts=LOGIN_MAX_ATTEMPTS)
    acct_id = _throttle_account_id(email)
    acct_blocked = bool(acct_id) and is_rate_limited(
        "login_fail_acct", acct_id, max_attempts=LOGIN_ACCOUNT_MAX_ATTEMPTS
    )
    return pair_blocked or acct_blocked


def record_failed_login(ip_addr: str, email: str) -> int:
    attempts = record_rate_limit_hit(
        "login_fail", _throttle_pair_id(ip_addr, email), window_seconds=LOGIN_LOCKOUT_SECONDS
    )
    acct_id = _throttle_account_id(email)
    if acct_id:
        record_rate_limit_hit("login_fail_acct", acct_id, window_seconds=LOGIN_LOCKOUT_SECONDS)
    record_audit(
        actor=None,
        action="auth.login_failed",
        summary=f"Gagal login percobaan ke-{attempts}",
        metadata={"attempts": attempts},
    )
    return attempts


def clear_failed_login(ip_addr: str, email: str) -> None:
    reset_rate_limit("login_fail", _throttle_pair_id(ip_addr, email))
    acct_id = _throttle_account_id(email)
    if acct_id:
        reset_rate_limit("login_fail_acct", acct_id)


@transaction.atomic
def register_public_user(
    *,
    email: str,
    full_name: str,
    password: str,
    role: str,
    phone: str = "",
    institution: str = "",
    requested_unit: str = "",
    assigned_school: School | None = None,
) -> User:
    """Create a pending user account; strictly forbids registering as ADMIN."""
    allowed_public_roles = {User.Role.NAKES, User.Role.PJ_KESWA, User.Role.GURU}
    if role not in allowed_public_roles:
        raise ValidationError("Peran Administrator tidak tersedia untuk pendaftaran mandiri.")

    unit_label = assigned_school.name if (role == User.Role.GURU and assigned_school) else (institution or requested_unit)
    user = User.objects.create_user(
        email=email,
        password=password,
        full_name=full_name.strip(),
        phone=(phone or "").strip(),
        role=role,
        approval_status=User.ApprovalStatus.PENDING,
        institution=(institution or unit_label).strip(),
        requested_unit=(requested_unit or unit_label).strip(),
        assigned_school=assigned_school if role == User.Role.GURU else None,
        is_active=True,
    )
    record_audit(
        actor=None,
        action="auth.registered",
        object_type="User",
        object_id=user.id,
        summary=f"Pendaftaran akun baru: {user.full_name} ({user.get_role_display()})",
        metadata={"role": user.role, "institution": user.institution},
    )
    return user


@transaction.atomic
def approve_user(*, admin_user: User, target_user: User, school: School | None = None) -> User:
    """Approve a pending registration (Administrator only); prevents self-approval."""
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat menyetujui akun.")
    if admin_user.id == target_user.id:
        raise PermissionDenied("Administrator tidak dapat menyetujui akunnya sendiri.")

    effective_school = school or target_user.assigned_school
    if target_user.role == User.Role.GURU and effective_school is None:
        raise ValidationError("Penugasan sekolah wajib dipilih sebelum menyetujui akun Guru.")

    target_user.approval_status = User.ApprovalStatus.APPROVED
    target_user.is_active = True
    target_user.assigned_school = effective_school if target_user.role == User.Role.GURU else None
    target_user.verified_by = admin_user
    target_user.verified_at = timezone.now()
    target_user.save(
        update_fields=["approval_status", "is_active", "assigned_school", "verified_by", "verified_at", "updated_at"]
    )

    if target_user.role == User.Role.GURU and effective_school is not None:
        SchoolMembership.objects.get_or_create(
            user=target_user,
            school=effective_school,
            active_from=timezone.localdate(),
            defaults={"assigned_by": admin_user},
        )

    record_audit(
        actor=admin_user,
        action="admin.user_approved",
        object_type="User",
        object_id=target_user.id,
        summary=f"Menyetujui akun {target_user.full_name} ({target_user.get_role_display()})",
        metadata={"school_id": str(effective_school.id) if effective_school else None},
    )
    return target_user


@transaction.atomic
def reject_user(*, admin_user: User, target_user: User) -> User:
    """Reject a pending registration (Administrator only)."""
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat menolak akun.")
    if admin_user.id == target_user.id:
        raise PermissionDenied("Administrator tidak dapat menolak akunnya sendiri.")

    target_user.approval_status = User.ApprovalStatus.REJECTED
    target_user.verified_by = admin_user
    target_user.verified_at = timezone.now()
    target_user.save(update_fields=["approval_status", "verified_by", "verified_at", "updated_at"])

    record_audit(
        actor=admin_user,
        action="admin.user_rejected",
        object_type="User",
        object_id=target_user.id,
        summary=f"Menolak pendaftaran {target_user.full_name}",
    )
    return target_user


@transaction.atomic
def deactivate_user(*, admin_user: User, target_user: User) -> User:
    """Deactivate an existing account (Administrator only; cannot deactivate self)."""
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat menonaktifkan akun.")
    if admin_user.id == target_user.id:
        raise PermissionDenied("Administrator tidak dapat menonaktifkan akunnya sendiri.")

    target_user.approval_status = User.ApprovalStatus.INACTIVE
    target_user.is_active = False
    target_user.save(update_fields=["approval_status", "is_active", "updated_at"])

    record_audit(
        actor=admin_user,
        action="admin.user_deactivated",
        object_type="User",
        object_id=target_user.id,
        summary=f"Menonaktifkan akun {target_user.full_name}",
    )
    return target_user
