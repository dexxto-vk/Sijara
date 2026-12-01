"""Comprehensive P07.2 (v0.8.2) Security Remediation, External Deletion Ledger, Restore Guard, Benchmark Allowlist & Complementary Suppression Test Suite."""
import datetime
import json
import os
import subprocess
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.accounts.models import User
from apps.analytics.aggregations import (
    COMPLEMENTARY_SUPPRESSED_LABEL,
    SUPPRESSED_LABEL,
    apply_teacher_cell_suppression,
    summarize_teacher_suppressed_total,
)
from apps.analytics.selectors import get_teacher_school_analytics
from apps.participants.models import Enrollment, Participant, ReportingPeriod, ScreeningRecord
from apps.retention.crypto import sha256_hex
from apps.retention.deletion_ledger import (
    append_deletion_entries,
    verify_deletion_ledger,
)
from apps.retention.models import DeletionManifest
from apps.schools.models import School, SchoolMembership
from apps.screening.models import AlgorithmVersion, Instrument, ScreeningResult
from scripts.benchmark_s7 import assert_isolated_benchmark_environment, cleanup_run_records

pytestmark = pytest.mark.django_db
REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_user(email: str, role: str) -> User:
    return User.objects.create_user(
        email=email,
        password="SijaraPass123!",
        full_name=f"User {role}",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


# =============================================================================
# 1. P1 #1 — EXTERNAL TAMPER-EVIDENT DELETION LEDGER & INDEPENDENT CHECKPOINT
# =============================================================================

def test_p07_2_deletion_ledger_hmac_chaining_checkpoint_and_tamper_detection(tmp_path):
    lpath = tmp_path / "gov" / "deletion_ledger.jsonl"
    cpath = tmp_path / "cp" / "deletion_ledger.checkpoint.json"

    with override_settings(DELETION_LEDGER_HMAC_KEY="ledger-key-p072-001", DELETION_LEDGER_HMAC_KEY_ID="lk1"):
        res = append_deletion_entries(
            items=[
                {"entity_type": "SCREENING_RECORD", "record_id": "rec-1", "event_type": "RETENTION_PURGE", "reason_ref": "RET-00001"},
                {"entity_type": "SCREENING_RECORD", "record_id": "rec-2", "event_type": "RETENTION_PURGE", "reason_ref": "RET-00001"},
            ],
            ledger_path=lpath,
            checkpoint_path=cpath,
        )
        assert res["appended"] == 2
        assert res["last_seq"] == 2

        # Valid verification passes
        verified = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath, require_checkpoint=True)
        assert verified["verified"] is True
        assert verified["entry_count"] == 2

        orig_lines = lpath.read_text(encoding="utf-8").splitlines()
        orig_cp = cpath.read_text(encoding="utf-8")

        # 1. Modified entry -> HMAC fails
        tampered = json.loads(orig_lines[0])
        tampered["record_id"] = "rec-tampered"
        lpath.write_text("\n".join([json.dumps(tampered), orig_lines[1]]) + "\n", encoding="utf-8")
        with pytest.raises(ValidationError, match="HMAC-SHA256"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)

        # 2. Reordered sequence -> sequence continuity fails
        lpath.write_text("\n".join([orig_lines[1], orig_lines[0]]) + "\n", encoding="utf-8")
        with pytest.raises(ValidationError, match="Urutan sequence"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)

        # 3. Duplicate sequence -> fails
        lpath.write_text("\n".join([orig_lines[0], orig_lines[0]]) + "\n", encoding="utf-8")
        with pytest.raises(ValidationError):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)

        # 4. Tail truncation (deleting final entry) -> detected by independent checkpoint!
        lpath.write_text(orig_lines[0] + "\n", encoding="utf-8")
        with pytest.raises(ValidationError, match="truncation"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)

        # Restore ledger, test missing checkpoint -> fails closed
        lpath.write_text("\n".join(orig_lines) + "\n", encoding="utf-8")
        cpath.unlink()
        with pytest.raises(ValidationError, match="Checkpoint independen"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)

        # Restore checkpoint, test modified checkpoint HMAC -> fails closed
        cp_bad = json.loads(orig_cp)
        cp_bad["last_verified_seq"] = 1
        cpath.write_text(json.dumps(cp_bad), encoding="utf-8")
        with pytest.raises(ValidationError, match="HMAC-SHA256 checkpoint"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        cpath.write_text(orig_cp, encoding="utf-8")

    # 5. Wrong HMAC key -> fails closed
    with override_settings(DELETION_LEDGER_HMAC_KEY="wrong-ledger-key-999", DELETION_LEDGER_HMAC_KEY_ID="lk1"):
        with pytest.raises(ValidationError, match="HMAC-SHA256"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)


def test_p07_2_reconcile_deletions_rejects_dummy_manifest_hash_and_is_idempotent(tmp_path):
    school = School.objects.create(npsn="20107201", name="SMPN Reconcile P072", kelurahan="Cilandak Barat")
    period = ReportingPeriod.objects.create(
        code="R72-2023", year=2023, label="2023",
        start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
    )
    p1 = Participant.objects.create(sijara_id="SJR-R72-001", full_name="Siswa Purged", normalized_name="siswa purged")
    p2 = Participant.objects.create(sijara_id="SJR-R72-002", full_name="Siswa Keep", normalized_name="siswa keep")
    scr_purged = ScreeningRecord.objects.create(
        screening_code="SCR-R72-PURGE", participant=p1, school=school, period=period,
        screening_date=datetime.date(2023, 4, 1),
    )
    scr_keep = ScreeningRecord.objects.create(
        screening_code="SCR-R72-KEEP", participant=p2, school=school, period=period,
        screening_date=datetime.date(2023, 4, 2),
    )

    # Dummy "0"*64 manifest hash MUST be rejected (fail-closed!)
    dm_bad = DeletionManifest.objects.create(
        purged_entities={"screenings": [str(scr_purged.id)]},
        total_purged_count=1,
        manifest_sha256="0" * 64,
    )
    with pytest.raises(CommandError, match="INTEGRITY ERROR"):
        call_command("reconcile_deletions", "--allow-missing-ledger")

    # Fix DB manifest hash to valid SHA-256 and write verified external ledger + checkpoint
    dm_bad.manifest_sha256 = sha256_hex(json.dumps(dm_bad.purged_entities, sort_keys=True).encode("utf-8"))
    dm_bad.save(update_fields=["manifest_sha256"])

    lpath = tmp_path / "deletion_ledger.jsonl"
    cpath = tmp_path / "deletion_ledger.checkpoint.json"
    with override_settings(DELETION_LEDGER_HMAC_KEY="reconcile-key-001", DELETION_LEDGER_HMAC_KEY_ID="lk1"):
        append_deletion_entries(
            items=[{"entity_type": "SCREENING_RECORD", "record_id": str(scr_purged.id), "event_type": "RETENTION_PURGE", "reason_ref": "RET-0001"}],
            ledger_path=lpath,
            checkpoint_path=cpath,
        )
        # Apply reconciliation -> removes ONLY scr_purged, preserves scr_keep
        call_command("reconcile_deletions", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath), "--apply")
        assert not ScreeningRecord.objects.filter(id=scr_purged.id).exists()
        assert ScreeningRecord.objects.filter(id=scr_keep.id).exists()
        # Repeated reconciliation is idempotent
        call_command("reconcile_deletions", "--ledger-path", str(lpath), "--checkpoint-path", str(cpath), "--apply")
        assert ScreeningRecord.objects.filter(id=scr_keep.id).exists()


# =============================================================================
# 2. P1 #2 — RESTORE ENVIRONMENT VALIDATION (FAIL-CLOSED)
# =============================================================================

@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script tested on Linux/CI")
def test_p07_2_restore_sh_fail_closed_environment_and_confirmation_guards(tmp_path):
    script = str(REPO_ROOT / "deploy/scripts/restore.sh")
    dummy_pkg = tmp_path / "dummy.sijara.bkp.enc"
    dummy_man = tmp_path / "dummy.manifest.json"
    dummy_pkg.write_bytes(b"dummy")
    dummy_man.write_text("{}", encoding="utf-8")

    def run_restore(env_overrides: dict, extra_args: list[str]):
        env = {
            "PATH": os.environ.get("PATH", ""),
            "DATABASE_URL": "postgres://sijara:pw@127.0.0.1:5432/sijara_test",
            "BACKUP_ENCRYPTION_KEY": "test-bkp-key",
        }
        env.update(env_overrides)
        return subprocess.run(
            ["sh", script, str(dummy_pkg), str(dummy_man), *extra_args],
            env=env,
            capture_output=True,
            text=True,
        )

    # Missing SIJARA_ENVIRONMENT -> BLOCKED (exit 2)
    r_missing = run_restore({}, ["--confirm-destructive-restore"])
    assert r_missing.returncode == 2 and "wajib diisi secara eksplisit" in r_missing.stderr

    # Empty SIJARA_ENVIRONMENT -> BLOCKED (exit 2)
    r_empty = run_restore({"SIJARA_ENVIRONMENT": ""}, ["--confirm-destructive-restore"])
    assert r_empty.returncode == 2

    # Invalid environment -> BLOCKED (exit 2)
    r_inv = run_restore({"SIJARA_ENVIRONMENT": "PROD_CUSTOM"}, ["--confirm-destructive-restore"])
    assert r_inv.returncode == 2 and "tidak dikenal" in r_inv.stderr

    # Case-insensitive production / Production / PRODUCTION without signed approval -> BLOCKED (exit 2)
    for prod_val in ("production", "Production", "PRODUCTION"):
        r_p = run_restore({"SIJARA_ENVIRONMENT": prod_val}, ["--confirm-destructive-restore", "--allow-production-override"])
        assert r_p.returncode == 2 and "PRODUCTION ditolak" in r_p.stderr

    # Missing --confirm-destructive-restore -> BLOCKED (exit 2)
    r_noconf = run_restore({"SIJARA_ENVIRONMENT": "STAGING"}, [])
    assert r_noconf.returncode == 2 and "--confirm-destructive-restore" in r_noconf.stderr

    # Wrong expected DB name -> BLOCKED (exit 2)
    r_wrongdb = run_restore({"SIJARA_ENVIRONMENT": "STAGING"}, ["--confirm-destructive-restore", "--expected-db-name", "other_db"])
    assert r_wrongdb.returncode == 2 and "tidak cocok" in r_wrongdb.stderr


# =============================================================================
# 3. P1 #3 — STRICT BENCHMARK DATABASE ALLOWLIST & EXPLICIT CLEANUP
# =============================================================================

def test_p07_2_benchmark_allowlist_and_explicit_cleanup():
    # Missing authorization -> blocked
    with pytest.raises(RuntimeError, match="--authorize-benchmark"):
        assert_isolated_benchmark_environment(authorized=False, run_id="BM001")

    # Missing Run ID -> blocked
    with pytest.raises(RuntimeError, match="--run-id"):
        assert_isolated_benchmark_environment(authorized=True, run_id="")

    # PRODUCTION & STAGING -> blocked
    for env in ("PRODUCTION", "STAGING", "UNKNOWN"):
        with override_settings(SIJARA_ENVIRONMENT=env):
            with pytest.raises(RuntimeError, match="fail-closed"):
                assert_isolated_benchmark_environment(authorized=True, run_id="BM001")

    # Unlisted database (even if name contains 'test'!) -> blocked by explicit allowlist!
    with override_settings(
        SIJARA_ENVIRONMENT="TEST",
        BENCHMARK_ALLOWED_DATABASES=[{"engine": "postgresql", "host": "127.0.0.1", "name": "only_this_db"}],
    ):
        with pytest.raises(RuntimeError, match="TIDAK terdaftar"):
            assert_isolated_benchmark_environment(authorized=True, run_id="BM001")

    # cleanup_run_records without confirm_cleanup=True -> blocked
    with pytest.raises(RuntimeError, match="--confirm-cleanup"):
        cleanup_run_records("BM001", confirm_cleanup=False)


# =============================================================================
# 4. P2 #6 — COMPLEMENTARY SUPPRESSION SEMANTICS & ACTUAL MMYS PRIVACY TESTS
# =============================================================================

def test_p07_2_complementary_suppression_neutral_label_and_actual_mmys_privacy():
    # 1. Exact cases: 2, 5, 12 -> Primary (2) gets "<5 (disamarkan demi privasi)", Complementary (5) gets neutral "Disamarkan demi privasi", NEVER "<5"!
    s1 = apply_teacher_cell_suppression({"NORMAL": 12, "RINGAN": 5, "BERAT": 2})
    assert s1["BERAT"]["display"] == SUPPRESSED_LABEL
    assert s1["RINGAN"]["complementary"] is True
    assert s1["RINGAN"]["display"] == COMPLEMENTARY_SUPPRESSED_LABEL
    assert "<5" not in s1["RINGAN"]["display"]
    assert s1["NORMAL"]["display"] == "12"

    # 2. Value 12 as complementary (e.g., Normal=12, Ringan=0, Berat=2) -> 12 gets neutral "Disamarkan demi privasi", NEVER "<5"!
    s2 = apply_teacher_cell_suppression({"NORMAL": 12, "RINGAN": 0, "BERAT": 2})
    assert s2["BERAT"]["display"] == SUPPRESSED_LABEL
    assert s2["NORMAL"]["complementary"] is True
    assert s2["NORMAL"]["display"] == COMPLEMENTARY_SUPPRESSED_LABEL
    assert "<5" not in s2["NORMAL"]["display"]

    # 3. Single small cell cases: (0,0,3), (0,3,0), (3,0,0) -> total MUST also be suppressed!
    for counts in (
        {"NORMAL": 0, "RINGAN": 0, "BERAT": 3},
        {"NORMAL": 0, "RINGAN": 3, "BERAT": 0},
        {"NORMAL": 3, "RINGAN": 0, "BERAT": 0},
    ):
        sup = apply_teacher_cell_suppression(counts)
        tot = summarize_teacher_suppressed_total(counts, sup)
        assert tot["suppressed"] is True
        assert tot["display"] == SUPPRESSED_LABEL

    # 4. Safe non-small single cell: (0,0,12) -> visible (not < 5)
    s_safe = apply_teacher_cell_suppression({"NORMAL": 0, "RINGAN": 0, "BERAT": 12})
    t_safe = summarize_teacher_suppressed_total({"NORMAL": 0, "RINGAN": 0, "BERAT": 12}, s_safe)
    assert s_safe["BERAT"]["display"] == "12"
    assert t_safe["display"] == "12"

    # 5. Actual MMYS ScreeningRecord + ScreeningResult teacher privacy test
    guru = _make_user("guru_mmys_p072@sijara.local", User.Role.GURU)
    school = School.objects.create(npsn="20107209", name="SMPN MMYS Privasi", kelurahan="Lebak Bulus")
    SchoolMembership.objects.create(user=guru, school=school)
    period = ReportingPeriod.objects.create(
        code="MMYS-2026", year=2026, label="2026",
        start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31),
    )
    inst, _ = Instrument.objects.get_or_create(code="MMYS_10_18", defaults={"name": "MMYS 10-18"})
    algo = AlgorithmVersion.objects.create(
        instrument=inst, version_number="v0.2-sim", status=AlgorithmVersion.Status.ACTIVE_SIMULATION,
        scoring_rules={"anxiety_items": ["q1", "q2", "q3"]},
    )

    # Seed 12 NORMAL + 0 RINGAN + 2 BERAT actual MMYS results
    categories = [ScreeningResult.Category.NORMAL] * 12 + [ScreeningResult.Category.BERAT] * 2
    for idx, cat in enumerate(categories):
        part = Participant.objects.create(
            sijara_id=f"SJR-MM72-{idx:03d}", full_name=f"Siswa MMYS {idx}", normalized_name=f"siswa mmys {idx}"
        )
        Enrollment.objects.create(participant=part, school=school, grade=8, school_year="2026/2027", is_current=True)
        scr = ScreeningRecord.objects.create(
            screening_code=f"SCR-MM72-{idx:03d}", participant=part, school=school, period=period,
            screening_date=datetime.date(2026, 6, 1),
        )
        ScreeningResult.objects.create(
            screening=scr, instrument_version="v1", algorithm_version=algo,
            anxiety_category=cat, depression_category=ScreeningResult.Category.NORMAL,
            completion_status=ScreeningResult.CompletionStatus.COMPLETE, is_latest=True,
        )

    analytics = get_teacher_school_analytics(user=guru)
    assert analytics["anxiety_suppressed"]["BERAT"]["display"] == SUPPRESSED_LABEL
    assert analytics["anxiety_suppressed"]["NORMAL"]["display"] == COMPLEMENTARY_SUPPRESSED_LABEL
    assert "<5" not in analytics["anxiety_suppressed"]["NORMAL"]["display"]


# =============================================================================
# 5. CRASH CONSISTENCY: DB ROLLBACK vs LEDGER, POST-COMMIT CRASH & CHECKPOINT RECOVERY
# =============================================================================

def test_p07_2_deletion_ledger_crash_consistency_rollback_omission_and_checkpoint_recovery(tmp_path):
    from django.db import transaction

    from apps.retention.deletion_ledger import (
        recover_checkpoint_from_committed_db,
        sync_deletion_manifests_to_ledger,
    )
    from apps.retention.export_services import create_retention_export
    from apps.retention.purge_services import (
        create_retention_batch,
        execute_authorized_purge,
        generate_purge_preview,
    )

    lpath = tmp_path / "crash_ledger.jsonl"
    cpath = tmp_path / "crash_ledger.cp.json"

    admin = _make_user("admin_crash_p072@sijara.local", User.Role.ADMIN)
    school = School.objects.create(npsn="20107277", name="SMPN Crash Test", kelurahan="Cilandak Barat")
    period = ReportingPeriod.objects.create(
        code="CR-2023", year=2023, label="2023",
        start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
    )
    part = Participant.objects.create(sijara_id="SJR-CR-001", full_name="Siswa Crash", normalized_name="siswa crash")
    scr = ScreeningRecord.objects.create(
        screening_code="SCR-CR-001", participant=part, school=school, period=period,
        screening_date=datetime.date(2023, 5, 1), created_by=admin,
    )

    with override_settings(
        PRIVATE_STORAGE_ROOT=tmp_path,
        SIJARA_ENVIRONMENT="SIMULATION",
        DELETION_LEDGER_PATH=lpath,
        DELETION_LEDGER_CHECKPOINT_PATH=cpath,
        DELETION_LEDGER_HMAC_KEY="crash-consistency-key-001",
    ):
        batch = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
        create_retention_export(actor=admin, batch=batch)
        generate_purge_preview(admin_user=admin, batch=batch)

        # Scenario A (P07.3-R2 hardened): calling execute_authorized_purge inside an outer transaction.atomic()
        # MUST be rejected fail-closed BEFORE any DB or ledger mutation!
        with transaction.atomic():
            with pytest.raises(ValidationError, match="transaksi DB luar"):
                execute_authorized_purge(admin_user=admin, batch=batch, justification="Outer tx test", dry_run=False)
        assert not lpath.exists() and not cpath.exists(), "Outer-tx rejection MUST NOT create ledger/checkpoint!"
        assert ScreeningRecord.objects.filter(id=scr.id).exists()

        # Scenario B: Committed DB DeletionManifest exists, but post-commit filesystem write crashed (ledger omitted)
        # -> sync_deletion_manifests_to_ledger() recovers it idempotently!
        pe = {"screenings": [str(scr.id)], "screening_results": [], "risk_indicators": []}
        DeletionManifest.objects.create(
            batch=batch,
            purged_entities=pe,
            total_purged_count=1,
            manifest_sha256=sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8")),
            authorized_by=admin,
        )
        sync1 = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert sync1["synced"] == 1
        assert verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)["entry_count"] == 1
        # Idempotent second sync appends 0 duplicates
        sync2 = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
        assert sync2["synced"] == 0 and sync2["already_in_sync"] is True

        # Scenario C: Crash between JSONL append and checkpoint update -> fail-closed until DB-backed recovery runs
        cpath.unlink()
        with pytest.raises(ValidationError, match="Checkpoint independen"):
            verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)
        rec = recover_checkpoint_from_committed_db(ledger_path=lpath, checkpoint_path=cpath)
        assert rec["recovered"] is True and rec["new_seq"] == 1
        assert verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath)["verified"] is True
