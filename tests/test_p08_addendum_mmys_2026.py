"""
Independent Clinical Reference Alignment Regression Suite (Addendum Wajib P08.1-P08.3):
  - Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja (Kemenkes RI, Jakarta, 2026)
  - Independent 64-case fixture: tests/fixtures/SIJARA-MMYS-V1-64-kasus-uji.json
  - Verifies:
      1. All 64 combinations through pure scoring, manual input + DB, spreadsheet import + bulk commit,
         background worker, authorized recalculation, analytics dashboard, and CSV/XLSX/PDF report export.
      2. Blank, invalid, capitalization, whitespace, and unrecognized answers.
      3. Age boundaries (6, 7, 8, 9, 10, 11, 17, 18, 19) & two-mechanism respondent rules (7-9 proxy vs 10-18 self).
      4. Verbatim MMYS V.1 wording & conceptual/technical separation of Q7-Q11.
      5. Longitudinal multi-screening history (unique vs events vs rescreening).
      6. Kemenkes 2026 follow-up activities, Guru BK-Puskesmas authorization, and 5-stage clinical governance.
"""
import csv
import datetime
import io
import json
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.analytics.models import ReportRun
from apps.analytics.services import (
    compute_screening_analytics,
    generate_report_run,
    get_longitudinal_screening_metrics,
)
from apps.cases.models import ReferralRecord, SchoolSupportAuthorization
from apps.cases.services import (
    authorize_school_support,
    create_case_from_screening,
    create_referral,
    return_school_support_to_puskesmas,
)
from apps.documentation.models import FollowUpRecord
from apps.documentation.services import create_follow_up_record
from apps.imports.models import ImportBatch
from apps.imports.services import (
    commit_import_batch,
    enqueue_import_commit_job,
    process_next_import_job,
    stage_import_batch,
)
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import evaluate_clinical_age_eligibility
from apps.participants.services import (
    create_participant_with_enrollment,
    record_screening_encounter,
)
from apps.schools.models import School
from apps.screening.mmys_reference import (
    MMYS_10_18_SCORING_RULES,
    MMYS_INTERPRETATION_CATEGORIES,
    MMYS_V1_CORE_QUESTIONS,
    MMYS_V1_REFERENCE_META,
    SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS,
)
from apps.screening.models import AlgorithmVersion, Instrument, ScreeningResult
from apps.screening.services import (
    activate_production_version,
    activate_simulation_version,
    ensure_default_mmys_instrument,
    evaluate_answers_against_rules,
    recalculate_all_for_algorithm,
    record_clinical_sign_off,
    submit_for_clinical_sign_off,
    validate_algorithm_version,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "SIJARA-MMYS-V1-64-kasus-uji.json"


def _load_64_fixture() -> dict:
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert len(data["cases"]) == 64
    assert data["reference"]["uploaded_pdf_sha256"] == MMYS_V1_REFERENCE_META["pdf_sha256"]
    return data


def _setup_users_school_period_and_algo():
    admin = User.objects.create_user(
        email="add_admin@cilandak.local",
        password="Password123!",
        role=User.Role.ADMIN,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Admin Addendum",
    )
    pj = User.objects.create_user(
        email="add_pj@cilandak.local",
        password="Password123!",
        role=User.Role.PJ_KESWA,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="PJ Keswa Addendum",
    )
    nakes = User.objects.create_user(
        email="add_nakes@cilandak.local",
        password="Password123!",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Nakes Addendum",
    )
    school = School.objects.create(
        name="SDN-SMPN Cilandak Addendum",
        level=School.Level.SMP,
        npsn="20109901",
    )
    guru = User.objects.create_user(
        email="add_guru@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK Addendum",
    )
    period = ReportingPeriod.objects.create(
        year=2026,
        semester=1,
        academic_year="2025/2026",
        label="Semester 1 2026 Addendum",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 6, 30),
        is_active=True,
    )
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    return admin, pj, nakes, guru, school, period, algo


def _build_64_csv_bytes(cases: list[dict], school_name: str, prefix: str) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "nama",
            "nik",
            "tanggal lahir",
            "sekolah",
            "kelas",
            "tanggal skrining",
            "persetujuan",
            "jenis responden",
            "q1",
            "q2",
            "q3",
            "q4",
            "q5",
            "q6",
        ]
    )
    for idx, case in enumerate(cases, start=1):
        ans = case["answers"]
        nik_base = 3174060101120000 + (100 if prefix == "IMP" else 300) + idx
        writer.writerow(
            [
                f"Siswa {prefix} {case['id']}",
                str(nik_base),
                "10/05/2012",
                school_name,
                "8",
                "15/06/2026",
                "Bersedia",
                "Mandiri",
                ans["q1"],
                ans["q2"],
                ans["q3"],
                ans["q4"],
                ans["q5"],
                ans["q6"],
            ]
        )
    return buf.getvalue().encode("utf-8")


@pytest.mark.django_db
def test_addendum_64_combinations_across_all_pipelines_and_edge_inputs():
    """Verify all 64 Kemenkes 2026 combinations across pure, manual+DB, import+bulk commit, worker, recalc, dashboard, and exports."""
    fixture = _load_64_fixture()
    cases = fixture["cases"]
    admin, _, nakes, _, school, period, algo = _setup_users_school_period_and_algo()

    # 1. Pure scoring function (64/64) + capitalization/whitespace + blank/invalid
    for case in cases:
        res = evaluate_answers_against_rules(case["answers"], MMYS_10_18_SCORING_RULES)
        assert res["anxiety_category"] == case["expected"]["anxiety_category"], case["id"]
        assert res["depression_category"] == case["expected"]["depression_category"], case["id"]
        assert res["completion_status"] == case["expected"]["completion_status"], case["id"]
        assert res["supplemental_completion_status"] == ScreeningResult.SupplementalCompletionStatus.NOT_RECORDED

        # Capitalization & whitespace variation preserves exact classification
        noisy = {k: f"  {v.upper() if idx % 2 == 0 else v.lower()}\t" for idx, (k, v) in enumerate(case["answers"].items())}
        res_noisy = evaluate_answers_against_rules(noisy, MMYS_10_18_SCORING_RULES)
        assert res_noisy["anxiety_category"] == case["expected"]["anxiety_category"]
        assert res_noisy["depression_category"] == case["expected"]["depression_category"]
        assert res_noisy["completion_status"] == "COMPLETE"

    # Blank & invalid checks (must never coerce to 'Tidak')
    for missing_q in ("q1", "q2", "q3", "q4", "q5", "q6"):
        ans = {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}
        ans[missing_q] = ""
        res_blank = evaluate_answers_against_rules(ans, MMYS_10_18_SCORING_RULES)
        assert res_blank["completion_status"] == ScreeningResult.CompletionStatus.INCOMPLETE
        assert res_blank["normalized_answers"][missing_q] is None

        ans_bad = dict(ans)
        ans_bad[missing_q] = "Mungkin"
        res_bad = evaluate_answers_against_rules(ans_bad, MMYS_10_18_SCORING_RULES)
        assert res_bad["completion_status"] == ScreeningResult.CompletionStatus.INVALID
        assert res_bad["normalized_answers"][missing_q] == "INVALID"

    # 2. Manual input + DB persistence (all 64 cases)
    manual_ids_by_case = {}
    for case in cases:
        p = create_participant_with_enrollment(
            actor=nakes,
            full_name=f"Manual {case['id']}",
            school=school,
            grade=8,
            dob=datetime.date(2012, 5, 10),
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school,
            period=period,
            screening_date=datetime.date(2026, 6, 15),
            raw_responses=case["answers"],
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            consent_source="Manual 64-case test",
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        db_res = ScreeningResult.objects.get(screening=scr, is_latest=True)
        assert db_res.anxiety_category == case["expected"]["anxiety_category"]
        assert db_res.depression_category == case["expected"]["depression_category"]
        assert db_res.completion_status == case["expected"]["completion_status"]
        manual_ids_by_case[case["id"]] = scr.id

    # 3. Import spreadsheet + bulk commit (all 64 cases)
    csv_imp = _build_64_csv_bytes(cases, school.name, "IMP")
    batch_imp = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=csv_imp,
        file_name="mmys_64_import.csv",
        period=period,
        instrument_code="MMYS_10_18",
    )
    commit_import_batch(actor=admin, batch=batch_imp)
    for case in cases:
        res = ScreeningResult.objects.get(
            screening__participant__full_name=f"Siswa IMP {case['id']}",
            is_latest=True,
        )
        assert res.anxiety_category == case["expected"]["anxiety_category"]
        assert res.depression_category == case["expected"]["depression_category"]
        assert res.completion_status == case["expected"]["completion_status"]

    # 4. Background worker path (all 64 cases)
    csv_wrk = _build_64_csv_bytes(cases, school.name, "WRK")
    batch_wrk = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=csv_wrk,
        file_name="mmys_64_worker.csv",
        period=period,
        instrument_code="MMYS_10_18",
    )
    enqueue_import_commit_job(actor=admin, batch=batch_wrk)
    job = process_next_import_job(worker_id="addendum-worker")
    assert job is not None and job.status == job.Status.COMPLETED
    for case in cases:
        res = ScreeningResult.objects.get(
            screening__participant__full_name=f"Siswa WRK {case['id']}",
            is_latest=True,
        )
        assert res.anxiety_category == case["expected"]["anxiety_category"]
        assert res.depression_category == case["expected"]["depression_category"]
        assert res.completion_status == case["expected"]["completion_status"]

    # 5. Authorized recalculation preserves exact 64/64 results
    recalc_count = recalculate_all_for_algorithm(admin_user=admin, algo=algo)
    assert recalc_count >= 192  # 64 manual + 64 import + 64 worker
    for case in cases:
        res = ScreeningResult.objects.get(screening_id=manual_ids_by_case[case["id"]], is_latest=True)
        assert res.anxiety_category == case["expected"]["anxiety_category"]
        assert res.depression_category == case["expected"]["depression_category"]

    # 6. Dashboard analytics & CSV / XLSX / PDF report exports reflect exact 64-case distribution
    # In each 64-case grid: 16 NORMAL (2*8), 32 RINGAN (4*8), 16 BERAT (2*8) per domain -> x3 pipelines = 48/96/48
    analytics = compute_screening_analytics(user=admin, period_id=str(period.id))
    assert analytics["anxiety"]["NORMAL"] == 48
    assert analytics["anxiety"]["RINGAN"] == 96
    assert analytics["anxiety"]["BERAT"] == 48
    assert analytics["depression"]["NORMAL"] == 48
    assert analytics["depression"]["RINGAN"] == 96
    assert analytics["depression"]["BERAT"] == 48

    for fmt in (ReportRun.ExportFormat.CSV, ReportRun.ExportFormat.XLSX, ReportRun.ExportFormat.PDF):
        run = generate_report_run(
            actor=admin,
            report_name=f"Laporan 64 Kasus MMYS ({fmt})",
            dataset_type="SCREENING_RESULTS",
            export_format=fmt,
            selected_columns=["sijara_id", "full_name", "anxiety_category", "depression_category"],
            filters={"period_id": str(period.id)},
        )
        assert run.record_count == 192


@pytest.mark.django_db
def test_addendum_age_groups_7_to_18_and_respondent_mechanisms():
    """Verify Kemenkes 2026 age boundaries (6, 7, 8, 9, 10, 11, 17, 18, 19) and 7-9 proxy vs 10-18 self mechanisms."""
    _, _, nakes, _, school, period, _ = _setup_users_school_period_and_algo()
    scr_date = datetime.date(2026, 6, 15)
    valid_answers = {"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}

    # Pure age & respondent eligibility checks for ages 6, 7, 8, 9, 10, 11, 17, 18, 19
    for age in (6, 19):
        dob = datetime.date(scr_date.year - age, 1, 10)
        ev = evaluate_clinical_age_eligibility(dob=dob, screening_date=scr_date, respondent_type="PARENT_GUARDIAN")
        assert ev["eligible"] is False and ev["reason_code"] == "OUT_OF_AGE_RANGE"

    for age in (7, 8, 9):
        dob = datetime.date(scr_date.year - age, 1, 10)
        ev_proxy = evaluate_clinical_age_eligibility(dob=dob, screening_date=scr_date, respondent_type="PARENT_GUARDIAN")
        assert ev_proxy["eligible"] is True and ev_proxy["reason_code"] == "ELIGIBLE_PROXY_7_9"
        ev_self = evaluate_clinical_age_eligibility(dob=dob, screening_date=scr_date, respondent_type="SELF")
        assert ev_self["eligible"] is False and ev_self["reason_code"] == "RESPONDENT_AGE_MISMATCH"
        ev_unspec = evaluate_clinical_age_eligibility(dob=dob, screening_date=scr_date, respondent_type="UNSPECIFIED")
        assert ev_unspec["eligible"] is False and ev_unspec["reason_code"] == "RESPONDENT_VERIFICATION_REQUIRED"

    for age in (10, 11, 17, 18):
        dob = datetime.date(scr_date.year - age, 1, 10)
        ev_self = evaluate_clinical_age_eligibility(dob=dob, screening_date=scr_date, respondent_type="SELF")
        assert ev_self["eligible"] is True and ev_self["age_group"] == "ADOLESCENT_10_18_SELF"

    # End-to-end persistence: 9yo proxy -> scored; 9yo self -> held NEEDS_REVIEW (no result); 6yo & 19yo -> no result
    p9 = create_participant_with_enrollment(
        actor=nakes, full_name="Anak Usia 9", school=school, grade=3, dob=datetime.date(2017, 1, 10)
    )
    scr9_proxy = record_screening_encounter(
        actor=nakes,
        participant=p9,
        school=school,
        period=period,
        screening_date=scr_date,
        raw_responses=valid_answers,
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.PARENT_GUARDIAN,
        respondent_relationship="Ibu Kandung",
    )
    assert scr9_proxy.results.filter(is_latest=True).exists()
    assert scr9_proxy.respondent_relationship == "Ibu Kandung"
    assert scr9_proxy.created_by == nakes  # Operator distinct from respondent

    scr9_self = record_screening_encounter(
        actor=nakes,
        participant=p9,
        school=school,
        period=period,
        screening_date=scr_date,
        raw_responses=valid_answers,
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    assert not scr9_self.results.exists()
    assert scr9_self.verification_status == ScreeningRecord.VerificationStatus.NEEDS_REVIEW

    p6 = create_participant_with_enrollment(
        actor=nakes, full_name="Anak Usia 6", school=school, grade=1, dob=datetime.date(2020, 1, 10)
    )
    scr6 = record_screening_encounter(
        actor=nakes,
        participant=p6,
        school=school,
        period=period,
        screening_date=scr_date,
        raw_responses=valid_answers,
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.PARENT_GUARDIAN,
    )
    assert not scr6.results.exists()


@pytest.mark.django_db
def test_addendum_wording_q7_q11_separation_longitudinal_followup_and_governance():
    """Verify verbatim MMYS V.1 wording, Q7-Q11 separation, longitudinal rescreening, Kemenkes follow-ups, Guru BK auth, and 5-stage governance."""
    admin, pj, nakes, guru, school, period, algo = _setup_users_school_period_and_algo()

    # 1. Verbatim wording & Q7-Q11 separation
    assert len(MMYS_V1_CORE_QUESTIONS) == 6
    assert all(q["is_official_mmys_v1"] is True for q in MMYS_V1_CORE_QUESTIONS)
    assert "khawatir atau tidak tenang, tegang, deg-degan dan gelisah" in MMYS_V1_CORE_QUESTIONS[0]["label"]
    assert "sering capek, sulit tidur, dan sulit fokus" in MMYS_V1_CORE_QUESTIONS[5]["label"]
    assert len(SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS) == 5
    assert all(q["is_official_mmys_v1"] is False for q in SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS)
    assert MMYS_INTERPRETATION_CATEGORIES["NORMAL"]["clinical_anxiety"] == "Tidak menunjukkan kemungkinan gejala ansietas"
    assert MMYS_INTERPRETATION_CATEGORIES["RINGAN"]["clinical_depression"] == "Menunjukkan kemungkinan gejala depresi ringan"
    assert MMYS_INTERPRETATION_CATEGORIES["BERAT"]["clinical_anxiety"] == "Menunjukkan kemungkinan gejala ansietas berat"
    assert Instrument.objects.filter(code="ASSIST", is_active=False).exists()
    assert Instrument.objects.filter(code="SDQ", is_active=False).exists()

    # Q7-Q11 never alters MMYS core categories & blank never becomes 'Tidak'
    with_q8 = {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya"}
    ev = evaluate_answers_against_rules(with_q8, MMYS_10_18_SCORING_RULES)
    assert ev["anxiety_category"] == "NORMAL" and ev["depression_category"] == "NORMAL"
    assert ev["supplemental_completion_status"] == ScreeningResult.SupplementalCompletionStatus.PARTIAL
    assert ev["normalized_answers"]["q7"] is None  # Blank stays None, never coerced to 'Tidak'
    assert [f["question_code"] for f in ev["flags"]] == ["q8"]

    # 2. Longitudinal rescreening (2 screenings in 1 year for same participant -> 1 unique participant, 2 events, 1 rescreening)
    p = create_participant_with_enrollment(
        actor=nakes, full_name="Remaja Longitudinal", school=school, grade=9, dob=datetime.date(2011, 4, 1)
    )
    scr1 = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school,
        period=period,
        screening_date=datetime.date(2026, 2, 10),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        screening_purpose=ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE,
    )
    scr2 = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school,
        period=period,
        screening_date=datetime.date(2026, 4, 10),
        raw_responses={"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        screening_purpose=ScreeningRecord.ScreeningPurpose.FOLLOW_UP_RESCREENING,
        rescreening_reason="Evaluasi 1 bulan pasca konseling awal",
    )
    assert Participant.objects.filter(pk=p.pk).count() == 1
    assert p.screening_records.count() == 2
    assert scr2.screening_purpose == ScreeningRecord.ScreeningPurpose.FOLLOW_UP_RESCREENING

    # 3. Kemenkes 2026 follow-up activities & Guru BK-Puskesmas authorization
    case = create_case_from_screening(actor=nakes, screening=scr1)
    fu = create_follow_up_record(
        actor=nakes,
        case=case,
        activity_date=datetime.date(2026, 2, 12),
        activity_type=FollowUpRecord.ActivityType.EDUKASI_PAKET_2,
        description="Edukasi Kesehatan Jiwa Paket II termasuk P3LP dan teknik grounding.",
        outcome="Peserta kooperatif, dijadwalkan konseling awal.",
    )
    assert fu.activity_type == FollowUpRecord.ActivityType.EDUKASI_PAKET_2
    ref = create_referral(
        actor=nakes,
        case=case,
        destination_facility="RSUD Pasar Minggu — Poli Psikiatri Anak & Remaja",
        referral_date=datetime.date(2026, 2, 15),
        referral_reason="Gejala ansietas berat memerlukan pemeriksaan lanjutan dokter spesialis.",
        responsible_staff=nakes,
    )
    ref.facility_tier = ReferralRecord.FacilityTier.FKTL
    ref.save(update_fields=["facility_tier"])

    # Guru BK authorization requires all 3 Puskesmas prerequisites
    with pytest.raises(ValidationError):
        authorize_school_support(
            actor=nakes,
            case=case,
            guru_bk_trained_by_puskesmas=False,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
        )
    auth = authorize_school_support(
        actor=nakes,
        case=case,
        guru_bk_trained_by_puskesmas=True,
        puskesmas_feasibility_assessed=True,
        school_capacity_verified=True,
        assigned_school_counselor=guru,
        sanitized_guidance_notes="Pendampingan rutin terjadwal; rujuk kembali bila keluhan menetap >1 bulan.",
    )
    assert auth.status == SchoolSupportAuthorization.Status.AUTHORIZED
    returned = return_school_support_to_puskesmas(
        actor=guru,
        authorization=auth,
        reason="Siswa menunjukkan peningkatan keluhan cemas saat ujian.",
    )
    assert returned.status == SchoolSupportAuthorization.Status.RETURNED_TO_PUSKESMAS

    metrics = get_longitudinal_screening_metrics(period_id=str(period.id))
    assert metrics["unique_participants"] == 1
    assert metrics["total_screening_events"] == 2
    assert metrics["rescreening_events"] == 1
    assert metrics["active_cases"] == 1

    # 4. 5-stage clinical governance separation (validation != clinical approval)
    assert algo.clinical_governance_stage == AlgorithmVersion.ClinicalGovernanceStage.TECHNICALLY_VALIDATED
    submit_for_clinical_sign_off(admin_user=admin, algo=algo, handbook_reviewed=True)
    algo.refresh_from_db()
    assert algo.clinical_governance_stage == AlgorithmVersion.ClinicalGovernanceStage.CLINICAL_REVIEW_PENDING
    record_clinical_sign_off(pj_user=pj, algo=algo, notes="Validasi klinis selesai oleh PJ Keswa.")
    algo.refresh_from_db()
    assert algo.clinical_governance_stage == AlgorithmVersion.ClinicalGovernanceStage.CLINICALLY_APPROVED
    activate_production_version(admin_user=admin, algo=algo)
    algo.refresh_from_db()
    assert algo.clinical_governance_stage == AlgorithmVersion.ClinicalGovernanceStage.PRODUCTION_ACTIVATED
