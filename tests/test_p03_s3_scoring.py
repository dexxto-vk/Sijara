"""Comprehensive automated test suite for SIJARA P03 — Stage S3: Clinical Scoring Engine (MMYS 10-18)."""
import datetime
import re
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.accounts.models import User
from apps.imports.models import ImportBatch
from apps.imports.services import commit_import_batch, stage_import_batch
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.schools.models import School, SchoolMembership
from apps.screening.mmys_reference import MMYS_10_18_SCORING_RULES
from apps.screening.models import AlgorithmVersion, RiskIndicator, ScoringExecution, ScreeningResult
from apps.screening.selectors import (
    SIMULATION_WARNING_TEXT,
    TEACHER_GENERALIZED_RISK_STATUS,
    get_dashboard_scoring_stats,
    visible_teacher_results_sanitized,
)
from apps.screening.services import (
    activate_production_version,
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    evaluate_answers_against_rules,
    normalize_binary_answer,
    recalculate_all_for_algorithm,
    record_clinical_sign_off,
    score_screening_record,
    submit_for_clinical_sign_off,
    validate_algorithm_version,
)


def _make_user(email: str, role: str, *, school: School | None = None) -> User:
    u = User.objects.create_user(
        email=email,
        full_name=f"User {role}",
        password="StrongPassword123!",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        assigned_school=school,
    )
    if school is not None:
        SchoolMembership.objects.get_or_create(user=u, school=school)
    return u


def _make_period() -> ReportingPeriod:
    return ReportingPeriod.objects.create(
        label="November 2026",
        year=2026,
        month=11,
        start_date=datetime.date(2026, 11, 1),
        end_date=datetime.date(2026, 11, 30),
    )


def _setup_active_simulation_mmys(admin_user: User, version: str = "v1.0-sim") -> AlgorithmVersion:
    inst, _ = ensure_default_mmys_instrument()
    algo = create_algorithm_draft(
        admin_user=admin_user,
        instrument=inst,
        version_number=version,
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Buku Saku Skrining Kemenkes 2026 & skrining mmys.xlsx",
        change_description="Inisialisasi MMYS 10-18 v1.0 untuk simulasi",
    )
    report = validate_algorithm_version(admin_user=admin_user, algo=algo)
    assert report["all_passed"] is True
    assert report["total"] == 21
    return activate_simulation_version(admin_user=admin_user, algo=algo)


@pytest.mark.parametrize(
    "pattern,expected",
    list(MMYS_10_18_SCORING_RULES["domains"]["anxiety"]["pattern_map"].items()),
)
def test_mmys_all_8_anxiety_patterns(pattern, expected):
    """Verify every single one of the 8 MMYS anxiety combinations (Q1-Q3)."""
    p1, p2, p3 = pattern.split("|")
    answers = {
        "q1": p1,
        "q2": p2,
        "q3": p3,
        "q4": "Tidak",
        "q5": "Tidak",
        "q6": "Tidak",
    }
    res = evaluate_answers_against_rules(answers, MMYS_10_18_SCORING_RULES)
    assert res["anxiety_category"] == expected
    assert res["depression_category"] == "NORMAL"
    assert res["completion_status"] == "COMPLETE"


@pytest.mark.parametrize(
    "pattern,expected",
    list(MMYS_10_18_SCORING_RULES["domains"]["depression"]["pattern_map"].items()),
)
def test_mmys_all_8_depression_patterns(pattern, expected):
    """Verify every single one of the 8 MMYS depression combinations (Q4-Q6)."""
    p4, p5, p6 = pattern.split("|")
    answers = {
        "q1": "Tidak",
        "q2": "Tidak",
        "q3": "Tidak",
        "q4": p4,
        "q5": p5,
        "q6": p6,
    }
    res = evaluate_answers_against_rules(answers, MMYS_10_18_SCORING_RULES)
    assert res["depression_category"] == expected
    assert res["anxiety_category"] == "NORMAL"
    assert res["completion_status"] == "COMPLETE"


def test_mmys_normalization_incomplete_and_invalid_independent_domains():
    """Incomplete or invalid items must never be silently classified as NORMAL, and domains stay independent."""
    assert normalize_binary_answer("Ya") == "Ya"
    assert normalize_binary_answer("Y") == "Ya"
    assert normalize_binary_answer("1") == "Ya"
    assert normalize_binary_answer("Tidak") == "Tidak"
    assert normalize_binary_answer("0") == "Tidak"
    assert normalize_binary_answer("") is None
    assert normalize_binary_answer("Mungkin") == "INVALID"

    # Anxiety incomplete (q2 blank), Depression valid (Ya|Ya|Ya -> BERAT)
    res_inc = evaluate_answers_against_rules(
        {"Q1": "Ya", "Q2": "", "Q3": "Tidak", "Q4": "Ya", "Q5": "Ya", "Q6": "Ya"},
        MMYS_10_18_SCORING_RULES,
    )
    assert res_inc["anxiety_category"] == "INCOMPLETE"
    assert res_inc["depression_category"] == "BERAT"
    assert res_inc["completion_status"] == "INCOMPLETE"

    # Depression invalid (q5 = "Mungkin"), Anxiety valid (Tidak|Tidak|Tidak -> NORMAL)
    res_inv = evaluate_answers_against_rules(
        {"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Mungkin", "Q6": "Tidak"},
        MMYS_10_18_SCORING_RULES,
    )
    assert res_inv["anxiety_category"] == "NORMAL"
    assert res_inv["depression_category"] == "INVALID"
    assert res_inv["completion_status"] == "INVALID"


def test_mmys_q7_to_q11_independent_risk_indicators():
    """Q7-Q11 risk items are stored independently without merging into anxiety/depression scores."""
    for code, meta in MMYS_10_18_SCORING_RULES["risk_indicators"].items():
        answers = {f"q{i}": "Tidak" for i in range(1, 12)}
        answers[code] = "Ya"
        res = evaluate_answers_against_rules(answers, MMYS_10_18_SCORING_RULES)
        assert res["anxiety_category"] == "NORMAL"
        assert res["depression_category"] == "NORMAL"
        assert len(res["flags"]) == 1
        assert res["flags"][0]["question_code"] == code
        assert res["flags"][0]["risk_category"] == meta["category"]
        assert res["flags"][0]["priority_status"] == meta["priority"]


@pytest.mark.django_db
def test_algorithm_5_stage_lifecycle_production_gate_and_immutability():
    """Enforce 5-stage lifecycle, PJ Keswa sign-off gate, handbook review gate, and immutability."""
    admin = _make_user("admin.s3@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj.s3@sijara.local", User.Role.PJ_KESWA)
    nakes = _make_user("nakes.s3@sijara.local", User.Role.NAKES)

    inst, _ = ensure_default_mmys_instrument()
    algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number="v1.0-prod-gate",
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Buku Saku 2026",
        change_description="Draft awal untuk uji gerbang produksi",
    )
    assert algo.status == AlgorithmVersion.Status.DRAFT

    # Cannot activate simulation before validation
    with pytest.raises(ValidationError):
        activate_simulation_version(admin_user=admin, algo=algo)

    # Non-admin cannot validate
    with pytest.raises(PermissionDenied):
        validate_algorithm_version(admin_user=nakes, algo=algo)

    report = validate_algorithm_version(admin_user=admin, algo=algo)
    assert report["all_passed"] is True
    assert algo.status == AlgorithmVersion.Status.VALIDATED_SIMULATION

    # Published/validated version is immutable (cannot mutate scoring_rules)
    algo.scoring_rules = {"tampered": True}
    with pytest.raises(ValidationError):
        algo.save()
    algo.refresh_from_db()

    # Activate simulation
    activate_simulation_version(admin_user=admin, algo=algo)
    assert algo.status == AlgorithmVersion.Status.ACTIVE_SIMULATION

    # Cannot activate production directly without handbook review & PJ Keswa sign-off
    with pytest.raises(ValidationError):
        activate_production_version(admin_user=admin, algo=algo)

    # Submitting for clinical sign-off requires handbook_reviewed=True
    with pytest.raises(ValidationError):
        submit_for_clinical_sign_off(admin_user=admin, algo=algo, handbook_reviewed=False)

    submit_for_clinical_sign_off(admin_user=admin, algo=algo, handbook_reviewed=True)
    assert algo.status == AlgorithmVersion.Status.PENDING_CLINICAL_SIGN_OFF

    # Still blocked from production before PJ Keswa signs off
    with pytest.raises(ValidationError):
        activate_production_version(admin_user=admin, algo=algo)

    # Admin or Nakes cannot perform clinical sign-off (PJ Keswa only)
    with pytest.raises(PermissionDenied):
        record_clinical_sign_off(pj_user=admin, algo=algo, notes="Bukan PJ Keswa")
    with pytest.raises(PermissionDenied):
        record_clinical_sign_off(pj_user=nakes, algo=algo, notes="Bukan PJ Keswa")

    # PJ Keswa performs clinical sign-off
    record_clinical_sign_off(
        pj_user=pj,
        algo=algo,
        notes="Terverifikasi sesuai Buku Saku Skrining Kesehatan Jiwa 2026.",
    )
    algo.refresh_from_db()
    assert algo.clinical_sign_off_by == pj

    # Now Admin can activate production
    activate_production_version(admin_user=admin, algo=algo)
    algo.refresh_from_db()
    assert algo.status == AlgorithmVersion.Status.ACTIVE_PRODUCTION


@pytest.mark.django_db
def test_auto_scoring_reproducibility_history_and_recalculation():
    """Auto-score on encounter creation, skip duplicates, and preserve history on Admin recalculation."""
    admin = _make_user("admin.recalc@sijara.local", User.Role.ADMIN)
    nakes = _make_user("nakes.recalc@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    period = _make_period()

    algo_v1 = _setup_active_simulation_mmys(admin, version="v1.0-sim")
    participant = create_participant_with_enrollment(
        actor=nakes,
        full_name="Siswa Uji Auto Skor",
        school=school,
        grade=8,
        dob=datetime.date(2012, 5, 10),
        nik_plain="3174061010120001",
    )
    AlgorithmVersion.objects.filter(pk=algo_v1.pk).update(supplemental_module_approved=True)
    rec = record_screening_encounter(
        actor=nakes,
        participant=participant,
        school=school,
        period=period,
        screening_date=datetime.date(2026, 11, 15),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        supplemental_indicators_approved=True,
        raw_responses={
            "Q1": "Ya", "Q2": "Tidak", "Q3": "Ya",
            "Q4": "Ya", "Q5": "Ya", "Q6": "Ya",
            "Q7": "Tidak", "Q8": "Ya", "Q9": "Tidak", "Q10": "Ya", "Q11": "Tidak",
        },
    )
    # Auto-scored on creation
    res1 = ScreeningResult.objects.get(screening=rec, algorithm_version=algo_v1)
    assert res1.anxiety_category == "BERAT"
    assert res1.depression_category == "BERAT"
    assert res1.is_latest is True
    assert set(res1.risk_indicators.values_list("question_code", flat=True)) == {"q8", "q10"}

    # Re-running score_screening_record without allow_recalculate skips duplicate execution
    res_dup = score_screening_record(screening=rec, algorithm=algo_v1, actor=nakes)
    assert res_dup.id == res1.id
    assert ScoringExecution.objects.filter(screening=rec, processing_status="SKIPPED_EXISTING").count() == 1

    # New algorithm version recalculation (Admin only) preserves v1 history
    algo_v2 = _setup_active_simulation_mmys(admin, version="v1.1-sim")
    with pytest.raises(PermissionDenied):
        recalculate_all_for_algorithm(admin_user=nakes, algo=algo_v2)

    count = recalculate_all_for_algorithm(admin_user=admin, algo=algo_v2)
    assert count == 1
    res1.refresh_from_db()
    res2 = ScreeningResult.objects.get(screening=rec, algorithm_version=algo_v2)
    assert res1.is_latest is False
    assert res2.is_latest is True
    assert ScreeningResult.objects.filter(screening=rec).count() == 2


@pytest.mark.django_db
def test_teacher_portal_strict_isolation_and_q7_q11_hiding(client):
    """Teachers must NEVER see Q7-Q11 details, clinical risk terms, NIK, other schools, or Puskesmas scoring routes."""
    admin = _make_user("admin.guru@sijara.local", User.Role.ADMIN)
    nakes = _make_user("nakes.guru@sijara.local", User.Role.NAKES)
    school_a = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    school_b = School.objects.create(name="SMPN 68 Jakarta", level=School.Level.SMP, kelurahan="Cipete Selatan")
    guru_a = _make_user("guru.a@sijara.local", User.Role.GURU, school=school_a)
    period = _make_period()

    _setup_active_simulation_mmys(admin, version="v1.0-sim")

    p_a = create_participant_with_enrollment(
        actor=nakes,
        full_name="Siswa Rahasia Sekolah A",
        school=school_a,
        grade=8,
        dob=datetime.date(2012, 5, 10),
        nik_plain="3174061111120009",
    )
    p_b = create_participant_with_enrollment(
        actor=nakes,
        full_name="Siswa Sekolah Lain B",
        school=school_b,
        grade=9,
        dob=datetime.date(2011, 5, 10),
        nik_plain="3174062222120008",
    )
    record_screening_encounter(
        actor=nakes,
        participant=p_a,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 11, 16),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        raw_responses={
            "Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak",
            "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak",
            "Q7": "Ya", "Q8": "Ya", "Q9": "Ya", "Q10": "Ya", "Q11": "Ya",
        },
    )
    record_screening_encounter(
        actor=nakes,
        participant=p_b,
        school=school_b,
        period=period,
        screening_date=datetime.date(2026, 11, 16),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        raw_responses={
            "Q1": "Ya", "Q2": "Ya", "Q3": "Ya",
            "Q4": "Ya", "Q5": "Ya", "Q6": "Ya",
            "Q7": "Tidak", "Q8": "Tidak", "Q9": "Tidak", "Q10": "Tidak", "Q11": "Tidak",
        },
    )

    # Authorize individual coordination for School A student (P09-02 minimum-necessary gate)
    from apps.cases.services import authorize_school_support, create_case_from_screening

    scr_a = ScreeningRecord.objects.filter(school=school_a).first()
    AlgorithmVersion.objects.filter(status=AlgorithmVersion.Status.ACTIVE_SIMULATION).update(
        supplemental_module_approved=True
    )
    ScreeningRecord.objects.filter(pk=scr_a.pk).update(supplemental_indicators_approved=True)
    scr_a.refresh_from_db()
    score_screening_record(screening=scr_a, actor=admin, allow_recalculate=True)
    case_a = create_case_from_screening(actor=admin, screening=scr_a)
    authorize_school_support(
        actor=admin,
        case=case_a,
        guru_bk_trained_by_puskesmas=True,
        puskesmas_feasibility_assessed=True,
        school_capacity_verified=True,
        assigned_school_counselor=guru_a,
        sanitized_guidance_notes="Pendampingan terjadwal.",
    )

    # Selector level check
    safe_rows = visible_teacher_results_sanitized(guru_a)
    assert len(safe_rows) == 1
    assert safe_rows[0]["participant_name"] == "Siswa Rahasia Sekolah A"
    assert safe_rows[0]["generalized_risk_status"] == TEACHER_GENERALIZED_RISK_STATUS
    assert "nik" not in safe_rows[0]
    assert "raw_responses" not in safe_rows[0]
    assert "risk_indicators" not in safe_rows[0]

    # HTTP level check for GURU
    client.force_login(guru_a)
    assert client.get(reverse("screening:algorithms")).status_code == 403
    assert client.get(reverse("screening:results")).status_code == 403

    for route_name in ("accounts:guru_dashboard", "accounts:guru_hasil", "accounts:guru_risiko"):
        resp = client.get(reverse(route_name))
        assert resp.status_code == 200
        body = resp.content.decode("utf-8")
        # Simulation warning must be displayed throughout simulation environment
        assert SIMULATION_WARNING_TEXT in body
        # Other school student must never appear
        assert "Siswa Sekolah Lain B" not in body
        # NIK must never appear
        assert "3174061111120009" not in body
        # Strip random CSRF token values so 2-char codes like q9 never match random tokens
        body_clean = re.sub(r'name="csrfmiddlewaretoken"[^>]*>', "", body)
        for forbidden in ("Q7", "Q8", "Q9", "Q10", "Q11", "bunuh diri", "menyakiti diri", "halusinasi", "narkoba"):
            assert not re.search(rf"\b{re.escape(forbidden)}\b", body_clean, flags=re.IGNORECASE)

    resp_risiko = client.get(reverse("accounts:guru_risiko"))
    assert TEACHER_GENERALIZED_RISK_STATUS in resp_risiko.content.decode("utf-8")

    # Nakes can access /skrining/hasil/ with Q7-Q11 details, but NOT /skrining/algoritma/
    client.force_login(nakes)
    assert client.get(reverse("screening:algorithms")).status_code == 403
    resp_nakes_results = client.get(reverse("screening:results"))
    assert resp_nakes_results.status_code == 200
    nakes_body = resp_nakes_results.content.decode("utf-8")
    assert "q8" in nakes_body.lower()
    assert "q11" in nakes_body.lower()


@pytest.mark.django_db
def test_dashboard_anti_double_counting_and_csv_import_auto_scoring(client):
    """Dashboard distinguishes total screenings vs unique participants; CSV import auto-scores rows."""
    admin = _make_user("admin.dash@sijara.local", User.Role.ADMIN)
    school = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    period = _make_period()
    _setup_active_simulation_mmys(admin, version="v1.0-sim")

    # 1 participant screened twice -> total_screenings=2, unique_participants=1
    p = create_participant_with_enrollment(
        actor=admin, full_name="Peserta Ganda", school=school, grade=8, dob=datetime.date(2012, 5, 10)
    )
    for day in (10, 20):
        record_screening_encounter(
            actor=admin,
            participant=p,
            school=school,
            period=period,
            screening_date=datetime.date(2026, 11, day),
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
        )

    stats = get_dashboard_scoring_stats(user=admin)
    assert stats["total_screenings"] == 2
    assert stats["unique_participants"] == 1

    # Import synthetic CSV fixture and confirm automatic scoring runs
    fixture_path = Path(__file__).resolve().parent / "fixtures" / "sample_mmys_q1_q11_sintetis.csv"
    with fixture_path.open("rb") as f:
        batch = stage_import_batch(
            actor=admin,
            file_name=fixture_path.name,
            file_bytes=f.read(),
            dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
            period=period,
        )
    AlgorithmVersion.objects.filter(status=AlgorithmVersion.Status.ACTIVE_SIMULATION).update(
        supplemental_module_approved=True
    )
    commit_import_batch(actor=admin, batch=batch, supplemental_indicators_approved=True)
    assert ScreeningResult.objects.count() >= 7
    assert RiskIndicator.objects.filter(question_code="q8").exists()
    assert RiskIndicator.objects.filter(question_code="q11").exists()

    # Dashboard renders with real stats & simulation warning
    client.force_login(admin)
    resp = client.get(reverse("accounts:puskesmas_dashboard"))
    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert SIMULATION_WARNING_TEXT in html
    assert "Distribusi Gejala Ansietas" in html
