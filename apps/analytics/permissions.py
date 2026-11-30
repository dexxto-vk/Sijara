"""RBAC and sensitive-field authorization guards for Analytics & Reporting."""
from django.core.exceptions import PermissionDenied

from apps.accounts.models import User

SENSITIVE_FIELD_KEYS = {
    "nik",
    "q7",
    "q8",
    "q9",
    "q10",
    "q11",
    "q7_q11_summary",
    "safety_assessment_flag",
    "closure_reason",
    "risk_category",
    "original_response",
}


def require_puskesmas_analytics(user: User):
    if not user or not getattr(user, "is_authenticated", False) or not user.is_approved or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas berwenang yang dapat mengakses analitik lintas sekolah.")


def can_export_sensitive_analytics(user: User) -> bool:
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and user.is_approved
        and user.role in {User.Role.ADMIN, User.Role.PJ_KESWA}
    )


def can_download_report_run(user: User, report_run) -> bool:
    if not user or not getattr(user, "is_authenticated", False) or not user.is_approved:
        return False
    if user.is_guru_role:
        return False
    if report_run.include_sensitive:
        return user.role in {User.Role.ADMIN, User.Role.PJ_KESWA}
    if user.role in {User.Role.ADMIN, User.Role.PJ_KESWA}:
        return True
    return report_run.generated_by_id == user.id


def validate_fields_for_role(user: User, fields: list[str], *, include_sensitive: bool = False):
    require_puskesmas_analytics(user)
    requested_sensitive = [f for f in fields if f in SENSITIVE_FIELD_KEYS]
    if requested_sensitive and not can_export_sensitive_analytics(user):
        raise PermissionDenied(
            "Peran Anda tidak diizinkan memilih atau menyimpan kolom sensitif (NIK/Q7-Q11/catatan klinis)."
        )
    if include_sensitive and not can_export_sensitive_analytics(user):
        raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang melakukan export sensitif.")
