"""Audit logging helper service."""
from typing import Any

from apps.lifecycle.models import AuditEvent


def record_audit(
    *,
    actor,
    action: str,
    summary: str,
    object_type: str = "",
    object_id: str = "",
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Create an append-only audit event with safe metadata."""
    safe_actor = actor if (actor is not None and getattr(actor, "is_authenticated", False)) else None
    return AuditEvent.objects.create(
        actor=safe_actor,
        action=action,
        object_type=object_type,
        object_id=str(object_id) if object_id else "",
        summary=summary[:255],
        metadata=metadata or {},
    )
