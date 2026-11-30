"""Models for Saved Report Templates and Immutable Reproducible ReportRun records."""
import uuid

from django.core.exceptions import ValidationError
from django.db import models

from apps.accounts.models import User
from apps.core.models import IdSequence


class DatasetType(models.TextChoices):
    SCHOOLS = "SCHOOLS", "Data Sekolah"
    PARTICIPANTS = "PARTICIPANTS", "Data Peserta"
    TARGETS = "TARGETS", "Target Sasaran Skrining"
    SCREENING_RECORDS = "SCREENING_RECORDS", "Catatan Skrining"
    SCREENING_RESULTS = "SCREENING_RESULTS", "Hasil Skoring Skrining"
    RISK_INDICATORS = "RISK_INDICATORS", "Indikator Risiko (Q7-Q11)"
    FOLLOW_UP_CASES = "FOLLOW_UP_CASES", "Kasus Tindak Lanjut"
    FOLLOW_UP_ACTIVITIES = "FOLLOW_UP_ACTIVITIES", "Aktivitas Tindak Lanjut"
    REFERRALS = "REFERRALS", "Catatan Rujukan"


class DenominatorSource(models.TextChoices):
    AUTO_INDIVIDUAL_FIRST = "AUTO_INDIVIDUAL_FIRST", "Prioritas Individual (fallback Agregat per sekolah)"
    INDIVIDUAL_ONLY = "INDIVIDUAL_ONLY", "Hanya Sasaran Individual (TargetMember)"
    AGGREGATE_ONLY = "AGGREGATE_ONLY", "Hanya Sasaran Agregat"


class ReportTemplate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True, default="")
    dataset_type = models.CharField(max_length=32, choices=DatasetType.choices)
    selected_columns = models.JSONField(default=list)
    filters = models.JSONField(default=dict, blank=True)
    denominator_source = models.CharField(
        max_length=32,
        choices=DenominatorSource.choices,
        default=DenominatorSource.AUTO_INDIVIDUAL_FIRST,
    )
    instrument_code = models.CharField(max_length=40, blank=True, default="")
    is_shared = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="report_templates")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["dataset_type", "is_shared"]),
            models.Index(fields=["created_by", "-updated_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_dataset_type_display()})"


class ReportRun(models.Model):
    class ExportFormat(models.TextChoices):
        CSV = "CSV", "CSV"
        XLSX = "XLSX", "Excel (.xlsx)"
        PDF = "PDF", "PDF (.pdf)"

    class Status(models.TextChoices):
        GENERATED = "GENERATED", "Selesai Dibuat"
        DOWNLOADED = "DOWNLOADED", "Telah Diunduh"
        FAILED = "FAILED", "Gagal"

    IMMUTABLE_FIELDS = (
        "report_code",
        "report_name",
        "dataset_type",
        "filters",
        "selected_columns",
        "reporting_period_label",
        "denominator_source",
        "instrument_code",
        "algorithm_versions",
        "record_count",
        "export_format",
        "include_sensitive",
        "justification",
        "is_simulation_data",
        "stored_relative_path",
        "file_checksum",
        "generated_by_id",
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_code = models.CharField(max_length=24, unique=True, editable=False)
    report_name = models.CharField(max_length=180)
    dataset_type = models.CharField(max_length=32, choices=DatasetType.choices)
    filters = models.JSONField(default=dict, blank=True)
    selected_columns = models.JSONField(default=list)
    reporting_period_label = models.CharField(max_length=120, blank=True, default="Semua Periode")
    denominator_source = models.CharField(
        max_length=32,
        choices=DenominatorSource.choices,
        default=DenominatorSource.AUTO_INDIVIDUAL_FIRST,
    )
    instrument_code = models.CharField(max_length=40, blank=True, default="")
    algorithm_versions = models.JSONField(default=list, blank=True)
    record_count = models.PositiveIntegerField(default=0)
    export_format = models.CharField(max_length=10, choices=ExportFormat.choices)
    include_sensitive = models.BooleanField(default=False)
    justification = models.TextField(blank=True, default="")
    is_simulation_data = models.BooleanField(default=True)
    stored_relative_path = models.CharField(max_length=300, blank=True, default="")
    file_checksum = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.GENERATED)
    download_count = models.PositiveIntegerField(default=0)
    generated_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="generated_report_runs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["report_code"]),
            models.Index(fields=["dataset_type", "-created_at"]),
            models.Index(fields=["generated_by", "-created_at"]),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            existing = ReportRun.objects.filter(pk=self.pk).first()
            if existing and existing.status in {self.Status.GENERATED, self.Status.DOWNLOADED}:
                for fld in self.IMMUTABLE_FIELDS:
                    if getattr(self, fld) != getattr(existing, fld):
                        raise ValidationError(
                            f"ReportRun {existing.report_code} bersifat immutable; kolom '{fld}' tidak dapat diubah."
                        )
        if not self.report_code:
            seq = IdSequence.next_value("report_code")
            self.report_code = f"RPT-{seq:05d}"
        super().save(*args, **kwargs)

    def record_download(self):
        ReportRun.objects.filter(pk=self.pk).update(
            status=self.Status.DOWNLOADED,
            download_count=models.F("download_count") + 1,
        )
        self.refresh_from_db(fields=["status", "download_count"])

    def __str__(self) -> str:
        return f"{self.report_code} — {self.report_name} ({self.export_format})"
