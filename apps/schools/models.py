"""Master School, SchoolAlias, and SchoolMembership models."""
import re
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


def normalize_school_name(raw_name: str) -> str:
    """Normalize school names by lowercasing and removing punctuation/extra spaces."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (raw_name or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


class School(models.Model):
    class Level(models.TextChoices):
        SD = "SD", "SD / Sederajat"
        SMP = "SMP", "SMP / Sederajat"
        SMA = "SMA", "SMA / Sederajat"
        SMK = "SMK", "SMK / Sederajat"
        MA = "MA", "MA / Sederajat"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    npsn = models.CharField(max_length=16, unique=True, null=True, blank=True)
    name = models.CharField(max_length=180, unique=True)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.SMP)
    address = models.TextField(blank=True, default="")
    kelurahan = models.CharField(max_length=100, blank=True, default="")
    kecamatan = models.CharField(max_length=100, blank=True, default="Cilandak")
    pic_name = models.CharField(max_length=120, blank=True, default="")
    contact_info = models.CharField(max_length=120, blank=True, default="")
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Sekolah"
        verbose_name_plural = "Sekolah"

    def default_bnba_age_range(self) -> str:
        """Fallback BNBA depression prevalence age range when DOB is missing/zero."""
        return "7-14" if self.level in {self.Level.SD, self.Level.SMP} else "15-18"

    def __str__(self) -> str:
        return f"{self.name} ({self.get_level_display()})"


class SchoolAlias(models.Model):
    """Maps inconsistent spreadsheet spellings to a single canonical School."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="aliases")
    alias_name = models.CharField(max_length=180)
    normalized_alias = models.CharField(max_length=180, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["alias_name"]
        verbose_name = "Alias Nama Sekolah"
        verbose_name_plural = "Alias Nama Sekolah"

    def save(self, *args, **kwargs):
        self.normalized_alias = normalize_school_name(self.alias_name)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.alias_name} -> {self.school.name}"


class SchoolMembership(models.Model):
    """Links one or more teacher accounts to an assigned school with active period history."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="school_memberships",
    )
    school = models.ForeignKey(
        School,
        on_delete=models.PROTECT,
        related_name="memberships",
    )
    active_from = models.DateField(default=timezone.localdate)
    active_to = models.DateField(null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_memberships",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "school", "active_from"],
                name="uq_school_membership_user_school_start",
            )
        ]
        ordering = ["-active_from"]
        verbose_name = "Penugasan Guru Sekolah"
        verbose_name_plural = "Penugasan Guru Sekolah"

    def is_currently_active(self) -> bool:
        today = timezone.localdate()
        return self.active_from <= today and (self.active_to is None or self.active_to >= today)

    def __str__(self) -> str:
        return f"{self.user.email} @ {self.school.name}"
