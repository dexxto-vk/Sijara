"""Column synonym auto-mapping and O(1) preloaded School/Alias/NPSN resolution."""
import difflib

from apps.schools.models import School, SchoolAlias, normalize_school_name

COLUMN_SYNONYMS = {
    "sijara_id": ["id sijara", "sijara_id", "sijara id", "participant id"],
    "full_name": ["nama", "nama lengkap", "nama peserta", "nama siswa", "nama pasien", "full name", "full_name", "d"],
    "nik": ["nik", "nomor induk kependudukan", "nomor identitas", "no ktp", "e"],
    "nisn": ["nisn", "nomor induk siswa"],
    "dob": ["tanggal lahir", "tgl lahir", "dob", "f"],
    "age_years": ["usia", "umur", "age"],
    "sex": ["jenis kelamin", "jk", "gender", "sex"],
    "school_name": ["sekolah", "nama sekolah", "asal sekolah", "school", "h"],
    "npsn": ["npsn"],
    "school_level": ["jenjang", "jenjang pendidikan", "tingkat sekolah", "level"],
    "pic_name": ["pic", "penanggung jawab", "kontak sekolah"],
    "contact_info": ["kontak", "telepon sekolah"],
    "grade": ["kelas", "grade", "tingkat", "v"],
    "address_text": ["alamat", "alamat domisili", "domisili", "g"],
    "kelurahan": ["kelurahan", "desa", "nama desa kelurahan"],
    "kecamatan": ["kecamatan", "nama kecamatan"],
    "phone": ["no hp", "no wa", "telepon", "phone", "k"],
    "screening_date": ["tanggal skrining", "tanggal pemeriksaan", "tgl skrining", "timestamp", "c"],
    "consent": ["consent", "informed consent", "persetujuan", "bersedia", "b"],
    "respondent_type": ["jenis responden", "respondent_type", "responden", "pengisi kuesioner"],
    "respondent_relationship": ["hubungan responden", "respondent_relationship", "hubungan wali"],
    "screening_purpose": ["tujuan skrining", "screening_purpose", "jenis skrining"],
    "rescreening_reason": ["alasan skrining ulang", "rescreening_reason", "alasan pengulangan"],
    "q1": ["q1", "pertanyaan 1", "jawaban pertanyaan 1", "l"],
    "q2": ["q2", "pertanyaan 2", "m"],
    "q3": ["q3", "pertanyaan 3", "n"],
    "q4": ["q4", "pertanyaan 4", "o"],
    "q5": ["q5", "pertanyaan 5", "p"],
    "q6": ["q6", "pertanyaan 6", "q"],
    "q7": ["q7", "pertanyaan 7", "narkoba", "zat", "r"],
    "q8": ["q8", "pertanyaan 8", "ide bunuh diri", "s"],
    "q9": ["q9", "pertanyaan 9", "percobaan", "t"],
    "q10": ["q10", "pertanyaan 10", "menyakiti diri", "u"],
    "q11": ["q11", "pertanyaan 11", "halusinasi", "x"],
    "target_count": ["jumlah sasaran", "sasaran", "target", "target_count"],
}

KNOWN_NON_QUESTION_TARGETS = {
    "sijara_id", "full_name", "nik", "nisn", "dob", "age_years", "sex",
    "school_name", "npsn", "school_level", "pic_name", "contact_info",
    "grade", "address_text", "kelurahan", "kecamatan", "phone",
    "screening_date", "consent", "respondent_type", "respondent_relationship",
    "screening_purpose", "rescreening_reason", "target_count",
}


def suggest_column_mapping(headers: list[str]) -> tuple[dict[str, str], dict[str, int]]:
    mapping = {}
    confidence = {}
    lower_headers = {h.lower().strip(): h for h in headers}

    for target, aliases in COLUMN_SYNONYMS.items():
        matched_col = None
        score = 0
        for alias in aliases:
            if alias in lower_headers:
                matched_col = lower_headers[alias]
                score = 100
                break
        if not matched_col:
            long_aliases = [a for a in aliases if len(a) > 2]
            best_ratio = 0.0
            for h_low, h_orig in lower_headers.items():
                if len(h_low) <= 2:
                    continue
                for alias in long_aliases:
                    ratio = difflib.SequenceMatcher(None, h_low, alias).ratio()
                    if ratio > best_ratio:
                        best_ratio = ratio
                        matched_col = h_orig
            if best_ratio >= 0.72:
                score = int(round(best_ratio * 100))
            else:
                matched_col = None
        if matched_col:
            mapping[target] = matched_col
            confidence[target] = score
    return mapping, confidence


class SchoolLookup:
    """In-memory preloaded school index (2 SQL queries total per batch, O(1) lookup per row)."""

    def __init__(self) -> None:
        self.by_id: dict[str, School] = {}
        self.by_npsn: dict[str, School] = {}
        self.by_alias: dict[str, School] = {}
        self.by_norm_name: dict[str, School] = {}

        for school in School.objects.all():
            self.by_id[str(school.id)] = school
            if school.npsn:
                self.by_npsn[school.npsn.strip()] = school
            if school.active:
                norm = normalize_school_name(school.name)
                if norm and norm not in self.by_norm_name:
                    self.by_norm_name[norm] = school

        for alias in SchoolAlias.objects.select_related("school").all():
            if alias.normalized_alias and alias.normalized_alias not in self.by_alias:
                self.by_alias[alias.normalized_alias] = alias.school

    def resolve(self, raw_school: str, npsn: str | None = None) -> School | None:
        if npsn:
            hit = self.by_npsn.get(npsn.strip())
            if hit is not None:
                return hit
        norm = normalize_school_name(raw_school)
        if not norm:
            return None
        hit = self.by_alias.get(norm)
        if hit is not None:
            return hit
        return self.by_norm_name.get(norm)


def resolve_school_by_name(raw_school: str, npsn: str | None = None) -> School | None:
    if npsn:
        by_npsn = School.objects.filter(npsn=npsn.strip()).first()
        if by_npsn:
            return by_npsn
    norm = normalize_school_name(raw_school)
    if not norm:
        return None
    alias = SchoolAlias.objects.filter(normalized_alias=norm).select_related("school").first()
    if alias:
        return alias.school
    for school in School.objects.filter(active=True):
        if normalize_school_name(school.name) == norm:
            return school
    return None
