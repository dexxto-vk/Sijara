"""Regression tests for Phase 4: Hybrid HKDF master key derivation, run_maintenance command, and prod/dev requirements split."""
import datetime
import io
import json
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.export_services import generate_report_run
from apps.analytics.models import DatasetType, ReportRun
from apps.schools.models import School
from config.settings.crypto_keys import derive_domain_key, resolve_strict_crypto_keys

pytestmark = pytest.mark.django_db


def test_p4_hkdf_master_key_derives_distinct_deterministic_subkeys():
    master = "sijara-test-master-key-with-sufficient-entropy-0123456789"
    env = {
        "SECRET_KEY": "django-secret-key-at-least-fifty-characters-long-0123456789",
        "SIJARA_MASTER_KEY": master,
    }
    resolved_1 = resolve_strict_crypto_keys(env)
    resolved_2 = resolve_strict_crypto_keys(env)
    assert resolved_1 == resolved_2

    core_keys = {
        resolved_1["NIK_ENCRYPTION_KEY"],
        resolved_1["ARCHIVE_ENCRYPTION_KEY"],
        resolved_1["MFA_ENCRYPTION_KEY"],
        resolved_1["BACKUP_ENCRYPTION_KEY"],
        resolved_1["DELETION_LEDGER_HMAC_KEY"],
    }
    assert len(core_keys) == 5
    assert resolved_1["NIK_ENCRYPTION_KEY"] != master
    assert resolved_1["NIK_HASH_PEPPER"] != resolved_1["NIK_ENCRYPTION_KEY"]

    # Explicit per-domain override takes precedence over HKDF master key
    env_override = {**env, "MFA_ENCRYPTION_KEY": "explicit-mfa-override-key-value-9999"}
    resolved_ov = resolve_strict_crypto_keys(env_override)
    assert resolved_ov["MFA_ENCRYPTION_KEY"] == "explicit-mfa-override-key-value-9999"
    assert resolved_ov["NIK_ENCRYPTION_KEY"] == resolved_1["NIK_ENCRYPTION_KEY"]


def test_p4_hkdf_fails_closed_on_short_missing_or_duplicate_keys():
    # Too short master key -> fail closed
    with pytest.raises(ImproperlyConfigured, match="minimal harus 32 karakter"):
        derive_domain_key("short-key", "nik_encryption")

    # Missing keys without master key -> fail closed
    with pytest.raises(ImproperlyConfigured, match="SIJARA_MASTER_KEY"):
        resolve_strict_crypto_keys({"SECRET_KEY": "valid-secret-key-only"})

    # Duplicate explicit keys -> fail closed
    with pytest.raises(ImproperlyConfigured, match="5 kunci yang berbeda"):
        resolve_strict_crypto_keys(
            {
                "SECRET_KEY": "secret-001",
                "NIK_ENCRYPTION_KEY": "same-key",
                "NIK_HASH_PEPPER": "pepper-001",
                "ARCHIVE_ENCRYPTION_KEY": "same-key",
                "MFA_ENCRYPTION_KEY": "mfa-001",
                "BACKUP_ENCRYPTION_KEY": "bkp-001",
                "DELETION_LEDGER_HMAC_KEY": "ldg-001",
            }
        )


def test_p4_run_maintenance_command_purges_expired_report_files(tmp_path):
    admin = User.objects.create_user(
        email="admin_p4_maint@sijara.local",
        password="SijaraPass123!",
        full_name="Admin Maint",
        role=User.Role.ADMIN,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=True,
    )
    School.objects.create(name="SMPN Maint Test", level=School.Level.SMP)

    priv_root = tmp_path / "priv"
    ledger_dir = tmp_path / "ext_gov"
    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_root,
        DELETION_LEDGER_DIR=ledger_dir,
        DELETION_LEDGER_PATH=ledger_dir / "deletion_ledger.jsonl",
        DELETION_LEDGER_CHECKPOINT_PATH=ledger_dir / "checkpoints" / "deletion_ledger.checkpoint.json",
    ):
        run = generate_report_run(
            actor=admin,
            report_name="Laporan Sensitif Lama",
            dataset_type=DatasetType.SCHOOLS,
            export_format=ReportRun.ExportFormat.CSV,
            include_sensitive=True,
            justification="Uji pemeliharaan rutin berkas kedaluwarsa",
        )
        # Age the sensitive report past 7-day retention cutoff
        ReportRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - datetime.timedelta(days=10))
        fpath = priv_root / run.stored_relative_path
        assert fpath.exists()

        out = io.StringIO()
        call_command("run_maintenance", "--json", stdout=out)
        data = json.loads(out.getvalue())
        assert data["purged_report_files"] == 1
        assert run.report_code in data["report_codes"]
        assert data["deletion_ledger_status"] == "not_initialized"
        assert not fpath.exists()
        # Immutable ReportRun metadata stays preserved
        assert ReportRun.objects.filter(pk=run.pk).exists()


def test_p4_requirements_split_and_docs_archive_structure():
    base = Path(settings.BASE_DIR)
    prod_req = (base / "requirements.txt").read_text(encoding="utf-8")
    dev_req = (base / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "pytest" not in prod_req
    assert "pytest" in dev_req and "-r requirements.txt" in dev_req
    assert (base / "docs" / "archive").is_dir()
    assert len(list((base / "docs" / "archive").glob("*.md"))) >= 20
