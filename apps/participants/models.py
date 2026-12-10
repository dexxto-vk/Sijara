"""Models for flexible participants, grade 1-12 enrollments, reporting periods, targets, screening records, and change logs."""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import IdSequence
from apps.participants.normalizers import normalize_name
from apps.participants.security import decrypt_nik, encrypt_nik, hash_nik
from apps.schools.models import School

GRADE_CHOICES = [(i, f"Kelas {i}") for i in range(1, 13)]


class Participant(models.Model):
    class NikStatus(models.TextChoices):
        ADA = "ADA", "Ada"
        TIDAK_ADA = "TIDAK_ADA", "Tidak ada"

    class Sex(models.TextChoices):
        L = "L", "Laki-laki"
        P = "P", "Perempuan"

    class SourceType(models.TextChoices):
        MANUAL = "MANUAL", "Input Manual"
        IMPORT = "IMPORT", "Import Spreadsheet"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sijara_id = models.CharField(max_length=24, unique=True, db_index=True, editable=False)
    full_name = models.CharField(max_length=180)
    normalized_name = models.CharField(max_length=180, db_index=True, editable=False)
    nik_status = models.CharField(max_length=15, choices=NikStatus.choices, default=NikStatus.TIDAK_ADA)
    nik_encrypted = models.TextField(blank=True, default="")
    nik_hash = models.CharField(max_length=64, unique=True, null=True, blank=True, db_index=True)
    nisn = models.CharField(max_length=20, null=True, blank=True, db_index=True)
    dob = models.DateField(null=True, blank=True)
    age_years = models.PositiveSmallIntegerField(null=True, blank=True)
    sex = models.CharField(max_length=1, choices=Sex.choices, null=True, blank=True)
    address_text = models.TextField(blank=True, default="")
    kelurahan = models.CharField(max_length=100, blank=True, default="")
    kecamatan = models.CharField(max_length=100, blank=True, default="")
    phone = models.CharField(max_length=30, blank=True, default="")
    source_type = models.CharField(max_length=15, choices=SourceType.choices, default=SourceType.MANUAL)
    source_batch_code = models.CharField(max_length=40, blank=True, default="", db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_participants"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Peserta"
        verbose_name_plural = "Peserta"

    def set_nik(self, plain_nik: str | None):
        if plain_nik:
            self.nik_status = self.NikStatus.ADA
            self.nik_encrypted = encrypt_nik(plain_nik)
            self.nik_hash = hash_nik(plain_nik)
        else:
            self.nik_status = self.NikStatus.TIDAK_ADA
            self.nik_encrypted = ""
            self.nik_hash = None

    def get_nik(self) -> str:
        """Decrypt NIK for authorized official export only."""
        return decrypt_nik(self.nik_encrypted) if self.nik_encrypted else ""

    def save(self, *args, **kwargs):
        self.normalized_name = normalize_name(self.full_name)
        if not self.sijara_id:
            floor = Participant.objects.count()
            while True:
                seq = IdSequence.next_value("participant_sijara_id", floor_value=floor)
                candidate = f"SIJARA-{seq:05d}"
                if not Participant.objects.filter(sijara_id=candidate).exists():
                    self.sijara_id = candidate
                    break
        super().save(*args, **kwargs)

    @property
    def current_enrollment(self):
        return self.enrollments.filter(is_current=True).select_related("school").first()

    def __str__(self) -> str:
        return f"{self.sijara_id} - {self.full_name}"


class Enrollment(models.Model):
    """Historical school and grade (1-12 without subclass) membership for a participant."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Aktif"
        TRANSFERRED = "TRANSFERRED", "Pindah Sekolah"
        GRADUATED = "GRADUATED", "Lulus"
        INACTIVE = "INACTIVE", "Nonaktif"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    participant = models.ForeignKey(Participant, on_delete=models.CASCADE, related_name="enrollments")
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="enrollments")
    grade = models.PositiveSmallIntegerField(choices=GRADE_CHOICES, null=True, blank=True, db_index=True)
    school_year = models.CharField(max_length=16, default="2026/2027")
    valid_from = models.DateField(default=timezone.localdate)
    valid_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    is_current = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_current", "-valid_from"]
        verbose_name = "Riwayat Sekolah & Kelas"
        verbose_name_plural = "Riwayat Sekolah & Kelas"

    def __str__(self) -> str:
        grade_txt = f"Kelas {self.grade}" if self.grade else "Kelas -"
        return f"{self.participant.sijara_id} @ {self.school.name} ({grade_txt})"


class ParticipantChangeLog(models.Model):
    """Field-level change history for participant profile traceability."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    participant = models.ForeignKey(Participant, on_delete=models.CASCADE, related_name="change_logs")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    field_name = models.CharField(max_length=60)
    old_value = models.TextField(blank=True, default="")
    new_value = models.TextField(blank=True, default="")
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-changed_at"]
        verbose_name = "Riwayat Perubahan Peserta"
        verbose_name_plural = "Riwayat Perubahan Peserta"


class ReportingPeriod(models.Model):
    class PeriodType(models.TextChoices):
        MONTH = "MONTH", "Bulanan"
        QUARTER = "QUARTER", "Triwulan"
        SEMESTER = "SEMESTER", "Semester"
        YEAR = "YEAR", "Tahun Kalender"
        ACADEMIC_YEAR = "ACADEMIC_YEAR", "Tahun Ajaran"
        CUSTOM = "CUSTOM", "Rentang Kustom"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=32, unique=True)
    period_type = models.CharField(max_length=20, choices=PeriodType.choices, default=PeriodType.YEAR)
    year = models.PositiveSmallIntegerField(db_index=True)
    month = models.PositiveSmallIntegerField(null=True, blank=True)
    quarter = models.PositiveSmallIntegerField(null=True, blank=True)
    semester = models.PositiveSmallIntegerField(null=True, blank=True)
    academic_year = models.CharField(max_length=16, blank=True, default="")
    label = models.CharField(max_length=100)
    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["-start_date"]
        verbose_name = "Periode Pelaporan"
        verbose_name_plural = "Periode Pelaporan"

    def __str__(self) -> str:
        return self.label


class TargetSet(models.Model):
    class Mode(models.TextChoices):
        AGGREGATE = "AGGREGATE", "Target Agregat (Jumlah)"
        INDIVIDUAL = "INDIVIDUAL", "Daftar Sasaran Individu"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="target_sets")
    period = models.ForeignKey(ReportingPeriod, on_delete=models.PROTECT, related_name="target_sets")
    instrument_code = models.CharField(max_length=40, default="MMYS_10_18")
    grade = models.PositiveSmallIntegerField(choices=GRADE_CHOICES, null=True, blank=True)
    mode = models.CharField(max_length=20, choices=Mode.choices, default=Mode.AGGREGATE)
    target_count = models.PositiveIntegerField(null=True, blank=True)
    source_info = models.CharField(max_length=160, blank=True, default="Input Puskesmas")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["school", "period", "instrument_code", "grade"],
                name="uq_target_set_school_period_inst_grade",
            )
        ]
        ordering = ["school__name"]
        verbose_name = "Target Sasaran"
        verbose_name_plural = "Target Sasaran"

    @property
    def effective_target_count(self) -> int:
        if self.mode == self.Mode.INDIVIDUAL:
            return self.members.filter(eligibility_status=TargetMember.Eligibility.ELIGIBLE).count()
        return self.target_count or 0

    def __str__(self) -> str:
        return f"{self.school.name} - {self.period.label} ({self.instrument_code})"


class TargetMember(models.Model):
    class Eligibility(models.TextChoices):
        ELIGIBLE = "ELIGIBLE", "Memenuhi Sasaran"
        INELIGIBLE = "INELIGIBLE", "Tidak Memenuhi"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    target_set = models.ForeignKey(TargetSet, on_delete=models.CASCADE, related_name="members")
    participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="target_memberships")
    grade = models.PositiveSmallIntegerField(choices=GRADE_CHOICES, null=True, blank=True)
    academic_year = models.CharField(max_length=16, default="2026/2027")
    eligibility_status = models.CharField(max_length=20, choices=Eligibility.choices, default=Eligibility.ELIGIBLE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["target_set", "participant"],
                name="uq_target_member_set_participant",
            )
        ]
        verbose_name = "Anggota Sasaran"
        verbose_name_plural = "Anggota Sasaran"


class ScreeningRecord(models.Model):
    """Raw screening encounter structure with explicit consent status (never assumed True)."""

    class Source(models.TextChoices):
        MANUAL = "MANUAL", "Input Manual"
        IMPORT = "IMPORT", "Import Spreadsheet"

    class VerificationStatus(models.TextChoices):
        PENDING = "PENDING", "Menunggu Skoring (S3)"
        VERIFIED = "VERIFIED", "Terverifikasi"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Perlu Verifikasi"

    class ConsentStatus(models.TextChoices):
        UNKNOWN = "UNKNOWN", "Tidak Diketahui"
        PENDING = "PENDING", "Menunggu Persetujuan"
        OBTAINED = "OBTAINED", "Diperoleh"
        DECLINED = "DECLINED", "Menolak"

    class RespondentType(models.TextChoices):
        SELF = "SELF", "Mandiri (Anak/Remaja 10-18 tahun)"
        PARENT_GUARDIAN = "PARENT_GUARDIAN", "Orang Tua / Wali (Perwakilan 7-9 tahun)"
        CAREGIVER = "CAREGIVER", "Pengasuh (Perwakilan 7-9 tahun — sesuai validasi institusi)"
        UNSPECIFIED = "UNSPECIFIED", "Belum Ditentukan / Perlu Verifikasi"

    class ScreeningPurpose(models.TextChoices):
        ANNUAL_ROUTINE = "ANNUAL_ROUTINE", "Skrining Berkala Tahunan (CKG)"
        FOLLOW_UP_RESCREENING = "FOLLOW_UP_RESCREENING", "Skrining Ulang / Evaluasi Tindak Lanjut"
        INDICATED_RESCREENING = "INDICATED_RESCREENING", "Skrining Ulang Atas Indikasi Perubahan Kondisi"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    screening_code = models.CharField(max_length=32, unique=True, db_index=True, editable=False)
    participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="screening_records")
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="screening_records")
    period = models.ForeignKey(ReportingPeriod, on_delete=models.PROTECT, related_name="screening_records")
    screening_date = models.DateField(default=timezone.localdate, db_index=True)
    instrument_code = models.CharField(max_length=40, default="MMYS_10_18", db_index=True)
    instrument_version = models.CharField(max_length=24, default="v1.0")
    raw_responses = models.JSONField(default=dict, blank=True)
    consent_status = models.CharField(
        max_length=20, choices=ConsentStatus.choices, default=ConsentStatus.UNKNOWN, db_index=True
    )
    consent_source = models.CharField(max_length=120, blank=True, default="")
    consent_timestamp = models.DateTimeField(null=True, blank=True)
    consent_recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="recorded_consents"
    )
    respondent_type = models.CharField(
        max_length=24, choices=RespondentType.choices, default=RespondentType.SELF, db_index=True
    )
    respondent_relationship = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Hubungan responden dengan peserta bila diwakili (mis. Ibu, Ayah, Wali, Pengasuh); terpisah dari operator input.",
    )
    screening_purpose = models.CharField(
        max_length=32, choices=ScreeningPurpose.choices, default=ScreeningPurpose.ANNUAL_ROUTINE, db_index=True
    )
    rescreening_reason = models.CharField(max_length=255, blank=True, default="")
    supplemental_indicators_approved = models.BooleanField(
        default=False,
        help_text="Status persetujuan terpisah penggunaan indikator tambahan Q7-Q11 (non-MMYS V.1).",
    )
    bnba_age_range = models.CharField(max_length=16, blank=True, default="")
    age_estimated = models.BooleanField(default=False)
    source = models.CharField(max_length=15, choices=Source.choices, default=Source.MANUAL, db_index=True)
    import_batch_code = models.CharField(max_length=40, blank=True, default="", db_index=True)
    verification_status = models.CharField(
        max_length=20, choices=VerificationStatus.choices, default=VerificationStatus.PENDING, db_index=True
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_screenings"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-screening_date", "-created_at"]
        indexes = [
            models.Index(fields=["school", "screening_date"]),
            models.Index(fields=["participant", "screening_date"]),
        ]
        verbose_name = "Catatan Skrining"
        verbose_name_plural = "Catatan Skrining"

    @property
    def consent_given(self) -> bool:
        return self.consent_status == self.ConsentStatus.OBTAINED

    def save(self, *args, **kwargs):
        if not self.screening_code:
            yr = timezone.localdate().year
            floor = ScreeningRecord.objects.count()
            while True:
                seq = IdSequence.next_value(f"screening_code_{yr}", floor_value=floor)
                candidate = f"SCR-{yr}-{seq:05d}"
                if not ScreeningRecord.objects.filter(screening_code=candidate).exists():
                    self.screening_code = candidate
                    break
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.screening_code} · {self.participant.sijara_id}"
