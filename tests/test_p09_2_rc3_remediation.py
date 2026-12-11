"""
Before/After Reproduction & Regression Suite for Audit P09.2 -> RC.3 (v1.0.0-rc.3):
Every test in this file reproduces an exact FAIL or PARTIAL finding from Audit P09.2
(SIJARA-P09.2-Audit-285fede.pdf & SIJARA-P09.2-Bukti-285fede.txt) on RC.2 (285fede)
and passes cleanly on RC.3.
"""
import csv
import datetime
import io
import json
import os
import subprocess
import sys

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
from apps.cases.models import ReferralRecord, SchoolSupportAuthorization
from apps.cases.services import authorize_school_support, create_case_from_screening, create_referral
from apps.imports.models import ImportBatch
from apps.imports.services import commit_import_batch, stage_import_batch
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.retention.archive_services import (
    archive_unresolved_case,
    remove_archived_operational_case,
    restore_archived_case,
)
from apps.retention.purge_services import purge_expired_report_run_files
from apps.schools.models import School, SchoolMembership
from apps.screening.models import AlgorithmVersion, Instrument, RiskIndicator, ScreeningResult
from apps.screening.selectors import visible_screening_results, visible_teacher_results_sanitized
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    score_screening_record,
    update_screening_consent,
    validate_algorithm_version,
)


def _setup_rc3_env():
    admin = User.objects.create_user(
        email="rc3_admin@cilandak.local",
        password="Password123!",
        role=User.Role.ADMIN,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Admin RC3",
    )
    pj = User.objects.create_user(
        email="rc3_pj@cilandak.local",
        password="Password123!",
        role=User.Role.PJ_KESWA,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="PJ Keswa RC3",
    )
    nakes = User.objects.create_user(
        email="rc3_nakes@cilandak.local",
        password="Password123!",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Nakes RC3",
    )
    school_a = School.objects.create(name="SMPN RC3 A", level=School.Level.SMP, npsn="20109921")
    school_b = School.objects.create(name="SMPN RC3 B", level=School.Level.SMP, npsn="20109922")
    guru_a = User.objects.create_user(
        email="rc3_guru_a@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_a,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK A",
    )
    guru_b = User.objects.create_user(
        email="rc3_guru_b@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_a,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK B (Satu Sekolah Tanpa Penugasan)",
    )
    guru_c = User.objects.create_user(
        email="rc3_guru_c@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_b,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK C (Sekolah Lain)",
    )
    SchoolMembership.objects.create(user=guru_a, school=school_a, active_from=datetime.date(2026, 1, 1))
    SchoolMembership.objects.create(user=guru_b, school=school_a, active_from=datetime.date(2026, 1, 1))
    SchoolMembership.objects.create(user=guru_c, school=school_b, active_from=datetime.date(2026, 1, 1))

    period = ReportingPeriod.objects.create(
        year=2026,
        semester=1,
        academic_year="2025/2026",
        label="Semester 1 2026 RC3",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 6, 30),
        is_active=True,
    )
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    return admin, pj, nakes, guru_a, guru_b, guru_c, school_a, school_b, period, algo


@pytest.mark.django_db
def test_rc3_p09_01_strict_consent_allowlist_csv_and_declined_access():
    """P09-01: Rejects 'Saya tak bersedia', 'Saya nggak setuju', 'Kurang setuju', 'Ya atau nanti', etc."""
    admin, _, _, _, _, _, school_a, _, period, _ = _setup_rc3_env()

    phrases = [
        ("Saya tak bersedia", ScreeningRecord.ConsentStatus.DECLINED, False),
        ("Saya nggak setuju", ScreeningRecord.ConsentStatus.DECLINED, False),
        ("Kurang setuju", ScreeningRecord.ConsentStatus.UNKNOWN, False),
        ("Ya atau nanti", ScreeningRecord.ConsentStatus.UNKNOWN, False),
        ("Ya / Tidak", ScreeningRecord.ConsentStatus.UNKNOWN, False),
        ("Belum bersedia", ScreeningRecord.ConsentStatus.PENDING, False),
        ("Tidak bersedia", ScreeningRecord.ConsentStatus.DECLINED, False),
        ("", ScreeningRecord.ConsentStatus.UNKNOWN, False),
        ("Bersedia", ScreeningRecord.ConsentStatus.OBTAINED, True),
    ]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["nama", "nik", "tanggal lahir", "sekolah", "kelas", "tanggal skrining", "persetujuan", "jenis responden", "q1", "q2", "q3", "q4", "q5", "q6"])
    for idx, (phrase, _, _) in enumerate(phrases, start=1):
        w.writerow([
            f"Peserta Consent {idx}",
            f"31740601011209{idx:02d}",
            "10/05/2012",
            school_a.name,
            "8",
            "15/06/2026",
            phrase,
            "Mandiri",
            "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak",
        ])

    batch = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=buf.getvalue().encode("utf-8"),
        file_name="p09_01_consent_phrases.csv",
        period=period,
    )
    commit_import_batch(actor=admin, batch=batch)

    assert ScreeningResult.objects.count() == 1
    for idx, (phrase, exp_status, exp_scored) in enumerate(phrases, start=1):
        scr = ScreeningRecord.objects.get(participant__full_name=f"Peserta Consent {idx}")
        assert scr.consent_status == exp_status, f"Phrase '{phrase}' got {scr.consent_status}, expected {exp_status}"
        assert ScreeningResult.objects.filter(screening=scr).exists() is exp_scored, f"Phrase '{phrase}' scoring mismatch"

    # After consent revoked to DECLINED, excluded from active list & new CSV/XLSX/PDF exports
    scr_ok = ScreeningRecord.objects.get(participant__full_name="Peserta Consent 9")
    update_screening_consent(
        actor=admin,
        screening=scr_ok,
        new_status=ScreeningRecord.ConsentStatus.DECLINED,
        consent_source="Pencabutan Wali",
        reason="Penolakan pasca skrining",
    )
    assert not visible_screening_results(admin).filter(screening=scr_ok).exists()
    for fmt in (ReportRun.ExportFormat.CSV, ReportRun.ExportFormat.XLSX, ReportRun.ExportFormat.PDF):
        run = generate_report_run(
            actor=admin,
            report_name=f"Post-Declined {fmt}",
            dataset_type="SCREENING_RESULTS",
            export_format=fmt,
            selected_columns=["sijara_id", "anxiety_category"],
            filters={"period_id": str(period.id)},
        )
        assert run.record_count == 0


@pytest.mark.django_db
def test_rc3_p09_02_guru_assigned_only_access_and_declined_policy():
    """P09-02: Unassigned Guru B (same school) and Guru C (other school) blocked from read & POST; DECLINED hides from Guru."""
    admin, _, nakes, guru_a, guru_b, guru_c, school_a, _, period, _ = _setup_rc3_env()
    p = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa P0902 Assigned", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
    )
    scr = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 15),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    case = create_case_from_screening(actor=nakes, screening=scr)
    auth = authorize_school_support(
        actor=nakes,
        case=case,
        guru_bk_trained_by_puskesmas=True,
        puskesmas_feasibility_assessed=True,
        school_capacity_verified=True,
        assigned_school_counselor=guru_a,
        sanitized_guidance_notes="Catatan khusus pendampingan Guru A.",
    )

    # Guru A (assigned): sees student & notes on both pages
    ca = Client()
    ca.force_login(guru_a)
    assert "Siswa P0902 Assigned" in ca.get(reverse("accounts:guru_hasil")).content.decode("utf-8")
    r_a_risiko = ca.get(reverse("accounts:guru_risiko")).content.decode("utf-8")
    assert "Siswa P0902 Assigned" in r_a_risiko
    assert "Catatan khusus pendampingan Guru A." in r_a_risiko

    # Guru B (same school, NOT assigned): MUST NOT see student, notes, form, OR modify via direct POST!
    cb = Client()
    cb.force_login(guru_b)
    assert len(visible_teacher_results_sanitized(guru_b)) == 0
    assert "Siswa P0902 Assigned" not in cb.get(reverse("accounts:guru_hasil")).content.decode("utf-8")
    r_b_risiko = cb.get(reverse("accounts:guru_risiko")).content.decode("utf-8")
    assert "Siswa P0902 Assigned" not in r_b_risiko
    assert "Catatan khusus pendampingan Guru A." not in r_b_risiko
    r_b_post = cb.post(
        reverse("cases:return_school_support", args=[auth.id]),
        {"return_referral_reason": "Percobaan mutasi oleh Guru B tidak ditugaskan"},
    )
    assert r_b_post.status_code == 403
    auth.refresh_from_db()
    assert auth.status == SchoolSupportAuthorization.Status.AUTHORIZED

    # Guru C (other school): blocked from read & POST
    cc = Client()
    cc.force_login(guru_c)
    assert cc.post(
        reverse("cases:return_school_support", args=[auth.id]),
        {"return_referral_reason": "Percobaan lintas sekolah"},
    ).status_code == 403

    # After DECLINED: BOTH guru_hasil AND guru_risiko hide student name and notes even while auth exists
    update_screening_consent(
        actor=admin,
        screening=scr,
        new_status=ScreeningRecord.ConsentStatus.DECLINED,
        consent_source="Pencabutan Wali",
        reason="Wali menolak pengolahan lebih lanjut",
    )
    assert "Siswa P0902 Assigned" not in ca.get(reverse("accounts:guru_hasil")).content.decode("utf-8")
    assert "Siswa P0902 Assigned" not in ca.get(reverse("accounts:guru_risiko")).content.decode("utf-8")


@pytest.mark.django_db
def test_rc3_p09_04_explicit_respondent_required_and_audit_command():
    """P09-04: respondent_type=None on age 14 MUST NOT guess SELF; audit command respects respondent_type."""
    _, _, nakes, _, _, _, school_a, _, period, _ = _setup_rc3_env()
    p14 = create_participant_with_enrollment(
        actor=nakes, full_name="Remaja 14 Tanpa Responden", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
    )
    scr_none = record_screening_encounter(
        actor=nakes,
        participant=p14,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 15),
        raw_responses={"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=None,
    )
    assert scr_none.respondent_type == ScreeningRecord.RespondentType.UNSPECIFIED
    assert not ScreeningResult.objects.filter(screening=scr_none).exists()

    # Valid 14yo SELF & valid 9yo PARENT_GUARDIAN must NOT be flagged as conflicts by audit_consent_and_age_records
    scr_14_ok = record_screening_encounter(
        actor=nakes,
        participant=p14,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 16),
        raw_responses={"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    p9 = create_participant_with_enrollment(
        actor=nakes, full_name="Anak 9 Proxy Valid", school=school_a, grade=3, dob=datetime.date(2017, 5, 10)
    )
    scr_9_ok = record_screening_encounter(
        actor=nakes,
        participant=p9,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 16),
        raw_responses={"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.PARENT_GUARDIAN,
        respondent_relationship="Ibu",
    )
    assert ScreeningResult.objects.filter(screening=scr_14_ok).exists()
    assert ScreeningResult.objects.filter(screening=scr_9_ok).exists()

    out = io.StringIO()
    call_command("audit_consent_and_age_records", "--json", stdout=out)
    rep = json.loads(out.getvalue())
    # Only scr_none (UNSPECIFIED) should be flagged; scr_14_ok and scr_9_ok MUST NOT be flagged!
    assert rep["counts"]["invalid_or_conflicting_age"] == 1
    assert scr_none.screening_code in rep["sample_codes"]["invalid_or_conflicting_age"]
    assert scr_14_ok.screening_code not in rep["sample_codes"]["invalid_or_conflicting_age"]
    assert scr_9_ok.screening_code not in rep["sample_codes"]["invalid_or_conflicting_age"]


@pytest.mark.django_db
def test_rc3_p09_05_legacy_algorithm_version_does_not_score_7_to_9():
    """P09-05: A legacy 10-18 AlgorithmVersion MUST NOT silently widen to score 9-year-old after instrument upgrade."""
    admin, _, nakes, _, _, _, school_a, _, period, _ = _setup_rc3_env()
    inst = Instrument.objects.get(code="MMYS_10_18")
    assert inst.min_age == 7
    # Create a legacy 10-18 AlgorithmVersion (pre-Kemenkes 2026, without is_official_mmys_v1 / min_age=10)
    AlgorithmVersion.objects.filter(instrument=inst).update(status=AlgorithmVersion.Status.DEACTIVATED)
    legacy_algo = AlgorithmVersion.objects.create(
        instrument=inst,
        version_number="v1.0-legacy-10-18",
        status=AlgorithmVersion.Status.ACTIVE_SIMULATION,
        question_definitions=[{"code": "q1", "domain": "anxiety", "label": "Q1 lama"}],
        response_options=["Ya", "Tidak"],
        scoring_rules=AlgorithmVersion.objects.first().scoring_rules,
        interpretation_categories=AlgorithmVersion.objects.first().interpretation_categories,
        validation_passed=True,
    )
    p9 = create_participant_with_enrollment(
        actor=nakes, full_name="Anak 9 Legacy Check", school=school_a, grade=3, dob=datetime.date(2017, 5, 10)
    )
    scr9 = ScreeningRecord.objects.create(
        participant=p9,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 15),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.PARENT_GUARDIAN,
        respondent_relationship="Ibu",
    )
    res = score_screening_record(screening=scr9, algorithm=legacy_algo, actor=admin)
    assert res is None
    assert not ScreeningResult.objects.filter(screening=scr9).exists()


@pytest.mark.django_db
def test_rc3_p09_06_archive_restore_preserves_referral_id_authors_and_timestamps(tmp_path):
    """P09-06: Archive restore preserves ReferralRecord.id, original creators, interpreted_at, and detected_at."""
    admin, _, nakes, guru_a, _, _, school_a, _, period, algo = _setup_rc3_env()
    AlgorithmVersion.objects.filter(pk=algo.pk).update(supplemental_module_approved=True)
    priv_dir = tmp_path / "priv"
    arc_dir = tmp_path / "archives"
    priv_dir.mkdir()
    arc_dir.mkdir()

    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir, ARCHIVE_ROOT=arc_dir):
        p9 = create_participant_with_enrollment(
            actor=nakes, full_name="Anak P0906 History", school=school_a, grade=3, dob=datetime.date(2017, 2, 1)
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p9,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 5, 10),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            consent_source="Formulir Fisik",
            respondent_type=ScreeningRecord.RespondentType.PARENT_GUARDIAN,
            respondent_relationship="Ibu",
            supplemental_indicators_approved=True,
        )
        orig_res = ScreeningResult.objects.get(screening=scr)
        orig_ri = RiskIndicator.objects.get(screening=scr, question_code="q8")
        # Backdate timestamps to prove restoration preserves exact historical times rather than auto_now_add=now()
        hist_ts = timezone.now() - datetime.timedelta(days=45)
        ScreeningResult.objects.filter(pk=orig_res.pk).update(interpreted_at=hist_ts)
        RiskIndicator.objects.filter(pk=orig_ri.pk).update(detected_at=hist_ts)
        orig_res.refresh_from_db()
        orig_ri.refresh_from_db()

        case = create_case_from_screening(actor=nakes, screening=scr)
        ref = create_referral(
            actor=nakes,
            case=case,
            destination_facility="IGD RSUD Pasar Minggu",
            referral_date=datetime.date(2026, 5, 11),
            referral_reason="Kegawatdaruratan Q8",
            responsible_staff=nakes,
        )
        ref.facility_tier = ReferralRecord.FacilityTier.IGD_RS
        ref.save(update_fields=["facility_tier"])
        orig_ref_id = ref.id

        arc = archive_unresolved_case(actor=admin, case=case)
        remove_archived_operational_case(actor=admin, archive_record=arc)

        restored = restore_archived_case(actor=admin, archive_record=arc, reason="Audit P09-06")
        assert restored.created_by_id == nakes.id  # Original creator preserved (NOT overwritten by restorer admin!)
        assert restored.source_screening.created_by_id == nakes.id
        restored_ref = restored.referrals.get()
        assert restored_ref.id == orig_ref_id
        assert restored_ref.created_by_id == nakes.id
        restored_res = restored.source_result
        assert abs((restored_res.interpreted_at - orig_res.interpreted_at).total_seconds()) < 1
        restored_ri = restored.linked_risk_indicators.get(question_code="q8")
        assert abs((restored_ri.detected_at - orig_ri.detected_at).total_seconds()) < 1


@pytest.mark.django_db
def test_rc3_p09_07_backup_cli_fails_closed_when_archive_missing(tmp_path):
    """P09-07: Separate CLI subprocess encrypt MUST fail-closed when expected archive manifest lists missing archive."""
    admin, _, nakes, _, _, _, school_a, _, period, _ = _setup_rc3_env()
    priv_dir = tmp_path / "priv"
    arc_dir = tmp_path / "archives"
    priv_dir.mkdir()
    arc_dir.mkdir()

    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir, ARCHIVE_ROOT=arc_dir):
        p = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Backup CLI", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 5, 10),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        case = create_case_from_screening(actor=nakes, screening=scr)
        arc = archive_unresolved_case(actor=admin, case=case)

        # Write archive inventory snapshot as backup.sh does, then run CLI subprocess against a MISSING archive dir!
        inv_path = tmp_path / "archive_inventory.json"
        inv_path.write_text(
            json.dumps([{"archive_code": arc.archive_code, "stored_relative_path": arc.stored_relative_path, "encrypted_sha256": arc.encrypted_sha256}]),
            encoding="utf-8",
        )
        dump_file = tmp_path / "db.dump"
        dump_file.write_bytes(b"PGDMP-TEST")
        env = dict(os.environ)
        env["BACKUP_ENCRYPTION_KEY"] = "test-cli-backup-key-0123456789abcdef"

        # 1. Missing archive dir with inventory -> MUST fail non-zero!
        r_missing = subprocess.run(
            [
                sys.executable, "-m", "apps.retention.backup_crypto", "encrypt",
                "--db-dump", str(dump_file),
                "--private-dir", str(priv_dir),
                "--archive-dir", str(tmp_path / "missing_arc"),
                "--archive-inventory", str(inv_path),
                "--out-package", str(tmp_path / "fail.enc"),
                "--out-manifest", str(tmp_path / "fail.manifest.json"),
                "--environment", "TEST",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert r_missing.returncode != 0, f"CLI encrypt should fail on missing archive dir: {r_missing.stdout} {r_missing.stderr}"

        # 2. Without --archive-dir when archive is only in arc_dir (not priv_dir) -> MUST fail non-zero!
        r_noarg = subprocess.run(
            [
                sys.executable, "-m", "apps.retention.backup_crypto", "encrypt",
                "--db-dump", str(dump_file),
                "--private-dir", str(priv_dir),
                "--archive-inventory", str(inv_path),
                "--out-package", str(tmp_path / "fail2.enc"),
                "--out-manifest", str(tmp_path / "fail2.manifest.json"),
                "--environment", "TEST",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert r_noarg.returncode != 0

        # 3. With valid --archive-dir -> CLI encrypt & verify succeed with archives_file_count >= 1!
        r_ok = subprocess.run(
            [
                sys.executable, "-m", "apps.retention.backup_crypto", "encrypt",
                "--db-dump", str(dump_file),
                "--private-dir", str(priv_dir),
                "--archive-dir", str(arc_dir),
                "--archive-inventory", str(inv_path),
                "--out-package", str(tmp_path / "ok.enc"),
                "--out-manifest", str(tmp_path / "ok.manifest.json"),
                "--environment", "TEST",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert r_ok.returncode == 0, r_ok.stderr
        r_ver = subprocess.run(
            [
                sys.executable, "-m", "apps.retention.backup_crypto", "verify",
                "--package", str(tmp_path / "ok.enc"),
                "--manifest", str(tmp_path / "ok.manifest.json"),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert r_ver.returncode == 0, r_ver.stderr
        ver_data = json.loads(r_ver.stdout)
        assert ver_data["verified"] is True and ver_data["archives_file_count"] == 1


@pytest.mark.django_db
def test_rc3_p09_08_dashboard_post_and_direct_service_blocked_on_corrupted_ledger(tmp_path):
    """P09-08: Corrupted ledger MUST block dashboard POST, direct service call, run_maintenance, and purge_expired_reports."""
    admin, _, _, _, _, _, _, _, period, _ = _setup_rc3_env()
    priv_dir = tmp_path / "priv"
    gov_dir = tmp_path / "ext_gov"
    priv_dir.mkdir()
    gov_dir.mkdir()

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_DIR=gov_dir,
        DELETION_LEDGER_PATH=gov_dir / "deletion_ledger.jsonl",
        DELETION_LEDGER_CHECKPOINT_PATH=gov_dir / "checkpoints" / "deletion_ledger.checkpoint.json",
    ):
        run = generate_report_run(
            actor=admin,
            report_name="Laporan Sensitif 10 Hari",
            dataset_type="SCREENING_RESULTS",
            export_format=ReportRun.ExportFormat.CSV,
            selected_columns=["sijara_id", "anxiety_category"],
            filters={"period_id": str(period.id)},
            include_sensitive=True,
            justification="Uji P09-08",
        )
        ReportRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - datetime.timedelta(days=10))
        fpath = priv_dir / run.stored_relative_path
        assert fpath.exists()

        # Corrupt external deletion ledger
        (gov_dir / "deletion_ledger.jsonl").write_text('{"seq":1,"corrupt":true,"hmac":"bad"}\n', encoding="utf-8")

        # 1. Direct service call MUST raise ValidationError and preserve file
        with pytest.raises(ValidationError):
            purge_expired_report_run_files(actor=admin)
        assert fpath.exists()

        # 2. Authenticated Admin POST to retention:dashboard MUST NOT delete file!
        ca = Client()
        ca.force_login(admin)
        r_post = ca.post(reverse("retention:dashboard"), {"action": "purge_expired_reports"})
        assert r_post.status_code == 302
        assert fpath.exists(), "Dashboard POST bypassed deletion ledger verification and deleted expired report!"

        # 3. Both management commands MUST also block
        with pytest.raises(CommandError):
            call_command("run_maintenance")
        with pytest.raises(CommandError):
            call_command("purge_expired_reports")
        assert fpath.exists()


@pytest.mark.django_db
def test_rc3_p09_09_case_detail_auth_form_and_dashboard_longitudinal_rendered():
    """P09-09: Case detail page renders Guru BK authorization form; master dashboard renders longitudinal metrics."""
    _, _, nakes, guru_a, _, _, school_a, _, period, _ = _setup_rc3_env()
    p = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa UI P0909", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
    )
    scr = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 15),
        raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )
    case = create_case_from_screening(actor=nakes, screening=scr)

    cn = Client()
    cn.force_login(nakes)
    r_det = cn.get(reverse("cases:detail", args=[case.id]))
    assert r_det.status_code == 200
    det_html = r_det.content.decode("utf-8")
    assert reverse("cases:authorize_school_support", args=[case.id]) in det_html
    assert "guru_bk_trained_by_puskesmas" in det_html
    assert guru_a.full_name in det_html

    r_dash = cn.get(reverse("analytics:master_dashboard"))
    assert r_dash.status_code == 200
    dash_html = r_dash.content.decode("utf-8")
    assert "Ringkasan Longitudinal &amp; Kelompok Usia" in dash_html or "Ringkasan Longitudinal" in dash_html
    assert "Skrining Ulang" in dash_html


@pytest.mark.django_db
def test_rc3_codex_01_teacher_docs_page_and_returned_auth_stay_isolated(tmp_path):
    """Codex Finding 1: /guru/dokumentasi-tindak-lanjut/ hides other-counselor & DECLINED cases; returning auth never widens access to peers."""
    from apps.cases.services import return_school_support_to_puskesmas
    from apps.documentation.services import create_authorized_school_copy

    admin, pj, nakes, guru_a, guru_b, _, school_a, _, period, _ = _setup_rc3_env()
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path / "priv"):
        p = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Rahasia Doc GuruA", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 15),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        case = create_case_from_screening(actor=nakes, screening=scr)
        auth = authorize_school_support(
            actor=nakes,
            case=case,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru_a,
            sanitized_guidance_notes="Catatan khusus Guru A",
        )
        create_authorized_school_copy(
            actor=pj,
            case=case,
            reason="Koordinasi BK resmi",
            summary_text="Ringkasan Khusus Guru A Saja",
        )

        # Guru A sees case & SchoolCopy on /guru/dokumentasi-tindak-lanjut/
        ca = Client()
        ca.force_login(guru_a)
        html_a = ca.get(reverse("accounts:guru_dokumentasi")).content.decode("utf-8")
        assert "Siswa Rahasia Doc GuruA" in html_a

        # Guru B (same school, unassigned) MUST NOT see case name or SchoolCopy metadata!
        cb = Client()
        cb.force_login(guru_b)
        html_b = cb.get(reverse("accounts:guru_dokumentasi")).content.decode("utf-8")
        assert "Siswa Rahasia Doc GuruA" not in html_b
        assert "Ringkasan Khusus Guru A Saja" not in html_b

        # After Guru A returns assignment while SchoolCopy remains, Guru B STILL MUST NOT see it!
        return_school_support_to_puskesmas(actor=guru_a, authorization=auth, reason="Selesai pendampingan sekolah")
        html_b_after_return = cb.get(reverse("accounts:guru_dokumentasi")).content.decode("utf-8")
        assert "Siswa Rahasia Doc GuruA" not in html_b_after_return
        assert "Ringkasan Khusus Guru A Saja" not in html_b_after_return

        # After DECLINED, Guru A ALSO sees nothing on /guru/dokumentasi-tindak-lanjut/
        update_screening_consent(
            actor=admin,
            screening=scr,
            new_status=ScreeningRecord.ConsentStatus.DECLINED,
            consent_source="Pencabutan Wali",
            reason="Wali menolak",
        )
        html_a_declined = ca.get(reverse("accounts:guru_dokumentasi")).content.decode("utf-8")
        assert "Siswa Rahasia Doc GuruA" not in html_a_declined


@pytest.mark.django_db
def test_rc3_codex_02_csv_without_respondent_col_and_archive_missing_fields_stay_unverified(tmp_path):
    """Codex Finding 2: CSV without respondent column stays UNSPECIFIED (unscored); archive missing consent/respondent defaults to UNKNOWN/UNSPECIFIED."""
    import zipfile

    from apps.retention.archive_services import _reconstruct_case_from_bundle

    admin, _, nakes, _, _, _, school_a, _, period, _ = _setup_rc3_env()

    # 1. Screening CSV WITHOUT respondent column for 14-year-old MUST hold as UNSPECIFIED & NOT auto-score
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["nama", "nik", "tanggal lahir", "sekolah", "kelas", "tanggal skrining", "persetujuan", "q1", "q2", "q3", "q4", "q5", "q6"])
    w.writerow(["Remaja CSV Tanpa Responden", "3174060101120988", "10/05/2012", school_a.name, "8", "15/06/2026", "Bersedia", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak"])
    batch = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=buf.getvalue().encode("utf-8"),
        file_name="codex_no_respondent_col.csv",
        period=period,
    )
    commit_import_batch(actor=admin, batch=batch)
    scr_csv = ScreeningRecord.objects.get(participant__full_name="Remaja CSV Tanpa Responden")
    assert scr_csv.respondent_type == ScreeningRecord.RespondentType.UNSPECIFIED
    assert not ScreeningResult.objects.filter(screening=scr_csv).exists()

    # 2. Archive bundle with missing/empty consent_status & respondent_type MUST default to UNKNOWN / UNSPECIFIED
    priv_dir = tmp_path / "priv"
    arc_dir = tmp_path / "arc"
    priv_dir.mkdir()
    arc_dir.mkdir()
    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir, ARCHIVE_ROOT=arc_dir):
        p = create_participant_with_enrollment(
            actor=nakes, full_name="Peserta Arsip Legacy Kosong", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 5, 10),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        case = create_case_from_screening(actor=nakes, screening=scr)
        arc = archive_unresolved_case(actor=admin, case=case)
        from apps.retention.archive_services import verify_and_read_archive

        zip_bytes, bundle = verify_and_read_archive(user=admin, archive_record=arc)
        remove_archived_operational_case(actor=admin, archive_record=arc)

        # Strip historical consent_status & respondent_type from bundle to simulate legacy/incomplete archive
        bundle["source_screening"].pop("consent_status", None)
        bundle["source_screening"]["respondent_type"] = ""
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("case_bundle.json", json.dumps(bundle).encode("utf-8"))
        restored = _reconstruct_case_from_bundle(
            actor=admin, archive_record=arc, zip_bytes=zbuf.getvalue(), bundle=bundle
        )
        assert restored.source_screening.consent_status == ScreeningRecord.ConsentStatus.UNKNOWN
        assert restored.source_screening.respondent_type == ScreeningRecord.RespondentType.UNSPECIFIED


@pytest.mark.django_db
def test_carbon_audit_p09_05_and_p09_03_bulk_import_age_bounds_and_pj_keswa_safety_alert():
    """
    Carbon Audit Finding 1 (HIGH):
    - Bulk import MUST enforce get_algorithm_age_bounds(active_algo, instrument) so a legacy 10-18
      algorithm NEVER auto-scores a 7-9yo child even after Instrument.min_age=7.
    - Bulk import MUST still alert PJ_KESWA via Notification when Q8-Q11='Ya' while supplemental
      approval is False.
    """
    import csv
    import io

    from apps.imports.models import ImportBatch
    from apps.imports.services.committers import commit_import_batch
    from apps.imports.services.staging import stage_import_batch
    from apps.notifications.models import Notification
    from apps.screening.models import AlgorithmVersion, Instrument, RiskIndicator, ScreeningResult

    admin, pj_keswa, _, _, _, _, school_a, _, period, algo = _setup_rc3_env()
    # 1. Switch active algorithm to legacy 10-18 version (is_official_mmys_v1=False)
    inst = Instrument.objects.get(code="MMYS_10_18")
    assert inst.min_age == 7
    algo.status = AlgorithmVersion.Status.DEACTIVATED
    algo.save(update_fields=["status"])

    legacy_algo = AlgorithmVersion.objects.create(
        instrument=inst,
        version_number="v1.0-legacy-test",
        status=AlgorithmVersion.Status.ACTIVE_SIMULATION,
        question_definitions=[{"code": "q1", "domain": "anxiety", "label": "Q1 lama"}],
        response_options=["Ya", "Tidak"],
        scoring_rules=algo.scoring_rules,
        interpretation_categories=algo.interpretation_categories,
        validation_passed=True,
        supplemental_module_approved=False,
    )
    assert legacy_algo.status == AlgorithmVersion.Status.ACTIVE_SIMULATION

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "nama", "nik", "tanggal lahir", "sekolah", "kelas", "tanggal skrining",
        "persetujuan", "jenis responden", "q1", "q2", "q3", "q4", "q5", "q6", "q8",
    ])
    # Child aged 9 (2017-05-10 on 2026-06-15) with PARENT_GUARDIAN -> MUST NOT auto-score under legacy 10-18
    w.writerow([
        "Anak 9 Thn Impor Legacy", "3174060101170901", "10/05/2017", school_a.name, "3", "15/06/2026",
        "Bersedia", "PARENT_GUARDIAN", "Ya", "Ya", "Ya", "Tidak", "Tidak", "Tidak", "Tidak",
    ])
    # Adolescent aged 14 (2012-05-10 on 2026-06-15) with SELF + Q8='Ya' -> MUST score MMYS & notify PJ_KESWA
    w.writerow([
        "Remaja 14 Thn Q8 Impor", "3174060101120902", "10/05/2012", school_a.name, "8", "15/06/2026",
        "Bersedia", "SELF", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Ya",
    ])

    batch = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=buf.getvalue().encode("utf-8"),
        file_name="carbon_p09_05_03.csv",
        period=period,
    )
    commit_import_batch(actor=admin, batch=batch)

    scr_child = ScreeningRecord.objects.get(participant__full_name="Anak 9 Thn Impor Legacy")
    assert not ScreeningResult.objects.filter(screening=scr_child).exists()
    assert scr_child.verification_status == ScreeningRecord.VerificationStatus.NEEDS_REVIEW

    scr_teen = ScreeningRecord.objects.get(participant__full_name="Remaja 14 Thn Q8 Impor")
    res_teen = ScreeningResult.objects.get(screening=scr_teen, is_latest=True)
    assert res_teen.supplemental_completion_status == ScreeningResult.SupplementalCompletionStatus.NOT_AUTHORIZED
    assert not RiskIndicator.objects.filter(screening=scr_teen).exists()
    assert Notification.objects.filter(
        recipient=pj_keswa,
        category=Notification.Category.CASE_REVIEW_REQUIRED,
        message__contains=scr_teen.screening_code,
    ).exists()


@pytest.mark.django_db
def test_carbon_audit_p09_01_declined_consent_excluded_everywhere_and_revocation_clears_results():
    """
    Carbon Audit Finding 2 (HIGH):
    - DECLINED consent records MUST NOT be counted as screened in coverage, longitudinal metrics,
      dashboard scoring stats, or exported in DatasetType.SCREENING_RECORDS.
    - Revoking consent (OBTAINED -> DECLINED) via update_screening_consent MUST deactivate existing
      ScreeningResult rows and delete active RiskIndicator rows.
    """
    from apps.analytics.aggregations import compute_screening_analytics, compute_screening_coverage
    from apps.analytics.models import DatasetType
    from apps.analytics.report_builder import build_report_rows
    from apps.analytics.services import get_longitudinal_screening_metrics
    from apps.screening.models import RiskIndicator, ScreeningResult
    from apps.screening.selectors import get_dashboard_scoring_stats, visible_screening_results
    from apps.screening.services import update_screening_consent

    admin, _, nakes, _, _, _, school_a, _, period, algo = _setup_rc3_env()
    algo.supplemental_module_approved = True
    algo.save(update_fields=["supplemental_module_approved"])

    p_declined = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa Menolak Awal", school=school_a, grade=8, dob=datetime.date(2012, 3, 10)
    )
    record_screening_encounter(
        actor=nakes,
        participant=p_declined,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 10),
        raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        consent_status=ScreeningRecord.ConsentStatus.DECLINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
    )

    p_revoked = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa Cabut Persetujuan", school=school_a, grade=8, dob=datetime.date(2012, 4, 15)
    )
    scr_revoked = record_screening_encounter(
        actor=nakes,
        participant=p_revoked,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 11),
        raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya"},
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        supplemental_indicators_approved=True,
    )
    assert ScreeningResult.objects.filter(screening=scr_revoked, is_latest=True).exists()
    assert RiskIndicator.objects.filter(screening=scr_revoked).exists()

    # Revoke consent -> DECLINED
    update_screening_consent(
        actor=nakes,
        screening=scr_revoked,
        new_status=ScreeningRecord.ConsentStatus.DECLINED,
        consent_source="Surat pencabutan orang tua",
        reason="Orang tua mencabut persetujuan skrining",
    )
    scr_revoked.refresh_from_db()
    assert scr_revoked.raw_responses == {}
    assert not ScreeningResult.objects.filter(screening=scr_revoked, is_latest=True).exists()
    assert not RiskIndicator.objects.filter(screening=scr_revoked).exists()

    # Verify all analytics, dashboard stats, and SCREENING_RECORDS export exclude both DECLINED records
    cov = compute_screening_coverage(user=admin, school_id=str(school_a.id), period_id=str(period.id))
    assert cov["total_unique_screened"] == 0
    assert cov["total_encounters"] == 0

    scr_analytics = compute_screening_analytics(user=admin, school_id=str(school_a.id), period_id=str(period.id))
    assert scr_analytics["total_unique_screened"] == 0
    assert scr_analytics["total_completed_records"] == 0

    long_metrics = get_longitudinal_screening_metrics(school_id=school_a.id, period_id=period.id)
    assert long_metrics["unique_participants"] == 0
    assert long_metrics["total_screening_events"] == 0

    dash_stats = get_dashboard_scoring_stats(user=admin, school_id=str(school_a.id), period_id=str(period.id))
    assert dash_stats["total_screenings"] == 0
    assert dash_stats["unique_participants"] == 0
    assert not visible_screening_results(admin, school_id=str(school_a.id)).exists()

    export_records = build_report_rows(
        user=admin,
        dataset_type=DatasetType.SCREENING_RECORDS,
        selected_columns=["screening_code", "participant_name", "consent_status"],
        filters={"school_id": str(school_a.id), "period_id": str(period.id)},
    )
    assert export_records["record_count"] == 0


@pytest.mark.django_db
def test_carbon_audit_p09_02_guru_bk_return_action_with_school_copy_and_school_follow_ups(tmp_path):
    """
    Carbon Audit Finding 3 (MEDIUM):
    - When a case has BOTH a sanitized SchoolCopy AND an active SchoolSupportAuthorization,
      /guru/indikator-risiko/ MUST preserve support_authorization (guidance notes + return form).
    - AUTHORIZED_SCHOOL_VIEW FollowUpRecord MUST also be returned and rendered on /guru/indikator-risiko/.
    """
    from apps.cases.services import authorize_school_support, create_case_from_screening
    from apps.documentation.models import FollowUpRecord, Visibility
    from apps.documentation.services import create_authorized_school_copy

    _, pj_keswa, nakes, guru_bk_a, _, _, school_a, _, period, _ = _setup_rc3_env()

    priv_dir = tmp_path / "priv_p09_02"
    priv_dir.mkdir()
    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir):
        # Case 1: BOTH SchoolCopy AND SchoolSupportAuthorization
        p1 = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Copy Dan Auth", school=school_a, grade=8, dob=datetime.date(2012, 5, 1)
        )
        s1 = record_screening_encounter(
            actor=nakes,
            participant=p1,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 12),
            raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        c1 = create_case_from_screening(actor=nakes, screening=s1)
        auth1 = authorize_school_support(
            actor=pj_keswa,
            case=c1,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru_bk_a,
            sanitized_guidance_notes="Pantau kehadiran dan dukungan emosional ringan",
        )
        create_authorized_school_copy(
            actor=pj_keswa,
            case=c1,
            reason="Koordinasi sekolah tersanitasi",
            summary_text="Surat koordinasi sekolah tersanitasi",
        )

        # Case 2: Only AUTHORIZED_SCHOOL_VIEW FollowUpRecord
        p2 = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa FollowUp Sekolah", school=school_a, grade=9, dob=datetime.date(2011, 8, 12)
        )
        s2 = record_screening_encounter(
            actor=nakes,
            participant=p2,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 13),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        c2 = create_case_from_screening(actor=nakes, screening=s2)
        FollowUpRecord.objects.create(
            case=c2,
            activity_type=FollowUpRecord.ActivityType.SCHOOL_COORDINATION,
            description="Catatan internal Puskesmas rahasia",
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            school_summary="Ringkasan koordinasi sekolah resmi untuk Guru BK",
            created_by=pj_keswa,
        )

        client = Client()
        client.force_login(guru_bk_a)
        resp = client.get("/guru/indikator-risiko/")
        assert resp.status_code == 200
        body = resp.content.decode("utf-8")
        # Both SchoolCopy description AND SchoolSupportAuthorization guidance + return URL MUST appear
        assert "Surat koordinasi sekolah tersanitasi" in body
        assert "Pantau kehadiran dan dukungan emosional ringan" in body
        assert reverse("cases:return_school_support", args=[auth1.id]) in body
        # School follow-up summary MUST appear (and internal description MUST NOT)
        assert "Ringkasan koordinasi sekolah resmi untuk Guru BK" in body
        assert "Catatan internal Puskesmas rahasia" not in body


@pytest.mark.django_db
def test_codex_recheck_consent_regrant_after_pending_and_unknown_restores_result_and_risks():
    """
    Codex Finding 1 (BLOCKING):
    OBTAINED -> PENDING -> OBTAINED and OBTAINED -> UNKNOWN -> OBTAINED under the same algorithm
    MUST reactivate ScreeningResult(is_latest=True) and restore active RiskIndicator rows.
    """
    from apps.screening.models import RiskIndicator, ScreeningResult
    from apps.screening.selectors import visible_screening_results
    from apps.screening.services import update_screening_consent

    admin, _, nakes, _, _, _, school_a, _, period, algo = _setup_rc3_env()
    algo.supplemental_module_approved = True
    algo.save(update_fields=["supplemental_module_approved"])

    for idx, hold_status in enumerate(
        [ScreeningRecord.ConsentStatus.PENDING, ScreeningRecord.ConsentStatus.UNKNOWN], start=1
    ):
        p = create_participant_with_enrollment(
            actor=nakes,
            full_name=f"Siswa Regrant {hold_status} {idx}",
            school=school_a,
            grade=8,
            dob=datetime.date(2012, 5, idx),
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 15),
            raw_responses={
                "q1": "Ya", "q2": "Ya", "q3": "Ya",
                "q4": "Tidak", "q5": "Tidak", "q6": "Tidak",
                "q8": "Ya",
            },
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            supplemental_indicators_approved=True,
        )
        assert ScreeningResult.objects.filter(screening=scr, is_latest=True).exists()
        assert RiskIndicator.objects.filter(screening=scr, question_code="q8").exists()

        # Hold consent -> deactivates result & removes risk indicators
        update_screening_consent(
            actor=nakes,
            screening=scr,
            new_status=hold_status,
            consent_source="Verifikasi ulang berkas",
            reason=f"Ditahan sementara ({hold_status})",
        )
        assert not ScreeningResult.objects.filter(screening=scr, is_latest=True).exists()
        assert not RiskIndicator.objects.filter(screening=scr).exists()

        # Re-grant consent -> MUST restore active result & RiskIndicator under same algorithm
        update_screening_consent(
            actor=nakes,
            screening=scr,
            new_status=ScreeningRecord.ConsentStatus.OBTAINED,
            consent_source="Lembar persetujuan terverifikasi ulang",
            reason="Persetujuan terverifikasi kembali",
        )
        res = ScreeningResult.objects.get(screening=scr, is_latest=True)
        assert res.anxiety_category == ScreeningResult.Category.BERAT
        assert RiskIndicator.objects.filter(screening=scr, result=res, question_code="q8").exists()
        assert visible_screening_results(admin, school_id=str(school_a.id)).filter(screening=scr).exists()


@pytest.mark.django_db
def test_codex_recheck_bulk_import_11_safety_alerts_lists_every_screening_code_without_truncation():
    """
    Codex Finding 2 (BLOCKING):
    A batch with >=11 Q8-Q11='Ya' screenings (when supplemental_authorized=False) MUST list EVERY
    flagged screening_code in PJ_KESWA notifications without truncating after 10.
    """
    import csv
    import io

    from apps.imports.models import ImportBatch
    from apps.imports.services.committers import commit_import_batch
    from apps.imports.services.staging import stage_import_batch
    from apps.notifications.models import Notification

    admin, pj_keswa, _, _, _, _, school_a, _, period, algo = _setup_rc3_env()
    algo.supplemental_module_approved = False
    algo.save(update_fields=["supplemental_module_approved"])

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "nama", "nik", "tanggal lahir", "sekolah", "kelas", "tanggal skrining",
        "persetujuan", "jenis responden", "q1", "q2", "q3", "q4", "q5", "q6", "q8",
    ])
    for i in range(1, 12):
        w.writerow([
            f"Remaja Kritis Impor {i:02d}",
            f"317406010112{i:04d}",
            "10/05/2012",
            school_a.name,
            "8",
            "15/06/2026",
            "Bersedia",
            "SELF",
            "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Ya",
        ])

    batch = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=buf.getvalue().encode("utf-8"),
        file_name="codex_11_safety_alerts.csv",
        period=period,
    )
    commit_import_batch(actor=admin, batch=batch)

    flagged_codes = list(
        ScreeningRecord.objects.filter(import_batch_code=batch.batch_code)
        .order_by("screening_code")
        .values_list("screening_code", flat=True)
    )
    assert len(flagged_codes) == 11

    combined_msgs = "\n".join(
        Notification.objects.filter(
            recipient=pj_keswa,
            category=Notification.Category.CASE_REVIEW_REQUIRED,
        ).values_list("message", flat=True)
    )
    assert "lainnya" not in combined_msgs
    for code in flagged_codes:
        assert code in combined_msgs


@pytest.mark.django_db
def test_codex_recheck_guru_bk_mixed_case_renders_school_copy_auth_and_multiple_follow_ups(tmp_path):
    """
    Codex Finding 3 (MEDIUM):
    - On a mixed case (SchoolCopy + SchoolSupportAuthorization + 2 AUTHORIZED_SCHOOL_VIEW FollowUpRecords),
      /guru/indikator-risiko/ MUST display SchoolCopy, authorization guidance + return form, AND BOTH follow-up summaries.
    - On a follow-up-only case with 2 AUTHORIZED_SCHOOL_VIEW FollowUpRecords, BOTH summaries MUST display.
    """
    from apps.cases.services import authorize_school_support, create_case_from_screening
    from apps.documentation.models import FollowUpRecord, Visibility
    from apps.documentation.services import create_authorized_school_copy

    _, pj_keswa, nakes, guru_bk_a, _, _, school_a, _, period, _ = _setup_rc3_env()

    priv_dir = tmp_path / "priv_codex_mixed"
    priv_dir.mkdir()
    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir):
        # Mixed case: SchoolCopy + Auth + 2 FollowUps
        p_mix = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Campuran Lengkap", school=school_a, grade=8, dob=datetime.date(2012, 6, 1)
        )
        s_mix = record_screening_encounter(
            actor=nakes,
            participant=p_mix,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 14),
            raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        c_mix = create_case_from_screening(actor=nakes, screening=s_mix)
        auth_mix = authorize_school_support(
            actor=pj_keswa,
            case=c_mix,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru_bk_a,
            sanitized_guidance_notes="Panduan pendampingan campuran",
        )
        create_authorized_school_copy(
            actor=pj_keswa,
            case=c_mix,
            reason="Koordinasi campuran",
            summary_text="Salinan dokumen campuran tersanitasi",
        )
        FollowUpRecord.objects.create(
            case=c_mix,
            activity_type=FollowUpRecord.ActivityType.SCHOOL_COORDINATION,
            description="Rahasia internal 1",
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            school_summary="Ringkasan follow-up campuran pertama",
            created_by=pj_keswa,
        )
        FollowUpRecord.objects.create(
            case=c_mix,
            activity_type=FollowUpRecord.ActivityType.FOLLOW_UP_EVALUATION,
            description="Rahasia internal 2",
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            school_summary="Ringkasan follow-up campuran kedua",
            created_by=pj_keswa,
        )

        # FollowUp-only case with 2 FollowUps
        p_fu = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Dua FollowUp", school=school_a, grade=9, dob=datetime.date(2011, 7, 2)
        )
        s_fu = record_screening_encounter(
            actor=nakes,
            participant=p_fu,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 15),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        c_fu = create_case_from_screening(actor=nakes, screening=s_fu)
        FollowUpRecord.objects.create(
            case=c_fu,
            activity_type=FollowUpRecord.ActivityType.SCHOOL_COORDINATION,
            description="Rahasia internal 3",
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            school_summary="Ringkasan khusus FU satu",
            created_by=pj_keswa,
        )
        FollowUpRecord.objects.create(
            case=c_fu,
            activity_type=FollowUpRecord.ActivityType.FOLLOW_UP_EVALUATION,
            description="Rahasia internal 4",
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            school_summary="Ringkasan khusus FU dua",
            created_by=pj_keswa,
        )

        client = Client()
        client.force_login(guru_bk_a)
        resp = client.get("/guru/indikator-risiko/")
        assert resp.status_code == 200
        body = resp.content.decode("utf-8")
        # Mixed case: ALL 4 elements MUST appear
        assert "Salinan dokumen campuran tersanitasi" in body
        assert "Panduan pendampingan campuran" in body
        assert reverse("cases:return_school_support", args=[auth_mix.id]) in body
        assert "Ringkasan follow-up campuran pertama" in body
        assert "Ringkasan follow-up campuran kedua" in body
        # FollowUp-only case: BOTH follow-ups MUST appear
        assert "Ringkasan khusus FU satu" in body
        assert "Ringkasan khusus FU dua" in body
        # Internal descriptions MUST NEVER leak
        for secret in ("Rahasia internal 1", "Rahasia internal 2", "Rahasia internal 3", "Rahasia internal 4"):
            assert secret not in body


@pytest.mark.django_db
def test_opus_f1_returned_counselor_loses_access_even_with_school_copy_and_followup(tmp_path):
    """
    Claude Opus F1:
    Once the assigned Guru BK (guru_a) returns school support (RETURNED) — even if a sanitized
    SchoolCopy and AUTHORIZED_SCHOOL_VIEW FollowUpRecord exist on the case — BOTH guru_a (former
    counselor) AND guru_b (unassigned same-school peer) MUST receive ZERO rows and be denied document access.
    """
    from apps.cases.services import (
        authorize_school_support,
        create_case_from_screening,
        return_school_support_to_puskesmas,
    )
    from apps.documentation.models import FollowUpRecord, Visibility
    from apps.documentation.services import can_access_document, create_authorized_school_copy
    from apps.screening.selectors import authorized_teacher_case_ids, visible_teacher_results_sanitized

    _, pj_keswa, nakes, guru_a, guru_b, _, school_a, _, period, _ = _setup_rc3_env()

    priv_dir = tmp_path / "priv_opus_f1"
    priv_dir.mkdir()
    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir):
        p = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Rujuk Balik F1", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
        )
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 15),
            raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        case = create_case_from_screening(actor=nakes, screening=scr)
        auth = authorize_school_support(
            actor=pj_keswa,
            case=case,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru_a,
            sanitized_guidance_notes="Pendampingan awal F1",
        )
        doc = create_authorized_school_copy(
            actor=pj_keswa,
            case=case,
            reason="Salinan koordinasi F1",
            summary_text="Dokumen sekolah F1",
        )
        FollowUpRecord.objects.create(
            case=case,
            activity_type=FollowUpRecord.ActivityType.SCHOOL_COORDINATION,
            description="Catatan klinis rahasia F1",
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            school_summary="Ringkasan FU F1",
            created_by=pj_keswa,
        )

        # Before return: guru_a has access; guru_b does not
        assert case.id in authorized_teacher_case_ids(guru_a)
        assert can_access_document(user=guru_a, doc=doc) is True
        assert case.id not in authorized_teacher_case_ids(guru_b)

        # Return to Puskesmas -> status becomes RETURNED
        return_school_support_to_puskesmas(
            actor=guru_a,
            authorization=auth,
            reason="Perlu evaluasi klinis lanjutan di Puskesmas",
        )

        # After return: BOTH former counselor (guru_a) AND peer (guru_b) MUST have ZERO access
        assert case.id not in authorized_teacher_case_ids(guru_a)
        assert case.id not in authorized_teacher_case_ids(guru_b)
        assert visible_teacher_results_sanitized(guru_a) == []
        assert visible_teacher_results_sanitized(guru_b) == []
        assert can_access_document(user=guru_a, doc=doc) is False
        assert can_access_document(user=guru_b, doc=doc) is False

        client = Client()
        client.force_login(guru_a)
        resp = client.get("/guru/indikator-risiko/")
        assert resp.status_code == 200
        body = resp.content.decode("utf-8")
        assert "Siswa Rujuk Balik F1" not in body
        assert "Dokumen sekolah F1" not in body
        assert "Ringkasan FU F1" not in body


@pytest.mark.django_db
def test_opus_f2_authorized_q8_q11_notifies_pj_keswa_on_manual_and_bulk_import():
    """
    Claude Opus F2:
    When Q7-Q11 IS authorized (supplemental_module_approved=True AND supplemental_indicators_approved=True),
    critical Q8-Q11='Ya' responses MUST emit both RiskIndicator AND immediate PJ_KESWA Notification
    on BOTH manual scoring and bulk import.
    """
    import csv
    import io

    from apps.imports.models import ImportBatch
    from apps.imports.services.committers import commit_import_batch
    from apps.imports.services.staging import stage_import_batch
    from apps.notifications.models import Notification
    from apps.screening.models import RiskIndicator

    admin, pj_keswa, nakes, _, _, _, school_a, _, period, algo = _setup_rc3_env()
    algo.supplemental_module_approved = True
    algo.save(update_fields=["supplemental_module_approved"])

    # 1. Manual scoring with authorized Q8='Ya'
    p_manual = create_participant_with_enrollment(
        actor=nakes, full_name="Remaja Q8 Manual Auth", school=school_a, grade=8, dob=datetime.date(2012, 5, 10)
    )
    scr_manual = record_screening_encounter(
        actor=nakes,
        participant=p_manual,
        school=school_a,
        period=period,
        screening_date=datetime.date(2026, 6, 15),
        raw_responses={
            "q1": "Tidak", "q2": "Tidak", "q3": "Tidak",
            "q4": "Tidak", "q5": "Tidak", "q6": "Tidak",
            "q8": "Ya",
        },
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        supplemental_indicators_approved=True,
    )
    assert RiskIndicator.objects.filter(screening=scr_manual, question_code="q8").exists()
    assert Notification.objects.filter(
        recipient=pj_keswa,
        category=Notification.Category.CASE_REVIEW_REQUIRED,
        message__contains=scr_manual.screening_code,
    ).exists()

    # 2. Bulk import with authorized Q9='Ya'
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "nama", "nik", "tanggal lahir", "sekolah", "kelas", "tanggal skrining",
        "persetujuan", "jenis responden", "q1", "q2", "q3", "q4", "q5", "q6", "q9",
    ])
    w.writerow([
        "Remaja Q9 Impor Auth", "3174060101129901", "10/05/2012", school_a.name, "8", "15/06/2026",
        "Bersedia", "SELF", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Ya",
    ])
    batch = stage_import_batch(
        actor=admin,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        file_bytes=buf.getvalue().encode("utf-8"),
        file_name="opus_f2_auth_q9.csv",
        period=period,
    )
    commit_import_batch(actor=admin, batch=batch, supplemental_indicators_approved=True)
    scr_imp = ScreeningRecord.objects.get(participant__full_name="Remaja Q9 Impor Auth")
    assert RiskIndicator.objects.filter(screening=scr_imp, question_code="q9").exists()
    assert Notification.objects.filter(
        recipient=pj_keswa,
        category=Notification.Category.CASE_REVIEW_REQUIRED,
        message__contains=scr_imp.screening_code,
    ).exists()
