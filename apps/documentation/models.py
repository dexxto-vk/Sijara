"""Follow-up documentation and private attachment models with strict visibility separation."""
import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.accounts.models import User
from apps.cases.models import FollowUpCase, ReferralRecord
from apps.core.models import IdSequence


class Visibility(models.TextChoices):
    HEALTHCARE_ONLY = "HEALTHCARE_ONLY", "Khusus Tenaga Kesehatan"
    AUTHORIZED_SCHOOL_VIEW = "AUTHORIZED_SCHOOL_VIEW", "Disetujui untuk Sekolah"
    ADMINISTRATIVE = "ADMINISTRATIVE", "Administratif Internal"


class FollowUpRecord(models.Model):
    class ActivityType(models.TextChoices):
        INITIAL_REVIEW = "INITIAL_REVIEW", "Peninjauan Awal"
        EDUKASI_PAKET_1 = "EDUKASI_PAKET_1", "Edukasi Kesehatan Jiwa Paket I"
        EDUKASI_PAKET_2 = "EDUKASI_PAKET_2", "Edukasi Kesehatan Jiwa Paket II (termasuk P3LP)"
        INITIAL_COUNSELING = "INITIAL_COUNSELING", "Konseling Awal (FKTP)"
        CLINICAL_EXAMINATION = "CLINICAL_EXAMINATION", "Pemeriksaan Lanjutan (Dokter / Psikolog Klinis)"
        AUTHORIZED_SCHOOL_SUPPORT = "AUTHORIZED_SCHOOL_SUPPORT", "Pendampingan Sekolah Terotorisasi"
        ASSESSMENT = "ASSESSMENT", "Asesmen Klinis"
        PARENT_CONTACT = "PARENT_CONTACT", "Kontak Orang Tua / Wali"
        SCHOOL_COORDINATION = "SCHOOL_COORDINATION", "Koordinasi Sekolah"
        COUNSELING = "COUNSELING", "Konseling / Konsultasi"
        REFERRAL = "REFERRAL", "Rujukan"
        REFERRAL_FKTP = "REFERRAL_FKTP", "Rujukan FKTP"
        REFERRAL_FKTL = "REFERRAL_FKTL", "Rujukan FKTL / Psikiater"
        EMERGENCY_HANDLING = "EMERGENCY_HANDLING", "Penanganan Kegawatdaruratan sesuai SOP"
        REFERRAL_MONITORING = "REFERRAL_MONITORING", "Pemantauan Rujukan"
        HOME_VISIT = "HOME_VISIT", "Kunjungan Rumah"
        FOLLOW_UP_EVALUATION = "FOLLOW_UP_EVALUATION", "Evaluasi Tindak Lanjut"
        RESCREENING_SCHEDULED = "RESCREENING_SCHEDULED", "Skrining Ulang / Evaluasi Berkala"
        CASE_CLOSURE = "CASE_CLOSURE", "Penutupan Kasus"

    class ExecutionStatus(models.TextChoices):
        PLANNED = "PLANNED", "Direncanakan"
        IN_PROGRESS = "IN_PROGRESS", "Sedang Berjalan"
        COMPLETED = "COMPLETED", "Selesai Dilaksanakan"
        CANCELLED = "CANCELLED", "Dibatalkan"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    follow_up_code = models.CharField(max_length=24, unique=True, editable=False)
    case = models.ForeignKey(FollowUpCase, on_delete=models.CASCADE, related_name="follow_ups")
    activity_date = models.DateField(default=timezone.localdate)
    activity_type = models.CharField(max_length=32, choices=ActivityType.choices, default=ActivityType.INITIAL_REVIEW)
    execution_status = models.CharField(
        max_length=20, choices=ExecutionStatus.choices, default=ExecutionStatus.COMPLETED, db_index=True
    )
    executor_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Petugas pelaksana tindakan (dokter, perawat, psikolog klinis, atau Guru BK terotorisasi).",
    )
    description = models.TextField()
    responsible_staff = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="follow_up_records"
    )
    outcome = models.TextField(blank=True, default="")
    next_action = models.CharField(max_length=255, blank=True, default="")
    next_follow_up_date = models.DateField(null=True, blank=True)
    visibility = models.CharField(max_length=32, choices=Visibility.choices, default=Visibility.HEALTHCARE_ONLY)
    school_summary = models.TextField(
        blank=True,
        default="",
        help_text="Ringkasan tersanitasi khusus koordinasi sekolah (tanpa detail klinis/Q7-Q11).",
    )
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_follow_ups"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-activity_date", "-created_at"]

    def save(self, *args, **kwargs):
        if not self.follow_up_code:
            seq = IdSequence.next_value("follow_up_code")
            self.follow_up_code = f"FU-{seq:05d}"
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.follow_up_code} ({self.get_activity_type_display()})"


class CaseDocument(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document_code = models.CharField(max_length=24, unique=True, editable=False)
    case = models.ForeignKey(FollowUpCase, on_delete=models.CASCADE, related_name="documents")
    related_follow_up = models.ForeignKey(
        FollowUpRecord, on_delete=models.SET_NULL, null=True, blank=True, related_name="documents"
    )
    related_referral = models.ForeignKey(
        ReferralRecord, on_delete=models.SET_NULL, null=True, blank=True, related_name="documents"
    )
    original_filename = models.CharField(max_length=255)
    stored_relative_path = models.CharField(max_length=300)
    mime_type = models.CharField(max_length=100)
    file_extension = models.CharField(max_length=12)
    file_size = models.PositiveBigIntegerField()
    sha256_hash = models.CharField(max_length=64)
    is_encrypted = models.BooleanField(default=False)
    encryption_key_id = models.CharField(max_length=32, blank=True, default="")
    stored_sha256_hash = models.CharField(max_length=64, blank=True, default="")
    description = models.TextField(blank=True, default="")

    visibility = models.CharField(max_length=32, choices=Visibility.choices, default=Visibility.HEALTHCARE_ONLY)
    is_sanitized_school_copy = models.BooleanField(
        default=False,
        help_text="Wajib True agar dokumen boleh berstatus AUTHORIZED_SCHOOL_VIEW (salinan tersanitasi terpisah).",
    )
    source_document = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="derived_school_copies"
    )
    replaces_document = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="replaced_by_versions"
    )
    is_current = models.BooleanField(default=True)

    visibility_authorized_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="authorized_documents"
    )
    visibility_authorized_at = models.DateTimeField(null=True, blank=True)
    visibility_reason = models.CharField(max_length=255, blank=True, default="")

    uploaded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="uploaded_case_documents"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["case", "visibility", "is_current"]),
            models.Index(fields=["document_code"]),
        ]

    def save(self, *args, **kwargs):
        if self.visibility == Visibility.AUTHORIZED_SCHOOL_VIEW and not self.is_sanitized_school_copy:
            raise ValidationError(
                "Dokumen klinis asli tidak boleh langsung dibuka ke sekolah; wajib membuat salinan tersanitasi terpisah."
            )
        if not self.document_code:
            seq = IdSequence.next_value("document_code")
            self.document_code = f"DOC-{seq:05d}"
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.document_code} — {self.original_filename}"
