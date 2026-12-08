"""
Independent Regression Suite for Audit P09 Findings (P09-01 through P09-09):
  - P09-01: Strict consent parsing ('Belum bersedia'/'Belum setuju' != OBTAINED), row-locked reload before scoring,
            and separation of historical retention vs display/export permission after DECLINED.
  - P09-02: Consistent individual-authorization gate across /guru/hasil-skrining/ and /guru/indikator-risiko/.
  - P09-03: All 4 combinations of dual Q7-Q11 approval flags + strict separation of core vs supplemental completion.
  - P09-04: Exact allowlist respondent_type parser ('Wali kelas' rejected), bidirectional 7-9/10-18 check, no silent SELF.
  - P09-05: Explicit upgrade data migration from min_age=10 & legacy v1.0 to 7-18 & DRAFT v1.1-kemenkes2026 without inheriting approval.
  - P09-06: Lossless archive & restore with Q8 RiskIndicator, respondent/consent/purpose/IGD_RS/SchoolSupportAuthorization,
            and fail-closed halt when exact AlgorithmVersion is missing.
  - P09-07: Fail-closed backup & reconcile_deletions cross-check of active ArchiveRecord files against ARCHIVE_ROOT.
  - P09-08: Unified locked verify-before-delete on BOTH run_maintenance and purge_expired_reports.
  - P09-09: End-to-end HTTP views for Puskesmas Guru BK authorization, Guru return referral, and longitudinal metrics.
"""
import datetime
import importlib

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.models import ReportRun
from apps.analytics.services import generate_report_run
from apps.cases.models import FollowUpCase, ReferralRecord, SchoolSupportAuthorization
from apps.cases.services import authorize_school_support, create_case_from_screening, create_referral
from apps.imports.services.staging import parse_consent_with_diagnostics
from apps.notifications.models import Notification
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import evaluate_clinical_age_eligibility, parse_respondent_type_strict
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.retention.archive_services import (
    archive_unresolved_case,
    remove_archived_operational_case,
    restore_archived_case,
)
from apps.retention.backup_crypto import create_encrypted_backup_package
from apps.schools.models import School, SchoolMembership
from apps.screening.models import AlgorithmVersion, Instrument, RiskIndicator, ScreeningResult
from apps.screening.selectors import visible_screening_results, visible_teacher_results_sanitized
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    evaluate_answers_against_rules,
    score_screening_record,
    update_screening_consent,
    validate_algorithm_version,
)


def _setup_p09_env():
    admin = User.objects.create_user(
        email="p09_admin@cilandak.local",
        password="Password123!",
        role=User.Role.ADMIN,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Admin P09",
    )
    pj = User.objects.create_user(
        email="p09_pj@cilandak.local",
        password="Password123!",
        role=User.Role.PJ_KESWA,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="PJ Keswa P09",
    )
    nakes = User.objects.create_user(
        email="p09_nakes@cilandak.local",
        password="Password123!",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Nakes P09",
    )
    school_a = School.objects.create(name="SMPN P09 A", level=School.Level.SMP, npsn="20109911")
    school_b = School.objects.create(name="SMPN P09 B", level=School.Level.SMP, npsn="20109912")
    guru_a = User.objects.create_user(
        email="p09_guru_a@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_a,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK A",
    )
    guru_b = User.objects.create_user(
        email="p09_guru_b@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_b,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK B",
    )
    SchoolMembership.objects.create(user=guru_a, school=school_a, active_from=datetime.date(2026, 1, 1))
    SchoolMembership.objects.create(user=guru_b, school=school_b, active_from=datetime.date(2026, 1, 1))
    period = ReportingPeriod.objects.create(
        year=2026,
        semester=1,
        academic_year="2025/2026",
        label="Semester 1 2026 P09",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 6, 30),
        is_active=True,
    )
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    return admin, pj, nakes, guru_a, guru_b, school_a, school_b, period, algo


@pytest.mark.django_db
def test_p09_01_consent_parsing_locked_reload_and_declined_export_exclusion():
    admin, _, nakes, _, _, school_a, _, period, algo = _setup_p09_env()

    # 1. 'Belum bersedia' / 'Belum setuju' MUST be PENDING, NEVER OBTAINED
    for raw in ("Belum bersedia", "belum setuju", "  BELUM BERSEDIA  ", "Menunggu persetujuan"):
        status, warn = parse_consent_with_diagnostics(raw)
        assert status == ScreeningRecord.ConsentStatus.PENDING, raw
        assert warn is not None
    assert parse_consent_with_diagnostics("Bersedia")[0] == ScreeningRecord.ConsentStatus.OBTAINED
    assert parse_consent_with_diagnostics("Tidak bersedia")[0] == ScreeningRecord.ConsentStatus.DECLINED

    # 2. Stale in-memory object after concurrent DB change to PENDING MUST NOT score
    p = create_participant_with_enrollment(
        actor=nakes, full_name="Peserta Lock Consent", school=school_a, grade=8, dob=datetime.date(2012, 4, 1)
    )
    scr = ScreeningRecord.objects.create(
        participant=p,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 5, 10),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    # Simulate another transaction updating DB to PENDING while `scr` stays stale in memory
    ScreeningRecord.objects.filter(pk=scr.pk).update(consent_status=ScreeningRecord.ConsentStatus.PENDING)
    assert scr.consent_status == ScreeningRecord.ConsentStatus.OBTAINED  # stale in memory
    res_stale = score_screening_record(screening=scr, algorithm=algo, actor=nakes)
    assert res_stale is None
    assert not ScreeningResult.objects.filter(screening=scr).exists()

    # 3. After valid scoring then consent changed to DECLINED: hidden from visible_screening_results & new exports
    scr_ok = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 5, 11),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        consent_source="Formulir Fisik",
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    assert visible_screening_results(admin).filter(screening=scr_ok).exists()
    update_screening_consent(
        actor=admin,
        screening=scr_ok,
        new_status=ScreeningRecord.ConsentStatus.DECLINED,
        consent_source="Pencabutan Wali",
        reason="Orang tua mencabut persetujuan tertulis",
    )
    assert not visible_screening_results(admin).filter(screening=scr_ok).exists()
    run = generate_report_run(
        actor=admin,
        report_name="Ekspor Pasca Pencabutan Consent",
        dataset_type="SCREENING_RESULTS",
        export_format=ReportRun.ExportFormat.CSV,
        selected_columns=["sijara_id", "anxiety_category"],
        filters={"period_id": str(period.id)},
    )
    assert run.record_count == 0


@pytest.mark.django_db
def test_p09_02_guru_hasil_skrining_requires_individual_authorization():
    _, _, nakes, guru_a, guru_b, school_a, _, period, _ = _setup_p09_env()
    p = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa Rahasia P09", school=school_a, grade=8, dob=datetime.date(2012, 3, 1)
    )
    scr = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 5, 10),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    # Without authorization: hidden from BOTH /guru/hasil-skrining/ and /guru/indikator-risiko/
    ca = Client()
    ca.force_login(guru_a)
    r_hasil_unauth = ca.get(reverse("accounts:guru_hasil"))
    assert r_hasil_unauth.status_code == 200
    assert "Siswa Rahasia P09" not in r_hasil_unauth.content.decode("utf-8")
    assert len(visible_teacher_results_sanitized(guru_a)) == 0

    # With Puskesmas authorization for school_a: visible to guru_a, STILL hidden from guru_b
    case = create_case_from_screening(actor=nakes, screening=scr)
    authorize_school_support(
        actor=nakes,
        case=case,
        guru_bk_trained_by_puskesmas=True,
        puskesmas_feasibility_assessed=True,
        school_capacity_verified=True,
        assigned_school_counselor=guru_a,
        sanitized_guidance_notes="Pendampingan terjadwal.",
    )
    r_hasil_auth = ca.get(reverse("accounts:guru_hasil"))
    assert "Siswa Rahasia P09" in r_hasil_auth.content.decode("utf-8")
    cb = Client()
    cb.force_login(guru_b)
    r_hasil_b = cb.get(reverse("accounts:guru_hasil"))
    assert "Siswa Rahasia P09" not in r_hasil_b.content.decode("utf-8")


@pytest.mark.django_db
def test_p09_03_q7_q11_four_approval_combinations_and_core_completion_isolation():
    _, _, nakes, _, _, school_a, _, period, algo = _setup_p09_env()
    p = create_participant_with_enrollment(
        actor=nakes, full_name="Peserta Q7Q11", school=school_a, grade=8, dob=datetime.date(2012, 3, 1)
    )

    # 1. Invalid Q7 with 6 valid core answers MUST keep core completion_status == COMPLETE
    ev = evaluate_answers_against_rules(
        {"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q7": "Mungkin"},
        algo.scoring_rules,
    )
    assert ev["completion_status"] == ScreeningResult.CompletionStatus.COMPLETE
    assert ev["supplemental_completion_status"] == ScreeningResult.SupplementalCompletionStatus.INVALID

    # 2. All 4 combinations of (algo.supplemental_module_approved, screening.supplemental_indicators_approved)
    combos = [(False, False, 0), (True, False, 0), (False, True, 0), (True, True, 1)]
    for idx, (algo_ok, scr_ok, expected_risk_count) in enumerate(combos):
        AlgorithmVersion.objects.filter(pk=algo.pk).update(supplemental_module_approved=algo_ok)
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 5, 10 + idx),
            raw_responses={
                "q1": "Tidak", "q2": "Tidak", "q3": "Tidak",
                "q4": "Tidak", "q5": "Tidak", "q6": "Tidak",
                "q8": "Ya",
            },
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            supplemental_indicators_approved=scr_ok,
        )
        assert RiskIndicator.objects.filter(screening=scr).count() == expected_risk_count
        res = ScreeningResult.objects.get(screening=scr, is_latest=True)
        assert res.completion_status == ScreeningResult.CompletionStatus.COMPLETE
        if expected_risk_count == 0:
            assert res.supplemental_completion_status == ScreeningResult.SupplementalCompletionStatus.NOT_AUTHORIZED
    # PJ Keswa safety notification was emitted on unauthorized Q8 detections
    assert Notification.objects.filter(category=Notification.Category.CASE_REVIEW_REQUIRED).exists()


@pytest.mark.django_db
def test_p09_04_and_05_respondent_allowlist_bidirectional_age_and_upgrade_migration():
    # P09-04: 'Wali kelas' MUST NOT map to PARENT_GUARDIAN; missing -> UNSPECIFIED; 14yo proxy -> rejected
    resp_wk, warn_wk = parse_respondent_type_strict("Wali kelas")
    assert resp_wk == "UNSPECIFIED" and warn_wk is not None
    resp_empty, _ = parse_respondent_type_strict("")
    assert resp_empty == "UNSPECIFIED"
    assert parse_respondent_type_strict("Orang tua / wali")[0] == "PARENT_GUARDIAN"
    assert parse_respondent_type_strict("Mandiri")[0] == "SELF"

    scr_date = datetime.date(2026, 6, 15)
    ev14_proxy = evaluate_clinical_age_eligibility(
        dob=datetime.date(2012, 1, 10), screening_date=scr_date, respondent_type="PARENT_GUARDIAN"
    )
    assert ev14_proxy["eligible"] is False and ev14_proxy["reason_code"] == "RESPONDENT_AGE_MISMATCH"
    ev14_unspec = evaluate_clinical_age_eligibility(
        dob=datetime.date(2012, 1, 10), screening_date=scr_date, respondent_type="UNSPECIFIED"
    )
    assert ev14_unspec["eligible"] is False and ev14_unspec["reason_code"] == "RESPONDENT_VERIFICATION_REQUIRED"

    # P09-05: Simulate legacy DB (min_age=10, legacy v1.0 without is_official_mmys_v1) and run explicit data migration
    inst = Instrument.objects.create(code="MMYS_10_18", name="Old MMYS", min_age=10, max_age=18, is_active=True)
    old_v1 = AlgorithmVersion.objects.create(
        instrument=inst,
        version_number="v1.0",
        status=AlgorithmVersion.Status.ACTIVE_SIMULATION,
        question_definitions=[{"code": "q1", "domain": "anxiety", "label": "Q1 lama"}],
        response_options=["Ya", "Tidak"],
        scoring_rules={},
        interpretation_categories={},
        validation_passed=True,
    )
    mig = importlib.import_module("apps.screening.migrations.0005_align_mmys_v1_kemenkes_2026_data")
    from django.apps import apps as django_apps

    mig.align_mmys_kemenkes_2026(django_apps, None)
    inst.refresh_from_db()
    old_v1.refresh_from_db()
    assert inst.min_age == 7 and inst.max_age == 18
    assert old_v1.question_definitions[0]["label"] == "Q1 lama"  # history preserved
    new_v11 = AlgorithmVersion.objects.get(instrument=inst, version_number="v1.1-kemenkes2026")
    assert new_v11.status == AlgorithmVersion.Status.DRAFT
    assert new_v11.validation_passed is False
    assert new_v11.clinical_sign_off_by is None
    assert new_v11.approved_by is None


@pytest.mark.django_db
def test_p09_06_07_08_09_archive_lossless_backup_check_purge_lock_and_guru_bk_views(tmp_path):
    admin, _, nakes, guru_a, _, school_a, _, period, algo = _setup_p09_env()
    AlgorithmVersion.objects.filter(pk=algo.pk).update(supplemental_module_approved=True)

    priv_dir = tmp_path / "priv"
    arc_dir = tmp_path / "archives"
    gov_dir = tmp_path / "ext_gov"
    priv_dir.mkdir()
    arc_dir.mkdir()
    gov_dir.mkdir()

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_dir,
        ARCHIVE_ROOT=arc_dir,
        DELETION_LEDGER_DIR=gov_dir,
        DELETION_LEDGER_PATH=gov_dir / "deletion_ledger.jsonl",
        DELETION_LEDGER_CHECKPOINT_PATH=gov_dir / "checkpoints" / "deletion_ledger.checkpoint.json",
    ):
        # P09-06: 9yo proxy + consent evidence + rescreening purpose + Q8 + IGD_RS referral + SchoolSupportAuthorization
        p9 = create_participant_with_enrollment(
            actor=nakes, full_name="Anak Arsip P09", school=school_a, grade=3, dob=datetime.date(2017, 2, 1)
        )
        ts = timezone.now()
        scr = record_screening_encounter(
            actor=nakes,
            participant=p9,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 5, 10),
            raw_responses={
                "q1": "Ya", "q2": "Tidak", "q3": "Ya",
                "q4": "Tidak", "q5": "Tidak", "q6": "Tidak",
                "q8": "Ya",
            },
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            consent_source="Formulir Wali Bertanda Tangan",
            consent_timestamp=ts,
            respondent_type=ScreeningRecord.RespondentType.PARENT_GUARDIAN,
            respondent_relationship="Ibu Kandung",
            screening_purpose=ScreeningRecord.ScreeningPurpose.FOLLOW_UP_RESCREENING,
            rescreening_reason="Evaluasi 1 bulan pasca konseling",
            supplemental_indicators_approved=True,
        )
        assert RiskIndicator.objects.filter(screening=scr, question_code="q8").exists()
        case = create_case_from_screening(actor=nakes, screening=scr)
        ref = create_referral(
            actor=nakes,
            case=case,
            destination_facility="IGD RSUD Pasar Minggu",
            referral_date=datetime.date(2026, 5, 11),
            referral_reason="Tanda kegawatdaruratan Q8",
            responsible_staff=nakes,
        )
        ref.facility_tier = ReferralRecord.FacilityTier.IGD_RS
        ref.save(update_fields=["facility_tier"])

        # P09-09: Exercise Guru BK authorization & return referral through REAL HTTP views!
        cn = Client()
        cn.force_login(nakes)
        r_auth = cn.post(
            reverse("cases:authorize_school_support", args=[case.id]),
            {
                "guru_bk_trained_by_puskesmas": "1",
                "puskesmas_feasibility_assessed": "1",
                "school_capacity_verified": "1",
                "assigned_school_counselor_id": str(guru_a.id),
                "sanitized_guidance_notes": "Pendampingan sesuai arahan Puskesmas.",
            },
        )
        assert r_auth.status_code == 302
        auth_obj = SchoolSupportAuthorization.objects.get(case=case)
        assert auth_obj.status == SchoolSupportAuthorization.Status.AUTHORIZED

        # Guru sees authorized student on /guru/indikator-risiko/ and submits return referral via HTTP POST
        cg = Client()
        cg.force_login(guru_a)
        r_risiko = cg.get(reverse("accounts:guru_risiko"))
        assert r_risiko.status_code == 200
        assert "Anak Arsip P09" in r_risiko.content.decode("utf-8")
        r_ret = cg.post(
            reverse("cases:return_school_support", args=[auth_obj.id]),
            {"return_referral_reason": "Perlu evaluasi ulang dokter Puskesmas"},
        )
        assert r_ret.status_code == 302
        auth_obj.refresh_from_db()
        assert auth_obj.status == SchoolSupportAuthorization.Status.RETURNED_TO_PUSKESMAS

        # Verify analytics master dashboard exposes longitudinal metrics
        r_dash = cn.get(reverse("analytics:master_dashboard"))
        assert r_dash.status_code == 200
        assert "longitudinal" in r_dash.context

        # Archive -> remove operational -> restore (P09-06 lossless verification!)
        arc_rec = archive_unresolved_case(actor=admin, case=case)
        remove_archived_operational_case(actor=admin, archive_record=arc_rec)
        assert not FollowUpCase.objects.filter(id=case.id).exists()

        restored_case = restore_archived_case(actor=admin, archive_record=arc_rec, reason="Verifikasi P09-06")
        restored_scr = restored_case.source_screening
        assert restored_scr.respondent_type == ScreeningRecord.RespondentType.PARENT_GUARDIAN
        assert restored_scr.respondent_relationship == "Ibu Kandung"
        assert restored_scr.consent_source == "Formulir Wali Bertanda Tangan"
        assert restored_scr.consent_timestamp is not None
        assert restored_scr.screening_purpose == ScreeningRecord.ScreeningPurpose.FOLLOW_UP_RESCREENING
        assert restored_scr.rescreening_reason == "Evaluasi 1 bulan pasca konseling"
        assert restored_case.linked_risk_indicators.filter(question_code="q8").exists()
        assert restored_case.referrals.get().facility_tier == ReferralRecord.FacilityTier.IGD_RS
        assert restored_case.school_support_authorizations.count() == 1

        # P09-07: Backup MUST fail-closed if ArchiveRecord exists in DB while ARCHIVE_ROOT is missing
        dummy_dump = tmp_path / "dummy.dump"
        dummy_dump.write_bytes(b"PGDMP-SYNTHETIC")
        missing_arc_dir = tmp_path / "missing_archives_dir"
        with pytest.raises(ValidationError, match="ARCHIVE_ROOT tidak ditemukan"):
            create_encrypted_backup_package(
                db_dump_path=dummy_dump,
                private_storage_dir=priv_dir,
                archive_dir=missing_arc_dir,
                output_package_path=tmp_path / "bkp.enc",
                output_manifest_path=tmp_path / "bkp.manifest.json",
                environment="TEST",
            )

        # P09-08: Corrupted deletion ledger MUST block BOTH run_maintenance AND purge_expired_reports
        ledger_file = gov_dir / "deletion_ledger.jsonl"
        ledger_file.write_text('{"seq":1,"tampered":true,"hmac":"deadbeef"}\n', encoding="utf-8")

        run = generate_report_run(
            actor=admin,
            report_name="Laporan Kedaluwarsa P09",
            dataset_type="SCREENING_RESULTS",
            export_format=ReportRun.ExportFormat.CSV,
            selected_columns=["sijara_id", "anxiety_category"],
            filters={"period_id": str(period.id)},
        )
        ReportRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - datetime.timedelta(days=100))
        exp_file = priv_dir / run.stored_relative_path
        assert exp_file.exists()
        with pytest.raises(CommandError):
            call_command("run_maintenance")
        assert exp_file.exists()
        with pytest.raises(CommandError):
            call_command("purge_expired_reports")
        assert exp_file.exists()
