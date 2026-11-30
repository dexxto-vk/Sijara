"""Models for reusable column mapping templates, staged import batches, and row-level reconciliation/rollback."""
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from apps.participants.models import Participant


class ImportMappingTemplate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    dataset_type = models.CharField(max_length=40, default="PARTICIPANTS")
    has_header = models.BooleanField(default=True)
    header_row = models.PositiveSmallIntegerField(default=1)
    column_map = models.JSONField(default=dict)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Template Pemetaan Import"
        verbose_name_plural = "Template Pemetaan Import"

    def __str__(self) -> str:
        return self.name


class ImportBatch(models.Model):
    class Status(models.TextChoices):
        UPLOADED = "UPLOADED", "Diunggah"
        MAPPED = "MAPPED", "Dipetakan"
        VALIDATED = "VALIDATED", "Tervalidasi"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Perlu Rekonsiliasi"
        COMMITTED = "COMMITTED", "Tersimpan"
        ROLLED_BACK = "ROLLED_BACK", "Di-rollback"
        FAILED = "FAILED", "Gagal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch_code = models.CharField(max_length=40, unique=True, db_index=True, editable=False)
    dataset_type = models.CharField(max_length=40, default="PARTICIPANTS")
    file_name = models.CharField(max_length=255)
    file_hash = models.CharField(max_length=64, db_index=True)
    sheet_name = models.CharField(max_length=120, blank=True, default="")
    has_header = models.BooleanField(default=True)
    header_row = models.PositiveSmallIntegerField(default=1)
    column_map = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.UPLOADED, db_index=True)
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    review_rows = models.PositiveIntegerField(default=0)
    error_rows = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    rolled_back_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Batch Import"
        verbose_name_plural = "Batch Import"

    def save(self, *args, **kwargs):
        if not self.batch_code:
            stamp = timezone.localdate().strftime("%Y%m%d")
            seq = ImportBatch.objects.count() + 1
            candidate = f"BATCH-{stamp}-{seq:03d}"
            while ImportBatch.objects.filter(batch_code=candidate).exists():
                seq += 1
                candidate = f"BATCH-{stamp}-{seq:03d}"
            self.batch_code = candidate
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.batch_code} ({self.file_name})"


class ImportRow(models.Model):
    class State(models.TextChoices):
        VALID = "VALID", "Valid"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Perlu Review"
        DUPLICATE_SKIPPED = "DUPLICATE_SKIPPED", "Duplikat Dilewati"
        ERROR = "ERROR", "Gagal Validasi"
        COMMITTED = "COMMITTED", "Tersimpan"
        ROLLED_BACK = "ROLLED_BACK", "Di-rollback"

    class ReviewDecision(models.TextChoices):
        PENDING = "PENDING", "Menunggu"
        CREATE_NEW = "CREATE_NEW", "Buat Peserta Baru"
        MERGE_EXISTING = "MERGE_EXISTING", "Gabung ke Peserta Ada"
        SKIP = "SKIP", "Lewati Baris"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="rows")
    row_number = models.PositiveIntegerField()
    raw_data = models.JSONField(default=dict)
    normalized_data = models.JSONField(default=dict)
    state = models.CharField(max_length=24, choices=State.choices, default=State.VALID, db_index=True)
    review_decision = models.CharField(max_length=24, choices=ReviewDecision.choices, default=ReviewDecision.PENDING)
    message = models.TextField(blank=True, default="")
    warning = models.TextField(blank=True, default="")
    candidate_participant = models.ForeignKey(
        Participant, null=True, blank=True, on_delete=models.SET_NULL, related_name="import_candidates"
    )
    created_participant = models.ForeignKey(
        Participant, null=True, blank=True, on_delete=models.SET_NULL, related_name="import_creations"
    )
    has_dependent_records = models.BooleanField(default=False)

    class Meta:
        ordering = ["row_number"]
        verbose_name = "Baris Import"
        verbose_name_plural = "Baris Import"
