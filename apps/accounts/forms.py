"""Authentication and dynamic self-registration forms (P01)."""
from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password

from apps.accounts.models import User
from apps.schools.models import School


class LoginForm(forms.Form):
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "nama@institusi.id", "autocomplete": "email"}),
    )
    password = forms.CharField(
        label="Kata Sandi",
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Masukkan kata sandi", "autocomplete": "current-password"}),
    )

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        self.is_pending_user = False
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        email = (cleaned.get("email") or "").lower().strip()
        password = cleaned.get("password")
        if email and password:
            user = authenticate(self.request, username=email, password=password)
            if user is None:
                # Check if user exists with valid password but is inactive (deactivated)
                existing = User.objects.filter(email=email).first()
                if existing and existing.check_password(password) and (
                    not existing.is_active or existing.approval_status == User.ApprovalStatus.INACTIVE
                ):
                    raise forms.ValidationError("Akun Anda berstatus nonaktif. Hubungi Administrator.")
                raise forms.ValidationError("Email atau kata sandi tidak sesuai.")
            if user.approval_status == User.ApprovalStatus.PENDING:
                self.is_pending_user = True
                raise forms.ValidationError("Akun Anda masih menunggu persetujuan Administrator.")
            if user.approval_status == User.ApprovalStatus.REJECTED:
                raise forms.ValidationError("Pendaftaran akun Anda ditolak oleh Administrator.")
            if user.approval_status == User.ApprovalStatus.INACTIVE or not user.is_active:
                raise forms.ValidationError("Akun Anda berstatus nonaktif. Hubungi Administrator.")
            self.user_cache = user
        return cleaned

    def get_user(self):
        return self.user_cache


class PublicRegistrationForm(forms.Form):
    full_name = forms.CharField(
        label="Nama Lengkap",
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Nama petugas atau guru"}),
    )
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "nama@institusi.id"}),
    )
    phone = forms.CharField(
        label="Nomor Telepon",
        max_length=30,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "08xxxxxxxxxx"}),
    )
    role = forms.ChoiceField(
        label="Jenis Pengguna",
        choices=User.PUBLIC_REGISTRATION_ROLES,
        widget=forms.Select(attrs={"class": "form-select", "id": "id_role_select"}),
    )
    institution = forms.CharField(
        label="Institusi Kesehatan",
        max_length=180,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Contoh: Puskesmas Kecamatan Cilandak"}),
    )
    assigned_school = forms.ModelChoiceField(
        label="Nama Sekolah (khusus Guru)",
        queryset=School.objects.filter(active=True),
        required=False,
        empty_label="Pilih sekolah...",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    password1 = forms.CharField(
        label="Kata Sandi",
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Minimal 8 karakter"}),
    )
    password2 = forms.CharField(
        label="Konfirmasi Kata Sandi",
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Ulangi kata sandi"}),
    )

    def clean_email(self):
        email = self.cleaned_data["email"].lower().strip()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("Email sudah terdaftar.")
        return email

    def clean_role(self):
        role = self.cleaned_data["role"]
        if role == User.Role.ADMIN:
            raise forms.ValidationError("Peran Administrator tidak tersedia untuk pendaftaran publik.")
        return role

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        if role == User.Role.GURU:
            if not cleaned.get("assigned_school") and not cleaned.get("institution"):
                self.add_error("assigned_school", "Pilih sekolah penugasan atau isi nama sekolah Anda.")
        elif role in {User.Role.NAKES, User.Role.PJ_KESWA}:
            if not (cleaned.get("institution") or "").strip():
                self.add_error("institution", "Institusi kesehatan wajib diisi untuk Nakes / PJ Keswa.")

        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Konfirmasi kata sandi tidak cocok.")
        if p1:
            validate_password(p1)
        return cleaned
