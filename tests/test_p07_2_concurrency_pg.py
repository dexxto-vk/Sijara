"""True Multi-Threaded Concurrency Tests (MFA TOTP, Recovery Codes & Retention Purge) using TransactionTestCase.

Designed to run against PostgreSQL (PostgreSQL 16 in CI / PostgreSQL 15.20 in sandbox).
Skipped automatically on SQLite because SQLite does not provide PostgreSQL row-level select_for_update() semantics.
"""
import datetime
import tempfile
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
