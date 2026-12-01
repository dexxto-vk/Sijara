"""True Multi-Threaded Concurrency Tests (MFA TOTP, Recovery Codes & Retention Purge) using TransactionTestCase.

Designed to run against PostgreSQL (PostgreSQL 16 in CI / PostgreSQL 15.20 in sandbox).
Skipped automatically on SQLite because SQLite does not provide PostgreSQL row-level select_for_update() semantics.
"""
import datetime
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyotp
import pytest
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings

from apps.accounts.mfa import (
    begin_mfa_enrollment,
    confirm_mfa_enrollment,
    verify_mfa_token,
)
from apps.accounts.models import User
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.retention.deletion_ledger import verify_deletion_ledger
from apps.retention.export_services import create_retention_export
from apps.retention.purge_services import (
    create_retention_batch,
    execute_authorized_purge,
    generate_purge_preview,
)
from apps.schools.models import School


@pytest.mark.skipif(
    connection.vendor != "postgresql",
    reason="PostgreSQL row-level locking concurrency tests require PostgreSQL (not SQLite).",
)
class PostgreSQLConcurrencyHardeningTests(TransactionTestCase):
    """Authoritative PostgreSQL concurrency tests using separate DB connections across worker threads."""

    def _make_user(self, email: str, role: str) -> User:
        return User.objects.create_user(
            email=email,
            password="SijaraPass123!",
            full_name=f"Concurrent {role}",
            role=role,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
            is_staff=(role == User.Role.ADMIN),
        )

    def test_concurrent_same_totp_only_one_succeeds(self):
        admin = self._make_user("conc_totp@sijara.local", User.Role.ADMIN)
        info = begin_mfa_enrollment(user=admin)
        secret = info["secret_display"]
        # Confirm with previous timestep so current timestep is fresh for concurrent test
        totp = pyotp.TOTP(secret)
        import time

        now_ts = int(time.time())
        confirm_mfa_enrollment(user=admin, otp_code=totp.at(now_ts))
        # Reset last_used_timestep to previous step so current step is genuinely fresh for concurrent test
        from apps.accounts.models import MFADevice
        MFADevice.objects.filter(user=admin).update(last_used_timestep=(now_ts // 30) - 1)
        fresh_code = totp.at(now_ts)

        def worker(_):
            close_old_connections()
            try:
                return verify_mfa_token(user=admin, token=fresh_code, ip_addr="10.0.0.5")
            except ValidationError:
                return "REJECTED"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, range(2)))

        assert results.count("totp") == 1, f"Expected exactly 1 TOTP acceptance, got {results}"
        assert results.count("REJECTED") == 1

    def test_concurrent_same_recovery_code_only_one_succeeds(self):
        admin = self._make_user("conc_rc_same@sijara.local", User.Role.ADMIN)
        info = begin_mfa_enrollment(user=admin)
        codes = confirm_mfa_enrollment(user=admin, otp_code=pyotp.TOTP(info["secret_display"]).now())
        rc0 = codes[0]

        def worker(_):
            close_old_connections()
            try:
                return verify_mfa_token(user=admin, token=rc0, ip_addr="10.0.0.6")
            except ValidationError:
                return "REJECTED"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, range(2)))

        assert results.count("recovery_code") == 1, f"Expected exactly 1 recovery consumption, got {results}"
        assert results.count("REJECTED") == 1

    def test_concurrent_different_recovery_codes_both_succeed(self):
        admin = self._make_user("conc_rc_diff@sijara.local", User.Role.ADMIN)
        info = begin_mfa_enrollment(user=admin)
        codes = confirm_mfa_enrollment(user=admin, otp_code=pyotp.TOTP(info["secret_display"]).now())
        pair = [codes[0], codes[1]]

        def worker(code):
            close_old_connections()
            try:
                return verify_mfa_token(user=admin, token=code, ip_addr="10.0.0.7")
            except ValidationError:
                return "REJECTED"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, pair))

        assert results.count("recovery_code") == 2, f"Expected both distinct recovery codes to succeed, got {results}"

    def test_concurrent_purge_same_batch_only_one_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            with override_settings(
                PRIVATE_STORAGE_ROOT=td_path,
                SIJARA_ENVIRONMENT="SIMULATION",
                DELETION_LEDGER_PATH=td_path / "ledger.jsonl",
                DELETION_LEDGER_CHECKPOINT_PATH=td_path / "ledger.cp.json",
                DELETION_LEDGER_HMAC_KEY="conc-purge-ledger-key-001",
            ):
                admin = self._make_user("conc_purge@sijara.local", User.Role.ADMIN)
                school = School.objects.create(npsn="20107288", name="SMPN Conc Purge", kelurahan="Cilandak Barat")
                period = ReportingPeriod.objects.create(
                    code="CP-2023", year=2023, label="2023",
                    start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
                )
                part = Participant.objects.create(
                    sijara_id="SJR-CP-001", full_name="Siswa Conc Purge", normalized_name="siswa conc purge"
                )
                ScreeningRecord.objects.create(
                    screening_code="SCR-CP-001", participant=part, school=school, period=period,
                    screening_date=datetime.date(2023, 5, 10), created_by=admin,
                )
                batch = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
                create_retention_export(actor=admin, batch=batch)
                generate_purge_preview(admin_user=admin, batch=batch)

                def worker(_):
                    close_old_connections()
                    try:
                        with override_settings(
                            PRIVATE_STORAGE_ROOT=td_path,
                            SIJARA_ENVIRONMENT="SIMULATION",
                            DELETION_LEDGER_PATH=td_path / "ledger.jsonl",
                            DELETION_LEDGER_CHECKPOINT_PATH=td_path / "ledger.cp.json",
                            DELETION_LEDGER_HMAC_KEY="conc-purge-ledger-key-001",
                        ):
                            res = execute_authorized_purge(
                                admin_user=admin,
                                batch=batch,
                                justification="Concurrent purge serialization test",
                                dry_run=False,
                            )
                            return f"OK:{res['deleted_screenings']}"
                    except ValidationError:
                        return "REJECTED"
                    finally:
                        close_old_connections()

                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(worker, range(2)))

                assert results.count("OK:1") == 1, f"Expected exactly 1 purge success, got {results}"
                assert results.count("REJECTED") == 1

    def test_concurrent_two_different_batches_preserve_monotonic_ledger_seq(self):
        """
        P07.3: Two DIFFERENT retention batches executing concurrently on PostgreSQL MUST serialize
        external deletion ledger sequence allocation via cross-process lock so seq is strictly monotonic,
        prev_hash chain is unbroken, and every purged screening is recorded exactly once.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            lpath = Path(tmpdir) / "ext_ledger.jsonl"
            cpath = Path(tmpdir) / "ext_ledger.checkpoint.json"
            with override_settings(
                SIJARA_ENVIRONMENT="SIMULATION",
                DELETION_LEDGER_PATH=lpath,
                DELETION_LEDGER_CHECKPOINT_PATH=cpath,
                DELETION_LEDGER_HMAC_KEY="pg-concurrent-two-batch-key",
            ):
                admin = self._make_user("conc_two_batch@sijara.local", User.Role.ADMIN)
                sch = School.objects.create(npsn="20109977", name="SMPN TwoBatch PG", kelurahan="Cilandak Barat")
                p2022 = ReportingPeriod.objects.create(
                    code="PG2B-2022", year=2022, label="2022",
                    start_date=datetime.date(2022, 1, 1), end_date=datetime.date(2022, 12, 31),
                )
                p2023 = ReportingPeriod.objects.create(
                    code="PG2B-2023", year=2023, label="2023",
                    start_date=datetime.date(2023, 1, 1), end_date=datetime.date(2023, 12, 31),
                )
                part_a = Participant.objects.create(sijara_id="SJR-2B-A", full_name="Siswa 2B A", normalized_name="siswa 2b a")
                part_b = Participant.objects.create(sijara_id="SJR-2B-B", full_name="Siswa 2B B", normalized_name="siswa 2b b")
                scr_a = ScreeningRecord.objects.create(
                    screening_code="SCR-2B-A", participant=part_a, school=sch, period=p2022,
                    screening_date=datetime.date(2022, 6, 1), created_by=admin,
                )
                scr_b = ScreeningRecord.objects.create(
                    screening_code="SCR-2B-B", participant=part_b, school=sch, period=p2023,
                    screening_date=datetime.date(2023, 6, 1), created_by=admin,
                )

                # Batch A targets cutoff <= 2022 (reference_year=2025); Batch B targets cutoff <= 2023 (reference_year=2026)
                b_a = create_retention_batch(admin_user=admin, reference_year=2025, is_dry_run=False)
                create_retention_export(actor=admin, batch=b_a)
                generate_purge_preview(admin_user=admin, batch=b_a)

                b_b = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=False)
                create_retention_export(actor=admin, batch=b_b)
                generate_purge_preview(admin_user=admin, batch=b_b)

                barrier = threading.Barrier(2)
                outcomes: list[dict] = []

                def worker(batch_obj, label: str):
                    close_old_connections()
                    try:
                        barrier.wait(timeout=10)
                        with override_settings(
                            SIJARA_ENVIRONMENT="SIMULATION",
                            DELETION_LEDGER_PATH=lpath,
                            DELETION_LEDGER_CHECKPOINT_PATH=cpath,
                            DELETION_LEDGER_HMAC_KEY="pg-concurrent-two-batch-key",
                        ):
                            res = execute_authorized_purge(
                                admin_user=admin,
                                batch=batch_obj,
                                justification=f"Concurrent different batch {label}",
                                dry_run=False,
                            )
                            outcomes.append({"ok": True, "label": label, "res": res})
                    except Exception as exc:
                        outcomes.append({"ok": False, "label": label, "err": str(exc)})
                    finally:
                        close_old_connections()

                t1 = threading.Thread(target=worker, args=(b_a, "A"))
                t2 = threading.Thread(target=worker, args=(b_b, "B"))
                t1.start()
                t2.start()
                t1.join(timeout=20)
                t2.join(timeout=20)

                assert all(o["ok"] for o in outcomes), f"Expected both distinct batches to succeed cleanly, got {outcomes}"
                assert not ScreeningRecord.objects.filter(pk__in=[scr_a.pk, scr_b.pk]).exists()

                st = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath, require_checkpoint=True)
                assert st["verified"] is True
                purged_rids = [e["record_id"] for e in st["entries"] if e["event_type"] == "RETENTION_PURGE"]
                assert str(scr_a.id) in purged_rids and str(scr_b.id) in purged_rids
                assert len(purged_rids) == len(set(purged_rids)), f"Duplicate purge entries found: {purged_rids}"
