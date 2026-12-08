"""P07.3 (v0.8.3) Security, Restore Safety, Two-Phase Deletion Ledger, Benchmark Isolation & E2E Route Tests."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pyotp
import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings

from apps.accounts.mfa import begin_mfa_enrollment, confirm_mfa_enrollment
from apps.accounts.models import User
from apps.cases.models import FollowUpCase
from apps.documentation.models import CaseDocument
from apps.imports.models import ImportBatch, ImportRow
from apps.participants.models import Enrollment, Participant, ReportingPeriod, ScreeningRecord
from apps.retention.backup_crypto import (
    create_encrypted_backup_package,
    decrypt_and_verify_backup_package,
    safe_extract_private_storage_tar,
)
from apps.retention.deletion_ledger import (
    EVENT_PURGE_ABORTED,
    EVENT_PURGE_COMMITTED,
    EVENT_RETENTION_PURGE,
    append_deletion_entries,
    is_path_inside_directory,
    migrate_legacy_ledger_to_external,
    resolve_ledger_paths,
    sync_deletion_manifests_to_ledger,
    verify_deletion_ledger,
)
from apps.retention.export_services import create_retention_export
from apps.retention.purge_services import (
    create_retention_batch,
    execute_authorized_purge,
    generate_purge_preview,
)
from apps.schools.models import School, SchoolMembership
from apps.screening.models import AlgorithmVersion, Instrument, ScreeningResult
from scripts.benchmark_s7 import cleanup_run_records, make_scale_run_id


def _mk_user(email: str, role: str, name: str) -> User:
    return User.objects.create_user(
        email=email,
        password="SijaraPass123!",
        full_name=name,
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


@pytest.mark.django_db
def test_p07_3_default_ledger_is_outside_private_storage_and_excluded_from_backup(tmp_path):
    """Default ledger/checkpoint MUST reside outside PRIVATE_STORAGE_ROOT and be excluded from backup/restore."""
    assert not is_path_inside_directory(Path(settings.DELETION_LEDGER_PATH), Path(settings.PRIVATE_STORAGE_ROOT))
    assert not is_path_inside_directory(
        Path(settings.DELETION_LEDGER_CHECKPOINT_PATH), Path(settings.PRIVATE_STORAGE_ROOT)
    )

    priv_dir = tmp_path / "private_storage"
    (priv_dir / "cases").mkdir(parents=True)
    (priv_dir / "cases" / "doc.txt").write_bytes(b"active-attachment-content")
    # Simulate legacy v0.8.2 files inside PRIVATE_STORAGE_ROOT
    (priv_dir / "governance").mkdir(parents=True)
    (priv_dir / "governance" / "deletion_ledger.jsonl").write_text('{"legacy":true}\n', encoding="utf-8")
    (priv_dir / "governance_checkpoints").mkdir(parents=True)
    (priv_dir / "governance_checkpoints" / "deletion_ledger.checkpoint.json").write_text("{}", encoding="utf-8")

    db_dump = tmp_path / "database.dump"
    db_dump.write_bytes(b"PGDMP-synthetic-dump")
    pkg = tmp_path / "bkp.sijara.bkp.enc"
    man = tmp_path / "bkp.manifest.json"

    with override_settings(BACKUP_ENCRYPTION_KEY="p073-backup-key-distinct"):
        res = create_encrypted_backup_package(
            db_dump_path=db_dump,
            private_storage_dir=priv_dir,
            output_package_path=pkg,
            output_manifest_path=man,
            environment="STAGING",
        )
        assert res["private_storage_file_count"] == 1
        ext_dir = tmp_path / "dec"
        decrypt_and_verify_backup_package(package_path=pkg, manifest_path=man, extract_dir=ext_dir)
        staged = tmp_path / "staged_priv"
        cnt = safe_extract_private_storage_tar(ext_dir / "private_storage.tar.gz", staged)
        assert cnt == 1
        assert (staged / "cases" / "doc.txt").exists()
        assert not (staged / "governance" / "deletion_ledger.jsonl").exists()
        assert not (staged / "governance_checkpoints" / "deletion_ledger.checkpoint.json").exists()


@pytest.mark.django_db
def test_p07_3_legacy_v082_ledger_fallback_and_migration(tmp_path):
    """Legacy v0.8.2 ledger inside PRIVATE_STORAGE_ROOT remains verifiable and migrates cleanly outside."""
    priv_dir = tmp_path / "priv"
    ext_dir = tmp_path / "ext_gov"
    leg_l = priv_dir / "governance" / "deletion_ledger.jsonl"
    leg_c = priv_dir / "governance_checkpoints" / "deletion_ledger.checkpoint.json"
    new_l = ext_dir / "deletion_ledger.jsonl"
    new_c = ext_dir / "checkpoints" / "deletion_ledger.checkpoint.json"

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_DIR=ext_dir,
        DELETION_LEDGER_PATH=new_l,
        DELETION_LEDGER_CHECKPOINT_PATH=new_c,
        DELETION_LEDGER_HMAC_KEY="p073-legacy-hmac-key",
    ):
        # Write legacy v0.8.2 ledger
        append_deletion_entries(
            items=[{
                "entity_type": "SCREENING_RECORD",
                "record_id": "11111111-1111-1111-1111-111111111111",
                "event_type": EVENT_RETENTION_PURGE,
                "reason_ref": "LEGACY-V082",
            }],
            ledger_path=leg_l,
            checkpoint_path=leg_c,
        )
        # Transparent fallback resolves legacy ledger when new path does not exist yet
        res_l, res_c, is_leg = resolve_ledger_paths()
        assert is_leg is True and res_l == leg_l and res_c == leg_c
        st = verify_deletion_ledger()
        assert st["verified"] is True and st["used_legacy_path"] is True and st["last_seq"] == 1

        # Migrate safely outside PRIVATE_STORAGE_ROOT
        mres = migrate_legacy_ledger_to_external()
        assert mres["migrated"] is True and new_l.exists() and new_c.exists()
        res_l2, res_c2, is_leg2 = resolve_ledger_paths()
        assert is_leg2 is False and res_l2 == new_l and res_c2 == new_c
        st2 = verify_deletion_ledger()
        assert st2["verified"] is True and st2["last_seq"] == 1 and st2["last_hash"] == st["last_hash"]


@pytest.mark.django_db
def test_p07_3_reconcile_verify_only_allow_missing_hardening_and_attachment_hash(tmp_path):
    """--verify-only, hardened --allow-missing-ledger, and --verify-attachments MUST fail closed."""
    lpath = tmp_path / "ext" / "deletion_ledger.jsonl"
    cpath = tmp_path / "ext" / "deletion_ledger.checkpoint.json"
    priv_dir = tmp_path / "priv"
    (priv_dir / "cases").mkdir(parents=True)

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_PATH=lpath,
        DELETION_LEDGER_CHECKPOINT_PATH=cpath,
        DELETION_LEDGER_HMAC_KEY="p073-hmac-key-check",
    ):
        # 1. Missing ledger fails --verify-only
        with pytest.raises(CommandError):
            call_command("reconcile_deletions", "--verify-only", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath))

        # 2. If checkpoint exists while ledger is missing, --allow-missing-ledger MUST STILL FAIL CLOSED!
        cpath.parent.mkdir(parents=True, exist_ok=True)
        cpath.write_text('{"dummy": true}', encoding="utf-8")
        with pytest.raises(CommandError):
            call_command(
                "reconcile_deletions",
                "--verify-only",
                "--allow-missing-ledger",
                "--ledger-path",
                str(lpath),
                "--checkpoint-path",
                str(cpath),
            )
        cpath.unlink()

        # 3. Valid ledger passes --verify-only; wrong HMAC fails closed
        append_deletion_entries(
            items=[{
                "entity_type": "SCREENING_RECORD",
                "record_id": "22222222-2222-2222-2222-222222222222",
                "event_type": EVENT_RETENTION_PURGE,
                "reason_ref": "TEST-01",
            }],
            ledger_path=lpath,
            checkpoint_path=cpath,
        )
        call_command("reconcile_deletions", "--verify-only", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath))

        with override_settings(DELETION_LEDGER_HMAC_KEY="wrong-key-999"):
            with pytest.raises(CommandError):
                call_command("reconcile_deletions", "--verify-only", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath))

        # 4. Attachment SHA-256 verification: passes on valid hash, fails closed on tampered or missing file
        admin = _mk_user("att_admin@sijara.local", User.Role.ADMIN, "Att Admin")
        sch = School.objects.create(npsn="20107788", name="SMPN Att Test", kelurahan="Cilandak Barat")
        per = ReportingPeriod.objects.create(
            code="ATT-2026", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
        )
        part = Participant.objects.create(sijara_id="SJR-ATT-001", full_name="Peserta Att", normalized_name="peserta att")
        case = FollowUpCase.objects.create(
            participant=part, school=sch, reporting_period=per, status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS, created_by=admin
        )
        doc_bytes = b"synthetic-attachment-bytes-v083"
        doc_path = priv_dir / "cases" / "doc1.txt"
        doc_path.write_bytes(doc_bytes)
        CaseDocument.objects.create(
            case=case,
            original_filename="doc1.txt",
            stored_relative_path="cases/doc1.txt",
            file_extension=".txt",
            file_size=len(doc_bytes),
            sha256_hash=hashlib.sha256(doc_bytes).hexdigest(),
            uploaded_by=admin,
        )
        call_command(
            "reconcile_deletions",
            "--verify-attachments",
            "--private-storage-root",
            str(priv_dir),
            "--ledger-path",
            str(lpath),
            "--checkpoint-path",
            str(cpath),
        )
        # Tamper file -> MUST fail closed
        doc_path.write_bytes(b"TAMPERED-CONTENT")
        with pytest.raises(CommandError):
            call_command(
                "reconcile_deletions",
                "--verify-attachments",
                "--private-storage-root",
                str(priv_dir),
                "--ledger-path",
                str(lpath),
                "--checkpoint-path",
                str(cpath),
            )


@pytest.mark.django_db(transaction=True)
def test_p07_3_two_phase_purge_crash_stages_and_rollback(tmp_path):
    """
    Test EVERY interruption point in the two-phase write-ahead deletion ledger:
    1. Crash after PURGE_INTENT before DB commit -> unresolved intent -> restore FAILS CLOSED -> sync resolves to PURGE_ABORTED & record stays available.
    2. Crash after DB commit before PURGE_COMMITTED -> unresolved intent -> restore FAILS CLOSED -> sync resolves idempotently to RETENTION_PURGE + PURGE_COMMITTED exactly once.
    3. Crash after JSONL append before checkpoint update -> checkpoint lag -> restore FAILS CLOSED -> sync recovers checkpoint idempotently.
    """
    lpath = tmp_path / "ext" / "deletion_ledger.jsonl"
    cpath = tmp_path / "ext" / "deletion_ledger.checkpoint.json"
    priv_dir = tmp_path / "priv"
    priv_dir.mkdir(parents=True)

    with override_settings(
        SIJARA_ENVIRONMENT="SIMULATION",
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_PATH=lpath,
        DELETION_LEDGER_CHECKPOINT_PATH=cpath,
        DELETION_LEDGER_HMAC_KEY="p073-two-phase-hmac-key",
    ):
        admin = _mk_user("tp_admin@sijara.local", User.Role.ADMIN, "Two Phase Admin")
        sch = School.objects.create(npsn="20107799", name="SMPN TwoPhase", kelurahan="Cilandak Barat")
        p2023 = ReportingPeriod.objects.create(
            code="TP-2023", year=2023, label="2023", start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31)
        )
        part1 = Participant.objects.create(sijara_id="SJR-TP-001", full_name="Siswa TP 1", normalized_name="siswa tp 1")
        scr1 = ScreeningRecord.objects.create(
            screening_code="SCR-TP-001", participant=part1, school=sch, period=p2023,
            screening_date=datetime.date(2023, 4, 10), created_by=admin,
        )

        # Case 1: Crash after PURGE_INTENT before DB commit
        b1 = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
        create_retention_export(actor=admin, batch=b1)
        generate_purge_preview(admin_user=admin, batch=b1)
        with pytest.raises(RuntimeError, match="PURGE_INTENT"):
            execute_authorized_purge(
                admin_user=admin, batch=b1, justification="Crash after intent", dry_run=False, _crash_after_intent=True
            )
        # DB rolled back -> scr1 still exists; external ledger has unresolved PURGE_INTENT -> MUST fail closed!
        assert ScreeningRecord.objects.filter(pk=scr1.pk).exists()
        with pytest.raises(ValidationError, match="PURGE_INTENT"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        # Sync resolves unresolved uncommitted intent to PURGE_ABORTED
        s1 = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert s1["resolved_intents"] == 1
        st1 = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert any(e["event_type"] == EVENT_PURGE_ABORTED for e in st1["entries"])
        assert not any(e["event_type"] == EVENT_RETENTION_PURGE for e in st1["entries"])
        assert ScreeningRecord.objects.filter(pk=scr1.pk).exists()

        # Case 2: Crash after DB commit before PURGE_COMMITTED
        b2 = create_retention_batch(admin_user=admin, reference_year=2027, is_dry_run=False)
        create_retention_export(actor=admin, batch=b2)
        generate_purge_preview(admin_user=admin, batch=b2)
        with pytest.raises(RuntimeError, match="after DB commit"):
            execute_authorized_purge(
                admin_user=admin, batch=b2, justification="Crash after DB commit", dry_run=False, _crash_after_db_commit=True
            )
        assert not ScreeningRecord.objects.filter(pk=scr1.pk).exists()
        with pytest.raises(ValidationError, match="PURGE_INTENT"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        # Idempotent sync resolves to RETENTION_PURGE + PURGE_COMMITTED exactly once
        s2 = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert s2["resolved_intents"] == 1 and s2["synced"] >= 2
        s2_repeat = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert s2_repeat["synced"] == 0
        st2 = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        purge_entries_for_scr1 = [
            e for e in st2["entries"] if e["event_type"] == EVENT_RETENTION_PURGE and e["record_id"] == str(scr1.id)
        ]
        assert len(purge_entries_for_scr1) == 1
        assert any(e["event_type"] == EVENT_PURGE_COMMITTED for e in st2["entries"])

        # Case 3: Crash after JSONL append before checkpoint update
        part2 = Participant.objects.create(sijara_id="SJR-TP-002", full_name="Siswa TP 2", normalized_name="siswa tp 2")
        scr2 = ScreeningRecord.objects.create(
            screening_code="SCR-TP-002", participant=part2, school=sch, period=p2023,
            screening_date=datetime.date(2023, 5, 10), created_by=admin,
        )
        b3 = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
        create_retention_export(actor=admin, batch=b3)
        generate_purge_preview(admin_user=admin, batch=b3)
        with pytest.raises(RuntimeError, match="before checkpoint"):
            execute_authorized_purge(
                admin_user=admin, batch=b3, justification="Crash before checkpoint", dry_run=False, _crash_before_checkpoint=True
            )
        assert not ScreeningRecord.objects.filter(pk=scr2.pk).exists()
        # Checkpoint lags behind JSONL -> MUST fail closed!
        with pytest.raises(ValidationError, match="Inkonsistensi"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        # Sync recovers checkpoint idempotently without duplicating entries
        s3 = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert s3["checkpoint_recovered"] is True and s3["synced"] == 0
        st3 = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        purge_entries_for_scr2 = [
            e for e in st3["entries"] if e["event_type"] == EVENT_RETENTION_PURGE and e["record_id"] == str(scr2.id)
        ]
        assert len(purge_entries_for_scr2) == 1


@pytest.mark.django_db
def test_p07_3_benchmark_run_id_isolation_same_5char_prefix():
    """Two valid run_ids sharing the same first 5 chars MUST have distinct identities & isolated cleanup."""
    id_a = make_scale_run_id("RUNAB1", 1, 1)
    id_b = make_scale_run_id("RUNAB2", 1, 1)
    assert id_a == "RUNAB1" and id_b == "RUNAB2" and id_a != id_b

    id_m1 = make_scale_run_id("BENCHALPHA", 1, 2)
    id_m2 = make_scale_run_id("BENCHBETA", 1, 2)
    assert id_m1 != id_m2

    admin = _mk_user("bm_iso@sijara.local", User.Role.ADMIN, "BM Iso")
    sch = School.objects.create(npsn="20107888", name="SMPN BM Iso", kelurahan="Cilandak Barat")
    per = ReportingPeriod.objects.create(
        code="BMI-2026", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )

    # Seed RUNAB1, RUNAB2, and a non-benchmark real record
    p_a = Participant.objects.create(sijara_id=f"SJR-{id_a}-000001", full_name="BM A", normalized_name="bm a")
    p_b = Participant.objects.create(sijara_id=f"SJR-{id_b}-000001", full_name="BM B", normalized_name="bm b")
    p_real = Participant.objects.create(sijara_id="SJR-REAL-000001", full_name="Siswa Asli", normalized_name="siswa asli")
    for p, code in ((p_a, f"SCR-{id_a}-000001-0"), (p_b, f"SCR-{id_b}-000001-0"), (p_real, "SCR-REAL-000001")):
        Enrollment.objects.create(participant=p, school=sch, grade=8, school_year="2026/2027", is_current=True)
        ScreeningRecord.objects.create(
            screening_code=code, participant=p, school=sch, period=per, screening_date=datetime.date(2026, 5, 1), created_by=admin
        )

    res = cleanup_run_records(id_a, confirm_cleanup=True)
    assert res["deleted_participants"] == 1 and res["deleted_screenings"] == 1
    assert not Participant.objects.filter(sijara_id__startswith=f"SJR-{id_a}-").exists()
    assert Participant.objects.filter(sijara_id=f"SJR-{id_b}-000001").exists()
    assert ScreeningRecord.objects.filter(screening_code=f"SCR-{id_b}-000001-0").exists()
    assert Participant.objects.filter(sijara_id="SJR-REAL-000001").exists()
    assert ScreeningRecord.objects.filter(screening_code="SCR-REAL-000001").exists()


@pytest.mark.django_db
def test_p07_3_real_routes_mfa_mmys_chart_privacy_and_navbar_logos():
    """Verify real E2E routes return 200 (never 404), MFA login works, chart JSON hides suppressed cells, and Kemenkes logo is removed."""
    admin = _mk_user("e2e_adm@sijara.local", User.Role.ADMIN, "Admin E2E")
    guru = _mk_user("e2e_guru@sijara.local", User.Role.GURU, "Guru E2E")
    sch = School.objects.create(npsn="20107999", name="SMPN Cilandak E2E", kelurahan="Cilandak Barat")
    SchoolMembership.objects.create(user=guru, school=sch)
    per = ReportingPeriod.objects.create(
        code="E2E3-2026", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )
    inst, _ = Instrument.objects.get_or_create(
        code="MMYS_10_18", defaults={"name": "MMYS 10-18", "min_age": 10, "max_age": 18, "created_by": admin}
    )
    algo = AlgorithmVersion.objects.create(
        instrument=inst, version_number="1.0-p073", status=AlgorithmVersion.Status.ACTIVE_SIMULATION, created_by=admin
    )

    for i in range(14):
        p = Participant.objects.create(sijara_id=f"SJR-E2E-{i:03d}", full_name=f"Siswa E2E {i}", normalized_name=f"siswa e2e {i}")
        Enrollment.objects.create(participant=p, school=sch, grade=8, school_year="2026/2027", is_current=True)
        scr = ScreeningRecord.objects.create(
            screening_code=f"SCR-E2E-{i:03d}", participant=p, school=sch, period=per,
            screening_date=datetime.date(2026, 5, 10), created_by=admin,
        )
        is_high = i < 2
        ScreeningResult.objects.create(
            screening=scr,
            algorithm_version=algo,
            is_latest=True,
            anxiety_category="BERAT" if is_high else "NORMAL",
            depression_category="RINGAN" if is_high else "NORMAL",
        )

    batch = ImportBatch.objects.create(
        batch_code="IMP-P073-001",
        file_name="synthetic_p073.xlsx",
        file_hash="b" * 64,
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=per,
        status=ImportBatch.Status.NEEDS_REVIEW,
        uploaded_by=admin,
        total_rows=1,
        valid_rows=1,
    )
    ImportRow.objects.create(
        batch=batch,
        row_number=1,
        state=ImportRow.State.VALID,
        raw_data={"nama": "Siswa Impor E2E"},
        normalized_data={"full_name": "Siswa Impor E2E", "school_name": "SMPN Cilandak E2E"},
    )

    # Enroll active MFA for admin and verify full login + TOTP flow
    enr = begin_mfa_enrollment(user=admin)
    confirm_mfa_enrollment(user=admin, otp_code=pyotp.TOTP(enr["secret_display"]).now())
    # Simulate enrollment completed on a prior day so current 30s TOTP timestep is fresh for login
    enr["device"].refresh_from_db()
    enr["device"].last_used_timestep = 0
    enr["device"].save(update_fields=["last_used_timestep"])

    with override_settings(REQUIRE_PRIVILEGED_MFA=True):
        c = Client()
        r_login = c.post("/masuk/", {"email": admin.email, "password": "SijaraPass123!"}, follow=True)
        assert any("/mfa/verifikasi/" in u for u, _ in r_login.redirect_chain)
        r_mfa = c.post("/mfa/verifikasi/", {"token": pyotp.TOTP(enr["secret_display"]).now()}, follow=True)
        assert r_mfa.status_code == 200

        # Real routes MUST return 200 with actual seeded records
        r_scr = c.get("/skrining/hasil/")
        assert r_scr.status_code == 200 and "Hasil Skoring MMYS" in r_scr.content.decode() and "SJR-E2E-000" in r_scr.content.decode()

        r_imp = c.get("/import/")
        assert r_imp.status_code == 200 and "IMP-P073-001" in r_imp.content.decode()

        r_prev = c.get(f"/import/{batch.id}/")
        assert r_prev.status_code == 200 and "Siswa Impor E2E" in r_prev.content.decode()

        # Non-existent route returns 404
        assert c.get("/rute-tidak-ada-404/").status_code == 404

        # Navbar branding: Kemenkes removed, Puskesmas Cilandak & Trisakti logos only
        dash_html = c.get("/dashboard/").content.decode()
        assert "logo_kemenkes.png" not in dash_html and "Kemenkes RI" not in dash_html
        assert "logo_pkm_cilandak.png" in dash_html and "logo_trisakti.png" in dash_html

    # Teacher dashboard: both primary (<5) and complementary labels present; chart JSON leaks ZERO suppressed counts
    cg = Client()
    assert cg.login(email=guru.email, password="SijaraPass123!")
    rg = cg.get("/guru/dashboard/")
    assert rg.status_code == 200
    ghtml = rg.content.decode()
    assert "&lt;5 (disamarkan demi privasi)" in ghtml
    assert "Disamarkan demi privasi" in ghtml
    m = re.search(
        r'<script[^>]*id="sijara-teacher-chart-data"[^>]*>(.*?)</script>',
        ghtml,
        flags=re.DOTALL,
    )
    assert m is not None
    chart_payload = json.loads(m.group(1))
    assert chart_payload["anxiety"] == [None, 0, None]
    assert chart_payload["depression"] == [None, None, 0]


@pytest.mark.skipif(shutil.which("sh") is None, reason="POSIX sh tidak tersedia di lingkungan Windows")
def test_p07_3_restore_sh_blocks_ledger_inside_private_storage(tmp_path):
    """restore.sh MUST fail closed if DELETION_LEDGER_PATH is inside PRIVATE_STORAGE_ROOT."""
    repo_root = Path(__file__).resolve().parent.parent
    restore_sh = repo_root / "deploy" / "scripts" / "restore.sh"
    priv_dir = tmp_path / "private_storage"
    priv_dir.mkdir(parents=True)
    inside_ledger = priv_dir / "governance" / "deletion_ledger.jsonl"
    inside_cp = priv_dir / "governance_checkpoints" / "deletion_ledger.checkpoint.json"
    pkg = tmp_path / "dummy.enc"
    man = tmp_path / "dummy.manifest.json"
    pkg.write_bytes(b"x")
    man.write_text("{}", encoding="utf-8")

    env = os.environ.copy()
    env.update({
        "SIJARA_ENVIRONMENT": "STAGING",
        "DATABASE_URL": "postgres://sijara:pass@127.0.0.1:5432/sijara_test",
        "BACKUP_ENCRYPTION_KEY": "test-bkp-key",
        "PRIVATE_STORAGE_ROOT": str(priv_dir),
        "PYTHON_BIN": sys.executable,
    })
    proc = subprocess.run(
        [
            "sh",
            str(restore_sh),
            str(pkg),
            str(man),
            "--confirm-destructive-restore",
            "--ledger-path",
            str(inside_ledger),
            "--checkpoint-path",
            str(inside_cp),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "berada di dalam PRIVATE_STORAGE_ROOT" in proc.stderr


@pytest.mark.django_db
def test_p07_3_r2_ledger_pair_verification_blocks_append_without_mutating_evidence(tmp_path):
    """
    Finding 1: append_deletion_entries MUST require verified (ledger, checkpoint) pair before append.
    - Legitimate first init (neither exists) succeeds at seq=1.
    - Missing ledger with existing checkpoint -> FAILS CLOSED; checkpoint bytes & SHA-256 unchanged.
    - Empty (0-byte) ledger with existing checkpoint -> FAILS CLOSED; both files unchanged.
    - Missing checkpoint with existing non-empty ledger -> FAILS CLOSED; ledger bytes & SHA-256 unchanged.
    - Stale/corrupt checkpoint with existing ledger -> FAILS CLOSED; both files unchanged.
    """
    lpath = tmp_path / "ext" / "deletion_ledger.jsonl"
    cpath = tmp_path / "ext" / "deletion_ledger.checkpoint.json"

    with override_settings(DELETION_LEDGER_HMAC_KEY="p073r2-pair-key"):
        r1 = append_deletion_entries(
            items=[{
                "entity_type": "SCREENING_RECORD",
                "record_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "event_type": EVENT_RETENTION_PURGE,
                "reason_ref": "INIT-001",
            }],
            ledger_path=lpath,
            checkpoint_path=cpath,
        )
        assert r1["last_seq"] == 1 and lpath.exists() and cpath.exists()
        orig_ledger_bytes = lpath.read_bytes()
        orig_cp_bytes = cpath.read_bytes()
        orig_ledger_sha = hashlib.sha256(orig_ledger_bytes).hexdigest()
        orig_cp_sha = hashlib.sha256(orig_cp_bytes).hexdigest()

        # Missing ledger while checkpoint exists -> FAIL CLOSED, zero mutation to checkpoint, no new ledger
        lpath.unlink()
        with pytest.raises(ValidationError, match="hilang"):
            append_deletion_entries(
                items=[{
                    "entity_type": "SCREENING_RECORD",
                    "record_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "event_type": EVENT_RETENTION_PURGE,
                    "reason_ref": "FORGE-NEW-CHAIN",
                }],
                ledger_path=lpath,
                checkpoint_path=cpath,
            )
        assert not lpath.exists()
        assert hashlib.sha256(cpath.read_bytes()).hexdigest() == orig_cp_sha

        # Empty (0-byte) ledger while checkpoint exists -> FAIL CLOSED, both unchanged
        lpath.write_bytes(b"")
        with pytest.raises(ValidationError, match="kosong"):
            append_deletion_entries(
                items=[{
                    "entity_type": "SCREENING_RECORD",
                    "record_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "event_type": EVENT_RETENTION_PURGE,
                    "reason_ref": "TRUNCATED-CHAIN",
                }],
                ledger_path=lpath,
                checkpoint_path=cpath,
            )
        assert lpath.read_bytes() == b""
        assert hashlib.sha256(cpath.read_bytes()).hexdigest() == orig_cp_sha

        # Missing checkpoint while non-empty ledger exists -> FAIL CLOSED, ledger byte-identical, no checkpoint created
        lpath.write_bytes(orig_ledger_bytes)
        cpath.unlink()
        with pytest.raises(ValidationError, match="checkpoint independen hilang"):
            append_deletion_entries(
                items=[{
                    "entity_type": "SCREENING_RECORD",
                    "record_id": "dddddddd-dddd-dddd-dddd-dddddddddddd",
                    "event_type": EVENT_RETENTION_PURGE,
                    "reason_ref": "NO-CHECKPOINT",
                }],
                ledger_path=lpath,
                checkpoint_path=cpath,
            )
        assert not cpath.exists()
        assert hashlib.sha256(lpath.read_bytes()).hexdigest() == orig_ledger_sha

        # Stale/corrupt checkpoint while ledger exists -> FAIL CLOSED, neither file modified
        cpath.write_text(
            json.dumps({
                "schema_version": "1.1",
                "last_verified_seq": 0,
                "last_verified_hash": "GENESIS",
                "checkpoint_timestamp_utc": "2026-01-01T00:00:00+00:00",
                "key_id": "lk1",
                "checkpoint_hmac": "0" * 64,
            }),
            encoding="utf-8",
        )
        stale_cp_sha = hashlib.sha256(cpath.read_bytes()).hexdigest()
        with pytest.raises(ValidationError):
            append_deletion_entries(
                items=[{
                    "entity_type": "SCREENING_RECORD",
                    "record_id": "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
                    "event_type": EVENT_RETENTION_PURGE,
                    "reason_ref": "STALE-CP",
                }],
                ledger_path=lpath,
                checkpoint_path=cpath,
            )
        assert hashlib.sha256(lpath.read_bytes()).hexdigest() == orig_ledger_sha
        assert hashlib.sha256(cpath.read_bytes()).hexdigest() == stale_cp_sha


@pytest.mark.django_db(transaction=True)
def test_p07_3_r2_outer_transaction_purge_rejected_and_internal_rollback_aborts_intent(tmp_path):
    """
    Finding 2:
    - Real purge inside an outer transaction.atomic() is rejected BEFORE any DB or ledger mutation.
    - Internal DB rollback inside execute_authorized_purge writes durable PURGE_ABORTED and preserves record.
    - Crash after DB commit leaves unresolved PURGE_INTENT -> reconcile_deletions --verify-only stops (fail-closed).
    """
    from unittest.mock import patch

    from django.db import transaction

    from apps.retention.models import DeletionManifest

    lpath = tmp_path / "ext" / "deletion_ledger.jsonl"
    cpath = tmp_path / "ext" / "deletion_ledger.checkpoint.json"
    priv_dir = tmp_path / "priv"
    priv_dir.mkdir(parents=True)

    with override_settings(
        SIJARA_ENVIRONMENT="SIMULATION",
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_PATH=lpath,
        DELETION_LEDGER_CHECKPOINT_PATH=cpath,
        DELETION_LEDGER_HMAC_KEY="p073r2-outer-tx-key",
    ):
        admin = _mk_user("r2_tx@sijara.local", User.Role.ADMIN, "R2 TX Admin")
        sch = School.objects.create(npsn="20107744", name="SMPN R2 TX", kelurahan="Cilandak Barat")
        p2023 = ReportingPeriod.objects.create(
            code="R2TX-2023", year=2023, label="2023", start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31)
        )
        part = Participant.objects.create(sijara_id="SJR-R2TX-001", full_name="Siswa R2 TX", normalized_name="siswa r2 tx")
        scr = ScreeningRecord.objects.create(
            screening_code="SCR-R2TX-001", participant=part, school=sch, period=p2023,
            screening_date=datetime.date(2023, 4, 10), created_by=admin,
        )
        batch = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
        create_retention_export(actor=admin, batch=batch)
        generate_purge_preview(admin_user=admin, batch=batch)

        # 1. Outer transaction MUST be rejected before any mutation
        with transaction.atomic():
            with pytest.raises(ValidationError, match="transaksi DB luar"):
                execute_authorized_purge(admin_user=admin, batch=batch, justification="Blocked outer tx", dry_run=False)
        assert ScreeningRecord.objects.filter(pk=scr.pk).exists()
        assert not lpath.exists() and not cpath.exists()

        # 2. Internal DB rollback -> PURGE_ABORTED written, record preserved
        with patch.object(DeletionManifest.objects, "create", side_effect=RuntimeError("Simulated DB commit failure")):
            with pytest.raises(RuntimeError, match="Simulated DB commit failure"):
                execute_authorized_purge(admin_user=admin, batch=batch, justification="Internal rollback", dry_run=False)
        assert ScreeningRecord.objects.filter(pk=scr.pk).exists()
        st = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert [e["event_type"] for e in st["entries"]] == ["PURGE_INTENT", EVENT_PURGE_ABORTED]

        # 3. Crash after DB commit before PURGE_COMMITTED -> restore --verify-only MUST fail closed!
        with pytest.raises(RuntimeError, match="after DB commit"):
            execute_authorized_purge(
                admin_user=admin, batch=batch, justification="Crash commit boundary", dry_run=False, _crash_after_db_commit=True
            )
        assert not ScreeningRecord.objects.filter(pk=scr.pk).exists()
        with pytest.raises(CommandError, match="PURGE_INTENT"):
            call_command("reconcile_deletions", "--verify-only", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath))


@pytest.mark.django_db
def test_p07_3_r2_upgrade_from_authentic_v082_artifacts(tmp_path):
    """
    Unit-level schema 1.0 legacy compatibility test for v0.8.2-format artifacts
    (schema 1.0 ledger + checkpoint inside PRIVATE_STORAGE_ROOT/governance*, DeletionManifest,
    active CaseDocument attachment, and legacy backup tar). End-to-end upgrade using actual executed
    tag v0.8.2 (commit 64d7e2d4) is verified separately in CI PostgreSQL 16 and the release harness.
    """
    import hmac as hmac_mod
    import tarfile

    from apps.retention.crypto import sha256_hex
    from apps.retention.models import DeletionManifest

    priv_dir = tmp_path / "priv_v082"
    ext_dir = tmp_path / "external_governance"
    (priv_dir / "cases").mkdir(parents=True)
    (priv_dir / "governance").mkdir(parents=True)
    (priv_dir / "governance_checkpoints").mkdir(parents=True)

    hmac_key = "v082-upgrade-hmac-key"
    admin = _mk_user("upg_v082@sijara.local", User.Role.ADMIN, "Upgrade Admin")
    sch = School.objects.create(npsn="20107755", name="SMPN Upgrade v082", kelurahan="Cilandak Barat")
    per = ReportingPeriod.objects.create(
        code="UPG-2026", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )
    part = Participant.objects.create(sijara_id="SJR-UPG-001", full_name="Peserta Aktif v082", normalized_name="peserta aktif v082")
    case = FollowUpCase.objects.create(
        participant=part, school=sch, reporting_period=per, status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS, created_by=admin
    )
    att_bytes = b"authentic-v082-case-attachment-content"
    att_sha = hashlib.sha256(att_bytes).hexdigest()
    (priv_dir / "cases" / "v082_doc.txt").write_bytes(att_bytes)
    CaseDocument.objects.create(
        case=case,
        original_filename="v082_doc.txt",
        stored_relative_path="cases/v082_doc.txt",
        file_extension=".txt",
        file_size=len(att_bytes),
        sha256_hash=att_sha,
        uploaded_by=admin,
    )

    purged_id = "99999999-9999-9999-9999-999999999999"
    pe = {"screenings": [purged_id], "screening_results": [], "risk_indicators": []}
    DeletionManifest.objects.create(
        purged_entities=pe,
        total_purged_count=1,
        manifest_sha256=sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8")),
        authorized_by=admin,
    )

    entry_body = {
        "entry_id": "v082-entry-0001",
        "seq": 1,
        "timestamp_utc": "2026-12-01T02:00:00+00:00",
        "entity_type": "SCREENING_RECORD",
        "record_id": purged_id,
        "event_type": "RETENTION_PURGE",
        "reason_ref": "RET-V082-001",
        "prev_hash": "GENESIS",
        "key_id": "lk1",
    }
    canon_entry = json.dumps(entry_body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    entry_hmac = hmac_mod.new(hmac_key.encode("utf-8"), canon_entry, hashlib.sha256).hexdigest()
    v082_entry = {**entry_body, "entry_hmac": entry_hmac}

    cp_body = {
        "schema_version": "1.0",
        "last_verified_seq": 1,
        "last_verified_hash": entry_hmac,
        "checkpoint_timestamp_utc": "2026-12-01T02:00:01+00:00",
        "key_id": "lk1",
    }
    canon_cp = json.dumps(cp_body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    cp_hmac = hmac_mod.new(hmac_key.encode("utf-8"), canon_cp, hashlib.sha256).hexdigest()
    v082_cp = {**cp_body, "checkpoint_hmac": cp_hmac}

    leg_l = priv_dir / "governance" / "deletion_ledger.jsonl"
    leg_c = priv_dir / "governance_checkpoints" / "deletion_ledger.checkpoint.json"
    leg_l.write_text(json.dumps(v082_entry, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    leg_c.write_text(json.dumps(v082_cp, indent=2, sort_keys=True), encoding="utf-8")

    v082_tar = tmp_path / "v082_private_storage.tar.gz"
    with tarfile.open(v082_tar, mode="w:gz") as tf:
        tf.add(priv_dir / "cases" / "v082_doc.txt", arcname="cases/v082_doc.txt")
        tf.add(leg_l, arcname="governance/deletion_ledger.jsonl")
        tf.add(leg_c, arcname="governance_checkpoints/deletion_ledger.checkpoint.json")

    new_l = ext_dir / "deletion_ledger.jsonl"
    new_c = ext_dir / "checkpoints" / "deletion_ledger.checkpoint.json"

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_DIR=ext_dir,
        DELETION_LEDGER_PATH=new_l,
        DELETION_LEDGER_CHECKPOINT_PATH=new_c,
        DELETION_LEDGER_HMAC_KEY=hmac_key,
    ):
        call_command("reconcile_deletions", "--verify-attachments", "--private-storage-root", str(priv_dir))
        call_command("reconcile_deletions", "--migrate-legacy-ledger")
        assert new_l.exists() and new_c.exists()

        extracted_dir = tmp_path / "extracted_v082"
        cnt = safe_extract_private_storage_tar(v082_tar, extracted_dir)
        assert cnt == 1
        assert not (extracted_dir / "governance" / "deletion_ledger.jsonl").exists()
        assert hashlib.sha256((extracted_dir / "cases" / "v082_doc.txt").read_bytes()).hexdigest() == att_sha

        r2 = append_deletion_entries(
            items=[{
                "entity_type": "SCREENING_RECORD",
                "record_id": "88888888-8888-8888-8888-888888888888",
                "event_type": EVENT_RETENTION_PURGE,
                "reason_ref": "POST-UPGRADE-002",
            }],
        )
        assert r2["last_seq"] == 2
        assert r2["entries"][0]["prev_hash"] == entry_hmac
        st = verify_deletion_ledger()
        assert st["verified"] is True and st["last_seq"] == 2


@pytest.mark.django_db(transaction=True)
def test_p07_3_r3_fresh_install_vs_both_files_lost_with_prior_purge_history(tmp_path):
    """
    Finding 1 (R2): Distinguish legitimate first initialization on a fresh install from
    BOTH ledger & checkpoint missing on an installation that already has prior purge history.
    """
    lpath = tmp_path / "ext" / "deletion_ledger.jsonl"
    cpath = tmp_path / "ext" / "deletion_ledger.checkpoint.json"
    priv_dir = tmp_path / "priv"
    priv_dir.mkdir(parents=True)

    with override_settings(
        SIJARA_ENVIRONMENT="SIMULATION",
        PRIVATE_STORAGE_ROOT=priv_dir,
        DELETION_LEDGER_PATH=lpath,
        DELETION_LEDGER_CHECKPOINT_PATH=cpath,
        DELETION_LEDGER_HMAC_KEY="p073r3-fresh-vs-history-key",
    ):
        admin = _mk_user("r3_adm@sijara.local", User.Role.ADMIN, "R3 Admin")
        sch = School.objects.create(npsn="20107733", name="SMPN R3 History", kelurahan="Cilandak Barat")
        p2022 = ReportingPeriod.objects.create(
            code="R3-2022", year=2022, label="2022", start_date=datetime.date(2022, 1, 1), end_date=datetime.date(2022, 12, 31)
        )
        p2024 = ReportingPeriod.objects.create(
            code="R3-2024", year=2024, label="2024", start_date=datetime.date(2024, 1, 1), end_date=datetime.date(2024, 12, 31)
        )
        part1 = Participant.objects.create(sijara_id="SJR-R3-001", full_name="Siswa R3 1", normalized_name="siswa r3 1")
        part2 = Participant.objects.create(sijara_id="SJR-R3-002", full_name="Siswa R3 2", normalized_name="siswa r3 2")
        scr1 = ScreeningRecord.objects.create(
            screening_code="SCR-R3-001", participant=part1, school=sch, period=p2022,
            screening_date=datetime.date(2022, 5, 10), created_by=admin,
        )
        scr2 = ScreeningRecord.objects.create(
            screening_code="SCR-R3-002", participant=part2, school=sch, period=p2024,
            screening_date=datetime.date(2024, 5, 10), created_by=admin,
        )

        # 1. Legitimate first initialization on fresh install (0 prior purge history in DB, neither file exists)
        assert not lpath.exists() and not cpath.exists()
        b1 = create_retention_batch(admin_user=admin, reference_year=2025, is_dry_run=False)
        create_retention_export(actor=admin, batch=b1)
        generate_purge_preview(admin_user=admin, batch=b1)
        r1 = execute_authorized_purge(admin_user=admin, batch=b1, justification="First legit purge", dry_run=False)
        assert r1["deleted_screenings"] == 1 and not ScreeningRecord.objects.filter(pk=scr1.pk).exists()
        assert lpath.exists() and cpath.exists()

        # 2. Simulate catastrophic loss of BOTH ledger AND checkpoint on an installation WITH prior purge history
        lpath.unlink()
        cpath.unlink()
        assert not lpath.exists() and not cpath.exists()

        # Direct append MUST fail closed BEFORE creating any file or starting GENESIS
        with pytest.raises(ValidationError, match="GENESIS"):
            append_deletion_entries(
                items=[{
                    "entity_type": "SCREENING_RECORD",
                    "record_id": "ffffffff-ffff-ffff-ffff-ffffffffffff",
                    "event_type": EVENT_RETENTION_PURGE,
                    "reason_ref": "ILLEGAL-NEW-GENESIS",
                }],
                ledger_path=lpath,
                checkpoint_path=cpath,
            )
        assert not lpath.exists() and not cpath.exists()

        # Second purge MUST ALSO fail closed BEFORE deleting scr2 or creating any ledger/checkpoint file
        b2 = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
        create_retention_export(actor=admin, batch=b2)
        generate_purge_preview(admin_user=admin, batch=b2)
        with pytest.raises(ValidationError, match="GENESIS"):
            execute_authorized_purge(admin_user=admin, batch=b2, justification="Blocked second purge", dry_run=False)
        assert ScreeningRecord.objects.filter(pk=scr2.pk).exists()
        assert not lpath.exists() and not cpath.exists()
@pytest.mark.django_db
def test_p07_3_r4_db_query_error_blocks_genesis_append_without_creating_files(tmp_path, monkeypatch):
    """
    Finding 1 (R3): When both ledger and checkpoint are missing, DB query failure
    (OperationalError or ProgrammingError) MUST fail closed BEFORE creating either file
    or starting GENESIS. Fresh-install initialization succeeds ONLY when DB check succeeds
    and proves prior purge history is empty.
    """
    from django.db import OperationalError, ProgrammingError

    from apps.retention.models import DeletionManifest, LifecycleEvent

    lpath = tmp_path / "ext_r4" / "deletion_ledger.jsonl"
    cpath = tmp_path / "ext_r4" / "deletion_ledger.checkpoint.json"
    sample_item = [{
        "entity_type": "SCREENING_RECORD",
        "record_id": "11111111-2222-3333-4444-555555555555",
        "event_type": EVENT_RETENTION_PURGE,
        "reason_ref": "R4-DB-ERROR-CHECK",
    }]

    with override_settings(DELETION_LEDGER_HMAC_KEY="p073r4-db-error-key"):
        # 1. OperationalError during DeletionManifest check -> fail closed, neither file created
        def _raise_operational(*args, **kwargs):
            raise OperationalError("simulated database connection failure")

        with monkeypatch.context() as mp:
            mp.setattr(DeletionManifest.objects, "exists", _raise_operational)
            with pytest.raises(ValidationError, match="OperationalError.*GENESIS|GENESIS.*OperationalError"):
                append_deletion_entries(items=sample_item, ledger_path=lpath, checkpoint_path=cpath)
        assert not lpath.exists() and not cpath.exists()

        # 2. ProgrammingError during LifecycleEvent check -> fail closed, neither file created
        def _raise_programming(*args, **kwargs):
            raise ProgrammingError("simulated missing retention_lifecycleevent table")

        with monkeypatch.context() as mp:
            mp.setattr(LifecycleEvent.objects, "filter", _raise_programming)
            with pytest.raises(ValidationError, match="ProgrammingError.*GENESIS|GENESIS.*ProgrammingError"):
                append_deletion_entries(items=sample_item, ledger_path=lpath, checkpoint_path=cpath)
        assert not lpath.exists() and not cpath.exists()

        # 3. Positive fresh-install control: DB check succeeds and proves empty history -> GENESIS allowed
        res = append_deletion_entries(items=sample_item, ledger_path=lpath, checkpoint_path=cpath)
        assert res["last_seq"] == 1
        assert lpath.exists() and cpath.exists()
