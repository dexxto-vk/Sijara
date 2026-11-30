"""Declarative MMYS 10-18 v1.0 reference configuration and predefined validation test vectors."""

MMYS_10_18_QUESTIONS = [
    {"code": "q1", "domain": "anxiety", "label": "Q1: Khawatir atau gelisah 2 minggu terakhir"},
    {"code": "q2", "domain": "anxiety", "label": "Q2: Berpikir berlebihan 2 minggu terakhir"},
    {"code": "q3", "domain": "anxiety", "label": "Q3: Sulit tidur dan konsentrasi 2 minggu terakhir"},
    {"code": "q4", "domain": "depression", "label": "Q4: Sedih atau tertekan 2 minggu terakhir"},
    {"code": "q5", "domain": "depression", "label": "Q5: Kehilangan minat aktivitas 2 minggu terakhir"},
    {"code": "q6", "domain": "depression", "label": "Q6: Capek atau sulit fokus 2 minggu terakhir"},
    {"code": "q7", "domain": "risk", "label": "Q7: Indikator penggunaan zat/narkoba"},
    {"code": "q8", "domain": "risk", "label": "Q8: Indikator ide bunuh diri"},
    {"code": "q9", "domain": "risk", "label": "Q9: Indikator percobaan bunuh diri"},
    {"code": "q10", "domain": "risk", "label": "Q10: Indikator menyakiti diri sendiri"},
    {"code": "q11", "domain": "risk", "label": "Q11: Indikator gejala halusinasi auditorik"},
]

MMYS_10_18_SCORING_RULES = {
    "method": "binary_pattern_map",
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
        "q7": {"category": "SUBSTANCE_USE", "priority": "CLINICAL_REVIEW_REQUIRED", "label": "Indikator penggunaan zat (asesmen lanjutan)"},
        "q8": {"category": "SUICIDAL_IDEATION", "priority": "IMMEDIATE_SAFETY_REVIEW", "label": "Indikator keselamatan Q8 (evaluasi segera sesuai SOP)"},
        "q9": {"category": "SUICIDE_ATTEMPT", "priority": "IMMEDIATE_SAFETY_REVIEW", "label": "Indikator keselamatan Q9 (evaluasi segera sesuai SOP)"},
        "q10": {"category": "SELF_HARM", "priority": "IMMEDIATE_SAFETY_REVIEW", "label": "Indikator keselamatan Q10 (evaluasi segera sesuai SOP)"},
        "q11": {"category": "AUDITORY_HALLUCINATION", "priority": "IMMEDIATE_SAFETY_REVIEW", "label": "Indikator klinis Q11 (penilaian klinis segera)"},
    },
}

MMYS_INTERPRETATION_CATEGORIES = {
    "NORMAL": {
        "ui_label": "Normal",
        "clinical_anxiety": "Tidak menunjukkan kemungkinan gejala ansietas",
        "clinical_depression": "Tidak menunjukkan kemungkinan gejala depresi",
        "bnba_label": "Normal",
    },
    "RINGAN": {
        "ui_label": "Ringan",
        "clinical_anxiety": "Kemungkinan gejala ansietas ringan",
        "clinical_depression": "Kemungkinan gejala depresi ringan",
        "bnba_label": "Ringan",
    },
    "BERAT": {
        "ui_label": "Berat",
        "clinical_anxiety": "Kemungkinan gejala ansietas berat",
        "clinical_depression": "Kemungkinan gejala depresi berat",
        "bnba_label": "Berat",
    },
    "INCOMPLETE": {
        "ui_label": "Belum lengkap",
        "clinical_anxiety": "Data ansietas belum lengkap; memerlukan kelengkapan respons",
        "clinical_depression": "Data depresi belum lengkap; memerlukan kelengkapan respons",
        "bnba_label": "",
    },
    "INVALID": {
        "ui_label": "Tidak valid",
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
    # Q7-Q11 independent risk indicators
    {"name": "Flag Q7 independen", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q7": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q7"]},
    {"name": "Flag Q8 keselamatan", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q8"]},
    {"name": "Flag Q9 keselamatan", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q9": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q9"]},
    {"name": "Flag Q10 keselamatan", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q10": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q10"]},
    {"name": "Flag Q11 klinis", "answers": {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q11": "Ya"}, "expected_anxiety": "NORMAL", "expected_depression": "NORMAL", "expected_flags": ["q11"]},
]
