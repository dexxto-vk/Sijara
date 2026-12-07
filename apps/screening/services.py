"""Clinical Scoring Engine services: normalization, declarative MMYS scoring, Q7-Q11 risk flags, algorithm lifecycle governance, and controlled recalculation."""
import hashlib
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.participants.models import ScreeningRecord
from apps.screening.mmys_reference import (
    MMYS_10_18_QUESTIONS,
    MMYS_10_18_SCORING_RULES,
    MMYS_INTERPRETATION_CATEGORIES,
    MMYS_VALIDATION_VECTORS,
)
from apps.screening.models import AlgorithmVersion, Instrument, RiskIndicator, ScoringExecution, ScreeningResult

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

    # Independent Q7-Q11 risk indicators
    risk_cfg = scoring_rules.get("risk_indicators", {})
    detected_flags = []
    has_invalid_risk = False
    for q_code, meta in risk_cfg.items():
        norm_val = normalized.get(q_code)
        orig_val = raw_responses.get(q_code)
        if orig_val is None:
            orig_val = raw_responses.get(q_code.upper(), "")
        if norm_val == "Ya":
            detected_flags.append({
                "question_code": q_code,
                "original_response": str(orig_val),
                "normalized_response": "Ya",
                "risk_category": meta["category"],
                "priority_status": meta["priority"],
            })
        elif norm_val == "INVALID":
            has_invalid_risk = True
            explanations.append(f"Indikator risiko {q_code.upper()} memiliki jawaban tidak valid.")

    if anxiety_cat == ScreeningResult.Category.INVALID or depression_cat == ScreeningResult.Category.INVALID:
        completion = ScreeningResult.CompletionStatus.INVALID
    elif anxiety_cat == ScreeningResult.Category.INCOMPLETE or depression_cat == ScreeningResult.Category.INCOMPLETE:
        completion = ScreeningResult.CompletionStatus.INCOMPLETE
    elif has_invalid_risk:
        completion = ScreeningResult.CompletionStatus.PENDING_REVIEW
    else:
        completion = ScreeningResult.CompletionStatus.COMPLETE

    return {
        "normalized_answers": normalized,
        "anxiety_category": anxiety_cat,
        "depression_category": depression_cat,
        "completion_status": completion,
        "flags": detected_flags,
        "explanation": " ".join(explanations),
    }


def ensure_default_mmys_instrument(*, actor=None) -> tuple[Instrument, AlgorithmVersion]:
    """Create MMYS 10-18 instrument + v1.0 DRAFT if not yet present (plus future-ready inactive PHQ-4 & SRQ-20 entries)."""
    mmys, _ = Instrument.objects.get_or_create(
        code="MMYS_10_18",
        defaults={
            "name": "MMYS (Mini MindHEAR Youth Scale) 10-18 Tahun",
            "min_age": 10,
            "max_age": 18,
            "description": "Instrumen skrining kesehatan jiwa anak dan remaja usia 10-18 tahun (Ansietas Q1-Q3, Depresi Q4-Q6, Indikator Risiko Q7-Q11).",
            "reference_source": "MMYS V.1 (2025) & Buku Saku Skrining Kesehatan Jiwa Anak dan Remaja (2026) — menunggu verifikasi PJ Keswa",
            "is_active": True,
            "created_by": actor if getattr(actor, "is_authenticated", False) else None,
        },
    )
    # Future-ready inactive instrument stubs (no scoring rules activated in S3)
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
    """Prefer ACTIVE_PRODUCTION, otherwise fallback to ACTIVE_SIMULATION."""
    prod = AlgorithmVersion.objects.filter(
        instrument__code=instrument_code, status=AlgorithmVersion.Status.ACTIVE_PRODUCTION
    ).first()
    if prod:
        return prod
    return AlgorithmVersion.objects.filter(
        instrument__code=instrument_code, status=AlgorithmVersion.Status.ACTIVE_SIMULATION
    ).first()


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
    if all_passed:
        algo.status = AlgorithmVersion.Status.VALIDATED_SIMULATION
    algo.save(update_fields=["validation_passed", "validation_report", "status", "updated_at"])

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
    if not algo.validation_passed or algo.status != AlgorithmVersion.Status.VALIDATED_SIMULATION:
        raise ValidationError("Algoritma harus lolos seluruh test vector validasi sebelum aktif di simulasi.")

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
    algo.save(update_fields=["handbook_reviewed", "status", "updated_at"])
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
    algo.save(update_fields=["clinical_sign_off_by", "clinical_sign_off_at", "clinical_sign_off_notes", "updated_at"])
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
    if algo.status != AlgorithmVersion.Status.PENDING_CLINICAL_SIGN_OFF:
        raise ValidationError("Algoritma harus berstatus Menunggu Sign-Off Klinis sebelum aktivasi produksi.")

    AlgorithmVersion.objects.filter(
        instrument=algo.instrument, status=AlgorithmVersion.Status.ACTIVE_PRODUCTION
    ).exclude(id=algo.id).update(status=AlgorithmVersion.Status.DEACTIVATED, deactivated_at=timezone.now())

    algo.status = AlgorithmVersion.Status.ACTIVE_PRODUCTION
    algo.approved_by = admin_user
    algo.activated_at = timezone.now()
    algo.save(update_fields=["status", "approved_by", "activated_at", "updated_at"])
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
    """Deterministically score a ScreeningRecord and persist ScreeningResult + RiskIndicator + ScoringExecution."""
    if screening.consent_status == ScreeningRecord.ConsentStatus.DECLINED:
        return None
    algo = algorithm or get_active_algorithm(screening.instrument_code)
    if algo is None:
        return None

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
    checksum = hashlib.sha256(
        json.dumps(
            {
                "a": evaluated["anxiety_category"],
                "d": evaluated["depression_category"],
                "c": evaluated["completion_status"],
                "f": sorted(f["question_code"] for f in evaluated["flags"]),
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
            explanation=evaluated["explanation"],
            processing_status="RECALCULATED" if allow_recalculate else "PROCESSED",
            is_latest=True,
        )

    for flg in evaluated["flags"]:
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
    count = 0
    for scr in ScreeningRecord.objects.filter(instrument_code=algo.instrument.code):
        score_screening_record(
            screening=scr,
            algorithm=algo,
            actor=admin_user,
            execution_source="ADMIN_RECALCULATION",
            allow_recalculate=True,
        )
        count += 1
    record_audit(
        actor=admin_user,
        action="algorithm.recalculated",
        object_type="AlgorithmVersion",
        object_id=algo.id,
        summary=f"Rekalkulasi terkontrol {algo.instrument.code} {algo.version_number} ({count} catatan skrining)",
    )
    return count
