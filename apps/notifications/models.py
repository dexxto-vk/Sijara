"""In-app internal notification model (strictly non-clinical previews)."""
import uuid

from django.db import models

from apps.accounts.models import User


class Notification(models.Model):
    class Category(models.TextChoices):
        CASE_ASSIGNED = "CASE_ASSIGNED", "Penugasan Kasus Baru"
        CASE_REASSIGNED = "CASE_REASSIGNED", "Pengalihan Penugasan Kasus"
        FOLLOW_UP_DUE = "FOLLOW_UP_DUE", "Tindak Lanjut Jatuh Tempo"
        FOLLOW_UP_UPCOMING = "FOLLOW_UP_UPCOMING", "Jadwal Tindak Lanjut Mendekat"
        REFERRAL_UPDATED = "REFERRAL_UPDATED", "Pembaruan Status Rujukan"
        CASE_REVIEW_REQUIRED = "CASE_REVIEW_REQUIRED", "Kasus Memerlukan Peninjauan"
        CASE_REOPENED = "CASE_REOPENED", "Kasus Dibuka Kembali"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    category = models.CharField(max_length=32, choices=Category.choices)
    title = models.CharField(max_length=160)
    message = models.CharField(max_length=300)
    related_case_code = models.CharField(max_length=32, blank=True, default="")
    action_url = models.CharField(max_length=255, blank=True, default="")
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "-created_at"]),
            models.Index(fields=["related_case_code"]),
        ]

    def __str__(self) -> str:
        return f"[{self.category}] {self.title} -> {self.recipient_id}"
