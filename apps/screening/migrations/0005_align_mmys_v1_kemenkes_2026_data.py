"""Explicit P09-05 data migration: upgrade existing MMYS_10_18 instrument to 7-18 years and create new DRAFT v1.1-kemenkes2026 without inheriting prior approval."""
from django.db import migrations

from apps.screening.mmys_reference import (
    MMYS_10_18_QUESTIONS,
    MMYS_10_18_SCORING_RULES,
    MMYS_INTERPRETATION_CATEGORIES,
)
from apps.screening.models import compute_algorithm_rules_hash


def align_mmys_kemenkes_2026(apps, schema_editor):
    Instrument = apps.get_model("screening", "Instrument")
    AlgorithmVersion = apps.get_model("screening", "AlgorithmVersion")

    mmys = Instrument.objects.filter(code="MMYS_10_18").first()
    if mmys is not None:
        mmys.min_age = 7
        mmys.max_age = 18
        mmys.name = "MMYS V.1 (Mini MINDHEAR Youth Scale Version 1 — Usia 7-18 Tahun)"
        mmys.description = (
            "Instrumen skrining kesehatan jiwa anak dan remaja usia 7-18 tahun "
            "(7-9 tahun diwakili orang tua/wali; 10-18 tahun mandiri; Skala A Ansietas Q1-Q3, "
            "Skala B Depresi Q4-Q6). Indikator tambahan Q7-Q11 dipisahkan sebagai modul keselamatan lokal."
        )
        mmys.reference_source = (
            "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja, Kemenkes RI (Jakarta, 2026) — "
            "https://repository.kemkes.go.id/book/1545 (menunggu sign-off klinis PJ Keswa)"
        )
        mmys.save(update_fields=["min_age", "max_age", "name", "description", "reference_source", "updated_at"])

        # Preserve all historical AlgorithmVersion rows untouched; if existing v1.0 uses legacy wording,
        # stage a brand-new DRAFT v1.1-kemenkes2026 that requires fresh validation & clinical sign-off
        # (NEVER inherits prior validation_passed / clinical_sign_off / approved_by).
        has_kemenkes_ver = AlgorithmVersion.objects.filter(
            instrument=mmys, version_number="v1.1-kemenkes2026"
        ).exists()
        existing_v1 = AlgorithmVersion.objects.filter(instrument=mmys, version_number="v1.0").first()
        if existing_v1 is not None and not has_kemenkes_ver:
            first_q = (existing_v1.question_definitions or [{}])[0]
            if not first_q.get("is_official_mmys_v1"):
                rules_hash = compute_algorithm_rules_hash(
                    question_definitions=MMYS_10_18_QUESTIONS,
                    response_options=["Ya", "Tidak"],
                    scoring_rules=MMYS_10_18_SCORING_RULES,
                    interpretation_categories=MMYS_INTERPRETATION_CATEGORIES,
                )
                AlgorithmVersion.objects.create(
                    instrument=mmys,
                    version_number="v1.1-kemenkes2026",
                    status="DRAFT",
                    clinical_governance_stage="REFERENCE_AVAILABLE",
                    supplemental_module_approved=False,
                    question_definitions=MMYS_10_18_QUESTIONS,
                    response_options=["Ya", "Tidak"],
                    scoring_rules=MMYS_10_18_SCORING_RULES,
                    interpretation_categories=MMYS_INTERPRETATION_CATEGORIES,
                    reference_document=(
                        "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja, Kemenkes RI (Jakarta, 2026) — "
                        "https://repository.kemkes.go.id/book/1545"
                    ),
                    change_description=(
                        "Migrasi upgrade Kemenkes RI 2026: batas usia 7-18 tahun (7-9 perwakilan, 10-18 mandiri), "
                        "redaksi verbatim 6 item inti MMYS V.1, dan pemisahan indikator tambahan Q7-Q11. "
                        "Wajib validasi ulang dan sign-off klinis PJ Keswa baru (tidak mewarisi persetujuan lama)."
                    ),
                    rules_integrity_hash=rules_hash,
                    validation_passed=False,
                    validation_report={},
                    handbook_reviewed=False,
                    clinical_sign_off_by=None,
                    clinical_sign_off_at=None,
                    clinical_sign_off_notes="",
                    approved_by=None,
                    activated_at=None,
                )

    # Ensure inactive backlog instrument stubs exist on upgraded DBs
    Instrument.objects.get_or_create(
        code="ASSIST",
        defaults={
            "name": "ASSIST (Skrining Tambahan NAPZA — Belum Diaktifkan)",
            "min_age": 15,
            "max_age": 18,
            "description": "Alcohol, Smoking, and Substance Involvement Screening Test (referensi Buku Saku Kemenkes 2026 hal. 14). Backlog.",
            "reference_source": "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja (Kemenkes RI, 2026, hal. 14)",
            "is_active": False,
        },
    )
    Instrument.objects.get_or_create(
        code="SDQ",
        defaults={
            "name": "SDQ (Strength and Difficulties Questionnaire — Belum Diaktifkan)",
            "min_age": 7,
            "max_age": 18,
            "description": "Skrining tambahan perilaku, hiperaktivitas, teman sebaya & emosional (referensi Buku Saku Kemenkes 2026 hal. 14). Backlog.",
            "reference_source": "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja (Kemenkes RI, 2026, hal. 14)",
            "is_active": False,
        },
    )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("screening", "0004_alter_screeningresult_supplemental_completion_status"),
    ]

    operations = [
        migrations.RunPython(align_mmys_kemenkes_2026, noop_reverse),
    ]
