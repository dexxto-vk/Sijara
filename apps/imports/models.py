"""Models for reusable column mapping templates, staged import batches, and 4-tier matching/rollback."""
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord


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
    class DatasetType(models.TextChoices):
        SCHOOLS = "SCHOOLS", "Master Sekolah"
        PARTICIPANTS = "PARTICIPANTS", "Master Peserta"
        INDIVIDUAL_TARGETS = "INDIVIDUAL_TARGETS", "Sasaran Individu"
        AGGREGATE_TARGETS = "AGGREGATE_TARGETS", "Sasaran Agregat"
        SCREENING_RESULTS = "SCREENING_RESULTS", "Hasil Skrining"

    class Status(models.TextChoices):
        UPLOADED = "UPLOADED", "Diunggah"
        MAPPED = "MAPPED", "Dipetakan"
        VALIDATED = "VALIDATED", "Tervalidasi"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Perlu Rekonsiliasi"
        COMMITTED = "COMMITTED", "Tersimpan"
        ROLLED_BACK = "ROLLED_BACK", "Di-rollback"
        CANCELLED = "CANCELLED", "Dibatalkan"
        FAILED = "FAILED", "Gagal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch_code = models.CharField(max_length=40, unique=True, db_index=True, editable=False)
    dataset_type = models.CharField(max_length=40, choices=DatasetType.choices, default=DatasetType.PARTICIPANTS)
    instrument_code = models.CharField(max_length=40, blank=True, default="MMYS_10_18")
    period = models.ForeignKey(ReportingPeriod, null=True, blank=True, on_delete=models.SET_NULL, related_name="import_batches")
    file_name = models.CharField(max_length=255)
    file_hash = models.CharField(max_length=64, db_index=True)
    sheet_name = models.CharField(max_length=120, blank=True, default="")
    available_sheets = models.JSONField(default=list, blank=True)
    has_header = models.BooleanField(default=True)
    header_row = models.PositiveSmallIntegerField(default=1)
    detected_headers = models.JSONField(default=list, blank=True)
    column_map = models.JSONField(default=dict, blank=True)
    mapping_confidence = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.UPLOADED, db_index=True)
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    warning_rows = models.PositiveIntegerField(default=0)
    review_rows = models.PositiveIntegerField(default=0)
    error_rows = models.PositiveIntegerField(default=0)
    processing_ms = models.PositiveIntegerField(default=0)
    rollback_reason = models.TextField(blank=True, default="")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="uploaded_batches")
    rolled_back_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="rolled_back_batches")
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
    class MatchLevel(models.TextChoices):
        EXACT_MATCH = "EXACT_MATCH", "Cocok Pasti"
        HIGH_CONFIDENCE_POSSIBLE = "HIGH_CONFIDENCE_POSSIBLE", "Kemungkinan Tinggi"
        UNCERTAIN = "UNCERTAIN", "Perlu Verifikasi"
        NEW = "NEW", "Peserta Baru"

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
    match_level = models.CharField(max_length=32, choices=MatchLevel.choices, default=MatchLevel.NEW)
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
    created_screening = models.ForeignKey(
        ScreeningRecord, null=True, blank=True, on_delete=models.SET_NULL, related_name="import_rows"
    )
    has_dependent_records = models.BooleanField(default=False)

    class Meta:
        ordering = ["row_number"]
        verbose_name = "Baris Import"
        verbose_name_plural = "Baris Import"
