"""Models for Data Retention Policy, Legal Holds, Retention Batches, Verified Exports, Encrypted Archives, Append-Only Lifecycle Events, and Deletion Manifests."""
import uuid

from django.core.exceptions import ValidationError
from django.db import models

from apps.accounts.models import User
from apps.core.models import IdSequence
from apps.schools.models import School


class LifecycleState(models.TextChoices):
    ACTIVE = "ACTIVE", "Aktif Operasional"
    EXPIRY_PENDING = "EXPIRY_PENDING", "Mendekati Kedaluwarsa"
    EXPORT_REQUIRED = "EXPORT_REQUIRED", "Menunggu Export"
    EXPORT_COMPLETED = "EXPORT_COMPLETED", "Export Terverifikasi"
    ARCHIVE_REQUIRED = "ARCHIVE_REQUIRED", "Menunggu Pengarsipan"
    ARCHIVED = "ARCHIVED", "Diarsipkan"
    PURGE_PENDING = "PURGE_PENDING", "Menunggu Otorisasi Purge"
    PURGED = "PURGED", "Dihapus Permanen"
    REVIEW_REQUIRED = "REVIEW_REQUIRED", "Perlu Tinjauan Manual"


class RetentionPolicy(models.Model):
    """Configurable retention governance policy (Admin-only edits; production purge locked by default)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    policy_name = models.CharField(max_length=120, default="Kebijakan Retensi Operasional SIJARA")
    operational_years_retained = models.PositiveSmallIntegerField(
        default=2,
        help_text="Default 2: tahun kalender berjalan + 1 tahun kalender sebelumnya.",
    )
    production_purge_approved = models.BooleanField(
        default=False,
        help_text="Wajib False secara default; penghapusan produksi tetap terkunci hingga persetujuan formal.",
    )
    production_purge_approved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_retention_policies"
    )
    production_purge_approved_at = models.DateTimeField(null=True, blank=True)
    production_purge_approval_note = models.TextField(blank=True, default="")

    sensitive_report_retention_days = models.PositiveSmallIntegerField(default=7)
    nonsensitive_report_retention_days = models.PositiveSmallIntegerField(default=90)
    backup_retention_days = models.PositiveSmallIntegerField(default=30)

    is_active = models.BooleanField(default=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="updated_retention_policies")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"{self.policy_name} ({self.operational_years_retained} th)"


class LegalHold(models.Model):
    class TargetType(models.TextChoices):
        PARTICIPANT = "PARTICIPANT", "Peserta"
        CASE = "CASE", "Kasus Tindak Lanjut"
        SCREENING = "SCREENING", "Catatan Skrining"
        SCHOOL = "SCHOOL", "Sekolah"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hold_code = models.CharField(max_length=24, unique=True, editable=False)
    target_type = models.CharField(max_length=24, choices=TargetType.choices)
    target_id = models.CharField(max_length=64, db_index=True)
    reason = models.TextField()
    is_active = models.BooleanField(default=True, db_index=True)
    placed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="placed_legal_holds")
    released_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="released_legal_holds")
    created_at = models.DateTimeField(auto_now_add=True)
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["target_type", "target_id", "is_active"])]

    def save(self, *args, **kwargs):
        if not self.hold_code:
            seq = IdSequence.next_value("legal_hold_code")
            self.hold_code = f"HOLD-{seq:05d}"
        super().save(*args, **kwargs)


class RetentionBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch_code = models.CharField(max_length=24, unique=True, editable=False)
    reference_year = models.PositiveSmallIntegerField(db_index=True)
    cutoff_year = models.PositiveSmallIntegerField(
        db_index=True,
        help_text="Data pada tahun kalender <= cutoff_year masuk alur retensi.",
    )
    is_dry_run = models.BooleanField(default=True)
    is_simulation_run = models.BooleanField(default=True)
    lifecycle_state = models.CharField(max_length=24, choices=LifecycleState.choices, default=LifecycleState.EXPIRY_PENDING)
    lock_active = models.BooleanField(default=False, db_index=True)

    summary_counts = models.JSONField(default=dict, blank=True)
    preview_snapshot = models.JSONField(default=dict, blank=True)
    preview_fingerprint = models.CharField(max_length=64, blank=True, default="")
    preview_generated_at = models.DateTimeField(null=True, blank=True)

    purge_authorized_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="authorized_purge_batches"
    )
    purge_authorized_at = models.DateTimeField(null=True, blank=True)
    purge_justification = models.TextField(blank=True, default="")
    error_message = models.TextField(blank=True, default="")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_retention_batches")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.batch_code:
            seq = IdSequence.next_value("retention_batch_code")
            self.batch_code = f"RET-{seq:05d}"
        super().save(*args, **kwargs)


class RetentionExport(models.Model):
    class Format(models.TextChoices):
        CSV = "CSV", "CSV"
        XLSX = "XLSX", "XLSX"
        PACKAGE = "PACKAGE", "Paket Arsip JSON/ZIP"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    export_code = models.CharField(max_length=24, unique=True, editable=False)
    batch = models.ForeignKey(RetentionBatch, on_delete=models.CASCADE, related_name="exports")
    export_format = models.CharField(max_length=16, choices=Format.choices, default=Format.PACKAGE)
    stored_relative_path = models.CharField(max_length=300)
    file_sha256 = models.CharField(max_length=64)
    manifest = models.JSONField(default=dict)
    verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.export_code:
            seq = IdSequence.next_value("retention_export_code")
            self.export_code = f"EXP-{seq:05d}"
        super().save(*args, **kwargs)


class ArchiveRecord(models.Model):
    class ArchiveType(models.TextChoices):
        UNRESOLVED_CASE = "UNRESOLVED_CASE", "Kasus Belum Selesai (Unresolved)"
        HISTORICAL_SCREENING = "HISTORICAL_SCREENING", "Riwayat Skrining Historis"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    archive_code = models.CharField(max_length=24, unique=True, editable=False)
    batch = models.ForeignKey(RetentionBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="archives")
    archive_type = models.CharField(max_length=32, choices=ArchiveType.choices, default=ArchiveType.UNRESOLVED_CASE)

    original_case_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    original_case_code = models.CharField(max_length=32, blank=True, default="", db_index=True)
    original_screening_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    original_screening_code = models.CharField(max_length=32, blank=True, default="")
    original_participant_id = models.CharField(max_length=64, db_index=True)
    original_participant_sijara_id = models.CharField(max_length=32, db_index=True)

    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="archive_records")
    calendar_year = models.PositiveSmallIntegerField(db_index=True)
    period_label = models.CharField(max_length=120, blank=True, default="")
    instrument_code = models.CharField(max_length=40, blank=True, default="MMYS_10_18")
    algorithm_version_label = models.CharField(max_length=64, blank=True, default="")
    original_case_status = models.CharField(max_length=32, blank=True, default="")

    stored_relative_path = models.CharField(max_length=300)
    encrypted_sha256 = models.CharField(max_length=64)
    encryption_key_id = models.CharField(max_length=32, default="ak1")
    schema_version = models.CharField(max_length=16, default="1.0")
    non_sensitive_manifest = models.JSONField(default=dict)

    is_restored = models.BooleanField(default=False, db_index=True)
    restored_at = models.DateTimeField(null=True, blank=True)
    restored_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="restored_archives"
    )
    restoration_reason = models.TextField(blank=True, default="")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_archives")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["archive_code"]),
            models.Index(fields=["calendar_year", "school"]),
            models.Index(fields=["original_case_code", "is_restored"]),
        ]

    def save(self, *args, **kwargs):
        if not self.archive_code:
            seq = IdSequence.next_value("archive_code")
            self.archive_code = f"ARC-{seq:05d}"
        super().save(*args, **kwargs)


class LifecycleEvent(models.Model):
    """Append-only immutable lifecycle event log (never stores plaintext NIK or clinical narratives)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(RetentionBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    event_type = models.CharField(max_length=48, db_index=True)
    object_type = models.CharField(max_length=48)
    object_id = models.CharField(max_length=64, db_index=True)
    previous_state = models.CharField(max_length=32, blank=True, default="")
    new_state = models.CharField(max_length=32, blank=True, default="")
    summary = models.CharField(max_length=300)
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self.pk and LifecycleEvent.objects.filter(pk=self.pk).exists():
            raise ValidationError("LifecycleEvent bersifat append-only dan tidak dapat dimodifikasi.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("LifecycleEvent tidak boleh dihapus.")


class DeletionManifest(models.Model):
    """Backup reconciliation manifest recording permanently purged IDs so backup restores never reintroduce deleted records."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    manifest_code = models.CharField(max_length=24, unique=True, editable=False)
    batch = models.ForeignKey(RetentionBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="deletion_manifests")
    purged_entities = models.JSONField(default=dict)
    total_purged_count = models.PositiveIntegerField(default=0)
    manifest_sha256 = models.CharField(max_length=64)
    authorized_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.manifest_code:
            seq = IdSequence.next_value("deletion_manifest_code")
            self.manifest_code = f"DEL-{seq:05d}"
        super().save(*args, **kwargs)
