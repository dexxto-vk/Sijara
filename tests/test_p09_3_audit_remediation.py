"""
Synthetic Regression & Failure-Injection Suite for Post-RC.3 Audit Remediation:
1. apps/documentation/services.py `can_access_document` parity with `authorized_teacher_case_ids`
   (case assignment scoping & consent revocation DECLINED enforcement on direct downloads).
2. deploy/scripts/backup.sh & apps/retention/backup_crypto.py single consistent PostgreSQL MVCC snapshot
   (REPEATABLE READ READ ONLY + pg_export_snapshot + pg_dump --snapshot) and archive/dump validation.
3. deploy/scripts/restore.sh unified rollback across ALL promotion stages (including failure while moving
   existing ARCHIVE_ROOT, originally-absent storage directories, and retaining pre-promotion backups
   whenever rollback fails).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.cases.services import authorize_school_support, create_case_from_screening
from apps.documentation.services import (
    can_access_document,
    create_authorized_school_copy,
    read_private_document_bytes,
    upload_case_document,
)
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.retention.backup_crypto import (
    create_encrypted_backup_package,
    decrypt_and_verify_backup_package,
    take_consistent_pg_snapshot_dump,
    validate_pg_custom_dump,
)
from apps.schools.models import School, SchoolMembership
from apps.screening.selectors import authorized_teacher_case_ids
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    update_screening_consent,
    validate_algorithm_version,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKUP_SH = REPO_ROOT / "deploy" / "scripts" / "backup.sh"
RESTORE_SH = REPO_ROOT / "deploy" / "scripts" / "restore.sh"


def _has_working_posix_sh() -> bool:
    if os.name == "nt":
        return False
    sh_bin = shutil.which("sh")
    if not sh_bin:
        return False
    try:
        r = subprocess.run([sh_bin, "-c", "true"], capture_output=True, check=False)
        return r.returncode == 0
    except OSError:
        return False


POSIX_SH_AVAILABLE = _has_working_posix_sh()


def _make_valid_pdf_bytes(text: str = "SIJARA synthetic clinical attachment") -> bytes:
    import io

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(50, 750, text)
    c.save()
    return buf.getvalue()


def _setup_doc_auth_env():
    admin = User.objects.create_user(
        email="rc4_admin@cilandak.local",
        password="Password123!",
        role=User.Role.ADMIN,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Admin Audit",
    )
    nakes = User.objects.create_user(
        email="rc4_nakes@cilandak.local",
        password="Password123!",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Nakes Audit",
    )
    school_a = School.objects.create(name="SMPN Audit A", level=School.Level.SMP, npsn="20109941")
    school_b = School.objects.create(name="SMPN Audit B", level=School.Level.SMP, npsn="20109942")

    guru_a = User.objects.create_user(
        email="rc4_guru_a@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_a,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK A (Ditugaskan)",
    )
    guru_b = User.objects.create_user(
        email="rc4_guru_b@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_a,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK B (Satu Sekolah Tidak Ditugaskan)",
    )
    guru_c = User.objects.create_user(
        email="rc4_guru_c@cilandak.local",
        password="Password123!",
        role=User.Role.GURU,
        assigned_school=school_b,
        approval_status=User.ApprovalStatus.APPROVED,
        full_name="Guru BK C (Sekolah Lain)",
    )
    for u, s in ((guru_a, school_a), (guru_b, school_a), (guru_c, school_b)):
        SchoolMembership.objects.create(user=u, school=s, active_from=datetime.date(2026, 1, 1))

    period = ReportingPeriod.objects.create(
        year=2026,
        semester=1,
        academic_year="2025/2026",
        label="Semester 1 2026 Audit",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 6, 30),
        is_active=True,
    )
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    return admin, nakes, guru_a, guru_b, guru_c, school_a, school_b, period


# =============================================================================
# 1. DOCUMENTATION AUTHORIZATION PARITY (can_access_document vs authorized_teacher_case_ids)
# =============================================================================


@pytest.mark.django_db
def test_p09_3_can_access_document_enforces_case_assignment_and_consent_revocation(tmp_path):
    """
    can_access_document & download endpoint MUST match authorized_teacher_case_ids:
      - Assigned Guru A can download current sanitized school copy, but NOT healthcare-only clinical doc.
      - Unassigned peer Guru B in the SAME school MUST be blocked (False / PermissionDenied / HTTP 403)
        when the case is actively assigned to Guru A.
      - Cross-school Guru C MUST be blocked.
      - After consent revocation (DECLINED), even assigned Guru A MUST be blocked (False / 403),
        even when holding a stale in-memory CaseDocument reference, while Puskesmas staff retain access.
      - For a case with a generic sanitized school copy (no exclusive counselor assignment), same-school
        teachers have access until consent is revoked (DECLINED), after which all teachers are blocked.
    """
    admin, nakes, guru_a, guru_b, guru_c, school_a, _, period = _setup_doc_auth_env()
    priv_dir = tmp_path / "priv"
    priv_dir.mkdir()

    with override_settings(PRIVATE_STORAGE_ROOT=priv_dir):
        # Case 1: Exclusively assigned to Guru A + sanitized school copy + private clinical doc
        p1 = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Kasus Eksklusif", school=school_a, grade=8, dob=datetime.date(2012, 4, 10)
        )
        scr1 = record_screening_encounter(
            actor=nakes,
            participant=p1,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 15),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        case1 = create_case_from_screening(actor=nakes, screening=scr1, assigned_staff=nakes)
        authorize_school_support(
            actor=nakes,
            case=case1,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru_a,
            sanitized_guidance_notes="Pendampingan eksklusif Guru A.",
        )
        clinical_doc = upload_case_document(
            actor=nakes,
            case=case1,
            file_bytes=_make_valid_pdf_bytes("Catatan klinis rahasia"),
            original_filename="klinis_rahasia.pdf",
        )
        school_copy = create_authorized_school_copy(
            actor=nakes,
            case=case1,
            reason="Salinan koordinasi untuk Guru A",
            source_document=clinical_doc,
            summary_text="Arahan umum sekolah tanpa detail klinis.",
        )

        assert case1.id in authorized_teacher_case_ids(guru_a)
        assert case1.id not in authorized_teacher_case_ids(guru_b)
        assert case1.id not in authorized_teacher_case_ids(guru_c)

        # Assigned Guru A: allowed on school_copy, blocked on clinical_doc
        assert can_access_document(user=guru_a, doc=school_copy) is True
        assert read_private_document_bytes(user=guru_a, doc=school_copy).startswith(b"%PDF-")
        assert can_access_document(user=guru_a, doc=clinical_doc) is False
        with pytest.raises(PermissionDenied):
            read_private_document_bytes(user=guru_a, doc=clinical_doc)

        # Unassigned same-school Guru B: BLOCKED on school_copy (parity with authorized_teacher_case_ids)
        assert can_access_document(user=guru_b, doc=school_copy) is False
        with pytest.raises(PermissionDenied):
            read_private_document_bytes(user=guru_b, doc=school_copy)

        # Other-school Guru C: BLOCKED
        assert can_access_document(user=guru_c, doc=school_copy) is False

        # HTTP endpoint parity checks
        dl_url = reverse("documentation:download", args=[school_copy.id])
        dl_clinical_url = reverse("documentation:download", args=[clinical_doc.id])

        ca, cb, cc, cn = Client(), Client(), Client(), Client()
        ca.force_login(guru_a)
        cb.force_login(guru_b)
        cc.force_login(guru_c)
        cn.force_login(nakes)

        assert ca.get(dl_url).status_code == 200
        assert ca.get(dl_clinical_url).status_code == 403
        assert cb.get(dl_url).status_code == 403
        assert cc.get(dl_url).status_code == 403
        assert cn.get(dl_url).status_code == 200
        assert cn.get(dl_clinical_url).status_code == 200

        # Consent revoked to DECLINED -> even assigned Guru A MUST lose download access immediately!
        update_screening_consent(
            actor=admin,
            screening=scr1,
            new_status=ScreeningRecord.ConsentStatus.DECLINED,
            consent_source="Pencabutan Wali",
            reason="Wali mencabut persetujuan pengolahan dan pembagian salinan",
        )
        assert case1.id not in authorized_teacher_case_ids(guru_a)
        # Stale in-memory `school_copy` reference (not refreshed) must STILL fail closed via DB check
        assert can_access_document(user=guru_a, doc=school_copy) is False
        with pytest.raises(PermissionDenied):
            read_private_document_bytes(user=guru_a, doc=school_copy)
        assert ca.get(dl_url).status_code == 403
        assert cb.get(dl_url).status_code == 403
        # Puskesmas staff remain authorized for healthcare record management
        assert can_access_document(user=admin, doc=school_copy) is True
        assert cn.get(dl_url).status_code == 200

        # Case 2: Generic sanitized school copy (no exclusive counselor assignment)
        p2 = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Salinan Umum", school=school_a, grade=8, dob=datetime.date(2012, 8, 15)
        )
        scr2 = record_screening_encounter(
            actor=nakes,
            participant=p2,
            school=school_a,
            period=period,
            screening_date=datetime.date(2026, 6, 16),
            raw_responses={"q1": "Ya", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
        )
        case2 = create_case_from_screening(actor=nakes, screening=scr2, assigned_staff=nakes)
        generic_copy = create_authorized_school_copy(
            actor=nakes,
            case=case2,
            reason="Koordinasi umum BK sekolah",
            summary_text="Koordinasi umum.",
        )
        dl_generic_url = reverse("documentation:download", args=[generic_copy.id])

        assert can_access_document(user=guru_a, doc=generic_copy) is True
        assert can_access_document(user=guru_b, doc=generic_copy) is True
        assert can_access_document(user=guru_c, doc=generic_copy) is False
        assert ca.get(dl_generic_url).status_code == 200
        assert cb.get(dl_generic_url).status_code == 200
        assert cc.get(dl_generic_url).status_code == 403

        # Revoking consent blocks BOTH Guru A and Guru B on the generic school copy
        update_screening_consent(
            actor=admin,
            screening=scr2,
            new_status=ScreeningRecord.ConsentStatus.DECLINED,
            consent_source="Pencabutan Wali",
            reason="Pencabutan persetujuan kasus 2",
        )
        assert can_access_document(user=guru_a, doc=generic_copy) is False
        assert can_access_document(user=guru_b, doc=generic_copy) is False
        assert ca.get(dl_generic_url).status_code == 403
        assert cb.get(dl_generic_url).status_code == 403


# =============================================================================
# 2. CONSISTENT PG SNAPSHOT & ARCHIVE VALIDATION (backup.sh & backup_crypto.py)
# =============================================================================


def test_p09_3_consistent_pg_snapshot_keeps_tx_open_and_validates_dump(tmp_path, monkeypatch):
    """
    take_consistent_pg_snapshot_dump MUST:
      - Open a REPEATABLE READ READ ONLY transaction and export a snapshot via pg_export_snapshot()
      - Query retention_archiverecord inside that exact transaction
      - Invoke pg_dump with --snapshot=<exported_id> WHILE the transaction is still open
      - Rollback & close the exporting connection cleanly afterwards
      - Validate the resulting dump archive (PGDMP header + pg_restore --list TOC non-empty)
    """
    events: list[str] = []

    class FakeCursor:
        def __init__(self, conn):
            self.conn = conn
            self._rows = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql):
            events.append(f"sql:{sql[:40]}")
            if "pg_export_snapshot" in sql:
                self._rows = [("0000000A-00000042-1", "repeatable read", "on")]
            elif "retention_archiverecord" in sql:
                self._rows = [
                    (
                        [
                            {
                                "archive_code": "ARC-00001",
                                "stored_relative_path": "ARC-00001.sijara.enc",
                                "encrypted_sha256": "a" * 64,
                            }
                        ],
                    )
                ]
            else:
                raise AssertionError(f"Unexpected SQL: {sql}")

        def fetchone(self):
            return self._rows.pop(0)

    class FakeConn:
        def __init__(self):
            self.isolation_level = None
            self.read_only = False
            self.rolled_back = False
            self.closed = False

        def cursor(self):
            return FakeCursor(self)

        def rollback(self):
            self.rolled_back = True
            events.append("conn:rollback")

        def close(self):
            self.closed = True
            events.append("conn:close")

    fake_conn = FakeConn()
    captured_cmds: list[list[str]] = []

    def fake_run(cmd, capture_output=True, text=True, check=False):
        captured_cmds.append(list(cmd))
        if cmd[0] == "pg_dump":
            # Critical invariant: exporting snapshot transaction MUST still be open when pg_dump runs!
            assert fake_conn.rolled_back is False
            assert fake_conn.closed is False
            assert "--snapshot=0000000A-00000042-1" in cmd
            out_idx = cmd.index("-f") + 1
            Path(cmd[out_idx]).write_bytes(b"PGDMP\x01\x0e\x00synthetic-valid-dump")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "pg_restore":
            assert "--list" in cmd
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=";\n; Archive created\n1; 1259 16384 TABLE public retention_archiverecord sijara\n",
                stderr="",
            )
        raise AssertionError(f"Unexpected subprocess command: {cmd}")

    monkeypatch.setattr("apps.retention.backup_crypto.subprocess.run", fake_run)

    dump_out = tmp_path / "database.dump"
    inv_out = tmp_path / "archive_inventory.json"
    res = take_consistent_pg_snapshot_dump(
        database_url="postgres://sijara:super_secret_pw@127.0.0.1:5432/sijara_test",
        out_dump_path=dump_out,
        out_inventory_path=inv_out,
        connect_fn=lambda url, autocommit=False: fake_conn,
    )

    assert fake_conn.read_only is True
    assert fake_conn.rolled_back is True
    assert fake_conn.closed is True
    assert res["snapshot_consistent"] is True
    assert res["archive_inventory_count"] == 1
    assert res["database_dump_toc_entries"] == 1
    assert json.loads(inv_out.read_text(encoding="utf-8"))[0]["archive_code"] == "ARC-00001"
    assert [c[0] for c in captured_cmds] == ["pg_dump", "pg_restore"]


def test_p09_3_consistent_pg_snapshot_fail_closed_and_redacts_secrets(tmp_path, monkeypatch):
    """Fail-closed on wrong isolation, failed pg_dump (with secret redaction), bad dump magic, or failed pg_restore --list."""
    # 1. Wrong isolation level -> fail-closed & connection closed
    closed_flags = {"closed": False, "rolled_back": False}

    class BadIsoConn:
        isolation_level = None
        read_only = False

        def cursor(self):
            class C:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, sql):
                    pass

                def fetchone(self):
                    return ("SNAP-1", "read committed", "on")

            return C()

        def rollback(self):
            closed_flags["rolled_back"] = True

        def close(self):
            closed_flags["closed"] = True

    with pytest.raises(ValidationError, match="REPEATABLE READ"):
        take_consistent_pg_snapshot_dump(
            database_url="postgres://sijara:secret123@127.0.0.1:5432/db",
            out_dump_path=tmp_path / "d1.dump",
            out_inventory_path=tmp_path / "i1.json",
            connect_fn=lambda url, autocommit=False: BadIsoConn(),
        )
    assert closed_flags["rolled_back"] and closed_flags["closed"]

    # 2. Failed pg_dump -> fail-closed & password/URL redacted from error message
    class OkConn:
        isolation_level = None
        read_only = False
        _step = 0

        def cursor(self):
            outer = self

            class C:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, sql):
                    pass

                def fetchone(self):
                    outer._step += 1
                    if outer._step == 1:
                        return ("SNAP-2", "repeatable read", "on")
                    return ([],)

            return C()

        def rollback(self):
            pass

        def close(self):
            pass

    secret_pw = "MyUltraSecretPgPass987"
    db_url = f"postgres://sijara:{secret_pw}@127.0.0.1:5432/sijara_db"
    monkeypatch.setattr(
        "apps.retention.backup_crypto.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr=f"connection failed for {db_url} with password {secret_pw}"
        ),
    )
    with pytest.raises(ValidationError) as exc_info:
        take_consistent_pg_snapshot_dump(
            database_url=db_url,
            out_dump_path=tmp_path / "d2.dump",
            out_inventory_path=tmp_path / "i2.json",
            connect_fn=lambda url, autocommit=False: OkConn(),
        )
    assert secret_pw not in str(exc_info.value)
    assert "<REDACTED" in str(exc_info.value)

    # 3. Dump validation rejects non-PGDMP, 0-byte, and empty/corrupt TOC
    bad_magic = tmp_path / "bad_magic.dump"
    bad_magic.write_bytes(b"NOT_A_PG_DUMP")
    with pytest.raises(ValidationError, match="PGDMP"):
        validate_pg_custom_dump(bad_magic)

    valid_magic = tmp_path / "corrupt_toc.dump"
    valid_magic.write_bytes(b"PGDMP\x00corrupt")
    monkeypatch.setattr(
        "apps.retention.backup_crypto.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="input file appears to be corrupt"),
    )
    with pytest.raises(ValidationError, match="pg_restore --list"):
        validate_pg_custom_dump(valid_magic)


def test_p09_3_archive_validation_rejects_empty_corrupt_unsafe_and_handles_legacy_subdir(tmp_path, monkeypatch):
    """backup_crypto archive validation rejects unsafe paths, 0-byte archives, hash mismatch, and handles legacy archives/ subdir."""
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", "test-p09-3-backup-key-0123456789abcdef")
    dump_file = tmp_path / "database.dump"
    dump_file.write_bytes(b"PGDMP-SYNTHETIC")
    priv_dir = tmp_path / "priv"
    arc_dir = tmp_path / "arc"
    priv_dir.mkdir()
    arc_dir.mkdir()

    # 1. Path traversal in archive inventory -> blocked
    with pytest.raises(ValidationError, match="Path archive inventory tidak aman"):
        create_encrypted_backup_package(
            db_dump_path=dump_file,
            private_storage_dir=priv_dir,
            archive_dir=arc_dir,
            expected_archives=[
                {"archive_code": "ARC-BAD", "stored_relative_path": "../escape.sijara.enc", "encrypted_sha256": ""}
            ],
            output_package_path=tmp_path / "bad1.enc",
            output_manifest_path=tmp_path / "bad1.manifest.json",
            environment="TEST",
        )

    # 2. 0-byte archive file -> blocked even if sha matches empty bytes
    empty_arc = arc_dir / "ARC-EMPTY.sijara.enc"
    empty_arc.write_bytes(b"")
    with pytest.raises(ValidationError, match="kosong atau memiliki checksum"):
        create_encrypted_backup_package(
            db_dump_path=dump_file,
            private_storage_dir=priv_dir,
            archive_dir=arc_dir,
            expected_archives=[
                {
                    "archive_code": "ARC-EMPTY",
                    "stored_relative_path": "ARC-EMPTY.sijara.enc",
                    "encrypted_sha256": hashlib.sha256(b"").hexdigest(),
                }
            ],
            output_package_path=tmp_path / "bad2.enc",
            output_manifest_path=tmp_path / "bad2.manifest.json",
            environment="TEST",
        )
    empty_arc.unlink()

    # 3. Archive located in legacy PRIVATE_STORAGE_ROOT/archives/<file> when archive_dir=None -> passes encrypt & verify
    legacy_dir = priv_dir / "archives"
    legacy_dir.mkdir()
    arc_bytes = b"SIJARA_ARC_V1\nsynthetic-encrypted-archive-payload"
    (legacy_dir / "ARC-LEG-01.sijara.enc").write_bytes(arc_bytes)
    pkg_out = tmp_path / "legacy_ok.enc"
    man_out = tmp_path / "legacy_ok.manifest.json"
    create_encrypted_backup_package(
        db_dump_path=dump_file,
        private_storage_dir=priv_dir,
        archive_dir=None,
        expected_archives=[
            {
                "archive_code": "ARC-LEG-01",
                "stored_relative_path": "ARC-LEG-01.sijara.enc",
                "encrypted_sha256": hashlib.sha256(arc_bytes).hexdigest(),
            }
        ],
        output_package_path=pkg_out,
        output_manifest_path=man_out,
        environment="TEST",
    )
    ver = decrypt_and_verify_backup_package(package_path=pkg_out, manifest_path=man_out)
    assert ver["verified"] is True
    assert ver["expected_archive_count"] == 1


@pytest.mark.django_db(transaction=True)
def test_p09_3_pg16_consistent_snapshot_excludes_post_snapshot_archive_record(tmp_path):
    """
    Live PostgreSQL 16 test (runs in CI PG16): proves pg_dump --snapshot and retention_archiverecord
    inventory share the EXACT SAME MVCC snapshot even when another transaction inserts & commits a new
    ArchiveRecord between pg_export_snapshot() and pg_dump execution!
    """
    if connection.vendor != "postgresql":
        pytest.skip("Memerlukan PostgreSQL nyata (berjalan otomatis di CI PG16)")

    import psycopg

    db_cfg = connection.settings_dict
    host = db_cfg.get("HOST") or "127.0.0.1"
    port = db_cfg.get("PORT") or "5432"
    name = db_cfg["NAME"]
    user = db_cfg["USER"]
    password = db_cfg["PASSWORD"]
    db_url = f"postgres://{user}:{password}@{host}:{port}/{name}"

    school = School.objects.create(name="SMPN Snapshot PG16", level=School.Level.SMP, npsn="20109955")

    from apps.retention.models import ArchiveRecord

    arc_before = ArchiveRecord.objects.create(
        original_participant_id="part-before",
        original_participant_sijara_id="SJR-SNAP-BEFORE",
        school=school,
        calendar_year=2023,
        stored_relative_path="ARC-SNAP-BEFORE.sijara.enc",
        encrypted_sha256="b" * 64,
    )

    inserted_after_code = "ARC-SNAP-AFTER-999"

    def inject_concurrent_archive_commit(snapshot_id: str, inventory: list[dict]) -> None:
        # Commit a NEW ArchiveRecord in an independent PG connection AFTER pg_export_snapshot()
        # and BEFORE pg_dump --snapshot=<snapshot_id> runs!
        import uuid

        with psycopg.connect(db_url, autocommit=True) as ext_conn:
            with ext_conn.cursor() as ext_cur:
                ext_cur.execute(
                    """
                    INSERT INTO retention_archiverecord (
                        id, archive_code, archive_type,
                        original_case_id, original_case_code, original_screening_id, original_screening_code,
                        original_participant_id, original_participant_sijara_id,
                        school_id, calendar_year, period_label, instrument_code, algorithm_version_label,
                        original_case_status, stored_relative_path, encrypted_sha256, encryption_key_id,
                        schema_version, non_sensitive_manifest, is_restored, restoration_reason, created_at
                    ) VALUES (
                        %s, %s, 'UNRESOLVED_CASE',
                        '', '', '', '',
                        'part-after', 'SJR-SNAP-AFTER',
                        %s, 2023, '2023', 'MMYS_10_18', '',
                        '', 'ARC-SNAP-AFTER.sijara.enc', %s, 'ak1',
                        '1.0', '{}'::jsonb, false, '', NOW()
                    )
                    """,
                    (str(uuid.uuid4()), inserted_after_code, str(school.id), "c" * 64),
                )

    dump_out = tmp_path / "pg_consistent.dump"
    inv_out = tmp_path / "pg_consistent_inv.json"
    res = take_consistent_pg_snapshot_dump(
        database_url=db_url,
        out_dump_path=dump_out,
        out_inventory_path=inv_out,
        before_pg_dump_hook=inject_concurrent_archive_commit,
    )
    assert res["snapshot_consistent"] is True

    inv = json.loads(inv_out.read_text(encoding="utf-8"))
    inv_codes = {row["archive_code"] for row in inv}
    assert arc_before.archive_code in inv_codes
    assert inserted_after_code not in inv_codes

    # Inspect the exact SQL data inside pg_dump custom archive via pg_restore -f - --data-only -t retention_archiverecord
    sql_proc = subprocess.run(
        ["pg_restore", "--data-only", "-t", "retention_archiverecord", "-f", "-", str(dump_out)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert arc_before.archive_code in sql_proc.stdout
    assert inserted_after_code not in sql_proc.stdout, (
        "pg_dump saw a post-snapshot ArchiveRecord! Dump and inventory are NOT from the same MVCC snapshot!"
    )


def test_p09_3_shell_scripts_lf_and_structural_contracts():
    """Verify LF line endings and key structural safeguards in backup.sh and restore.sh (runs on all platforms)."""
    backup_bytes = BACKUP_SH.read_bytes()
    restore_bytes = RESTORE_SH.read_bytes()
    assert b"\r\n" not in backup_bytes, "deploy/scripts/backup.sh contains CRLF!"
    assert b"\r\n" not in restore_bytes, "deploy/scripts/restore.sh contains CRLF!"

    backup_text = backup_bytes.decode("utf-8")
    restore_text = restore_bytes.decode("utf-8")

    # backup.sh uses single consistent snapshot-dump CLI (no separate post-dump psql query)
    assert "apps.retention.backup_crypto snapshot-dump" in backup_text
    assert "psql " not in backup_text
    assert 'BACKUP_COMPLETED="1"' in backup_text

    # restore.sh guards archive move, tracks initial dir existence, and retains pre-promote backup on rollback failure
    assert 'PRIVATE_EXISTED_BEFORE="0"' in restore_text
    assert 'ARCHIVE_EXISTED_BEFORE="0"' in restore_text
    assert 'if ! mv "${ARCHIVE_DIR}" "${PREV_ARCHIVE_BAK}"; then' in restore_text
    assert 'RETAIN_PRE_PROMOTE_BACKUP="1"' in restore_text
    assert "RETAINED BACKUP:" in restore_text


# =============================================================================
# 3. SYNTHETIC FAILURE-INJECTION TESTS FOR deploy/scripts/restore.sh (AND backup.sh)
# =============================================================================


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _build_restore_failure_injection_harness(tmp_path: Path):
    """
    Build a real SIJARA_BKP_V1 encrypted backup package (with private_storage + archives) plus
    deterministic stub binaries (psql, pg_dump, pg_restore, mv, python_wrapper) to exercise the
    REAL `deploy/scripts/restore.sh` across every promotion & rollback failure point.
    """
    bkp_key = "test-fi-backup-encryption-key-0123456789abcdef"
    hmac_key = "test-fi-deletion-ledger-hmac-key-0123456789abc"

    src_priv = tmp_path / "src_priv"
    src_arc = tmp_path / "src_arc"
    src_priv.mkdir()
    src_arc.mkdir()
    (src_priv / "case_documents").mkdir()
    (src_priv / "case_documents" / "promoted_doc.txt").write_text("NEW_PROMOTED_PRIV_CONTENT", encoding="utf-8")
    arc_payload = b"SIJARA_ARC_V1\nNEW_PROMOTED_ARC_CONTENT"
    (src_arc / "ARC-NEW-01.sijara.enc").write_bytes(arc_payload)

    src_dump = tmp_path / "src_db.dump"
    src_dump.write_bytes(b"PGDMP_PROMOTED_STAGE_DB_STATE")

    pkg_path = tmp_path / "fi_backup.sijara.bkp.enc"
    man_path = tmp_path / "fi_backup.manifest.json"
    with override_settings(BACKUP_ENCRYPTION_KEY=bkp_key, BACKUP_ENCRYPTION_KEY_ID="bk1"):
        create_encrypted_backup_package(
            db_dump_path=src_dump,
            private_storage_dir=src_priv,
            archive_dir=src_arc,
            expected_archives=[
                {
                    "archive_code": "ARC-NEW-01",
                    "stored_relative_path": "ARC-NEW-01.sijara.enc",
                    "encrypted_sha256": hashlib.sha256(arc_payload).hexdigest(),
                }
            ],
            output_package_path=pkg_path,
            output_manifest_path=man_path,
            environment="STAGING",
        )

    stub_bin = tmp_path / "stub_bin"
    stub_bin.mkdir()
    state_dir = tmp_path / "db_state"
    state_dir.mkdir()
    real_mv = shutil.which("mv") or "/bin/mv"

    # Stub psql: supports CREATE/DROP DATABASE, pg_terminate_backend, and live OID isolation query
    _write_executable(
        stub_bin / "psql",
        f"""#!{sys.executable}
import os, sys
from pathlib import Path
from urllib.parse import urlparse

args = sys.argv[1:]
db_url = ""
sql = ""
i = 0
while i < len(args):
    a = args[i]
    if a == "-c" and i + 1 < len(args):
        sql = args[i + 1]
        i += 2
        continue
    if a.startswith("postgres://") or a.startswith("postgresql://"):
        db_url = a
    i += 1

db_name = urlparse(db_url).path.lstrip("/") if db_url else "unknown"
if "pg_control_system" in sql:
    oid = "16384" if db_name == "sijara_target" else "24576"
    print(f"7000000000000000001|127.0.0.1:5432|{{db_name}}|{{oid}}")
    sys.exit(0)
sys.exit(0)
""",
    )

    # Stub pg_dump: writes DB state file content with PGDMP prefix
    _write_executable(
        stub_bin / "pg_dump",
        f"""#!{sys.executable}
import os, sys
from pathlib import Path
from urllib.parse import urlparse

args = sys.argv[1:]
out_file = ""
db_url = ""
i = 0
while i < len(args):
    a = args[i]
    if a == "-f" and i + 1 < len(args):
        out_file = args[i + 1]
        i += 2
        continue
    if a.startswith("--file="):
        out_file = a.split("=", 1)[1]
    elif a.startswith("postgres://") or a.startswith("postgresql://"):
        db_url = a
    i += 1

db_name = urlparse(db_url).path.lstrip("/")
state_path = Path(os.environ["FI_STATE_DIR"]) / f"{{db_name}}.state"
content = state_path.read_bytes() if state_path.exists() else f"PGDMP_STATE_{{db_name}}".encode()
Path(out_file).write_bytes(content)
sys.exit(0)
""",
    )

    # Stub pg_restore: handles --list, normal staging/target restore, and configurable failure injection
    _write_executable(
        stub_bin / "pg_restore",
        f"""#!{sys.executable}
import os, sys
from pathlib import Path
from urllib.parse import urlparse

args = sys.argv[1:]
if "--list" in args:
    dump_path = Path(args[-1])
    if not dump_path.exists() or not dump_path.read_bytes().startswith(b"PGDMP"):
        sys.stderr.write("invalid dump archive\\n")
        sys.exit(1)
    print("1; 1259 16384 TABLE public dummy sijara")
    sys.exit(0)

db_url = ""
dump_file = args[-1]
for a in args:
    if a.startswith("--dbname="):
        db_url = a.split("=", 1)[1]

db_name = urlparse(db_url).path.lstrip("/")
dump_name = Path(dump_file).name

if db_name == "sijara_target" and dump_name == "verified_reconciled.dump":
    if os.environ.get("FI_FAIL_PHASE3C_PROMOTE_DB") == "1":
        sys.stderr.write("INJECTED FAILURE: Phase 3c pg_restore target promotion failed\\n")
        sys.exit(1)

if db_name == "sijara_target" and dump_name == "pre_promote_target.dump":
    if os.environ.get("FI_FAIL_ROLLBACK_DB") == "1":
        sys.stderr.write("INJECTED FAILURE: Rollback pg_restore from pre_promote_target.dump failed\\n")
        sys.exit(1)

state_path = Path(os.environ["FI_STATE_DIR"]) / f"{{db_name}}.state"
state_path.write_bytes(Path(dump_file).read_bytes())
sys.exit(0)
""",
    )

    # Stub mv: wraps real mv, injects failures based on FI_FAIL_MV_RULE
    _write_executable(
        stub_bin / "mv",
        f"""#!{sys.executable}
import os, subprocess, sys

src, dst = sys.argv[1], sys.argv[2]
rule = os.environ.get("FI_FAIL_MV_RULE", "")
priv_dir = os.environ.get("PRIVATE_STORAGE_ROOT", "").rstrip("/")
arc_dir = os.environ.get("ARCHIVE_ROOT", "").rstrip("/")

def matches(r: str) -> bool:
    if r == "move_old_archive" and src == arc_dir and ".prev_bak_" in dst:
        return True
    if r == "promote_staged_archive" and src.endswith("staged_archives") and dst == arc_dir:
        return True
    if r == "promote_staged_private" and src.endswith("staged_private_storage") and dst == priv_dir:
        return True
    if r == "rollback_private" and ".prev_bak_" in src and dst == priv_dir:
        return True
    return False

for part in [x.strip() for x in rule.split(",") if x.strip()]:
    if matches(part):
        sys.stderr.write(f"INJECTED MV FAILURE ({{part}}): {{src}} -> {{dst}}\\n")
        sys.exit(1)

sys.exit(subprocess.call([{real_mv!r}, *sys.argv[1:]]))
""",
    )

    # Stub PYTHON_BIN: runs real python for crypto_keys, backup_crypto, inline scripts; mocks `-m django ...`
    python_wrapper = stub_bin / "python_fi"
    _write_executable(
        python_wrapper,
        f"""#!{sys.executable}
import os, subprocess, sys
from urllib.parse import urlparse

args = sys.argv[1:]
if len(args) >= 3 and args[0] == "-m" and args[1] == "django":
    cmd = args[2]
    db_name = urlparse(os.environ.get("DATABASE_URL", "")).path.lstrip("/")
    if db_name == "sijara_target" and "--verify-only" not in args:
        if cmd == "reconcile_deletions" and os.environ.get("FI_FAIL_PHASE3D_VERIFY") == "1":
            sys.stderr.write("INJECTED FAILURE: Phase 3d post-promotion reconcile_deletions failed\\n")
            sys.exit(1)
        if cmd == "check" and os.environ.get("FI_FAIL_PHASE3D_CHECK") == "1":
            sys.stderr.write("INJECTED FAILURE: Phase 3d post-promotion django check failed\\n")
            sys.exit(1)
    sys.exit(0)

env = os.environ.copy()
env.pop("DJANGO_SETTINGS_MODULE", None)
env["PYTHONPATH"] = {str(REPO_ROOT)!r} + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
sys.exit(subprocess.call([{sys.executable!r}, *args], env=env))
""",
    )

    return {
        "pkg_path": pkg_path,
        "man_path": man_path,
        "stub_bin": stub_bin,
        "state_dir": state_dir,
        "python_wrapper": python_wrapper,
        "bkp_key": bkp_key,
        "hmac_key": hmac_key,
    }


def _run_restore_fi(
    harness: dict,
    *,
    priv_dir: Path,
    arc_dir: Path,
    tmpdir: Path,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    tmpdir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{harness['stub_bin']}:{env.get('PATH', '')}",
            "TMPDIR": str(tmpdir),
            "PYTHON_BIN": str(harness["python_wrapper"]),
            "SIJARA_ENVIRONMENT": "STAGING",
            "DATABASE_URL": "postgres://sijara:pw@127.0.0.1:5432/sijara_target",
            "PRIVATE_STORAGE_ROOT": str(priv_dir),
            "ARCHIVE_ROOT": str(arc_dir),
            "BACKUP_ENCRYPTION_KEY": harness["bkp_key"],
            "DELETION_LEDGER_HMAC_KEY": harness["hmac_key"],
            "FI_STATE_DIR": str(harness["state_dir"]),
        }
    )
    if extra_env:
        env.update(extra_env)

    return subprocess.run(
        [
            "sh",
            str(RESTORE_SH),
            str(harness["pkg_path"]),
            str(harness["man_path"]),
            "--confirm-destructive-restore",
            "--expected-db-name",
            "sijara_target",
            "--expected-db-host",
            "127.0.0.1",
            "--staging-database-url",
            "postgres://sijara:pw@127.0.0.1:5432/sijara_stage",
            "--allow-missing-ledger",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.skipif(not POSIX_SH_AVAILABLE, reason="POSIX sh failure-injection tests run on Linux/CI")
def test_p09_3_restore_fi_move_old_archive_fails_rolls_back_private_storage(tmp_path):
    """
    Failure injection #1: Moving existing ARCHIVE_ROOT -> .prev_bak_* fails AFTER PRIVATE_STORAGE_ROOT
    was promoted. restore.sh MUST roll back PRIVATE_STORAGE_ROOT cleanly to its pre-promotion content
    and leave ARCHIVE_ROOT and target DB untouched.
    """
    harness = _build_restore_failure_injection_harness(tmp_path)
    target_db_state = harness["state_dir"] / "sijara_target.state"
    target_db_state.write_bytes(b"PGDMP_ORIGINAL_TARGET_DB")

    priv_dir = tmp_path / "target_priv"
    arc_dir = tmp_path / "target_arc"
    priv_dir.mkdir()
    arc_dir.mkdir()
    (priv_dir / "orig_priv.txt").write_text("ORIGINAL_PRIV_SENTINEL", encoding="utf-8")
    (arc_dir / "orig_arc.txt").write_text("ORIGINAL_ARC_SENTINEL", encoding="utf-8")
    run_tmp = tmp_path / "run_tmp_1"

    proc = _run_restore_fi(
        harness,
        priv_dir=priv_dir,
        arc_dir=arc_dir,
        tmpdir=run_tmp,
        extra_env={"FI_FAIL_MV_RULE": "move_old_archive"},
    )
    assert proc.returncode != 0
    assert "Phase 3b-archives:" in proc.stdout
    assert "INJECTED MV FAILURE (move_old_archive)" in proc.stderr
    assert "ROLLBACK:" in proc.stderr
    assert (priv_dir / "orig_priv.txt").read_text(encoding="utf-8") == "ORIGINAL_PRIV_SENTINEL"
    assert not (priv_dir / "case_documents" / "promoted_doc.txt").exists()
    assert (arc_dir / "orig_arc.txt").read_text(encoding="utf-8") == "ORIGINAL_ARC_SENTINEL"
    assert target_db_state.read_bytes() == b"PGDMP_ORIGINAL_TARGET_DB"
    assert not list(tmp_path.glob("target_priv.prev_bak_*"))
    assert not list(tmp_path.glob("target_arc.prev_bak_*"))
    assert not list(run_tmp.glob(".sijara_restore_tmp_*"))

    # Also verify failure while promoting staged_archives -> ARCHIVE_ROOT AFTER existing ARCHIVE_ROOT moved to .prev_bak_*
    run_tmp_1b = tmp_path / "run_tmp_1b"
    proc_1b = _run_restore_fi(
        harness,
        priv_dir=priv_dir,
        arc_dir=arc_dir,
        tmpdir=run_tmp_1b,
        extra_env={"FI_FAIL_MV_RULE": "promote_staged_archive"},
    )
    assert proc_1b.returncode != 0
    assert "Phase 3b-archives:" in proc_1b.stdout
    assert "INJECTED MV FAILURE (promote_staged_archive)" in proc_1b.stderr
    assert "ROLLBACK:" in proc_1b.stderr
    assert (priv_dir / "orig_priv.txt").read_text(encoding="utf-8") == "ORIGINAL_PRIV_SENTINEL"
    assert (arc_dir / "orig_arc.txt").read_text(encoding="utf-8") == "ORIGINAL_ARC_SENTINEL"
    assert not (arc_dir / "ARC-NEW-01.sijara.enc").exists()
    assert not list(tmp_path.glob("target_priv.prev_bak_*"))
    assert not list(tmp_path.glob("target_arc.prev_bak_*"))
    assert not list(run_tmp_1b.glob(".sijara_restore_tmp_*"))


@pytest.mark.skipif(not POSIX_SH_AVAILABLE, reason="POSIX sh failure-injection tests run on Linux/CI")
def test_p09_3_restore_fi_originally_absent_private_dir_removed_on_archive_move_failure(tmp_path):
    """
    Failure injection #2: PRIVATE_STORAGE_ROOT did NOT exist before restore. After PRIVATE_STORAGE_ROOT
    is promoted, moving existing ARCHIVE_ROOT fails -> rollback MUST remove the newly created
    PRIVATE_STORAGE_ROOT so target returns to its original absent state.
    """
    harness = _build_restore_failure_injection_harness(tmp_path)
    target_db_state = harness["state_dir"] / "sijara_target.state"
    target_db_state.write_bytes(b"PGDMP_ORIGINAL_TARGET_DB")

    priv_dir = tmp_path / "absent_priv_dir"  # intentionally NOT created
    arc_dir = tmp_path / "existing_arc_dir"
    arc_dir.mkdir()
    (arc_dir / "orig_arc.txt").write_text("ORIGINAL_ARC_SENTINEL", encoding="utf-8")
    run_tmp = tmp_path / "run_tmp_2"

    proc = _run_restore_fi(
        harness,
        priv_dir=priv_dir,
        arc_dir=arc_dir,
        tmpdir=run_tmp,
        extra_env={"FI_FAIL_MV_RULE": "move_old_archive"},
    )
    assert proc.returncode != 0
    assert "Phase 3b:" in proc.stdout and "Phase 3b-archives:" in proc.stdout
    assert "INJECTED MV FAILURE (move_old_archive)" in proc.stderr
    assert "ROLLBACK:" in proc.stderr
    assert not priv_dir.exists(), "Originally absent PRIVATE_STORAGE_ROOT was left behind after rollback!"
    assert (arc_dir / "orig_arc.txt").read_text(encoding="utf-8") == "ORIGINAL_ARC_SENTINEL"
    assert target_db_state.read_bytes() == b"PGDMP_ORIGINAL_TARGET_DB"
    assert not list(run_tmp.glob(".sijara_restore_tmp_*"))


@pytest.mark.skipif(not POSIX_SH_AVAILABLE, reason="POSIX sh failure-injection tests run on Linux/CI")
def test_p09_3_restore_fi_phase3c_and_phase3d_rollback_absent_dirs_and_existing_dirs(tmp_path):
    """
    Failure injection #3 & #4:
      - Phase 3c DB promotion fails when ARCHIVE_ROOT was originally absent -> PRIVATE_STORAGE_ROOT
        restored, originally absent ARCHIVE_ROOT removed, target DB restored.
      - Phase 3d post-promotion verification fails when BOTH PRIVATE_STORAGE_ROOT and ARCHIVE_ROOT
        were originally absent -> BOTH removed and target DB restored to pre-promotion state.
    """
    harness = _build_restore_failure_injection_harness(tmp_path)
    target_db_state = harness["state_dir"] / "sijara_target.state"

    # Case A: Phase 3c fails; priv existed, archive absent
    target_db_state.write_bytes(b"PGDMP_PRE_PROMOTE_CASE_A")
    priv_a = tmp_path / "priv_a"
    priv_a.mkdir()
    (priv_a / "orig.txt").write_text("ORIG_A", encoding="utf-8")
    arc_a = tmp_path / "absent_arc_a"
    run_tmp_a = tmp_path / "run_tmp_3a"

    proc_a = _run_restore_fi(
        harness,
        priv_dir=priv_a,
        arc_dir=arc_a,
        tmpdir=run_tmp_a,
        extra_env={"FI_FAIL_PHASE3C_PROMOTE_DB": "1"},
    )
    assert proc_a.returncode != 0
    assert "Phase 3c:" in proc_a.stdout
    assert "INJECTED FAILURE: Phase 3c pg_restore target promotion failed" in proc_a.stderr
    assert "ROLLBACK:" in proc_a.stderr
    assert (priv_a / "orig.txt").read_text(encoding="utf-8") == "ORIG_A"
    assert not arc_a.exists(), "Originally absent ARCHIVE_ROOT must be removed on Phase 3c rollback!"
    assert target_db_state.read_bytes() == b"PGDMP_PRE_PROMOTE_CASE_A"
    assert not list(run_tmp_a.glob(".sijara_restore_tmp_*"))

    # Case B: Phase 3d post-promotion verification fails; BOTH priv & archive originally absent
    target_db_state.write_bytes(b"PGDMP_PRE_PROMOTE_CASE_B")
    priv_b = tmp_path / "absent_priv_b"
    arc_b = tmp_path / "absent_arc_b"
    run_tmp_b = tmp_path / "run_tmp_3b"

    proc_b = _run_restore_fi(
        harness,
        priv_dir=priv_b,
        arc_dir=arc_b,
        tmpdir=run_tmp_b,
        extra_env={"FI_FAIL_PHASE3D_VERIFY": "1"},
    )
    assert proc_b.returncode != 0
    assert "Phase 3d:" in proc_b.stdout
    assert "INJECTED FAILURE: Phase 3d post-promotion reconcile_deletions failed" in proc_b.stderr
    assert "ROLLBACK:" in proc_b.stderr
    assert not priv_b.exists(), "Originally absent PRIVATE_STORAGE_ROOT must be removed on Phase 3d rollback!"
    assert not arc_b.exists(), "Originally absent ARCHIVE_ROOT must be removed on Phase 3d rollback!"
    assert target_db_state.read_bytes() == b"PGDMP_PRE_PROMOTE_CASE_B"
    assert not list(run_tmp_b.glob(".sijara_restore_tmp_*"))


@pytest.mark.skipif(not POSIX_SH_AVAILABLE, reason="POSIX sh failure-injection tests run on Linux/CI")
def test_p09_3_restore_fi_retains_backups_when_rollback_fails(tmp_path):
    """
    Failure injection #5 & #6:
      - When DB rollback itself fails (Phase 3d fails + rollback pg_restore fails), cleanup() MUST
        RETAIN `pre_promote_target.dump` on disk while still removing staged/new plaintext temp files.
      - When storage rollback itself fails (move_old_archive fails + rollback mv of PREV_PRIVATE_BAK fails),
        cleanup() MUST RETAIN BOTH `PREV_PRIVATE_BAK` (with original sentinel) AND `pre_promote_target.dump`.
    """
    harness = _build_restore_failure_injection_harness(tmp_path)
    target_db_state = harness["state_dir"] / "sijara_target.state"

    # Case 5: DB rollback fails -> pre_promote_target.dump MUST be retained!
    target_db_state.write_bytes(b"PGDMP_CRITICAL_PRE_PROMOTE_BACKUP")
    priv_5 = tmp_path / "priv_5"
    arc_5 = tmp_path / "arc_5"
    priv_5.mkdir()
    arc_5.mkdir()
    (priv_5 / "orig.txt").write_text("ORIG_5", encoding="utf-8")
    (arc_5 / "orig.txt").write_text("ORIG_ARC_5", encoding="utf-8")
    run_tmp_5 = tmp_path / "run_tmp_5"

    proc_5 = _run_restore_fi(
        harness,
        priv_dir=priv_5,
        arc_dir=arc_5,
        tmpdir=run_tmp_5,
        extra_env={
            "FI_FAIL_PHASE3D_CHECK": "1",
            "FI_FAIL_ROLLBACK_DB": "1",
        },
    )
    assert proc_5.returncode != 0
    assert "Phase 3d:" in proc_5.stdout
    assert "INJECTED FAILURE: Phase 3d post-promotion django check failed" in proc_5.stderr
    assert "INJECTED FAILURE: Rollback pg_restore from pre_promote_target.dump failed" in proc_5.stderr
    assert "CRITICAL" in proc_5.stderr
    assert "RETAINED BACKUP: pre_promote_target.dump dipertahankan di " in proc_5.stderr
    m5 = re.search(r"pre_promote_target\.dump dipertahankan di (\S+)", proc_5.stderr)
    assert m5 is not None
    retained_dump = Path(m5.group(1))
    assert retained_dump.exists(), "pre_promote_target.dump was deleted despite rollback failure!"
    assert retained_dump.read_bytes() == b"PGDMP_CRITICAL_PRE_PROMOTE_BACKUP"
    # Other plaintext temp artifacts inside WORK_TMP must still be cleaned up
    assert not (retained_dump.parent / "database.dump").exists()
    assert not (retained_dump.parent / "verified_reconciled.dump").exists()
    # Storage rollback still succeeded cleanly
    assert (priv_5 / "orig.txt").read_text(encoding="utf-8") == "ORIG_5"
    assert (arc_5 / "orig.txt").read_text(encoding="utf-8") == "ORIG_ARC_5"

    # Case 6: Storage rollback fails -> PREV_PRIVATE_BAK and pre_promote_target.dump MUST be retained!
    target_db_state.write_bytes(b"PGDMP_PRE_PROMOTE_CASE_6")
    priv_6 = tmp_path / "priv_6"
    arc_6 = tmp_path / "arc_6"
    priv_6.mkdir()
    arc_6.mkdir()
    (priv_6 / "orig6.txt").write_text("ORIG_6_SENTINEL", encoding="utf-8")
    (arc_6 / "orig6.txt").write_text("ORIG_ARC_6", encoding="utf-8")
    run_tmp_6 = tmp_path / "run_tmp_6"

    proc_6 = _run_restore_fi(
        harness,
        priv_dir=priv_6,
        arc_dir=arc_6,
        tmpdir=run_tmp_6,
        extra_env={"FI_FAIL_MV_RULE": "move_old_archive,rollback_private"},
    )
    assert proc_6.returncode != 0
    assert "Phase 3b-archives:" in proc_6.stdout
    assert "INJECTED MV FAILURE (move_old_archive)" in proc_6.stderr
    assert "INJECTED MV FAILURE (rollback_private)" in proc_6.stderr
    assert "CRITICAL ROLLBACK ERROR" in proc_6.stderr
    retained_priv_baks = list(tmp_path.glob("priv_6.prev_bak_*"))
    assert len(retained_priv_baks) == 1
    assert (retained_priv_baks[0] / "orig6.txt").read_text(encoding="utf-8") == "ORIG_6_SENTINEL"
    m6 = re.search(r"pre_promote_target\.dump dipertahankan di (\S+)", proc_6.stderr)
    assert m6 is not None and Path(m6.group(1)).exists()


@pytest.mark.skipif(not POSIX_SH_AVAILABLE, reason="POSIX sh failure-injection tests run on Linux/CI")
def test_p09_3_restore_fi_happy_path_and_backup_sh_removes_unverified_outputs_on_failure(tmp_path):
    """
    Verify restore.sh happy path completes cleanly with zero temp leftovers, AND verify backup.sh
    removes unverified package/manifest outputs on failure (fail-closed).
    """
    harness = _build_restore_failure_injection_harness(tmp_path)
    target_db_state = harness["state_dir"] / "sijara_target.state"
    target_db_state.write_bytes(b"PGDMP_OLD_TARGET")

    priv_ok = tmp_path / "priv_ok"
    arc_ok = tmp_path / "arc_ok"
    priv_ok.mkdir()
    arc_ok.mkdir()
    (priv_ok / "old.txt").write_text("OLD", encoding="utf-8")
    run_tmp_ok = tmp_path / "run_tmp_ok"

    proc_ok = _run_restore_fi(harness, priv_dir=priv_ok, arc_dir=arc_ok, tmpdir=run_tmp_ok)
    assert proc_ok.returncode == 0, proc_ok.stderr
    assert (priv_ok / "case_documents" / "promoted_doc.txt").read_text(encoding="utf-8") == "NEW_PROMOTED_PRIV_CONTENT"
    assert (arc_ok / "ARC-NEW-01.sijara.enc").exists()
    assert target_db_state.read_bytes() == b"PGDMP_PROMOTED_STAGE_DB_STATE"
    assert not list(tmp_path.glob("priv_ok.prev_bak_*"))
    assert not list(tmp_path.glob("arc_ok.prev_bak_*"))
    assert not list(run_tmp_ok.glob(".sijara_restore_tmp_*"))

    # backup.sh failure-injection: snapshot-dump fails -> exit non-zero & zero partial artifacts left in backup dir
    bkp_out_dir = tmp_path / "bkp_fail_dir"
    env_bkp = os.environ.copy()
    env_bkp.update(
        {
            "DATABASE_URL": "postgres://sijara:pw@127.0.0.1:5432/nonexistent_db_fi",
            "BACKUP_ENCRYPTION_KEY": harness["bkp_key"],
            "SIJARA_ENVIRONMENT": "STAGING",
            "PYTHON_BIN": sys.executable,
            "PYTHONPATH": str(REPO_ROOT),
        }
    )
    proc_bkp = subprocess.run(
        ["sh", str(BACKUP_SH), str(bkp_out_dir)],
        env=env_bkp,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bkp.returncode != 0
    assert not list(bkp_out_dir.glob("*.sijara.bkp.enc"))
    assert not list(bkp_out_dir.glob("*.manifest.json"))
    assert not list(bkp_out_dir.glob(".sijara_bkp_tmp_*"))
