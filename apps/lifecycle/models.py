"""Append-only audit event model for SIJARA."""
import uuid

from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    """Append-only audit trail. Never stores passwords, tokens, NIK, or raw clinical narratives."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    action = models.CharField(max_length=100, db_index=True)
    object_type = models.CharField(max_length=80, blank=True, default="")
    object_id = models.CharField(max_length=64, blank=True, default="")
    summary = models.CharField(max_length=255)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Log Audit"
        verbose_name_plural = "Log Audit"

    def __str__(self) -> str:
        return f"{self.created_at:%Y-%m-%d %H:%M} | {self.action} | {self.summary}"
