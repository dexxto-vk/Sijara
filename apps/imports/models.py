"""Models for column mapping templates, import batches, staged rows, and automatic DB effect tracking for safe rollback."""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import IdSequence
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
        STAGING_QUEUED = "STAGING_QUEUED", "Menunggu Staging Latar Belakang"
        STAGING = "STAGING", "Staging"
        UPLOADED = "UPLOADED", "Diunggah"
        MAPPED = "MAPPED", "Dipetakan"
        VALIDATED = "VALIDATED", "Tervalidasi"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Perlu Rekonsiliasi"
        PROCESSING = "PROCESSING", "Sedang Diproses"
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
    duplicate_of_batch_code = models.CharField(max_length=40, blank=True, default="")
    duplicate_override_reason = models.TextField(blank=True, default="")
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

    @property
    def is_closed(self) -> bool:
        return self.status in {
            self.Status.STAGING_QUEUED,
            self.Status.PROCESSING,
            self.Status.COMMITTED,
            self.Status.ROLLED_BACK,
            self.Status.CANCELLED,
            self.Status.FAILED,
        }

    def save(self, *args, **kwargs):
        if not self.batch_code:
            stamp = timezone.localdate().strftime("%Y%m%d")
            floor = ImportBatch.objects.count()
            while True:
                seq = IdSequence.next_value(f"import_batch_{stamp}", floor_value=floor)
                candidate = f"BATCH-{stamp}-{seq:03d}"
                if not ImportBatch.objects.filter(batch_code=candidate).exists():
                    self.batch_code = candidate
                    break
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.batch_code} ({self.file_name})"


class ImportRow(models.Model):
    class MatchLevel(models.TextChoices):
        EXACT_MATCH = "EXACT_MATCH", "Cocok Pasti"
        HIGH_CONFIDENCE_POSSIBLE = "HIGH_CONFIDENCE_POSSIBLE", "Kemungkinan Tinggi"
        UNCERTAIN = "UNCERTAIN", "Perlu Verifikasi"
        NEW = "NEW", "Entitas Baru"

    class State(models.TextChoices):
        VALID = "VALID", "Valid"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Perlu Review"
        DUPLICATE_SKIPPED = "DUPLICATE_SKIPPED", "Duplikat Dilewati"
        ERROR = "ERROR", "Gagal Validasi"
        COMMITTED = "COMMITTED", "Tersimpan"
        ROLLED_BACK = "ROLLED_BACK", "Di-rollback"

    class ReviewDecision(models.TextChoices):
        PENDING = "PENDING", "Menunggu"
        CREATE_NEW = "CREATE_NEW", "Buat Baru"
        MERGE_EXISTING = "MERGE_EXISTING", "Gabung ke Data Ada"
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


class ImportBatchEffect(models.Model):
    """Automatic DB effect log per imported row with before_snapshot for safe atomic rollback."""

    class EffectType(models.TextChoices):
        CREATE_SCHOOL = "CREATE_SCHOOL", "Buat Sekolah"
        UPDATE_SCHOOL = "UPDATE_SCHOOL", "Perbarui Sekolah"
        CREATE_PARTICIPANT = "CREATE_PARTICIPANT", "Buat Peserta"
        UPDATE_PARTICIPANT = "UPDATE_PARTICIPANT", "Perbarui Peserta"
        CREATE_ENROLLMENT = "CREATE_ENROLLMENT", "Buat Enrollment"
        CREATE_SCREENING = "CREATE_SCREENING", "Buat Skrining"
        CREATE_TARGET_SET = "CREATE_TARGET_SET", "Buat TargetSet"
        UPDATE_TARGET_SET = "UPDATE_TARGET_SET", "Perbarui TargetSet"
        CREATE_TARGET_MEMBER = "CREATE_TARGET_MEMBER", "Buat TargetMember"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="effects")
    row = models.ForeignKey(ImportRow, null=True, blank=True, on_delete=models.SET_NULL, related_name="effects")
    effect_type = models.CharField(max_length=32, choices=EffectType.choices, db_index=True)
    object_id = models.UUIDField(db_index=True)
    before_snapshot = models.JSONField(default=dict, blank=True)
    reverted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Efek Database Batch"
        verbose_name_plural = "Efek Database Batch"


class ImportJob(models.Model):
    """DB-backed background job queue with lease/heartbeat/fencing recovery for large import staging & commits."""

    class JobType(models.TextChoices):
        STAGE = "STAGE", "Staging Berkas Besar"
        COMMIT = "COMMIT", "Simpan Batch"

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Menunggu Antrean"
        RUNNING = "RUNNING", "Sedang Diproses"
        COMPLETED = "COMPLETED", "Selesai"
        FAILED = "FAILED", "Gagal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="jobs")
    job_type = models.CharField(max_length=20, choices=JobType.choices, default=JobType.COMMIT)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED, db_index=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="requested_import_jobs",
    )
    override_duplicate = models.BooleanField(default=False)
    override_reason = models.TextField(blank=True, default="")
    staging_file_path = models.CharField(max_length=300, blank=True, default="")
    staging_options = models.JSONField(default=dict, blank=True)
    worker_id = models.CharField(max_length=80, blank=True, default="")
    lease_token = models.UUIDField(null=True, blank=True, db_index=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)
    total_rows = models.PositiveIntegerField(default=0)
    processed_rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Antrean Proses Import"
        verbose_name_plural = "Antrean Proses Import"

    @property
    def progress_pct(self) -> int:
        if self.status == self.Status.COMPLETED:
            return 100
        if self.total_rows <= 0:
            return 0
        return min(99, int(round((self.processed_rows / self.total_rows) * 100)))

    def __str__(self) -> str:
        return f"Job {self.batch.batch_code} ({self.get_status_display()})"
