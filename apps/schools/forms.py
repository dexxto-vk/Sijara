"""Forms for managing schools and aliases (Puskesmas staff only)."""
from django import forms

from apps.schools.models import School, SchoolAlias


class SchoolForm(forms.ModelForm):
    class Meta:
        model = School
        fields = ["name", "npsn", "level", "kelurahan", "address", "pic_name"]
        labels = {
            "name": "Nama Sekolah",
            "npsn": "NPSN (opsional)",
            "level": "Jenjang",
            "kelurahan": "Kelurahan",
            "address": "Alamat Sekolah",
            "pic_name": "Penanggung Jawab Sekolah",
        }
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Contoh: SMP A (Fiktif)"}),
            "npsn": forms.TextInput(attrs={"class": "form-control", "placeholder": "Opsional"}),
            "level": forms.Select(attrs={"class": "form-select"}),
            "kelurahan": forms.TextInput(attrs={"class": "form-control", "placeholder": "Contoh: Cipete Selatan"}),
            "address": forms.Textarea(attrs={"class": "form-control", "rows": 2}),
            "pic_name": forms.TextInput(attrs={"class": "form-control"}),
        }


class SchoolAliasForm(forms.ModelForm):
    class Meta:
        model = SchoolAlias
        fields = ["school", "alias_name"]
        labels = {
            "school": "Sekolah Resmi",
            "alias_name": "Variasi Penulisan / Alias",
        }
        widgets = {
            "school": forms.Select(attrs={"class": "form-select"}),
            "alias_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Contoh: ma. manaratul islam"}),
        }
