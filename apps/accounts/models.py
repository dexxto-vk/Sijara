"""Custom UUID User model with phone, institution, assigned_school, role, and approval/active status."""
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    def create_user(self, email: str, password: str | None = None, **extra_fields):
        if not email:
            raise ValueError("Email wajib diisi.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault("role", User.Role.ADMIN)
        extra_fields.setdefault("approval_status", User.ApprovalStatus.APPROVED)
        extra_fields.setdefault("institution", "Puskesmas Kecamatan Cilandak")
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("verified_at", timezone.now())
        return self.create_user(email=email, password=password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Administrator"
        PJ_KESWA = "PJ_KESWA", "PJ Kesehatan Jiwa"
        NAKES = "NAKES", "Tenaga Kesehatan (Nakes)"
        GURU = "GURU", "Guru"

    class ApprovalStatus(models.TextChoices):
        PENDING = "PENDING", "Menunggu Persetujuan"
        APPROVED = "APPROVED", "Disetujui"
        REJECTED = "REJECTED", "Ditolak"
        INACTIVE = "INACTIVE", "Nonaktif"

    PUBLIC_REGISTRATION_ROLES = (
        (Role.NAKES, "Tenaga Kesehatan (Nakes)"),
        (Role.PJ_KESWA, "PJ Kesehatan Jiwa"),
        (Role.GURU, "Guru"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True, db_index=True)
    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=30, blank=True, default="")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.NAKES, db_index=True)
    approval_status = models.CharField(
        max_length=20,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
        db_index=True,
    )
    institution = models.CharField(max_length=180, blank=True, default="")
    requested_unit = models.CharField(max_length=180, blank=True, default="")
    assigned_school = models.ForeignKey(
        "schools.School",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_teachers",
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    verified_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verified_users",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    session_version = models.PositiveIntegerField(default=1)
    mfa_session_invalidated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Pengguna"
        verbose_name_plural = "Pengguna"

    @property
    def is_approved(self) -> bool:
        return self.is_active and self.approval_status == self.ApprovalStatus.APPROVED

    @property
    def is_admin_role(self) -> bool:
        return self.is_approved and self.role == self.Role.ADMIN

    @property
    def is_puskesmas_staff(self) -> bool:
        return self.is_approved and self.role in {
            self.Role.ADMIN,
            self.Role.PJ_KESWA,
            self.Role.NAKES,
        }

    @property
    def is_guru_role(self) -> bool:
        return self.is_approved and self.role == self.Role.GURU

    def __str__(self) -> str:
        return f"{self.full_name} ({self.get_role_display()})"


class MFADevice(models.Model):
    """Encrypted RFC 6238 TOTP device for privileged accounts (ADMIN & PJ_KESWA)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="mfa_device")
    secret_encrypted = models.TextField()
    key_id = models.CharField(max_length=32, default="mk1")
    pending_secret_encrypted = models.TextField(blank=True, default="")
    pending_key_id = models.CharField(max_length=32, blank=True, default="")
    pending_created_at = models.DateTimeField(null=True, blank=True)
    is_confirmed = models.BooleanField(default=False, db_index=True)
    enrolled_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_used_timestep = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Perangkat MFA"
        verbose_name_plural = "Perangkat MFA"

    def __str__(self) -> str:
        status = "Aktif" if self.is_confirmed else "Belum Dikonfirmasi"
        return f"MFA {self.user.email} ({status})"


class MFARecoveryCode(models.Model):
    """Single-use one-way hashed recovery codes for privileged MFA accounts."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="mfa_recovery_codes")
    code_hash = models.CharField(max_length=255)
    used_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["user", "used_at"])]
        verbose_name = "Kode Pemulihan MFA"
        verbose_name_plural = "Kode Pemulihan MFA"
