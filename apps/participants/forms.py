"""Forms for manual participant entry (flexible NIK + grade 1-12 dropdown) and target sets."""
from django import forms
from apps.participants.models import GRADE_CHOICES, Participant, ReportingPeriod, TargetSet
from apps.participants.normalizers import normalize_nik
from apps.schools.models import School


class ParticipantCreateForm(forms.Form):
    full_name = forms.CharField(
        label="Nama Lengkap",
        max_length=180,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Nama siswa"}),
    )
    school = forms.ModelChoiceField(
        label="Sekolah",
        queryset=School.objects.filter(active=True),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    grade = forms.TypedChoiceField(
        label="Kelas",
        choices=[("", "Pilih kelas...")] + GRADE_CHOICES,
        coerce=int,
        required=False,
        empty_value=None,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    nik_status = forms.ChoiceField(
        label="Status NIK",
        choices=Participant.NikStatus.choices,
        initial=Participant.NikStatus.TIDAK_ADA,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    nik_plain = forms.CharField(
        label="NIK (16 digit, isi jika ada)",
        required=False,
        max_length=16,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Kosongkan jika tidak ada"}),
    )
    nisn = forms.CharField(
        label="NISN (opsional)",
        required=False,
        max_length=20,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    dob = forms.DateField(
        label="Tanggal Lahir (opsional)",
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    sex = forms.ChoiceField(
        label="Jenis Kelamin",
        choices=[("", "Belum diketahui")] + list(Participant.Sex.choices),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    address_text = forms.CharField(
        label="Alamat Domisili (teks bebas)",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "Jalan / RT / RW seadanya"}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("nik_status") == Participant.NikStatus.ADA:
            nik, err = normalize_nik(cleaned.get("nik_plain"))
            if err or not nik:
                self.add_error("nik_plain", err or "NIK wajib 16 digit jika status NIK adalah Ada.")
            else:
                cleaned["nik_plain"] = nik
        else:
            cleaned["nik_plain"] = None
        return cleaned


class TargetSetForm(forms.ModelForm):
    class Meta:
        model = TargetSet
        fields = ["school", "period", "instrument_code", "mode", "target_count"]
        labels = {
            "school": "Sekolah",
            "period": "Periode",
            "instrument_code": "Instrumen",
            "mode": "Mode Sasaran",
            "target_count": "Jumlah Sasaran Agregat",
        }
        widgets = {
            "school": forms.Select(attrs={"class": "form-select"}),
            "period": forms.Select(attrs={"class": "form-select"}),
            "instrument_code": forms.Select(
                choices=[("MMYS_10_18", "MMYS 10-18 tahun"), ("PHQ_4", "PHQ-4 (Dewasa)"), ("SRQ_20", "SRQ-20 (Dewasa)"), ("EPDS", "EPDS")],
                attrs={"class": "form-select"},
            ),
            "mode": forms.Select(attrs={"class": "form-select"}),
            "target_count": forms.NumberInput(attrs={"class": "form-control", "min": 0}),
        }
