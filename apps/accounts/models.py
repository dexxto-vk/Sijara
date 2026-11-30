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
