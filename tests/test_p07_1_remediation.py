"""Comprehensive P07.1 (v0.8.1) Security Remediation, Retention Integrity & Governance Test Suite."""
import datetime

import pyotp
import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.utils import timezone

from apps.accounts.mfa import (
    _decrypt_totp_secret,
    admin_reset_user_mfa,
    begin_mfa_enrollment,
    confirm_mfa_enrollment,
)
from apps.accounts.models import MFADevice, User
from apps.analytics.aggregations import (
    SUPPRESSED_LABEL,
    apply_teacher_cell_suppression,
    summarize_teacher_suppressed_total,
)
from apps.analytics.models import ReportRun
from apps.cases.models import FollowUpCase, ReferralRecord
from apps.documentation.models import CaseDocument, FollowUpRecord
from apps.participants.models import Enrollment, Participant, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import normalize_name
from apps.retention.archive_services import (
    archive_unresolved_case,
    restore_archived_case,
)
from apps.retention.backup_crypto import (
    create_encrypted_backup_package,
    decrypt_and_verify_backup_package,
    decrypt_backup_bytes,
    encrypt_backup_bytes,
    rotate_backup_envelope,
)
from apps.retention.export_services import create_retention_export
from apps.retention.models import DeletionManifest, RetentionPolicy
from apps.retention.purge_services import (
    create_retention_batch,
    execute_authorized_purge,
    generate_purge_preview,
    get_authoritative_environment,
)
from apps.schools.models import School, SchoolMembership
from apps.screening.models import AlgorithmVersion, Instrument, ScreeningResult
from scripts.benchmark_s7 import assert_isolated_benchmark_environment, cleanup_run_records

pytestmark = pytest.mark.django_db


def _make_user(email: str, role: str, password: str = "SijaraPass123!") -> User:
    return User.objects.create_user(
        email=email,
        password=password,
        full_name=f"User {role}",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


def _setup_enrolled_mfa(user: User) -> tuple[MFADevice, str]:
    info = begin_mfa_enrollment(user=user)
    code = pyotp.TOTP(info["secret_display"]).now()
    confirm_mfa_enrollment(user=user, otp_code=code)
    device = MFADevice.objects.get(user=user)
    return device, info["secret_display"]


# =============================================================================
# 1. P0 #1 — MFA BYPASS, ENROLLMENT SECURITY & PER-USER SESSION INVALIDATION
# =============================================================================

@override_settings(REQUIRE_PRIVILEGED_MFA=True)
def test_p0_1_mfa_unverified_admin_cannot_access_reset_or_reenroll():
    admin = _make_user("admin_mfa_p071@sijara.local", User.Role.ADMIN)
    target = _make_user("pj_target_p071@sijara.local", User.Role.PJ_KESWA)
    _setup_enrolled_mfa(admin)
    _setup_enrolled_mfa(target)

    c = Client()
    assert c.login(email=admin.email, password="SijaraPass123!")
    s = c.session
    s["user_session_version"] = admin.session_version
    s.save()

    # Unverified admin must NOT reach /mfa/reset/<id>/
    r_reset = c.post(f"/mfa/reset/{target.id}/")
    assert r_reset.status_code == 302
    assert "/mfa/verifikasi/" in r_reset.url

    # Unverified admin with active MFA must NOT reach /mfa/enroll/ to overwrite own secret
    r_enroll = c.get("/mfa/daftar/")
    assert r_enroll.status_code == 302
    assert "/mfa/verifikasi/" in r_enroll.url


@override_settings(REQUIRE_PRIVILEGED_MFA=True)
def test_p0_1_failed_or_aborted_reenrollment_preserves_active_mfa_device():
    admin = _make_user("admin_reenroll_p071@sijara.local", User.Role.ADMIN)
    device, original_secret = _setup_enrolled_mfa(admin)
    assert device.is_confirmed is True

    # Start re-enrollment: pending secret must be isolated from active secret
    pending_info = begin_mfa_enrollment(user=admin)
    device.refresh_from_db()
    assert device.is_confirmed is True
    assert _decrypt_totp_secret(device.secret_encrypted) == original_secret
    assert _decrypt_totp_secret(device.pending_secret_encrypted) == pending_info["secret_display"]
    assert pending_info["secret_display"] != original_secret

    # Failed confirmation must NOT deactivate or overwrite active secret
    with pytest.raises(ValidationError):
        confirm_mfa_enrollment(user=admin, otp_code="000000")
    device.refresh_from_db()
    assert device.is_confirmed is True
    assert _decrypt_totp_secret(device.secret_encrypted) == original_secret


@override_settings(REQUIRE_PRIVILEGED_MFA=True)
def test_p0_1_admin_reset_invalidates_only_target_user_session():
    admin = _make_user("admin_sess_p071@sijara.local", User.Role.ADMIN)
    target = _make_user("pj_sess_p071@sijara.local", User.Role.PJ_KESWA)
    bystander = _make_user("nakes_sess_p071@sijara.local", User.Role.NAKES)
    _setup_enrolled_mfa(admin)
    _, target_secret = _setup_enrolled_mfa(target)

    # Target logs in and verifies MFA
    c_target = Client()
    assert c_target.login(email=target.email, password="SijaraPass123!")
    sess_t = c_target.session
    sess_t["user_session_version"] = target.session_version
    sess_t["mfa_verified_user_id"] = str(target.id)
    sess_t["mfa_verified_session_version"] = target.session_version
    sess_t.save()
    assert c_target.get("/dashboard/").status_code == 200

    # Bystander logs in
    c_bystander = Client()
    assert c_bystander.login(email=bystander.email, password="SijaraPass123!")
    assert c_bystander.get("/dashboard/").status_code == 200

    # Admin resets ONLY target's MFA
    old_version = target.session_version
    admin_reset_user_mfa(admin_user=admin, target_user=target, justification="Perangkat hilang")
    target.refresh_from_db()
    assert target.session_version == old_version + 1
    assert target.mfa_session_invalidated_at is not None

    # Target's existing session is immediately invalidated (redirect to login)
    r_target_after = c_target.get("/dashboard/")
    assert r_target_after.status_code == 302
    assert "/masuk/" in r_target_after.url

    # Bystander's active session MUST remain completely untouched!
    assert c_bystander.get("/dashboard/").status_code == 200


# =============================================================================
# 2. P0 #2 — PRODUCTION PURGE ENVIRONMENT SEPARATION (FAIL-CLOSED)
# =============================================================================

@pytest.mark.django_db(transaction=True)
def test_p0_2_production_purge_blocked_even_if_mmys_simulation_or_stale_batch_flag(tmp_path):
    admin = _make_user("admin_purge_p071@sijara.local", User.Role.ADMIN)
    school = School.objects.create(npsn="20107101", name="SMPN P071 Satu", kelurahan="Cilandak Barat")
    period = ReportingPeriod.objects.create(
        code="P071-2023", year=2023, label="2023",
        start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
    )
    part = Participant.objects.create(
        sijara_id="SJR-P071-001", full_name="Peserta Retensi 2023",
        normalized_name=normalize_name("Peserta Retensi 2023"),
    )
    ScreeningRecord.objects.create(
        screening_code="SCR-P071-001", participant=part, school=school, period=period,
        screening_date=datetime.date(2023, 5, 10),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED, created_by=admin,
    )

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path, SIJARA_ENVIRONMENT="SIMULATION"):
        batch = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
        assert batch.is_simulation_run is True
        create_retention_export(actor=admin, batch=batch)
        generate_purge_preview(admin_user=admin, batch=batch)

    # Ensure policy default is locked
    pol = RetentionPolicy.objects.filter(is_active=True).first()
    if pol:
        pol.production_purge_approved = False
        pol.save(update_fields=["production_purge_approved"])

    # Switch authoritative environment to PRODUCTION: stale batch.is_simulation_run=True MUST NOT bypass!
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path, SIJARA_ENVIRONMENT="PRODUCTION"):
        with pytest.raises(ValidationError, match="PRODUCTION terkunci"):
            execute_authorized_purge(admin_user=admin, batch=batch, justification="Uji blokir produksi", dry_run=False)

    # Switch authoritative environment to STAGING: MUST also be blocked!
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path, SIJARA_ENVIRONMENT="STAGING"):
        with pytest.raises(ValidationError, match="STAGING terkunci"):
            execute_authorized_purge(admin_user=admin, batch=batch, justification="Uji blokir staging", dry_run=False)

    # Missing/invalid SIJARA_ENVIRONMENT MUST fail closed
    with override_settings(SIJARA_ENVIRONMENT=""):
        with pytest.raises(ValidationError, match="fail-closed"):
            get_authoritative_environment()


# =============================================================================
# 3. P0 #3 — SAFE ISOLATED BENCHMARK & SELECTIVE RUN-ID CLEANUP
# =============================================================================

def test_p0_3_benchmark_rejects_production_and_cleans_only_tagged_records():
    # Reject missing authorization
    with pytest.raises(RuntimeError, match="--authorize-benchmark"):
        assert_isolated_benchmark_environment(authorized=False, run_id="BM01")

    # Reject PRODUCTION & STAGING
    with override_settings(SIJARA_ENVIRONMENT="PRODUCTION"):
        with pytest.raises(RuntimeError, match="fail-closed"):
            assert_isolated_benchmark_environment(authorized=True, run_id="BM01")

    with override_settings(SIJARA_ENVIRONMENT="STAGING"):
        with pytest.raises(RuntimeError, match="fail-closed"):
            assert_isolated_benchmark_environment(authorized=True, run_id="BM01")

    # Selective cleanup deletes ONLY tagged run-id records
    non_bm = Participant.objects.create(
        sijara_id="SJR-REAL-001", full_name="Peserta Non Benchmark",
        normalized_name=normalize_name("Peserta Non Benchmark"),
    )
    bm_p = Participant.objects.create(
        sijara_id="SJR-RUNXYZ-000001", full_name="Siswa Benchmark RUNXYZ",
        normalized_name=normalize_name("Siswa Benchmark RUNXYZ"),
    )
    res = cleanup_run_records("RUNXYZ", confirm_cleanup=True)
    assert res["deleted_participants"] == 1
    assert Participant.objects.filter(id=non_bm.id).exists() is True
    assert Participant.objects.filter(id=bm_p.id).exists() is False


# =============================================================================
# 4. P0 #4 — ENCRYPTED BACKUP (SIJARA_BKP_V1) & AUTOMATED RECONCILIATION
# =============================================================================

def test_p0_4_encrypted_backup_tamper_rotation_and_reconcile_deletions(tmp_path):
    # 1. Unique nonce & AES-256-GCM encryption/decryption
    with override_settings(BACKUP_ENCRYPTION_KEY="bkp-key-v1-secret", BACKUP_ENCRYPTION_KEY_ID="bk1"):
        env1, kid1, sha1 = encrypt_backup_bytes(b"identical-payload")
        env2, kid2, sha2 = encrypt_backup_bytes(b"identical-payload")
        assert env1 != env2  # unique 96-bit nonce
        assert kid1 == "bk1" and kid2 == "bk1"
        pt, _ = decrypt_backup_bytes(env1, expected_encrypted_sha256=sha1)
        assert pt == b"identical-payload"

        # Tampered ciphertext MUST fail
        tampered = env1[:-1] + bytes([env1[-1] ^ 0xFF])
        with pytest.raises(ValidationError):
            decrypt_backup_bytes(tampered, expected_encrypted_sha256=sha1)
        with pytest.raises(ValidationError):
            decrypt_backup_bytes(tampered)

    # 2. Wrong key MUST fail
    with override_settings(BACKUP_ENCRYPTION_KEY="wrong-backup-key", BACKUP_ENCRYPTION_KEY_ID="bk1"):
        with pytest.raises(ValidationError):
            decrypt_backup_bytes(env1)

    # 3. Key rotation from bk1 -> bk2
    with override_settings(
        BACKUP_ENCRYPTION_KEY="bkp-key-v2-rotated",
        BACKUP_ENCRYPTION_KEY_ID="bk2",
        BACKUP_ENCRYPTION_KEY_PREVIOUS="bk1:bkp-key-v1-secret",
    ):
        rot_env, new_kid, new_sha = rotate_backup_envelope(env1, expected_encrypted_sha256=sha1)
        assert new_kid == "bk2"
        pt2, dec_kid = decrypt_backup_bytes(rot_env, expected_encrypted_sha256=new_sha)
        assert pt2 == b"identical-payload"
        assert dec_kid == "bk2"

    # 4. Full encrypted backup package + non-sensitive manifest + verification
    db_dump = tmp_path / "database.dump"
    db_dump.write_bytes(b"PGDMP-SYNTHETIC-DUMP-PAYLOAD-001")
    priv_dir = tmp_path / "private_storage"
    priv_dir.mkdir()
    (priv_dir / "doc1.txt").write_text("private-attachment-content", encoding="utf-8")

    out_pkg = tmp_path / "backup.sijara.bkp.enc"
    out_man = tmp_path / "backup.manifest.json"
    with override_settings(BACKUP_ENCRYPTION_KEY="bkp-key-pkg-001", BACKUP_ENCRYPTION_KEY_ID="bk1"):
        man = create_encrypted_backup_package(
            db_dump_path=db_dump,
            private_storage_dir=priv_dir,
            output_package_path=out_pkg,
            output_manifest_path=out_man,
            environment="STAGING",
        )
        assert man["envelope_format"] == "SIJARA_BKP_V1"
        assert man["encryption_keys_excluded"] is True
        assert b"PGDMP-SYNTHETIC" not in out_pkg.read_bytes()

        ver = decrypt_and_verify_backup_package(
            package_path=out_pkg,
            manifest_path=out_man,
            extract_dir=tmp_path / "extracted",
        )
        assert ver["verified"] is True
        assert (tmp_path / "extracted" / "database.dump").read_bytes() == b"PGDMP-SYNTHETIC-DUMP-PAYLOAD-001"

    # 5. Automated DeletionManifest reconciliation blocks/removes reintroduced purged screening
    school = School.objects.create(npsn="20107102", name="SMPN Reconcile", kelurahan="Cilandak Barat")
    period = ReportingPeriod.objects.create(
        code="REC-2023", year=2023, label="2023",
        start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
    )
    part = Participant.objects.create(sijara_id="SJR-REC-001", full_name="Siswa Reconcile", normalized_name="siswa reconcile")
    scr = ScreeningRecord.objects.create(
        screening_code="SCR-REC-001", participant=part, school=school, period=period,
        screening_date=datetime.date(2023, 3, 15), consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
    )
    import json

    from apps.retention.crypto import sha256_hex
    pe = {"screenings": [str(scr.id)], "screening_results": [], "risk_indicators": []}
    DeletionManifest.objects.create(
        purged_entities=pe,
        total_purged_count=1,
        manifest_sha256=sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8")),
    )

    # P07.3 hardened: --allow-missing-ledger MUST fail closed when DB already contains DeletionManifest!
    missing_l = tmp_path / "absent_ledger.jsonl"
    missing_c = tmp_path / "absent_ledger.checkpoint.json"
    with pytest.raises(CommandError, match="RECONCILE LEDGER ERROR"):
        call_command(
            "reconcile_deletions",
            "--allow-missing-ledger",
            "--ledger-path",
            str(missing_l),
            "--checkpoint-path",
            str(missing_c),
        )

    # With verified external deletion ledger: check-only fails on reintroduction, --apply removes it cleanly
    from apps.retention.deletion_ledger import sync_deletion_manifests_to_ledger
    lpath = tmp_path / "p071_reconcile.jsonl"
    cpath = tmp_path / "p071_reconcile.checkpoint.json"
    sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
    with pytest.raises(CommandError, match="RECONCILE FAILED"):
        call_command("reconcile_deletions", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath))

    call_command("reconcile_deletions", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath), "--apply")
    assert ScreeningRecord.objects.filter(id=scr.id).exists() is False
    call_command("reconcile_deletions", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath))


# =============================================================================
# 5. P1 #5 — TRUE ARCHIVE LIFECYCLE & RECONSTRUCTION RESTORATION
# =============================================================================

def test_p1_5_true_archive_removal_and_full_reconstruction_restoration(tmp_path):
    admin = _make_user("admin_arc_p071@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj_arc_p071@sijara.local", User.Role.PJ_KESWA)
    school = School.objects.create(npsn="20107103", name="SMPN Arsip Penuh", kelurahan="Pondok Labu")
    period_2023 = ReportingPeriod.objects.create(
        code="ARC-2023", year=2023, label="2023",
        start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
    )
    inst, _ = Instrument.objects.get_or_create(code="MMYS_10_18", defaults={"name": "MMYS 10-18"})
    algo = AlgorithmVersion.objects.create(
        instrument=inst, version_number="v0.1-sim", status=AlgorithmVersion.Status.ACTIVE_SIMULATION,
        scoring_rules={"anxiety_items": ["q1", "q2", "q3"]},
    )
    part = Participant.objects.create(
        sijara_id="SJR-ARC-001", full_name="Peserta Multi Tahun", normalized_name="peserta multi tahun",
    )
    Enrollment.objects.create(participant=part, school=school, grade=8, school_year="2023/2024", is_current=True)
    scr = ScreeningRecord.objects.create(
        screening_code="SCR-ARC-001", participant=part, school=school, period=period_2023,
        screening_date=datetime.date(2023, 6, 10), consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Tidak"}, created_by=admin,
    )
    res = ScreeningResult.objects.create(
        screening=scr, instrument_version="v1", algorithm_version=algo,
        anxiety_category=ScreeningResult.Category.RINGAN,
        depression_category=ScreeningResult.Category.NORMAL,
        completion_status=ScreeningResult.CompletionStatus.COMPLETE, is_latest=True,
    )
    case = FollowUpCase.objects.create(
        participant=part, school=school, source_screening=scr, source_result=res,
        reporting_period=period_2023, source_algorithm_version_label="MMYS_10_18 v0.1-sim",
        source_anxiety_category="RINGAN", source_depression_category="NORMAL",
        status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS, initial_notes="Catatan rahasia sintetis",
        created_by=admin,
    )
    orig_case_id = case.id
    orig_case_code = case.case_code
    orig_scr_id = scr.id

    FollowUpRecord.objects.create(
        case=case, activity_date=datetime.date(2023, 6, 15),
        activity_type=FollowUpRecord.ActivityType.ASSESSMENT, description="Asesmen awal",
    )
    ReferralRecord.objects.create(
        case=case, destination_facility="RSUD Pasar Minggu",
        referral_date=datetime.date(2023, 6, 20), referral_reason="Evaluasi lanjutan",
    )

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path, ARCHIVE_ROOT=tmp_path / "archives"):
        att_rel = "case_docs/sample_note.txt"
        att_abs = tmp_path / att_rel
        att_abs.parent.mkdir(parents=True, exist_ok=True)
        att_bytes = b"lampiran-kasus-sintetis-p071"
        att_abs.write_bytes(att_bytes)
        from apps.documentation.services import DOC_ENVELOPE_PREFIX, read_private_document_bytes
        from apps.retention.crypto import sha256_hex

        CaseDocument.objects.create(
            case=case, original_filename="sample_note.txt", stored_relative_path=att_rel,
            mime_type="text/plain", file_extension="txt", file_size=len(att_bytes),
            sha256_hash=sha256_hex(att_bytes), uploaded_by=admin,
        )

        # Archive AND remove expired operational case/screening records
        arc = archive_unresolved_case(actor=admin, case=case, remove_operational_records=True)

        # Operational Case & Screening are truly removed, while shared Participant is preserved!
        assert FollowUpCase.objects.filter(id=orig_case_id).exists() is False
        assert ScreeningRecord.objects.filter(id=orig_scr_id).exists() is False
        assert Participant.objects.filter(id=part.id).exists() is True
        assert att_abs.exists() is False

        # True reconstruction restoration by PJ_KESWA from encrypted archive package
        restored = restore_archived_case(actor=pj, archive_record=arc, reason="Tindak lanjut klinis dibuka kembali")
        assert restored.id == orig_case_id
        assert restored.case_code == orig_case_code
        assert restored.source_screening_id == orig_scr_id
        assert restored.source_algorithm_version_label == "MMYS_10_18 v0.1-sim"
        assert restored.follow_ups.count() == 1
        assert restored.referrals.count() == 1
        assert restored.documents.count() == 1
        assert att_abs.exists() is True
        # Restored attachment MUST remain encrypted at rest (SIJARA_DOC_V1) and decrypt to exact original bytes
        assert att_abs.read_bytes().startswith(DOC_ENVELOPE_PREFIX)
        assert read_private_document_bytes(user=pj, doc=restored.documents.first()) == att_bytes

        # Duplicate restoration MUST be blocked
        with pytest.raises(ValidationError, match="sudah pernah direstorasi"):
            restore_archived_case(actor=pj, archive_record=arc, reason="Coba duplikasi")


# =============================================================================
# 6. P1 #6 — RETENTION RBAC ENFORCEMENT (NAKES READ-ONLY, GURU 403)
# =============================================================================

@override_settings(REQUIRE_PRIVILEGED_MFA=False)
def test_p1_6_retention_rbac_nakes_readonly_and_guru_403(tmp_path):
    nakes = _make_user("nakes_rbac_p071@sijara.local", User.Role.NAKES)
    guru = _make_user("guru_rbac_p071@sijara.local", User.Role.GURU)
    pj = _make_user("pj_rbac_p071@sijara.local", User.Role.PJ_KESWA)

    # NAKES: 403 on dashboard, policy, and all POST mutations; 200 read-only on archives GET
    c_nakes = Client()
    assert c_nakes.login(email=nakes.email, password="SijaraPass123!")
    assert c_nakes.get("/retensi/dashboard/").status_code == 403
    assert c_nakes.post("/retensi/dashboard/", {"action": "purge_expired_reports"}).status_code == 403
    assert c_nakes.post("/retensi/dashboard/", {"action": "archive_unresolved"}).status_code == 403
    assert c_nakes.get("/retensi/kebijakan/").status_code == 403
    assert c_nakes.get("/retensi/arsip/").status_code == 200
    assert c_nakes.post("/retensi/arsip/", {"action": "restore"}).status_code == 403
    assert c_nakes.post("/retensi/arsip/", {"action": "rotate_key"}).status_code == 403

    # GURU: 403 on ALL retention/archive endpoints
    c_guru = Client()
    assert c_guru.login(email=guru.email, password="SijaraPass123!")
    assert c_guru.get("/retensi/dashboard/").status_code == 403
    assert c_guru.get("/retensi/arsip/").status_code == 403
    assert c_guru.get("/retensi/kebijakan/").status_code == 403

    # PJ_KESWA: 200 on dashboard & archives, 403 on policy & admin-only purge POST
    c_pj = Client()
    assert c_pj.login(email=pj.email, password="SijaraPass123!")
    assert c_pj.get("/retensi/dashboard/").status_code == 200
    assert c_pj.get("/retensi/arsip/").status_code == 200
    assert c_pj.get("/retensi/kebijakan/").status_code == 403
    assert c_pj.post("/retensi/dashboard/", {"action": "execute_purge"}).status_code == 403

    # System management command purge_expired_reports works independently of NAKES UI
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        rel = "reports/exp_report.csv"
        (tmp_path / "reports").mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("col1,col2\n1,2\n", encoding="utf-8")
        rr = ReportRun.objects.create(
            report_name="Laporan Uji Retensi", dataset_type="SCREENING_RECORDS",
            export_format="CSV", include_sensitive=True,
            stored_relative_path=rel, file_checksum="a" * 64, generated_by=pj,
        )
        ReportRun.objects.filter(id=rr.id).update(created_at=timezone.now() - datetime.timedelta(days=10))
        call_command("purge_expired_reports")
        assert (tmp_path / rel).exists() is False
        assert ReportRun.objects.filter(id=rr.id).exists() is True  # metadata preserved


# =============================================================================
# 7. P1 #7 — SMALL-GROUP SUPPRESSION & ANTI-RECONSTRUCTION
# =============================================================================

@override_settings(REQUIRE_PRIVILEGED_MFA=False)
def test_p1_7_small_group_total_suppression_and_portal_guru_no_raw_count():
    # Single non-zero small cell: Normal=0, Ringan=0, Berat=3 -> Total MUST also be suppressed!
    counts = {"NORMAL": 0, "RINGAN": 0, "BERAT": 3}
    sup = apply_teacher_cell_suppression(counts)
    tot = summarize_teacher_suppressed_total(counts, sup)
    assert sup["BERAT"]["suppressed"] is True
    assert tot["suppressed"] is True
    assert tot["display"] == SUPPRESSED_LABEL

    # Portal Guru dashboard MUST NOT expose raw active_coordination_count when 0 < n < 5
    school = School.objects.create(npsn="20107104", name="SMPN Privasi Kecil", kelurahan="Lebak Bulus")
    guru = _make_user("guru_priv_p071@sijara.local", User.Role.GURU)
    SchoolMembership.objects.create(user=guru, school=school)
    period = ReportingPeriod.objects.create(
        code="PRV-2026", year=2026, label="2026",
        start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31),
    )
    from apps.cases.models import SchoolSupportAuthorization

    for idx in range(2):
        p = Participant.objects.create(
            sijara_id=f"SJR-PRV-{idx:03d}", full_name=f"Siswa Privasi {idx}",
            normalized_name=f"siswa privasi {idx}",
        )
        Enrollment.objects.create(participant=p, school=school, grade=7, school_year="2026/2027", is_current=True)
        c_obj = FollowUpCase.objects.create(
            participant=p, school=school, reporting_period=period,
            status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
        )
        SchoolSupportAuthorization.objects.create(
            case=c_obj,
            school=school,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru,
            status=SchoolSupportAuthorization.Status.AUTHORIZED,
        )

    c_guru = Client()
    assert c_guru.login(email=guru.email, password="SijaraPass123!")
    resp = c_guru.get("/guru/dashboard/")
    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "&lt;5 (disamarkan demi privasi)" in html
    # Raw active_coordination_count ("2") must NOT appear inside the coordination card
    assert '<div class="fs-2 fw-bold text-warning">2</div>' not in html
