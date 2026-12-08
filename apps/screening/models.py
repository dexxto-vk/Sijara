"""Database models for configurable instruments, versioned immutable algorithms, screening results, risk indicators, and scoring executions."""
import hashlib
import json
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.participants.models import ScreeningRecord


def compute_algorithm_rules_hash(
    *,
    question_definitions,
    response_options,
    scoring_rules,
    interpretation_categories,
) -> str:
    payload = {
        "question_definitions": question_definitions or [],
        "response_options": response_options or [],
        "scoring_rules": scoring_rules or {},
        "interpretation_categories": interpretation_categories or {},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class Instrument(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=40, unique=True, db_index=True)
    name = models.CharField(max_length=160)
    min_age = models.PositiveSmallIntegerField(default=7)
    max_age = models.PositiveSmallIntegerField(default=18)
    description = models.TextField(blank=True, default="")
    reference_source = models.CharField(max_length=255, blank=True, default="")
    is_active = models.BooleanField(default=False, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_instruments")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "Instrumen Skrining"
        verbose_name_plural = "Instrumen Skrining"

    def __str__(self) -> str:
        return f"{self.name} ({self.min_age}-{self.max_age} th)"


class AlgorithmVersion(models.Model):
    """Strict 5-stage simulation-vs-production lifecycle with immutability after DRAFT."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        VALIDATED_SIMULATION = "VALIDATED_SIMULATION", "Tervalidasi (Simulasi)"
        ACTIVE_SIMULATION = "ACTIVE_SIMULATION", "Aktif Simulasi"
        PENDING_CLINICAL_SIGN_OFF = "PENDING_CLINICAL_SIGN_OFF", "Menunggu Sign-Off Klinis PJ Keswa"
        ACTIVE_PRODUCTION = "ACTIVE_PRODUCTION", "Aktif Produksi"
        DEACTIVATED = "DEACTIVATED", "Dinonaktifkan"

    class ClinicalGovernanceStage(models.TextChoices):
        REFERENCE_AVAILABLE = "REFERENCE_AVAILABLE", "Referensi Klinis Tersedia"
        TECHNICALLY_VALIDATED = "TECHNICALLY_VALIDATED", "Tervalidasi Secara Teknis"
        CLINICAL_REVIEW_PENDING = "CLINICAL_REVIEW_PENDING", "Menunggu Tinjauan Klinis PJ Keswa"
        CLINICALLY_APPROVED = "CLINICALLY_APPROVED", "Disetujui Klinis oleh PJ Keswa"
        PRODUCTION_ACTIVATED = "PRODUCTION_ACTIVATED", "Diaktifkan untuk Produksi oleh ADMIN"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    instrument = models.ForeignKey(Instrument, on_delete=models.PROTECT, related_name="versions")
    version_number = models.CharField(max_length=32)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.DRAFT, db_index=True)
    clinical_governance_stage = models.CharField(
        max_length=32,
        choices=ClinicalGovernanceStage.choices,
        default=ClinicalGovernanceStage.REFERENCE_AVAILABLE,
        db_index=True,
    )
    supplemental_module_approved = models.BooleanField(
        default=False,
        help_text="Persetujuan klinis terpisah untuk modul indikator keselamatan lokal Q7-Q11 (non-MMYS V.1).",
    )
    question_definitions = models.JSONField(default=list)
    response_options = models.JSONField(default=list)
    scoring_rules = models.JSONField(default=dict)
    interpretation_categories = models.JSONField(default=dict)
    reference_document = models.CharField(max_length=255, blank=True, default="")
    change_description = models.TextField(blank=True, default="")
    rules_integrity_hash = models.CharField(max_length=64, blank=True, default="")
    validation_passed = models.BooleanField(default=False)
    validation_report = models.JSONField(default=dict, blank=True)
    handbook_reviewed = models.BooleanField(default=False)
    clinical_sign_off_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="signed_off_algorithms"
    )
    clinical_sign_off_at = models.DateTimeField(null=True, blank=True)
    clinical_sign_off_notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_algorithms"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="approved_algorithms"
    )
    activated_at = models.DateTimeField(null=True, blank=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["instrument", "version_number"], name="uq_instrument_version_number"),
        ]
        ordering = ["-created_at"]
        verbose_name = "Versi Algoritma"
        verbose_name_plural = "Versi Algoritma"

    @property
    def is_immutable(self) -> bool:
        return self.status != self.Status.DRAFT

    def compute_current_rules_hash(self) -> str:
        return compute_algorithm_rules_hash(
            question_definitions=self.question_definitions,
            response_options=self.response_options,
            scoring_rules=self.scoring_rules,
            interpretation_categories=self.interpretation_categories,
        )

    def save(self, *args, **kwargs):
        current_hash = self.compute_current_rules_hash()
        if self.pk and AlgorithmVersion.objects.filter(pk=self.pk).exists():
            orig = AlgorithmVersion.objects.get(pk=self.pk)
            rules_changed = (
                orig.scoring_rules != self.scoring_rules
                or orig.question_definitions != self.question_definitions
                or orig.response_options != self.response_options
                or orig.interpretation_categories != self.interpretation_categories
            )
            if rules_changed:
                if orig.is_immutable:
                    raise ValidationError(
                        "Versi algoritma yang sudah dipublikasikan bersifat immutable; buat versi baru untuk mengubah aturan."
                    )
                # Editing a DRAFT's rules or question definitions invalidates any prior validation/sign-off metadata
                self.validation_passed = False
                self.validation_report = {}
                self.handbook_reviewed = False
                self.clinical_sign_off_by = None
                self.clinical_sign_off_at = None
                self.clinical_sign_off_notes = ""
        if not self.rules_integrity_hash or self.status == self.Status.DRAFT:
            self.rules_integrity_hash = current_hash
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.instrument.code} {self.version_number} ({self.get_status_display()})"


class ScreeningResult(models.Model):
    class Category(models.TextChoices):
        NORMAL = "NORMAL", "Normal"
        RINGAN = "RINGAN", "Ringan"
        BERAT = "BERAT", "Berat"
        INCOMPLETE = "INCOMPLETE", "Belum lengkap"
        INVALID = "INVALID", "Tidak valid"

    class CompletionStatus(models.TextChoices):
        COMPLETE = "COMPLETE", "Lengkap"
        INCOMPLETE = "INCOMPLETE", "Belum lengkap"
        INVALID = "INVALID", "Tidak valid"
        PENDING_REVIEW = "PENDING_REVIEW", "Perlu Review Petugas"

    class SupplementalCompletionStatus(models.TextChoices):
        NOT_RECORDED = "NOT_RECORDED", "Tidak Diisi / Tidak Digunakan"
        NOT_AUTHORIZED = "NOT_AUTHORIZED", "Belum Diotorisasi (Q7-Q11)"
        PARTIAL = "PARTIAL", "Terisi Sebagian"
        COMPLETE = "COMPLETE", "Lengkap (Q7-Q11)"
        INVALID = "INVALID", "Mengandung Nilai Tidak Valid"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    screening = models.ForeignKey(ScreeningRecord, on_delete=models.PROTECT, related_name="results")
    instrument_version = models.CharField(max_length=32)
    algorithm_version = models.ForeignKey(AlgorithmVersion, on_delete=models.PROTECT, related_name="results")
    normalized_answers = models.JSONField(default=dict)
    anxiety_category = models.CharField(max_length=20, choices=Category.choices, db_index=True)
    depression_category = models.CharField(max_length=20, choices=Category.choices, db_index=True)
    completion_status = models.CharField(max_length=24, choices=CompletionStatus.choices, db_index=True)
    supplemental_completion_status = models.CharField(
        max_length=24,
        choices=SupplementalCompletionStatus.choices,
        default=SupplementalCompletionStatus.NOT_RECORDED,
        db_index=True,
    )
    explanation = models.TextField(blank=True, default="")
    processing_status = models.CharField(max_length=24, default="PROCESSED")
    is_latest = models.BooleanField(default=True, db_index=True)
    interpreted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["screening", "algorithm_version"],
                name="uq_result_screening_algorithm_version",
            )
        ]
        ordering = ["-interpreted_at"]
        verbose_name = "Hasil Skoring Skrining"
        verbose_name_plural = "Hasil Skoring Skrining"

    def anxiety_clinical_text(self) -> str:
        cats = self.algorithm_version.interpretation_categories or {}
        return cats.get(self.anxiety_category, {}).get("clinical_anxiety", self.get_anxiety_category_display())

    def depression_clinical_text(self) -> str:
        cats = self.algorithm_version.interpretation_categories or {}
        return cats.get(self.depression_category, {}).get("clinical_depression", self.get_depression_category_display())

    def __str__(self) -> str:
        return f"{self.screening.screening_code} [{self.anxiety_category}/{self.depression_category}]"


class RiskIndicator(models.Model):
    """Independent Q7-Q11 risk flags (strictly hidden in detail from Teacher Portal)."""

    class ReviewStatus(models.TextChoices):
        OPEN = "OPEN", "Menunggu Review Klinis"
        REVIEWED = "REVIEWED", "Sudah Ditinjau"
        RESOLVED = "RESOLVED", "Selesai Ditindaklanjuti"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    screening = models.ForeignKey(ScreeningRecord, on_delete=models.PROTECT, related_name="risk_indicators")
    result = models.ForeignKey(ScreeningResult, on_delete=models.CASCADE, related_name="risk_indicators")
    algorithm_version = models.ForeignKey(AlgorithmVersion, on_delete=models.PROTECT, related_name="risk_indicators")
    question_code = models.CharField(max_length=16, db_index=True)
    original_response = models.CharField(max_length=120, blank=True, default="")
    normalized_response = models.CharField(max_length=32, blank=True, default="")
    risk_category = models.CharField(max_length=48, db_index=True)
    priority_status = models.CharField(max_length=48, default="CLINICAL_REVIEW_REQUIRED")
    review_status = models.CharField(max_length=24, choices=ReviewStatus.choices, default=ReviewStatus.OPEN, db_index=True)
    detected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["screening", "algorithm_version", "question_code"],
                name="uq_risk_screening_algo_question",
            )
        ]
        ordering = ["-detected_at"]
        verbose_name = "Indikator Risiko Tambahan"
        verbose_name_plural = "Indikator Risiko Tambahan"


class ScoringExecution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    screening = models.ForeignKey(ScreeningRecord, on_delete=models.PROTECT, related_name="scoring_executions")
    algorithm_version = models.ForeignKey(AlgorithmVersion, on_delete=models.PROTECT, related_name="executions")
    executed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    execution_source = models.CharField(max_length=32, default="AUTO")
    processing_status = models.CharField(max_length=24, default="SUCCESS")
    result_checksum = models.CharField(max_length=64)
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-executed_at"]
        verbose_name = "Riwayat Eksekusi Skoring"
        verbose_name_plural = "Riwayat Eksekusi Skoring"
