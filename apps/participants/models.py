"""Models for flexible participants, grade 1-12 enrollments, reporting periods, and screening targets."""
import uuid
from django.db import models
from django.utils import timezone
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
    source_batch_code = models.CharField(max_length=40, blank=True, default="", db_index=True)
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
        return decrypt_nik(self.nik_encrypted) if self.nik_encrypted else ""

    def save(self, *args, **kwargs):
        self.normalized_name = normalize_name(self.full_name)
        if not self.sijara_id:
            seq = Participant.objects.count() + 1
            candidate = f"SIJARA-{seq:05d}"
            while Participant.objects.filter(sijara_id=candidate).exists():
                seq += 1
                candidate = f"SIJARA-{seq:05d}"
            self.sijara_id = candidate
        super().save(*args, **kwargs)

    @property
    def current_enrollment(self):
        return self.enrollments.filter(is_current=True).select_related("school").first()

    def __str__(self) -> str:
        return f"{self.sijara_id} - {self.full_name}"


class Enrollment(models.Model):
    """Historical school and grade (1-12 without subclass) membership for a participant."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    participant = models.ForeignKey(Participant, on_delete=models.CASCADE, related_name="enrollments")
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="enrollments")
    grade = models.PositiveSmallIntegerField(choices=GRADE_CHOICES, null=True, blank=True, db_index=True)
    school_year = models.CharField(max_length=16, default="2026/2027")
    valid_from = models.DateField(default=timezone.localdate)
    valid_to = models.DateField(null=True, blank=True)
    is_current = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_current", "-valid_from"]
        verbose_name = "Riwayat Sekolah & Kelas"
        verbose_name_plural = "Riwayat Sekolah & Kelas"

    def __str__(self) -> str:
        grade_txt = f"Kelas {self.grade}" if self.grade else "Kelas -"
        return f"{self.participant.sijara_id} @ {self.school.name} ({grade_txt})"


class ReportingPeriod(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=24, unique=True)
    year = models.PositiveSmallIntegerField(db_index=True)
    month = models.PositiveSmallIntegerField(null=True, blank=True)
    label = models.CharField(max_length=80)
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
    mode = models.CharField(max_length=20, choices=Mode.choices, default=Mode.AGGREGATE)
    target_count = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["school", "period", "instrument_code"],
                name="uq_target_set_school_period_instrument",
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
