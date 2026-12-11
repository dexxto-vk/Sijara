"""Clinical Scoring Engine services: normalization, declarative MMYS scoring, Q7-Q11 risk flags, algorithm lifecycle governance, and controlled recalculation."""
import hashlib
import json

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.participants.models import ScreeningRecord
from apps.participants.normalizers import evaluate_clinical_age_eligibility
from apps.screening.mmys_reference import (
    MMYS_10_18_QUESTIONS,
    MMYS_10_18_SCORING_RULES,
    MMYS_INTERPRETATION_CATEGORIES,
    MMYS_VALIDATION_VECTORS,
)
from apps.screening.models import AlgorithmVersion, Instrument, RiskIndicator, ScoringExecution, ScreeningResult

VALID_CLINICAL_ENVIRONMENTS = {"LOCAL", "SIMULATION", "STAGING", "PRODUCTION", "TEST"}


def get_clinical_environment() -> str:
    """Return authoritative SIJARA_ENVIRONMENT (fail-closed if missing or unrecognized)."""
    env = (getattr(settings, "SIJARA_ENVIRONMENT", "") or "").strip().upper()
    if env not in VALID_CLINICAL_ENVIRONMENTS:
        raise ValidationError(
            "Konfigurasi SIJARA_ENVIRONMENT tidak valid atau kosong; eksekusi skoring klinis diblokir (fail-closed)."
        )
    return env


def assert_algorithm_authorized_for_scoring(
    *,
    algo: AlgorithmVersion | None,
    instrument_code: str,
    environment: str | None = None,
) -> AlgorithmVersion:
    """
    Single authoritative algorithm authorization check used by ALL scoring, import, worker,
    view, and recalculation pathways (P08-CRIT-03):
      - Rejects None, instrument mismatch, unvalidated versions, or tampered rules_integrity_hash.
      - Rejects DRAFT, DEACTIVATED, VALIDATED_SIMULATION, and PENDING_CLINICAL_SIGN_OFF in ALL environments.
      - In PRODUCTION: ONLY allows ACTIVE_PRODUCTION with complete validation, handbook review,
        independent PJ Keswa sign-off, separate ADMIN activation (clinical_sign_off_by != approved_by),
        and intact rules_integrity_hash. NEVER falls back to ACTIVE_SIMULATION.
    """
    env = (environment or get_clinical_environment()).strip().upper()
    if env not in VALID_CLINICAL_ENVIRONMENTS:
        raise ValidationError(f"Lingkungan klinis '{env}' tidak dikenali (fail-closed).")

    if algo is None:
        raise ValidationError(
            f"Tidak ada versi algoritma klinis yang sah untuk instrumen {instrument_code} pada lingkungan {env}."
        )

    if algo.instrument.code != instrument_code:
        raise ValidationError(
            f"Ketidakcocokan instrumen algoritma: skrining menggunakan {instrument_code}, "
            f"tetapi algoritma adalah {algo.instrument.code} ({algo.version_number})."
        )

    if not algo.validation_passed:
        raise ValidationError(
            f"Algoritma {algo.instrument.code} {algo.version_number} belum lolos validasi test vector."
        )

    expected_hash = algo.compute_current_rules_hash()
    if algo.rules_integrity_hash and algo.rules_integrity_hash != expected_hash:
        raise ValidationError(
            f"Integritas aturan algoritma {algo.instrument.code} {algo.version_number} berubah pasca-validasi; "
            "validasi dan persetujuan klinis lama tidak lagi berlaku."
        )

    if env == "PRODUCTION":
        if algo.status != AlgorithmVersion.Status.ACTIVE_PRODUCTION:
            raise ValidationError(
                f"Lingkungan PRODUCTION hanya mengizinkan algoritma berstatus ACTIVE_PRODUCTION; "
                f"menolak {algo.instrument.code} {algo.version_number} ({algo.status})."
            )
        if not algo.handbook_reviewed:
            raise ValidationError(
                f"Algoritma produksi {algo.version_number} tidak memenuhi syarat: tinjauan buku saku belum dikonfirmasi."
            )
        if not algo.clinical_sign_off_by_id or not algo.clinical_sign_off_at:
            raise ValidationError(
                f"Algoritma produksi {algo.version_number} tidak memenuhi syarat: belum ada sign-off klinis PJ Keswa."
            )
        if not algo.approved_by_id or not algo.activated_at:
            raise ValidationError(
                f"Algoritma produksi {algo.version_number} tidak memenuhi syarat: belum ada aktivasi resmi Administrator."
            )
        if algo.clinical_sign_off_by_id == algo.approved_by_id:
            raise ValidationError(
                "Pelanggaran pemisahan kewenangan: pemberi sign-off klinis tidak boleh sama dengan pengaktif produksi."
            )
        return algo

    # Non-production environments: allow ACTIVE_PRODUCTION (with full checks) or ACTIVE_SIMULATION only
    if algo.status == AlgorithmVersion.Status.ACTIVE_PRODUCTION:
        if (
            not algo.handbook_reviewed
            or not algo.clinical_sign_off_by_id
            or not algo.clinical_sign_off_at
            or not algo.approved_by_id
            or algo.clinical_sign_off_by_id == algo.approved_by_id
        ):
            raise ValidationError(
                f"Algoritma ACTIVE_PRODUCTION {algo.version_number} tidak memiliki metadata otorisasi yang utuh."
            )
        return algo

    if algo.status == AlgorithmVersion.Status.ACTIVE_SIMULATION:
        return algo

    raise ValidationError(
        f"Algoritma berstatus {algo.status} ({algo.instrument.code} {algo.version_number}) "
        "tidak diizinkan untuk menghasilkan skor operasional."
    )


def get_algorithm_age_bounds(
    algo: AlgorithmVersion | None,
    instrument: Instrument | None = None,
) -> tuple[int, int]:
    """
    P09-05: Enforce version-level clinical age bounds so upgrading Instrument.min_age from 10 to 7
    NEVER silently widens a legacy 10-18 AlgorithmVersion to score 7-9 year olds.
    """
    inst = (algo.instrument if algo is not None else None) or instrument
    min_age = inst.min_age if inst else 7
    max_age = inst.max_age if inst else 18

    if algo is not None:
        rules = algo.scoring_rules or {}
        age_range = rules.get("age_range")
        if isinstance(age_range, dict) and age_range.get("min") is not None and age_range.get("max") is not None:
            return int(age_range["min"]), int(age_range["max"])

        inst_code = inst.code if inst is not None else ""
        if inst_code == "MMYS_10_18":
            qdefs = algo.question_definitions or []
            first_q = qdefs[0] if isinstance(qdefs, list) and qdefs and isinstance(qdefs[0], dict) else {}
            if first_q.get("is_official_mmys_v1") is True:
                return 7, 18
            # Legacy pre-Kemenkes2026 MMYS_10_18 version stays strictly scoped to 10-18 years
            return 10, 18

    return min_age, max_age


def evaluate_screening_eligibility_for_scoring(
    screening: ScreeningRecord,
    *,
    instrument: Instrument | None = None,
    algorithm: AlgorithmVersion | None = None,
) -> dict:
    """
    Centralized consent + clinical age eligibility gate before ANY automated scoring or recalculation.
    Returns dict with keys: eligible (bool), reason_code (str), message (str), age_years (int|None).
    """
    if screening.consent_status == ScreeningRecord.ConsentStatus.DECLINED:
        return {
            "eligible": False,
            "reason_code": "CONSENT_DECLINED",
            "message": "Peserta/wali menolak persetujuan; skoring klinis diblokir.",
            "age_years": None,
        }
    if screening.consent_status != ScreeningRecord.ConsentStatus.OBTAINED:
        return {
            "eligible": False,
            "reason_code": "CONSENT_NOT_OBTAINED",
            "message": (
                f"Status persetujuan adalah {screening.consent_status}; "
                "skoring klinis otomatis ditahan sampai persetujuan OBTAINED diverifikasi."
            ),
            "age_years": None,
        }

    inst = (
        (algorithm.instrument if algorithm is not None else None)
        or instrument
        or Instrument.objects.filter(code=screening.instrument_code).first()
    )
    min_age, max_age = get_algorithm_age_bounds(algorithm, inst)

    age_check = evaluate_clinical_age_eligibility(
        dob=screening.participant.dob,
        screening_date=screening.screening_date,
        min_age=min_age,
        max_age=max_age,
        explicit_age=screening.participant.age_years,
        respondent_type=getattr(screening, "respondent_type", None),
    )
    if not age_check["eligible"]:
        return {
            "eligible": False,
            "reason_code": age_check["reason_code"],
            "message": age_check["message"],
            "age_years": age_check["age_years"],
            "age_group": age_check.get("age_group", "UNKNOWN"),
        }

    return {
        "eligible": True,
        "reason_code": age_check.get("reason_code", "ELIGIBLE"),
        "message": "",
        "age_years": age_check["age_years"],
        "age_group": age_check.get("age_group", "ADOLESCENT_10_18_SELF"),
    }

YES_SYNONYMS = {"ya", "y", "yes", "1", "true", "benar"}
NO_SYNONYMS = {"tidak", "t", "no", "0", "false", "salah"}
EMPTY_SYNONYMS = {"", "-", "--", "none", "null", "kosong", "n/a"}


def normalize_binary_answer(raw_value) -> str | None:
    """Return 'Ya', 'Tidak', None (missing), or 'INVALID' (unrecognized). Never turns missing/invalid into 'Tidak'."""
    if raw_value is None:
        return None
    s = str(raw_value).strip().lower()
    if s in EMPTY_SYNONYMS:
        return None
    if s in YES_SYNONYMS:
        return "Ya"
    if s in NO_SYNONYMS:
        return "Tidak"
    return "INVALID"


def evaluate_answers_against_rules(raw_responses: dict, scoring_rules: dict) -> dict:
    """Pure deterministic declarative evaluator (zero exec/eval)."""
    normalized = {}
    for q_idx in range(1, 12):
        key = f"q{q_idx}"
        val = raw_responses.get(key)
        if val is None:
            # Also accept uppercase keys like Q1..Q11
            val = raw_responses.get(key.upper())
        normalized[key] = normalize_binary_answer(val)

    domains_cfg = scoring_rules.get("domains", {})
    explanations = []

    def eval_domain(domain_key: str, label: str) -> str:
        cfg = domains_cfg.get(domain_key, {})
        qs = cfg.get("questions", [])
        pmap = cfg.get("pattern_map", {})
        vals = [normalized.get(q) for q in qs]
        if any(v == "INVALID" for v in vals):
            explanations.append(f"Domain {label} mengandung jawaban tidak dikenali.")
            return ScreeningResult.Category.INVALID
        if any(v is None for v in vals):
            explanations.append(f"Domain {label} belum lengkap (ada pertanyaan kosong).")
            return ScreeningResult.Category.INCOMPLETE
        pattern_key = "|".join(vals)
        cat = pmap.get(pattern_key)
        if not cat:
            explanations.append(f"Pola {label} ({pattern_key}) tidak ditemukan pada aturan versi ini.")
            return ScreeningResult.Category.INVALID
        return cat

    anxiety_cat = eval_domain("anxiety", "Ansietas")
    depression_cat = eval_domain("depression", "Depresi")

    # Independent local supplemental Q7-Q11 risk indicators (separate from official 6-item MMYS V.1)
    risk_cfg = scoring_rules.get("risk_indicators", {})
    detected_flags = []
    has_invalid_risk = False
    answered_risk_count = 0
    for q_code, meta in risk_cfg.items():
        norm_val = normalized.get(q_code)
        orig_val = raw_responses.get(q_code)
        if orig_val is None:
            orig_val = raw_responses.get(q_code.upper(), "")
        if norm_val == "Ya":
            answered_risk_count += 1
            detected_flags.append({
                "question_code": q_code,
                "original_response": str(orig_val),
                "normalized_response": "Ya",
                "risk_category": meta["category"],
                "priority_status": meta["priority"],
            })
        elif norm_val == "Tidak":
            answered_risk_count += 1
        elif norm_val == "INVALID":
            has_invalid_risk = True
            explanations.append(f"Indikator risiko {q_code.upper()} memiliki jawaban tidak valid.")

    if has_invalid_risk:
        supplemental_completion = ScreeningResult.SupplementalCompletionStatus.INVALID
    elif answered_risk_count == 0:
        supplemental_completion = ScreeningResult.SupplementalCompletionStatus.NOT_RECORDED
    elif risk_cfg and answered_risk_count == len(risk_cfg):
        supplemental_completion = ScreeningResult.SupplementalCompletionStatus.COMPLETE
    else:
        supplemental_completion = ScreeningResult.SupplementalCompletionStatus.PARTIAL

    # P09-03: Core MMYS V.1 completion_status depends STRICTLY on Q1-Q6;
    # Q7-Q11 status is tracked independently in supplemental_completion_status.
    if anxiety_cat == ScreeningResult.Category.INVALID or depression_cat == ScreeningResult.Category.INVALID:
        completion = ScreeningResult.CompletionStatus.INVALID
    elif anxiety_cat == ScreeningResult.Category.INCOMPLETE or depression_cat == ScreeningResult.Category.INCOMPLETE:
        completion = ScreeningResult.CompletionStatus.INCOMPLETE
    else:
        completion = ScreeningResult.CompletionStatus.COMPLETE

    return {
        "normalized_answers": normalized,
        "anxiety_category": anxiety_cat,
        "depression_category": depression_cat,
        "completion_status": completion,
        "supplemental_completion_status": supplemental_completion,
        "flags": detected_flags,
        "explanation": " ".join(explanations),
    }


def ensure_default_mmys_instrument(*, actor=None) -> tuple[Instrument, AlgorithmVersion]:
    """Create MMYS V.1 (7-18 years, code MMYS_10_18 for historical compatibility) + v1.0 DRAFT and future-ready inactive instrument stubs (ASSIST, SDQ, PHQ-4, SRQ-20)."""
    mmys, _ = Instrument.objects.get_or_create(
        code="MMYS_10_18",
        defaults={
            "name": "MMYS V.1 (Mini MINDHEAR Youth Scale Version 1 — Usia 7-18 Tahun)",
            "min_age": 7,
            "max_age": 18,
            "description": (
                "Instrumen skrining kesehatan jiwa anak dan remaja usia 7-18 tahun "
                "(7-9 tahun diwakili orang tua/wali; 10-18 tahun mandiri; Skala A Ansietas Q1-Q3, "
                "Skala B Depresi Q4-Q6). Indikator tambahan Q7-Q11 dipisahkan sebagai modul keselamatan lokal."
            ),
            "reference_source": (
                "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja, Kemenkes RI (Jakarta, 2026) — "
                "https://repository.kemkes.go.id/book/1545 (menunggu sign-off klinis PJ Keswa)"
            ),
            "is_active": True,
            "created_by": actor if getattr(actor, "is_authenticated", False) else None,
        },
    )
    # Future-ready inactive instrument stubs (no clinical scoring rules activated without full instrument & clinical approval)
    Instrument.objects.get_or_create(
        code="ASSIST",
        defaults={
            "name": "ASSIST (Skrining Tambahan NAPZA — Belum Diaktifkan)",
            "min_age": 15,
            "max_age": 18,
            "description": "Alcohol, Smoking, and Substance Involvement Screening Test (8 pertanyaan wawancara petugas; referensi Buku Saku Kemenkes 2026 hal. 14). Backlog — belum memiliki algoritma aktif.",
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
            "description": "Skrining tambahan perilaku, hiperaktivitas, teman sebaya & emosional (referensi Buku Saku Kemenkes 2026 hal. 14). Backlog — belum memiliki algoritma aktif.",
            "reference_source": "Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja (Kemenkes RI, 2026, hal. 14)",
            "is_active": False,
        },
    )
    Instrument.objects.get_or_create(
        code="PHQ_4",
        defaults={"name": "PHQ-4 (Dewasa)", "min_age": 19, "max_age": 99, "is_active": False},
    )
    Instrument.objects.get_or_create(
        code="SRQ_20",
        defaults={"name": "SRQ-20 (Dewasa)", "min_age": 19, "max_age": 99, "is_active": False},
    )

    algo, _ = AlgorithmVersion.objects.get_or_create(
        instrument=mmys,
        version_number="v1.0",
        defaults={
            "status": AlgorithmVersion.Status.DRAFT,
            "question_definitions": MMYS_10_18_QUESTIONS,
            "response_options": ["Ya", "Tidak"],
            "scoring_rules": MMYS_10_18_SCORING_RULES,
            "interpretation_categories": MMYS_INTERPRETATION_CATEGORIES,
            "reference_document": "Formula spreadsheet MMYS Cilandak & Master Development Plan v1.0 (menunggu review Buku Saku 2026)",
            "change_description": "Konfigurasi awal MMYS 10-18 v1.0 berbasis pola biner Q1-Q6 dan indikator independen Q7-Q11.",
            "created_by": actor if getattr(actor, "is_authenticated", False) else None,
        },
    )
    return mmys, algo


def get_active_algorithm(instrument_code: str = "MMYS_10_18") -> AlgorithmVersion | None:
    """
    Return the authorized active algorithm for the current SIJARA_ENVIRONMENT:
      - PRODUCTION: ONLY a fully verified ACTIVE_PRODUCTION version (NEVER falls back to ACTIVE_SIMULATION).
      - Non-PRODUCTION: prefers valid ACTIVE_PRODUCTION, otherwise valid ACTIVE_SIMULATION.
    """
    env = get_clinical_environment()
    prod = (
        AlgorithmVersion.objects.select_related("instrument")
        .filter(instrument__code=instrument_code, status=AlgorithmVersion.Status.ACTIVE_PRODUCTION)
        .first()
    )
    if prod is not None:
        try:
            return assert_algorithm_authorized_for_scoring(
                algo=prod, instrument_code=instrument_code, environment=env
            )
        except ValidationError:
            return None

    if env == "PRODUCTION":
        return None

    sim = (
        AlgorithmVersion.objects.select_related("instrument")
        .filter(instrument__code=instrument_code, status=AlgorithmVersion.Status.ACTIVE_SIMULATION)
        .first()
    )
    if sim is not None:
        try:
            return assert_algorithm_authorized_for_scoring(
                algo=sim, instrument_code=instrument_code, environment=env
            )
        except ValidationError:
            return None
    return None


@transaction.atomic
def create_algorithm_draft(
    *,
    admin_user: User,
    instrument: Instrument,
    version_number: str,
    scoring_rules: dict,
    reference_document: str,
    change_description: str,
    question_definitions: list | None = None,
) -> AlgorithmVersion:
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat membuat versi algoritma baru.")
    algo = AlgorithmVersion.objects.create(
        instrument=instrument,
        version_number=version_number.strip(),
        status=AlgorithmVersion.Status.DRAFT,
        question_definitions=question_definitions or MMYS_10_18_QUESTIONS,
        response_options=["Ya", "Tidak"],
        scoring_rules=scoring_rules,
        interpretation_categories=MMYS_INTERPRETATION_CATEGORIES,
        reference_document=reference_document.strip(),
        change_description=change_description.strip(),
        created_by=admin_user,
    )
    record_audit(
        actor=admin_user,
        action="algorithm.draft_created",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Membuat draft algoritma {instrument.code} {algo.version_number}",
    )
    return algo


@transaction.atomic
def validate_algorithm_version(*, admin_user: User, algo: AlgorithmVersion) -> dict:
    """Run all 21 predefined MMYS test vectors (8 anxiety + 8 depression + 5 Q7-Q11)."""
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat memvalidasi algoritma.")
    if algo.status != AlgorithmVersion.Status.DRAFT:
        raise ValidationError("Validasi ulang hanya dilakukan pada versi berstatus Draft.")

    cases_report = []
    all_passed = True
    for vec in MMYS_VALIDATION_VECTORS:
        actual = evaluate_answers_against_rules(vec["answers"], algo.scoring_rules)
        actual_flags = sorted(f["question_code"] for f in actual["flags"])
        expected_flags = sorted(vec["expected_flags"])
        ok = (
            actual["anxiety_category"] == vec["expected_anxiety"]
            and actual["depression_category"] == vec["expected_depression"]
            and actual_flags == expected_flags
        )
        if not ok:
            all_passed = False
        cases_report.append({
            "name": vec["name"],
            "expected": f"{vec['expected_anxiety']} / {vec['expected_depression']} / {expected_flags}",
            "actual": f"{actual['anxiety_category']} / {actual['depression_category']} / {actual_flags}",
            "passed": ok,
        })

    report = {
        "total": len(cases_report),
        "passed_count": sum(1 for c in cases_report if c["passed"]),
        "failed_count": sum(1 for c in cases_report if not c["passed"]),
        "all_passed": all_passed,
        "cases": cases_report,
    }
    algo.validation_passed = all_passed
    algo.validation_report = report
    algo.rules_integrity_hash = algo.compute_current_rules_hash()
    if all_passed:
        algo.status = AlgorithmVersion.Status.VALIDATED_SIMULATION
        algo.clinical_governance_stage = AlgorithmVersion.ClinicalGovernanceStage.TECHNICALLY_VALIDATED
    algo.save(
        update_fields=[
            "validation_passed",
            "validation_report",
            "rules_integrity_hash",
            "status",
            "clinical_governance_stage",
            "updated_at",
        ]
    )

    record_audit(
        actor=admin_user,
        action="algorithm.validated",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Validasi {algo.instrument.code} {algo.version_number}: {report['passed_count']}/{report['total']} lulus",
    )
    return report


@transaction.atomic
def activate_simulation_version(*, admin_user: User, algo: AlgorithmVersion) -> AlgorithmVersion:
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat mengaktifkan algoritma simulasi.")
    if get_clinical_environment() == "PRODUCTION":
        raise ValidationError(
            "Aktivasi algoritma SIMULASI diblokir pada lingkungan PRODUCTION (fail-closed)."
        )
    if not algo.validation_passed or algo.status != AlgorithmVersion.Status.VALIDATED_SIMULATION:
        raise ValidationError("Algoritma harus lolos seluruh test vector validasi sebelum aktif di simulasi.")
    if algo.rules_integrity_hash and algo.rules_integrity_hash != algo.compute_current_rules_hash():
        raise ValidationError("Aturan algoritma berubah setelah validasi; jalankan ulang validasi test vector.")

    AlgorithmVersion.objects.filter(
        instrument=algo.instrument, status=AlgorithmVersion.Status.ACTIVE_SIMULATION
    ).exclude(id=algo.id).update(status=AlgorithmVersion.Status.DEACTIVATED, deactivated_at=timezone.now())

    algo.status = AlgorithmVersion.Status.ACTIVE_SIMULATION
    algo.approved_by = admin_user
    algo.activated_at = timezone.now()
    algo.save(update_fields=["status", "approved_by", "activated_at", "updated_at"])
    record_audit(
        actor=admin_user,
        action="algorithm.activated_simulation",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Mengaktifkan {algo.instrument.code} {algo.version_number} untuk SIMULASI (data sintetis)",
    )
    return algo


@transaction.atomic
def submit_for_clinical_sign_off(*, admin_user: User, algo: AlgorithmVersion, handbook_reviewed: bool) -> AlgorithmVersion:
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat mengajukan sign-off klinis.")
    if not algo.validation_passed:
        raise ValidationError("Algoritma belum lolos validasi test vector.")
    if not handbook_reviewed:
        raise ValidationError("Tinjauan Buku Saku Skrining 2026 wajib dikonfirmasi sebelum mengajukan sign-off klinis.")
    algo.handbook_reviewed = True
    algo.status = AlgorithmVersion.Status.PENDING_CLINICAL_SIGN_OFF
    algo.clinical_governance_stage = AlgorithmVersion.ClinicalGovernanceStage.CLINICAL_REVIEW_PENDING
    algo.save(update_fields=["handbook_reviewed", "status", "clinical_governance_stage", "updated_at"])
    record_audit(
        actor=admin_user,
        action="algorithm.submitted_sign_off",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Mengajukan {algo.instrument.code} {algo.version_number} untuk sign-off klinis PJ Keswa",
    )
    return algo


@transaction.atomic
def record_clinical_sign_off(*, pj_user: User, algo: AlgorithmVersion, notes: str) -> AlgorithmVersion:
    if pj_user.role != User.Role.PJ_KESWA or not pj_user.is_approved:
        raise PermissionDenied("Hanya PJ Kesehatan Jiwa yang berwenang memberikan sign-off klinis.")
    if algo.status != AlgorithmVersion.Status.PENDING_CLINICAL_SIGN_OFF:
        raise ValidationError("Algoritma belum diajukan untuk sign-off klinis.")
    if not (notes or "").strip():
        raise ValidationError("Catatan sign-off klinis wajib diisi.")
    algo.clinical_sign_off_by = pj_user
    algo.clinical_sign_off_at = timezone.now()
    algo.clinical_sign_off_notes = notes.strip()
    algo.clinical_governance_stage = AlgorithmVersion.ClinicalGovernanceStage.CLINICALLY_APPROVED
    algo.save(
        update_fields=[
            "clinical_sign_off_by",
            "clinical_sign_off_at",
            "clinical_sign_off_notes",
            "clinical_governance_stage",
            "updated_at",
        ]
    )
    record_audit(
        actor=pj_user,
        action="algorithm.clinical_signed_off",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"PJ Keswa memberikan sign-off klinis untuk {algo.instrument.code} {algo.version_number}",
    )
    return algo


@transaction.atomic
def activate_production_version(*, admin_user: User, algo: AlgorithmVersion) -> AlgorithmVersion:
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat mengaktifkan algoritma produksi.")
    if not algo.validation_passed:
        raise ValidationError("Aktivasi produksi ditolak: test vector validasi belum lulus.")
    if not algo.handbook_reviewed:
        raise ValidationError("Aktivasi produksi ditolak: Buku Saku Skrining 2026 belum ditinjau.")
    if not algo.clinical_sign_off_by or not algo.clinical_sign_off_at:
        raise ValidationError("Aktivasi produksi ditolak: belum ada sign-off klinis dari PJ Keswa.")
    if algo.clinical_sign_off_by_id == admin_user.id:
        raise ValidationError(
            "Aktivasi produksi ditolak: pihak yang memberikan sign-off klinis tidak dapat mengaktifkan versinya sendiri."
        )
    if algo.rules_integrity_hash and algo.rules_integrity_hash != algo.compute_current_rules_hash():
        raise ValidationError(
            "Aktivasi produksi ditolak: integritas aturan algoritma berubah setelah validasi/sign-off."
        )
    if algo.status != AlgorithmVersion.Status.PENDING_CLINICAL_SIGN_OFF:
        raise ValidationError("Algoritma harus berstatus Menunggu Sign-Off Klinis sebelum aktivasi produksi.")

    AlgorithmVersion.objects.filter(
        instrument=algo.instrument, status=AlgorithmVersion.Status.ACTIVE_PRODUCTION
    ).exclude(id=algo.id).update(status=AlgorithmVersion.Status.DEACTIVATED, deactivated_at=timezone.now())

    algo.status = AlgorithmVersion.Status.ACTIVE_PRODUCTION
    algo.clinical_governance_stage = AlgorithmVersion.ClinicalGovernanceStage.PRODUCTION_ACTIVATED
    algo.approved_by = admin_user
    algo.activated_at = timezone.now()
    algo.save(update_fields=["status", "clinical_governance_stage", "approved_by", "activated_at", "updated_at"])
    record_audit(
        actor=admin_user,
        action="algorithm.activated_production",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Mengaktifkan {algo.instrument.code} {algo.version_number} untuk PRODUKSI",
    )
    return algo


@transaction.atomic
def score_screening_record(
    *,
    screening: ScreeningRecord,
    algorithm: AlgorithmVersion | None = None,
    actor=None,
    execution_source: str = "AUTO",
    allow_recalculate: bool = False,
) -> ScreeningResult | None:
    """
    Deterministically score a ScreeningRecord and persist ScreeningResult + RiskIndicator + ScoringExecution.
    Enforces:
      1. Strict algorithm authorization via assert_algorithm_authorized_for_scoring (P08-CRIT-03).
      2. Strict consent (OBTAINED only; DECLINED blocked; UNKNOWN/PENDING held) and clinical age eligibility.
      3. Rejecting an unauthorized explicit algorithm raises ValidationError WITHOUT touching existing results.
    """
    env = get_clinical_environment()

    # Validate explicit algorithm FIRST (fail-closed before any DB mutation!)
    if algorithm is not None:
        algo = assert_algorithm_authorized_for_scoring(
            algo=algorithm,
            instrument_code=screening.instrument_code,
            environment=env,
        )
    else:
        algo = get_active_algorithm(screening.instrument_code)

    # P09-01: Lock & reload ScreeningRecord from DB BEFORE checking consent/age eligibility
    # so stale in-memory objects can NEVER score after concurrent consent change to PENDING/DECLINED.
    screening = ScreeningRecord.objects.select_for_update().select_related("participant").get(pk=screening.pk)

    eligibility = evaluate_screening_eligibility_for_scoring(
        screening,
        instrument=algo.instrument if algo is not None else None,
        algorithm=algo,
    )
    if not eligibility["eligible"]:
        if screening.consent_status == ScreeningRecord.ConsentStatus.DECLINED:
            if screening.raw_responses:
                screening.raw_responses = {}
                screening.save(update_fields=["raw_responses"])
            return None
        if screening.verification_status != ScreeningRecord.VerificationStatus.NEEDS_REVIEW:
            screening.verification_status = ScreeningRecord.VerificationStatus.NEEDS_REVIEW
            screening.save(update_fields=["verification_status"])
        return None

    if algo is None:
        if screening.verification_status == ScreeningRecord.VerificationStatus.VERIFIED:
            return None
        screening.verification_status = ScreeningRecord.VerificationStatus.PENDING
        screening.save(update_fields=["verification_status"])
        return None

    # Re-verify algorithm authorization even when resolved via get_active_algorithm
    algo = assert_algorithm_authorized_for_scoring(
        algo=algo,
        instrument_code=screening.instrument_code,
        environment=env,
    )

    existing = ScreeningResult.objects.filter(screening=screening, algorithm_version=algo).first()
    if existing and not allow_recalculate:
        checksum = hashlib.sha256(
            json.dumps(
                {
                    "a": existing.anxiety_category,
                    "d": existing.depression_category,
                    "c": existing.completion_status,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        ScoringExecution.objects.create(
            screening=screening,
            algorithm_version=algo,
            executed_by=actor if getattr(actor, "is_authenticated", False) else None,
            execution_source=execution_source,
            processing_status="SKIPPED_EXISTING",
            result_checksum=checksum,
        )
        return existing

    evaluated = evaluate_answers_against_rules(screening.raw_responses or {}, algo.scoring_rules)
    # P09-03: Enforce dual approval gate for local supplemental Q7-Q11 processing
    supplemental_authorized = bool(algo.supplemental_module_approved and screening.supplemental_indicators_approved)
    effective_flags = evaluated["flags"] if supplemental_authorized else []
    eff_supp_status = evaluated["supplemental_completion_status"]
    if not supplemental_authorized and eff_supp_status != ScreeningResult.SupplementalCompletionStatus.NOT_RECORDED:
        eff_supp_status = ScreeningResult.SupplementalCompletionStatus.NOT_AUTHORIZED

    checksum = hashlib.sha256(
        json.dumps(
            {
                "a": evaluated["anxiety_category"],
                "d": evaluated["depression_category"],
                "c": evaluated["completion_status"],
                "f": sorted(f["question_code"] for f in effective_flags),
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    # Mark previous results for this screening as non-latest while preserving history
    ScreeningResult.objects.filter(screening=screening, is_latest=True).exclude(algorithm_version=algo).update(is_latest=False)

    if existing and allow_recalculate:
        existing.normalized_answers = evaluated["normalized_answers"]
        existing.anxiety_category = evaluated["anxiety_category"]
        existing.depression_category = evaluated["depression_category"]
        existing.completion_status = evaluated["completion_status"]
        existing.supplemental_completion_status = eff_supp_status
        existing.explanation = evaluated["explanation"]
        existing.processing_status = "RECALCULATED"
        existing.is_latest = True
        existing.save()
        result = existing
        RiskIndicator.objects.filter(screening=screening, algorithm_version=algo).delete()
    else:
        result = ScreeningResult.objects.create(
            screening=screening,
            instrument_version=algo.version_number,
            algorithm_version=algo,
            normalized_answers=evaluated["normalized_answers"],
            anxiety_category=evaluated["anxiety_category"],
            depression_category=evaluated["depression_category"],
            completion_status=evaluated["completion_status"],
            supplemental_completion_status=eff_supp_status,
            explanation=evaluated["explanation"],
            processing_status="RECALCULATED" if allow_recalculate else "PROCESSED",
            is_latest=True,
        )

    for flg in effective_flags:
        RiskIndicator.objects.update_or_create(
            screening=screening,
            algorithm_version=algo,
            question_code=flg["question_code"],
            defaults={
                "result": result,
                "original_response": flg["original_response"],
                "normalized_response": flg["normalized_response"],
                "risk_category": flg["risk_category"],
                "priority_status": flg["priority_status"],
            },
        )

    # P09-03 + Opus F2: Always alert PJ Keswa through the authorized internal safety channel when
    # critical safety items (Q8-Q11) are answered 'Ya' — BOTH when Q7-Q11 is authorized (IMMEDIATE_SAFETY_REVIEW)
    # AND when it is not yet authorized (manual safety review).
    if any(f["question_code"] in {"q8", "q9", "q10", "q11"} for f in evaluated["flags"]):
        from apps.notifications.models import Notification
        from apps.notifications.services import notify_role

        if supplemental_authorized:
            alert_title = f"Indikator Keselamatan Segera Q8-Q11 ({screening.screening_code})"
            alert_message = (
                f"Indikator keselamatan prioritas segera (Q8-Q11) terdeteksi pada {screening.screening_code}; "
                "mohon peninjauan dan tindak lanjut klinis segera oleh PJ Keswa sesuai SOP."
            )
        else:
            alert_title = f"Peninjauan Keselamatan Manual Diperlukan ({screening.screening_code})"
            alert_message = (
                f"Respons indikator tambahan terdeteksi pada {screening.screening_code} namun modul Q7-Q11 "
                "belum memiliki persetujuan ganda; mohon peninjauan keselamatan langsung oleh PJ Keswa sesuai SOP."
            )
        notify_role(
            role=User.Role.PJ_KESWA,
            category=Notification.Category.CASE_REVIEW_REQUIRED,
            title=alert_title,
            message=alert_message,
            action_url="/skrining/hasil/",
        )

    # Update screening verification status
    if evaluated["completion_status"] == ScreeningResult.CompletionStatus.COMPLETE:
        screening.verification_status = ScreeningRecord.VerificationStatus.VERIFIED
    else:
        screening.verification_status = ScreeningRecord.VerificationStatus.NEEDS_REVIEW
    screening.instrument_version = algo.version_number
    screening.save(update_fields=["verification_status", "instrument_version"])

    ScoringExecution.objects.create(
        screening=screening,
        algorithm_version=algo,
        executed_by=actor if getattr(actor, "is_authenticated", False) else None,
        execution_source=execution_source,
        processing_status="SUCCESS",
        result_checksum=checksum,
    )
    return result


@transaction.atomic
def recalculate_all_for_algorithm(*, admin_user: User, algo: AlgorithmVersion) -> int:
    """Controlled Administrator-only recalculation preserving original algorithm versions on historical records."""
    if not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat menjalankan rekalkulasi historis.")
    # Enforce algorithm production/status/integrity authorization BEFORE touching any screening records!
    algo = assert_algorithm_authorized_for_scoring(
        algo=algo,
        instrument_code=algo.instrument.code,
    )
    count = 0
    for scr in ScreeningRecord.objects.select_related("participant").filter(instrument_code=algo.instrument.code):
        res = score_screening_record(
            screening=scr,
            algorithm=algo,
            actor=admin_user,
            execution_source="ADMIN_RECALCULATION",
            allow_recalculate=True,
        )
        if res is not None:
            count += 1
    record_audit(
        actor=admin_user,
        action="algorithm.recalculated",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Rekalkulasi terkontrol {algo.instrument.code} {algo.version_number} ({count} catatan skrining)",
    )
    return count


@transaction.atomic
def update_screening_consent(
    *,
    actor: User,
    screening: ScreeningRecord,
    new_status: str,
    consent_source: str,
    reason: str,
) -> ScreeningRecord:
    """Audited consent review workflow for resolving UNKNOWN/PENDING consent records safely."""
    if not actor or not getattr(actor, "is_authenticated", False) or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas berwenang yang dapat memverifikasi status persetujuan.")
    if new_status not in ScreeningRecord.ConsentStatus.values:
        raise ValidationError(f"Status persetujuan tidak valid: '{new_status}'.")
    if not (reason or "").strip():
        raise ValidationError("Alasan perubahan status persetujuan wajib diisi.")
    if new_status == ScreeningRecord.ConsentStatus.OBTAINED and not (consent_source or "").strip():
        raise ValidationError("Sumber/bukti persetujuan wajib dicatat untuk status OBTAINED.")

    screening = ScreeningRecord.objects.select_for_update().get(pk=screening.pk)
    prev_status = screening.consent_status
    screening.consent_status = new_status
    screening.consent_source = (consent_source or "").strip()[:120]
    screening.consent_recorded_by = actor
    screening.consent_timestamp = (
        timezone.now()
        if new_status in {ScreeningRecord.ConsentStatus.OBTAINED, ScreeningRecord.ConsentStatus.DECLINED}
        else None
    )

    revoked_results = 0
    revoked_risks = 0
    if new_status == ScreeningRecord.ConsentStatus.DECLINED:
        # P09-01: Remove raw clinical answers AND deactivate any previously computed results/risks on refusal/revocation.
        screening.raw_responses = {}
        screening.verification_status = ScreeningRecord.VerificationStatus.VERIFIED
        revoked_results = ScreeningResult.objects.filter(screening=screening, is_latest=True).update(
            is_latest=False,
            processing_status="REVOKED_DECLINED",
        )
        revoked_risks, _ = RiskIndicator.objects.filter(screening=screening).delete()
    elif new_status in {ScreeningRecord.ConsentStatus.UNKNOWN, ScreeningRecord.ConsentStatus.PENDING}:
        screening.verification_status = ScreeningRecord.VerificationStatus.NEEDS_REVIEW
        revoked_results = ScreeningResult.objects.filter(screening=screening, is_latest=True).update(
            is_latest=False,
            processing_status="HELD_CONSENT_REVIEW",
        )
        revoked_risks, _ = RiskIndicator.objects.filter(screening=screening).delete()

    screening.save(
        update_fields=[
            "consent_status",
            "consent_source",
            "consent_recorded_by",
            "consent_timestamp",
            "raw_responses",
            "verification_status",
        ]
    )
    record_audit(
        actor=actor,
        action="screening.consent_updated",
        object_type="ScreeningRecord",
        object_id=screening.id,
        summary=f"Memperbarui persetujuan {screening.screening_code}: {prev_status} -> {new_status}",
        metadata={
            "previous_status": prev_status,
            "new_status": new_status,
            "consent_source": screening.consent_source,
            "reason": reason.strip()[:200],
            "revoked_results": revoked_results,
            "revoked_risks": revoked_risks,
        },
    )

    if new_status == ScreeningRecord.ConsentStatus.OBTAINED and screening.raw_responses:
        # Allow recalculation so results previously deactivated on PENDING/UNKNOWN are reactivated
        # and active RiskIndicator rows are cleanly restored under the same algorithm version.
        score_screening_record(
            screening=screening,
            actor=actor,
            execution_source="CONSENT_REVIEW",
            allow_recalculate=True,
        )
    return screening
