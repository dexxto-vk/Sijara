"""Declarative MMYS V.1 (Kemenkes RI 2026) reference configuration, separate SIJARA supplemental Q7-Q11 safety indicators, and validation vectors."""

# Official clinical reference metadata (Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja, Kemenkes RI 2026)
MMYS_V1_REFERENCE_META = {
    "instrument_name": "Mini MINDHEAR Youth Scale Version 1 (MMYS V.1)",
    "title": "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja",
    "publisher": "Kementerian Kesehatan Republik Indonesia",
    "directorate": "Direktorat Pelayanan Kesehatan Kelompok Rentan",
    "city": "Jakarta",
    "year": 2026,
    "catalogue_url": "https://repository.kemkes.go.id/book/1545",
    "pdf_sha256": "48eb99044c8f93e77df891030e3b8eba51f3bbfb0fc15ebd5a8d7bdc360208cf",
    "printed_pages_instrument": [11, 12],
    "pdf_pages_instrument": [15, 16],
    "recall_period": "14 hari terakhir (2 minggu terakhir)",
    "age_range": {"min": 7, "max": 18, "proxy_min": 7, "proxy_max": 9, "self_min": 10, "self_max": 18},
    "filling_instructions": (
        "Pilihlah salah satu jawaban untuk setiap pertanyaan sesuai dengan perasaan yang paling "
        "menggambarkan kondisi anda (10 - 18 tahun) atau anak (7 - 9 tahun) dalam 2 minggu terakhir. "
        "Berikanlah tanda centang (✓) atau silang (x) pada pilihan jawaban."
    ),
    "caregiver_governance_note": (
        "Halaman cetak 11 menyatakan kuesioner diisi orang tua/wali untuk anak usia 7-9 tahun, "
        "sedangkan diagram alur halaman cetak 7-8 juga menyebut pengasuh; kewenangan pengasuh "
        "memerlukan validasi kebijakan institusi Puskesmas."
    ),
}

# Strict 5-stage clinical governance separation (automated test pass != clinical approval)
CLINICAL_GOVERNANCE_STAGES = (
    "REFERENCE_AVAILABLE",
    "TECHNICALLY_VALIDATED",
    "CLINICAL_REVIEW_PENDING",
    "CLINICALLY_APPROVED",
    "PRODUCTION_ACTIVATED",
)

# Official 6 core MMYS V.1 questions (verbatim from printed page 11 / PDF page 15)
MMYS_V1_CORE_QUESTIONS = [
    {
        "code": "q1",
        "domain": "anxiety",
        "scale": "Skala A",
        "instrument_group": "MMYS_V1_CORE",
        "is_official_mmys_v1": True,
        "reference_page": "Hal. cetak 11 (PDF 15)",
        "label": (
            "Dalam 2 minggu terakhir, Saya sering merasa khawatir atau tidak tenang, tegang, "
            "deg-degan dan gelisah terutama terhadap hal-hal negatif atau yang belum tentu terjadi"
        ),
    },
    {
        "code": "q2",
        "domain": "anxiety",
        "scale": "Skala A",
        "instrument_group": "MMYS_V1_CORE",
        "is_official_mmys_v1": True,
        "reference_page": "Hal. cetak 11 (PDF 15)",
        "label": (
            "Dalam 2 minggu terakhir, Saya berpikir berlebihan dan tidak bisa mengendalikan diri, "
            "terutama terhadap hal-hal negatif atau yang belum tentu terjadi"
        ),
    },
    {
        "code": "q3",
        "domain": "anxiety",
        "scale": "Skala A",
        "instrument_group": "MMYS_V1_CORE",
        "is_official_mmys_v1": True,
        "reference_page": "Hal. cetak 11 (PDF 15)",
        "label": (
            "Dalam 2 minggu terakhir, Saya sulit tidur dan berkonsentrasi terutama saat memikirkan "
            "hal-hal negatif yang belum tentu terjadi"
        ),
    },
    {
        "code": "q4",
        "domain": "depression",
        "scale": "Skala B",
        "instrument_group": "MMYS_V1_CORE",
        "is_official_mmys_v1": True,
        "reference_page": "Hal. cetak 11 (PDF 15)",
        "label": (
            "Dalam 2 minggu terakhir, Saya sering merasa sedih atau tertekan padahal tidak ada penyebab yang jelas"
        ),
    },
    {
        "code": "q5",
        "domain": "depression",
        "scale": "Skala B",
        "instrument_group": "MMYS_V1_CORE",
        "is_official_mmys_v1": True,
        "reference_page": "Hal. cetak 11 (PDF 15)",
        "label": (
            "Dalam 2 minggu terakhir, Saya tidak tertarik lagi dengan kegiatan atau hal-hal yang biasanya saya suka"
        ),
    },
    {
        "code": "q6",
        "domain": "depression",
        "scale": "Skala B",
        "instrument_group": "MMYS_V1_CORE",
        "is_official_mmys_v1": True,
        "reference_page": "Hal. cetak 11 (PDF 15)",
        "label": (
            "Dalam 2 minggu terakhir, Saya merasa sering capek, sulit tidur, dan sulit fokus saat belajar atau melakukan kegiatan"
        ),
    },
]

# Separate local supplemental safety indicators (Q7-Q11) — NOT part of the 6 official MMYS V.1 questions
SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS = [
    {
        "code": "q7",
        "domain": "risk",
        "scale": "Indikator Tambahan Lokal (Non-MMYS)",
        "instrument_group": "SIJARA_LOCAL_SUPPLEMENTAL",
        "is_official_mmys_v1": False,
        "requires_separate_clinical_approval": True,
        "reference_source": "Protokol Lokal Puskesmas Kecamatan Cilandak (bukan bagian 6 item resmi MMYS V.1; lihat skrining tambahan ASSIST hal. 14)",
        "label": "Q7 (Indikator Tambahan): Indikator penggunaan zat/narkoba",
    },
    {
        "code": "q8",
        "domain": "risk",
        "scale": "Indikator Tambahan Lokal (Non-MMYS)",
        "instrument_group": "SIJARA_LOCAL_SUPPLEMENTAL",
        "is_official_mmys_v1": False,
        "requires_separate_clinical_approval": True,
        "reference_source": "Protokol Keselamatan Lokal Puskesmas Kecamatan Cilandak (bukan bagian 6 item resmi MMYS V.1; selaras kewaspadaan kegawatdaruratan hal. 26)",
        "label": "Q8 (Indikator Tambahan): Indikator ide bunuh diri",
    },
    {
        "code": "q9",
        "domain": "risk",
        "scale": "Indikator Tambahan Lokal (Non-MMYS)",
        "instrument_group": "SIJARA_LOCAL_SUPPLEMENTAL",
        "is_official_mmys_v1": False,
        "requires_separate_clinical_approval": True,
        "reference_source": "Protokol Keselamatan Lokal Puskesmas Kecamatan Cilandak (bukan bagian 6 item resmi MMYS V.1; selaras kewaspadaan kegawatdaruratan hal. 26)",
        "label": "Q9 (Indikator Tambahan): Indikator percobaan bunuh diri",
    },
    {
        "code": "q10",
        "domain": "risk",
        "scale": "Indikator Tambahan Lokal (Non-MMYS)",
        "instrument_group": "SIJARA_LOCAL_SUPPLEMENTAL",
        "is_official_mmys_v1": False,
        "requires_separate_clinical_approval": True,
        "reference_source": "Protokol Keselamatan Lokal Puskesmas Kecamatan Cilandak (bukan bagian 6 item resmi MMYS V.1; selaras kewaspadaan self-harm hal. 26)",
        "label": "Q10 (Indikator Tambahan): Indikator menyakiti diri sendiri",
    },
    {
        "code": "q11",
        "domain": "risk",
        "scale": "Indikator Tambahan Lokal (Non-MMYS)",
        "instrument_group": "SIJARA_LOCAL_SUPPLEMENTAL",
        "is_official_mmys_v1": False,
        "requires_separate_clinical_approval": True,
        "reference_source": "Protokol Keselamatan Lokal Puskesmas Kecamatan Cilandak (bukan bagian 6 item resmi MMYS V.1; selaras tanda psikosis/halusinasi hal. 26)",
        "label": "Q11 (Indikator Tambahan): Indikator gejala halusinasi auditorik",
    },
]

# Backward-compatible combined question list (each item explicitly tagged with instrument_group & is_official_mmys_v1)
MMYS_10_18_QUESTIONS = MMYS_V1_CORE_QUESTIONS + SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS

MMYS_10_18_SCORING_RULES = {
    "method": "binary_pattern_map",
    "official_core_questions": ["q1", "q2", "q3", "q4", "q5", "q6"],
    "supplemental_questions": ["q7", "q8", "q9", "q10", "q11"],
    "domains": {
        "anxiety": {
            "questions": ["q1", "q2", "q3"],
            "pattern_map": {
                "Tidak|Tidak|Tidak": "NORMAL",
                "Tidak|Ya|Tidak": "NORMAL",
                "Tidak|Tidak|Ya": "RINGAN",
                "Ya|Tidak|Tidak": "RINGAN",
                "Tidak|Ya|Ya": "RINGAN",
                "Ya|Ya|Tidak": "RINGAN",
                "Ya|Tidak|Ya": "BERAT",
                "Ya|Ya|Ya": "BERAT",
            },
        },
        "depression": {
            "questions": ["q4", "q5", "q6"],
            "pattern_map": {
                "Tidak|Tidak|Tidak": "NORMAL",
                "Tidak|Ya|Tidak": "NORMAL",
                "Tidak|Tidak|Ya": "RINGAN",
                "Ya|Tidak|Tidak": "RINGAN",
                "Tidak|Ya|Ya": "RINGAN",
                "Ya|Ya|Tidak": "RINGAN",
                "Ya|Tidak|Ya": "BERAT",
                "Ya|Ya|Ya": "BERAT",
            },
        },
    },
    "risk_indicators": {
        "q7": {
            "category": "SUBSTANCE_USE",
            "priority": "CLINICAL_REVIEW_REQUIRED",
            "is_official_mmys_v1": False,
            "label": "Indikator tambahan Q7 — penggunaan zat (asesmen lanjutan / pertimbangkan ASSIST)",
        },
        "q8": {
            "category": "SUICIDAL_IDEATION",
            "priority": "IMMEDIATE_SAFETY_REVIEW",
            "is_official_mmys_v1": False,
            "label": "Indikator keselamatan tambahan Q8 — ide bunuh diri (evaluasi segera sesuai SOP)",
        },
        "q9": {
            "category": "SUICIDE_ATTEMPT",
            "priority": "IMMEDIATE_SAFETY_REVIEW",
            "is_official_mmys_v1": False,
            "label": "Indikator keselamatan tambahan Q9 — percobaan bunuh diri (evaluasi segera sesuai SOP)",
        },
        "q10": {
            "category": "SELF_HARM",
            "priority": "IMMEDIATE_SAFETY_REVIEW",
            "is_official_mmys_v1": False,
            "label": "Indikator keselamatan tambahan Q10 — menyakiti diri (evaluasi segera sesuai SOP)",
        },
        "q11": {
            "category": "AUDITORY_HALLUCINATION",
            "priority": "IMMEDIATE_SAFETY_REVIEW",
            "is_official_mmys_v1": False,
            "label": "Indikator klinis tambahan Q11 — halusinasi auditorik (penilaian klinis segera)",
        },
    },
}

MMYS_NON_DIAGNOSTIC_DISCLAIMER = (
    "Hasil ini merupakan skrining awal (BUKAN diagnosis). Penegakan diagnosis memerlukan pemeriksaan "
    "oleh tenaga kesehatan berwenang (dokter/psikolog klinis). Kategori 'Tidak menunjukkan kemungkinan gejala' "
    "tidak menyimpulkan peserta bebas dari seluruh masalah kesehatan jiwa."
)

# Exact interpretation terminology aligned with Buku Saku Kemenkes RI 2026 (printed p. 12 / PDF p. 16)
MMYS_INTERPRETATION_CATEGORIES = {
    "NORMAL": {
        "ui_label": "Tidak menunjukkan kemungkinan gejala",
        "short_label": "Normal",
        "clinical_anxiety": "Tidak menunjukkan kemungkinan gejala ansietas",
        "clinical_depression": "Tidak menunjukkan kemungkinan gejala depresi",
        "bnba_label": "Normal",
    },
    "RINGAN": {
        "ui_label": "Menunjukkan kemungkinan gejala ringan",
        "short_label": "Ringan",
        "clinical_anxiety": "Menunjukkan kemungkinan gejala ansietas ringan",
        "clinical_depression": "Menunjukkan kemungkinan gejala depresi ringan",
        "bnba_label": "Ringan",
    },
    "BERAT": {
        "ui_label": "Menunjukkan kemungkinan gejala berat",
        "short_label": "Berat",
        "clinical_anxiety": "Menunjukkan kemungkinan gejala ansietas berat",
        "clinical_depression": "Menunjukkan kemungkinan gejala depresi berat",
        "bnba_label": "Berat",
    },
    "INCOMPLETE": {
        "ui_label": "Belum lengkap",
        "short_label": "Belum lengkap",
        "clinical_anxiety": "Data ansietas belum lengkap; memerlukan kelengkapan seluruh 6 pertanyaan inti MMYS V.1",
        "clinical_depression": "Data depresi belum lengkap; memerlukan kelengkapan seluruh 6 pertanyaan inti MMYS V.1",
        "bnba_label": "",
    },
    "INVALID": {
        "ui_label": "Tidak valid",
        "short_label": "Tidak valid",
        "clinical_anxiety": "Respons ansietas tidak dikenali; perlu verifikasi petugas",
        "clinical_depression": "Respons depresi tidak dikenali; perlu verifikasi petugas",
        "bnba_label": "",
    },
}

MMYS_VALIDATION_VECTORS = [
    # 8 Anxiety patterns
    {"name": "Ansietas TTT -> NORMAL", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas TYT -> NORMAL", "answers": {"q1": "Tidak", "q2": "Ya", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas TTY -> RINGAN", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "RINGAN", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas YTT -> RINGAN", "answers": {"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "RINGAN", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas TYY -> RINGAN", "answers": {"q1": "Tidak", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "RINGAN", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas YYT -> RINGAN", "answers": {"q1": "Ya", "q2": "Ya", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "RINGAN", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas YTY -> BERAT", "answers": {"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "BERAT", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Ansietas YYY -> BERAT", "answers": {"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "BERAT", "expected_depression": "NORMAL", "expected_flags": []},
    # 8 Depression patterns
    {"name": "Depresi TTT -> NORMAL", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Depresi TYT -> NORMAL", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Ya", "q6": "Tidak"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": []},
    {"name": "Depresi TTY -> RINGAN", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "RINGAN", "expected_flags": []},
    {"name": "Depresi YTT -> RINGAN", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Ya", "q5": "Tidak", "q6": "Tidak"}, "expected_anxiety": "NORMAL", "expected_depression": "RINGAN", "expected_flags": []},
    {"name": "Depresi TYY -> RINGAN", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Ya", "q6": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "RINGAN", "expected_flags": []},
    {"name": "Depresi YYT -> RINGAN", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Ya", "q5": "Ya", "q6": "Tidak"}, "expected_anxiety": "NORMAL", "expected_depression": "RINGAN", "expected_flags": []},
    {"name": "Depresi YTY -> BERAT", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Ya", "q5": "Tidak", "q6": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "BERAT", "expected_flags": []},
    {"name": "Depresi YYY -> BERAT", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Ya", "q5": "Ya", "q6": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "BERAT", "expected_flags": []},
    # Q7-Q11 independent local supplemental safety indicators (never alter MMYS core categories)
    {"name": "Flag Q7 independen", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q7": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q7"]},
    {"name": "Flag Q8 keselamatan", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q8"]},
    {"name": "Flag Q9 keselamatan", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q9": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q9"]},
    {"name": "Flag Q10 keselamatan", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q10": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q10"]},
    {"name": "Flag Q11 klinis", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q11": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q11"]},
]
