"""Forms for manual participant entry/edit, school transfer, targets, periods, and screening encounters (dd/mm/yyyy)."""
from django import forms
from django.utils import timezone

from apps.participants.models import (
    GRADE_CHOICES,
    Participant,
    ReportingPeriod,
    ScreeningRecord,
    TargetSet,
)
from apps.participants.normalizers import normalize_nik
from apps.schools.models import School

DATE_WIDGET_ATTRS = {"class": "form-control", "placeholder": "dd/mm/yyyy"}
DATE_INPUT_FMTS = ["%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"]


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
        label="Tanggal Lahir (dd/mm/yyyy, opsional)",
        required=False,
        input_formats=DATE_INPUT_FMTS,
        widget=forms.DateInput(format="%d/%m/%Y", attrs=DATE_WIDGET_ATTRS),
    )
    age_years = forms.IntegerField(
        label="Usia (jika tanggal lahir kosong)",
        required=False,
        min_value=5,
        max_value=25,
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Opsional"}),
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
    kelurahan = forms.CharField(
        label="Kelurahan (opsional)", required=False, max_length=100, widget=forms.TextInput(attrs={"class": "form-control"})
    )
    kecamatan = forms.CharField(
        label="Kecamatan (opsional)", required=False, max_length=100, widget=forms.TextInput(attrs={"class": "form-control"})
    )
    phone = forms.CharField(
        label="Kontak / No. HP (opsional)", required=False, max_length=30, widget=forms.TextInput(attrs={"class": "form-control"})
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


class ParticipantEditForm(forms.Form):
    full_name = forms.CharField(label="Nama Lengkap", max_length=180, widget=forms.TextInput(attrs={"class": "form-control"}))
    nik_plain = forms.CharField(
        label="Lengkapi / Perbarui NIK (16 digit, opsional)",
        required=False,
        max_length=16,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Biarkan kosong jika tidak diubah"}),
    )
    nisn = forms.CharField(label="NISN (opsional)", required=False, max_length=20, widget=forms.TextInput(attrs={"class": "form-control"}))
    dob = forms.DateField(
        label="Tanggal Lahir (dd/mm/yyyy)",
        required=False,
        input_formats=DATE_INPUT_FMTS,
        widget=forms.DateInput(format="%d/%m/%Y", attrs=DATE_WIDGET_ATTRS),
    )
    age_years = forms.IntegerField(label="Usia (tahun)", required=False, min_value=5, max_value=25, widget=forms.NumberInput(attrs={"class": "form-control"}))
    sex = forms.ChoiceField(
        label="Jenis Kelamin",
        choices=[("", "Belum diketahui")] + list(Participant.Sex.choices),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    address_text = forms.CharField(label="Alamat Domisili", required=False, widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}))
    kelurahan = forms.CharField(label="Kelurahan", required=False, max_length=100, widget=forms.TextInput(attrs={"class": "form-control"}))
    kecamatan = forms.CharField(label="Kecamatan", required=False, max_length=100, widget=forms.TextInput(attrs={"class": "form-control"}))
    phone = forms.CharField(label="Kontak", required=False, max_length=30, widget=forms.TextInput(attrs={"class": "form-control"}))

    def clean_nik_plain(self):
        raw = self.cleaned_data.get("nik_plain")
        if not (raw or "").strip():
            return None
        nik, err = normalize_nik(raw)
        if err:
            raise forms.ValidationError(err)
        return nik


class SchoolTransferForm(forms.Form):
    new_school = forms.ModelChoiceField(
        label="Sekolah Baru", queryset=School.objects.filter(active=True), widget=forms.Select(attrs={"class": "form-select"})
    )
    grade = forms.TypedChoiceField(
        label="Kelas Baru",
        choices=[("", "Pilih kelas...")] + GRADE_CHOICES,
        coerce=int,
        required=False,
        empty_value=None,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    school_year = forms.CharField(label="Tahun Ajaran", initial="2026/2027", max_length=16, widget=forms.TextInput(attrs={"class": "form-control"}))
    effective_date = forms.DateField(
        label="Tanggal Pindah (dd/mm/yyyy)",
        initial=timezone.localdate,
        input_formats=DATE_INPUT_FMTS,
        widget=forms.DateInput(format="%d/%m/%Y", attrs=DATE_WIDGET_ATTRS),
    )


class ScreeningRecordForm(forms.Form):
    period = forms.ModelChoiceField(
        label="Periode Pelaporan", queryset=ReportingPeriod.objects.filter(is_active=True), widget=forms.Select(attrs={"class": "form-select"})
    )
    screening_date = forms.DateField(
        label="Tanggal Skrining (dd/mm/yyyy)",
        initial=timezone.localdate,
        input_formats=DATE_INPUT_FMTS,
        widget=forms.DateInput(format="%d/%m/%Y", attrs=DATE_WIDGET_ATTRS),
    )
    instrument_code = forms.ChoiceField(
        label="Instrumen",
        choices=[
            ("MMYS_10_18", "MMYS V.1 (Usia 7-18 tahun — 7-9 diwakili, 10-18 mandiri)"),
            ("ASSIST", "ASSIST (Skrining Tambahan NAPZA — Belum Diaktifkan)"),
            ("SDQ", "SDQ (Skrining Tambahan — Belum Diaktifkan)"),
            ("PHQ_4", "PHQ-4"),
            ("SRQ_20", "SRQ-20"),
            ("EPDS", "EPDS"),
        ],
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    consent_status = forms.ChoiceField(
        label="Status Informed Consent",
        choices=ScreeningRecord.ConsentStatus.choices,
        initial=ScreeningRecord.ConsentStatus.PENDING,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    consent_source = forms.CharField(
        label="Sumber Persetujuan (opsional)",
        required=False,
        initial="Formulir Input Manual",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    respondent_type = forms.ChoiceField(
        label="Jenis Responden Pengisi Kuesioner",
        choices=ScreeningRecord.RespondentType.choices,
        initial=ScreeningRecord.RespondentType.SELF,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    respondent_relationship = forms.CharField(
        label="Hubungan Responden (bila diwakili orang tua/wali/pengasuh)",
        required=False,
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Contoh: Ibu Kandung / Ayah / Wali"}),
    )
    screening_purpose = forms.ChoiceField(
        label="Tujuan Skrining",
        choices=ScreeningRecord.ScreeningPurpose.choices,
        initial=ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    rescreening_reason = forms.CharField(
        label="Alasan Skrining Ulang (jika skrining ulang)",
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Contoh: Evaluasi 1 bulan pasca konseling"}),
    )
    notes = forms.CharField(
        label="Catatan Respons Mentah (Skoring otomatis aktif pada S3)",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )


class TargetSetForm(forms.ModelForm):
    class Meta:
        model = TargetSet
        fields = ["school", "period", "instrument_code", "grade", "mode", "target_count", "source_info"]
        labels = {
            "school": "Sekolah",
            "period": "Periode",
            "instrument_code": "Instrumen",
            "grade": "Kelas (opsional)",
            "mode": "Mode Sasaran",
            "target_count": "Jumlah Sasaran Agregat",
            "source_info": "Sumber Data Sasaran",
        }
        widgets = {
            "school": forms.Select(attrs={"class": "form-select"}),
            "period": forms.Select(attrs={"class": "form-select"}),
            "instrument_code": forms.Select(
                choices=[("MMYS_10_18", "MMYS 10-18 tahun"), ("PHQ_4", "PHQ-4 (Dewasa)"), ("SRQ_20", "SRQ-20 (Dewasa)"), ("EPDS", "EPDS")],
                attrs={"class": "form-select"},
            ),
            "grade": forms.Select(choices=[("", "Semua kelas")] + GRADE_CHOICES, attrs={"class": "form-select"}),
            "mode": forms.Select(attrs={"class": "form-select"}),
            "target_count": forms.NumberInput(attrs={"class": "form-control", "min": 0}),
            "source_info": forms.TextInput(attrs={"class": "form-control"}),
        }


class IndividualTargetForm(forms.Form):
    target_set = forms.ModelChoiceField(
        label="Target Sekolah / Periode",
        queryset=TargetSet.objects.filter(mode=TargetSet.Mode.INDIVIDUAL).select_related("school", "period"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    participant = forms.ModelChoiceField(
        label="Peserta",
        queryset=Participant.objects.all(),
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
    academic_year = forms.CharField(label="Tahun Ajaran", initial="2026/2027", max_length=16, widget=forms.TextInput(attrs={"class": "form-control"}))


class ReportingPeriodForm(forms.ModelForm):
    start_date = forms.DateField(label="Tanggal Mulai (dd/mm/yyyy)", input_formats=DATE_INPUT_FMTS, widget=forms.DateInput(format="%d/%m/%Y", attrs=DATE_WIDGET_ATTRS))
    end_date = forms.DateField(label="Tanggal Selesai (dd/mm/yyyy)", input_formats=DATE_INPUT_FMTS, widget=forms.DateInput(format="%d/%m/%Y", attrs=DATE_WIDGET_ATTRS))

    class Meta:
        model = ReportingPeriod
        fields = ["code", "period_type", "year", "month", "quarter", "semester", "academic_year", "label", "start_date", "end_date"]
        labels = {
            "code": "Kode Periode",
            "period_type": "Tipe Periode",
            "year": "Tahun Kalender",
            "month": "Bulan (1-12, opsional)",
            "quarter": "Triwulan (1-4, opsional)",
            "semester": "Semester (1-2, opsional)",
            "academic_year": "Tahun Ajaran (opsional)",
            "label": "Label Tampilan",
        }
        widgets = {
            "code": forms.TextInput(attrs={"class": "form-control", "placeholder": "2026-11"}),
            "period_type": forms.Select(attrs={"class": "form-select"}),
            "year": forms.NumberInput(attrs={"class": "form-control", "value": 2026}),
            "month": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 12}),
            "quarter": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 4}),
            "semester": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 2}),
            "academic_year": forms.TextInput(attrs={"class": "form-control", "placeholder": "2026/2027"}),
            "label": forms.TextInput(attrs={"class": "form-control", "placeholder": "November 2026"}),
        }
