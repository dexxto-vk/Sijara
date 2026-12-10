"""Centralized Case Management, Status Workflow, Assignment History, and Referral Tracking models."""
import uuid

from django.db import models
from django.utils import timezone

from apps.accounts.models import User
from apps.core.models import IdSequence
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.schools.models import School
from apps.screening.models import RiskIndicator, ScreeningResult


class FollowUpCase(models.Model):
    class Category(models.TextChoices):
        SCREENING_FOLLOW_UP = "SCREENING_FOLLOW_UP", "Tindak Lanjut Hasil Skrining"
        RISK_INDICATOR_REVIEW = "RISK_INDICATOR_REVIEW", "Peninjauan Indikator Risiko"
        MANUAL_REFERRAL = "MANUAL_REFERRAL", "Pencatatan Manual Puskesmas"
        COORDINATED_SUPPORT = "COORDINATED_SUPPORT", "Koordinasi Dukungan Sekolah"

    class Status(models.TextChoices):
        NEW = "NEW", "Baru"
        PENDING_REVIEW = "PENDING_REVIEW", "Menunggu Peninjauan"
        UNDER_ASSESSMENT = "UNDER_ASSESSMENT", "Dalam Asesmen"
        FOLLOW_UP_IN_PROGRESS = "FOLLOW_UP_IN_PROGRESS", "Tindak Lanjut Berjalan"
        WAITING_FOR_FAMILY = "WAITING_FOR_FAMILY", "Menunggu Respons Keluarga"
        REFERRED = "REFERRED", "Dirujuk"
        WAITING_FOR_REFERRAL_RESULT = "WAITING_FOR_REFERRAL_RESULT", "Menunggu Hasil Rujukan"
        COMPLETED = "COMPLETED", "Selesai"
        CLOSED = "CLOSED", "Ditutup"
        CANCELLED = "CANCELLED", "Dibatalkan"

    class Priority(models.TextChoices):
        UNASSIGNED_REVIEW = "UNASSIGNED_REVIEW", "Menunggu Penilaian Prioritas Staf"
        ROUTINE = "ROUTINE", "Rutin"
        PRIORITY = "PRIORITY", "Prioritas"
        URGENT = "URGENT", "Mendesak"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case_code = models.CharField(max_length=24, unique=True, editable=False)
    participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="follow_up_cases")
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="follow_up_cases")
    source_screening = models.ForeignKey(
        ScreeningRecord, on_delete=models.PROTECT, null=True, blank=True, related_name="follow_up_cases"
    )
    source_result = models.ForeignKey(
        ScreeningResult, on_delete=models.PROTECT, null=True, blank=True, related_name="follow_up_cases"
    )
    reporting_period = models.ForeignKey(ReportingPeriod, on_delete=models.PROTECT, related_name="follow_up_cases")

    # Preserved historical snapshot of scoring version & interpretation at case creation
    source_algorithm_version_label = models.CharField(max_length=64, blank=True, default="")
    source_anxiety_category = models.CharField(max_length=24, blank=True, default="")
    source_depression_category = models.CharField(max_length=24, blank=True, default="")
    source_q7_q11_snapshot = models.JSONField(default=dict, blank=True)

    linked_risk_indicators = models.ManyToManyField(RiskIndicator, blank=True, related_name="follow_up_cases")
    safety_assessment_flag = models.BooleanField(
        default=False,
        help_text="Penanda internal asesmen keselamatan untuk Q8-Q10 (bukan diagnosis klinis otomatis).",
    )
    requires_human_priority_review = models.BooleanField(default=True)

    case_created_date = models.DateField(default=timezone.localdate)
    case_category = models.CharField(max_length=32, choices=Category.choices, default=Category.SCREENING_FOLLOW_UP)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PENDING_REVIEW)
    priority = models.CharField(max_length=24, choices=Priority.choices, default=Priority.UNASSIGNED_REVIEW)
    priority_assigned_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="prioritized_cases"
    )
    priority_assigned_at = models.DateTimeField(null=True, blank=True)
    priority_reason = models.CharField(max_length=255, blank=True, default="")

    assigned_staff = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_cases"
    )
    last_follow_up_date = models.DateField(null=True, blank=True)
    next_follow_up_date = models.DateField(null=True, blank=True)
    resolution_date = models.DateField(null=True, blank=True)
    closure_reason = models.TextField(blank=True, default="")
    initial_notes = models.TextField(blank=True, default="")

    is_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    episode_number = models.PositiveSmallIntegerField(default=1)
    additional_episode_reason = models.CharField(max_length=255, blank=True, default="")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_cases")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="updated_cases")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_screening", "episode_number"],
                condition=models.Q(source_screening__isnull=False),
                name="uq_case_source_screening_episode",
            )
        ]
        indexes = [
            models.Index(fields=["case_code"]),
            models.Index(fields=["status", "priority"]),
            models.Index(fields=["school", "reporting_period"]),
            models.Index(fields=["assigned_staff", "status"]),
            models.Index(fields=["case_created_date"]),
        ]

    def save(self, *args, **kwargs):
        if not self.case_code:
            seq = IdSequence.next_value("case_code")
            self.case_code = f"CASE-{seq:05d}"
        super().save(*args, **kwargs)

    @property
    def is_closed_state(self) -> bool:
        return self.status in {self.Status.COMPLETED, self.Status.CLOSED, self.Status.CANCELLED}

    def __str__(self) -> str:
        return f"{self.case_code} — {self.participant.sijara_id} ({self.get_status_display()})"


class CaseStatusTransition(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(FollowUpCase, on_delete=models.CASCADE, related_name="status_transitions")
    previous_status = models.CharField(max_length=32, choices=FollowUpCase.Status.choices)
    new_status = models.CharField(max_length=32, choices=FollowUpCase.Status.choices)
    changed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    reason = models.TextField()
    related_follow_up_code = models.CharField(max_length=32, blank=True, default="")
    is_reopen = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.case.case_code}: {self.previous_status} -> {self.new_status}"


class CaseAssignmentHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(FollowUpCase, on_delete=models.CASCADE, related_name="assignment_history")
    previous_staff = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="previous_case_assignments"
    )
    new_staff = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="new_case_assignments"
    )
    assigned_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="performed_case_assignments"
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ReferralRecord(models.Model):
    class Status(models.TextChoices):
        NOT_REFERRED = "NOT_REFERRED", "Belum Dirujuk"
        PREPARING = "PREPARING", "Persiapan Rujukan"
        REFERRED = "REFERRED", "Dirujuk"
        ACCEPTED = "ACCEPTED", "Diterima Fasilitas Tujuan"
        WAITING_FOR_SERVICE = "WAITING_FOR_SERVICE", "Menunggu Layanan"
        COMPLETED = "COMPLETED", "Selesai"
        UNABLE_TO_CONTACT = "UNABLE_TO_CONTACT", "Tidak Dapat Dihubungi"
        CANCELLED = "CANCELLED", "Dibatalkan"

    class FacilityTier(models.TextChoices):
        FKTP = "FKTP", "FKTP (Puskesmas / Klinik Pratama)"
        FKTL = "FKTL", "FKTL (Rumah Sakit / Psikiater)"
        IGD_RS = "IGD_RS", "IGD Rumah Sakit (Kegawatdaruratan)"
        RETURN_TO_PUSKESMAS = "RETURN_TO_PUSKESMAS", "Rujukan Kembali Sekolah ke Puskesmas"
        OTHER = "OTHER", "Fasilitas Lainnya"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    referral_code = models.CharField(max_length=24, unique=True, editable=False)
    case = models.ForeignKey(FollowUpCase, on_delete=models.CASCADE, related_name="referrals")
    referring_facility = models.CharField(max_length=160, default="Puskesmas Kecamatan Cilandak")
    destination_facility = models.CharField(max_length=180)
    facility_tier = models.CharField(max_length=24, choices=FacilityTier.choices, default=FacilityTier.FKTL)
    referral_date = models.DateField(default=timezone.localdate)
    referral_reason = models.TextField()
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PREPARING)
    responsible_staff = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="responsible_referrals"
    )
    family_contacted_at = models.DateTimeField(null=True, blank=True)
    facility_received_at = models.DateTimeField(null=True, blank=True)
    follow_up_result = models.TextField(blank=True, default="")
    return_visit_date = models.DateField(null=True, blank=True)
    completion_status = models.CharField(max_length=32, default="OPEN")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_referrals")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-referral_date", "-created_at"]

    def save(self, *args, **kwargs):
        if not self.referral_code:
            seq = IdSequence.next_value("referral_code")
            self.referral_code = f"REF-{seq:05d}"
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.referral_code} ({self.destination_facility} - {self.get_status_display()})"


class SchoolSupportAuthorization(models.Model):
    """
    Documents Puskesmas-authorized Guru BK / school mentoring per Buku Saku Kemenkes 2026 (hal. 7):
      - Pembinaan Guru BK oleh Puskesmas
      - Penilaian kelayakan tindak lanjut di sekolah oleh Puskesmas
      - Otorisasi Puskesmas & penugasan pendampingan
      - Pemantauan & mekanisme rujukan kembali ke Puskesmas
    Grants ONLY sanitized coordination scope (minimum necessary access; never opens raw clinical notes/Q7-Q11).
    """

    class Status(models.TextChoices):
        PENDING_ASSESSMENT = "PENDING_ASSESSMENT", "Menunggu Penilaian Kelayakan Puskesmas"
        AUTHORIZED = "AUTHORIZED", "Diotorisasi Puskesmas untuk Pendampingan"
        MONITORING = "MONITORING", "Dalam Pemantauan"
        RETURNED_TO_PUSKESMAS = "RETURNED_TO_PUSKESMAS", "Dirujuk Kembali ke Puskesmas"
        COMPLETED = "COMPLETED", "Pendampingan Selesai"
        REVOKED = "REVOKED", "Otorisasi Dicabut"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(FollowUpCase, on_delete=models.CASCADE, related_name="school_support_authorizations")
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="support_authorizations")
    guru_bk_trained_by_puskesmas = models.BooleanField(
        default=False, help_text="Konfirmasi Guru BK/sekolah telah mendapat pembinaan dari Puskesmas."
    )
    puskesmas_feasibility_assessed = models.BooleanField(
        default=False, help_text="Konfirmasi penilaian Puskesmas bahwa kondisi peserta layak didampingi di sekolah."
    )
    school_capacity_verified = models.BooleanField(
        default=False, help_text="Konfirmasi sekolah/Guru BK dinilai mampu melakukan pendampingan sesuai kewenangan."
    )
    status = models.CharField(max_length=28, choices=Status.choices, default=Status.PENDING_ASSESSMENT, db_index=True)
    authorized_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="issued_school_support_authorizations"
    )
    authorized_at = models.DateTimeField(null=True, blank=True)
    assigned_school_counselor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_school_supports"
    )
    sanitized_guidance_notes = models.TextField(
        blank=True,
        default="",
        help_text="Arahan pendampingan tersanitasi untuk Guru BK (dilarang memuat detail klinis/Q7-Q11).",
    )
    monitoring_notes = models.TextField(blank=True, default="")
    return_referral_reason = models.TextField(blank=True, default="")
    return_referral_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Otorisasi Pendampingan Sekolah"
        verbose_name_plural = "Otorisasi Pendampingan Sekolah"

    def __str__(self) -> str:
        return f"{self.case.case_code} · {self.school.name} ({self.get_status_display()})"
