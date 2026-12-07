"""Regression tests for SIJARA P08.3 (v0.9.3): zero-write /healthz/, /healthz/ready/, version consistency, and ops infrastructure."""
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client, override_settings

from apps.accounts.models import User
from apps.retention.backup_crypto import create_encrypted_backup_package
from config.version import SIJARA_VERSION

pytestmark = pytest.mark.django_db


def _mk_user(email: str, role: str) -> User:
    return User.objects.create_user(
        email=email,
        password="SijaraPass123!",
        full_name=f"User {role}",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


@override_settings(REQUIRE_PRIVILEGED_MFA=False)
def test_p083_public_healthz_zero_disk_writes_and_restricted_ready_diagnostics(tmp_path):
    admin = _mk_user("admin_p083@sijara.local", User.Role.ADMIN)
    nakes = _mk_user("nakes_p083@sijara.local", User.Role.NAKES)

    priv = tmp_path / "priv"
    arc = tmp_path / "arc"
    gov = tmp_path / "gov"
    priv.mkdir()
    arc.mkdir()
    gov.mkdir()

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv,
        ARCHIVE_ROOT=arc,
        DELETION_LEDGER_DIR=gov,
        DELETION_LEDGER_PATH=gov / "deletion_ledger.jsonl",
        DELETION_LEDGER_CHECKPOINT_PATH=gov / "checkpoints" / "deletion_ledger.checkpoint.json",
        HEALTH_DIAGNOSTICS_TOKEN="internal-monitor-token-p083",
    ):
        c = Client()
        # Public /healthz/ MUST NOT write .healthz_probe or leak version/environment
        r_pub = c.get("/healthz/")
        assert r_pub.status_code == 200
        pub_data = r_pub.json()
        assert pub_data == {"status": "ok", "database": "ok", "private_storage": "ok"}
        assert list(priv.iterdir()) == []

        # /healthz/ready/ rejects anonymous & NAKES (403)
        assert c.get("/healthz/ready/").status_code == 403
        cn = Client()
        cn.force_login(nakes)
        assert cn.get("/healthz/ready/").status_code == 403

        # /healthz/ready/ accepts valid X-Sijara-Health-Token
        r_tok = c.get("/healthz/ready/", HTTP_X_SIJARA_HEALTH_TOKEN="internal-monitor-token-p083")
        assert r_tok.status_code == 200
        diag = r_tok.json()
        assert diag["status"] == "ok"
        assert diag["version"] == SIJARA_VERSION
        assert diag["archive_storage"] == "ok"
        assert "import_queue_backlog" in diag
        assert "worker_heartbeat" in diag
        assert "last_maintenance" in diag
        assert "deletion_ledger" in diag
        assert "disk_usage" in diag

        # /healthz/ready/ accepts authenticated ADMIN
        ca = Client()
        ca.force_login(admin)
        r_adm = ca.get("/healthz/ready/")
        assert r_adm.status_code == 200
        assert r_adm.json()["version"] == SIJARA_VERSION


def test_p083_version_consistency_and_docker_compose_hardening(tmp_path):
    # Backup manifest MUST use single source of truth SIJARA_VERSION
    dump = tmp_path / "db.dump"
    dump.write_bytes(b"PGDMP-ver-check")
    priv = tmp_path / "priv"
    priv.mkdir()
    manifest = create_encrypted_backup_package(
        db_dump_path=dump,
        private_storage_dir=priv,
        output_package_path=tmp_path / "b.sijara.bkp.enc",
        output_manifest_path=tmp_path / "b.manifest.json",
    )
    assert manifest["app_version"] == SIJARA_VERSION

    base = Path(settings.BASE_DIR)
    compose_text = (base / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "worker_heartbeat.json" in compose_text
    assert "max-size:" in compose_text
    assert "ARCHIVE_ROOT: /data/archives" in compose_text
    assert "ENABLE_DJANGO_ADMIN" in compose_text

    ci_text = (base / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "upload_case_document(" in ci_text
    assert "continue-on-error: true" not in ci_text
