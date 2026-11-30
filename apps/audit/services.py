"""Re-export AuditLog & record_audit so audit module is the canonical S1-S7 audit boundary."""
from apps.lifecycle.models import AuditEvent as AuditLog
from apps.lifecycle.services import record_audit

__all__ = ["AuditLog", "record_audit"]
