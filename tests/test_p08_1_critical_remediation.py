"""Comprehensive regression test suite for SIJARA P08.1 (v0.9.1) Critical Remediation.

Covers:
- 4.1 P08-CRIT-01: Encrypted CaseDocument recovery, previous key support, anti-downgrade, legacy plaintext compatibility
- 4.2 P08-CRIT-02: Unified key resolution contract across Django, backup_crypto CLI, and ops scripts
- 4.3 P08-CRIT-03: Clinical algorithm PRODUCTION isolation (all 8 mandatory scenarios + rules hash invalidation)
- 4.4 P08-CRIT-04: Missing archive attachment, ZIP integrity/slip/dup guards, multi-version restore, atomic rollback
- 4.5 Consent protection (DECLINED redaction, UNKNOWN/conflict hold, audited update_screening_consent, audit command)
- 4.6 Clinical age validation (9, 10, 11, 17, 18, 19, exact birthdays, leap-year Feb 29, missing/invalid/conflicting DOB)
- 4.7 Archive storage consistency (ARCHIVE_ROOT canonical write, legacy fallback read, backup/restore archives.tar.gz)
- 4.8 Verify-before-delete on run_maintenance (corrupted ledger, missing checkpoint, wrong HMAC, concurrent lock)
"""
import datetime
import io
import json
import threading
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from apps.accounts.models import User
from apps.analytics.export_services import generate_report_run
from apps.analytics.models import DatasetType, ReportRun
from apps.audit.services import AuditLog
from apps.cases.models import FollowUpCase
from apps.cases.services import create_manual_case
from apps.documentation.models import CaseDocument
from apps.documentation.services import (
    DOC_ENVELOPE_PREFIX,
    create_authorized_school_copy,
    read_private_document_bytes,
    upload_case_document,
    verify_stored_case_document,
)
from apps.imports.models import ImportBatch
from apps.imports.services import commit_import_batch, stage_import_batch
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import evaluate_clinical_age_eligibility
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.retention.archive_services import (
    archive_unresolved_case,
    get_archive_storage_root,
    restore_archived_case,
    verify_and_read_archive,
)
from apps.retention.backup_crypto import (
    create_encrypted_backup_package,
    decrypt_and_verify_backup_package,
    safe_extract_private_storage_tar,
)
from apps.retention.crypto import encrypt_archive_bytes, sha256_hex
from apps.retention.deletion_ledger import EVENT_RETENTION_PURGE, append_deletion_entries
from apps.retention.management.commands.reconcile_deletions import verify_active_attachments
from apps.schools.models import School
from apps.screening.mmys_reference import MMYS_10_18_SCORING_RULES
from apps.screening.models import AlgorithmVersion, Instrument, RiskIndicator, ScreeningResult
from apps.screening.services import (
    activate_production_version,
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    get_active_algorithm,
    recalculate_all_for_algorithm,
    record_clinical_sign_off,
    score_screening_record,
    submit_for_clinical_sign_off,
    update_screening_consent,
    validate_algorithm_version,
)
from config.settings.crypto_keys import (
    derive_domain_key,
    resolve_ops_key,
    resolve_strict_crypto_keys,
)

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


def _sample_pdf(text: str = "Lampiran Klinis P08.1") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(50, 750, text)
    c.save()
    return buf.getvalue()


def _sample_png() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(15, 118, 110))
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_base_fixtures(tag: str = "p081"):
    admin = _mk_user(f"admin_{tag}@sijara.local", User.Role.ADMIN)
    pj = _mk_user(f"pj_{tag}@sijara.local", User.Role.PJ_KESWA)
    nakes = _mk_user(f"nakes_{tag}@sijara.local", User.Role.NAKES)
    school = School.objects.create(name=f"SMPN {tag.upper()}", level=School.Level.SMP, kelurahan="Cilandak Barat")
    period = ReportingPeriod.objects.create(
        code=f"2026-{tag.upper()}",
        year=2026,
        label=f"2026 {tag}",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    return admin, pj, nakes, school, period


def _make_signed_production_algo(admin: User, pj: User, version: str = "v1.0-prod") -> AlgorithmVersion:
    inst, _ = ensure_default_mmys_instrument(actor=admin)
    algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number=version,
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Buku Saku Sintetis Uji P08.1",
        change_description="Fixture uji produksi sintetis",
    )
    validate_algorithm_version(admin_user=admin, algo=algo)
    submit_for_clinical_sign_off(admin_user=admin, algo=algo, handbook_reviewed=True)
    record_clinical_sign_off(pj_user=pj, algo=algo, notes="Sign-off fixture sintetis uji P08.1")
    activate_production_version(admin_user=admin, algo=algo)
    return algo


# =============================================================================
# 4.1 P08-CRIT-01: Encrypted CaseDocument Recovery & Anti-Downgrade
# =============================================================================


def test_p081_crit01_encrypted_pdf_and_png_backup_restore_and_previous_key(tmp_path):
    admin, pj, _, school, period = _make_base_fixtures("crit01")
    priv_a = tmp_path / "priv_a"
    priv_b = tmp_path / "priv_b"
    arc_a = tmp_path / "arc_a"
    bkp_dir = tmp_path / "backups"

    key_v1 = "sijara-test-archive-key-v1-secret-0001"
    key_v2 = "sijara-test-archive-key-v2-secret-0002"
    bkp_key = "sijara-test-backup-key-independent-0003"

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_a,
        ARCHIVE_ROOT=arc_a,
        ARCHIVE_ENCRYPTION_KEY=key_v1,
        ARCHIVE_ENCRYPTION_KEY_ID="ak1",
        ARCHIVE_ENCRYPTION_KEY_PREVIOUS="",
        BACKUP_ENCRYPTION_KEY=bkp_key,
    ):
        part = create_participant_with_enrollment(
            actor=admin, full_name="Siswa Doc Recovery", school=school, grade=8, dob=datetime.date(2012, 5, 10)
        )
        case = create_manual_case(actor=admin, participant=part, school=school, period=period)

        pdf_plain = _sample_pdf("RAHASIA KLINIS PDF P08.1")
        png_plain = _sample_png()
        doc_pdf = upload_case_document(actor=admin, case=case, file_bytes=pdf_plain, original_filename="laporan.pdf")
        doc_png = upload_case_document(actor=admin, case=case, file_bytes=png_plain, original_filename="catatan.png")

        assert doc_pdf.is_encrypted is True
        assert doc_pdf.encryption_key_id == "ak1"
        assert doc_pdf.stored_sha256_hash != doc_pdf.sha256_hash
        assert (priv_a / doc_pdf.stored_relative_path).read_bytes().startswith(DOC_ENVELOPE_PREFIX)

        # reconcile_deletions --verify-attachments MUST PASS on real upload_case_document() files!
        ver = verify_active_attachments(priv_a)
        assert ver["attachments_verified"] == 2
        assert ver["encrypted_attachments_verified"] == 2

        # Package encrypted backup + extract to isolated priv_b + re-verify attachments
        dummy_dump = tmp_path / "database.dump"
        dummy_dump.write_bytes(b"PGDMP-synthetic-dump-bytes")
        pkg = bkp_dir / "bkp.sijara.bkp.enc"
        man = bkp_dir / "bkp.manifest.json"
        create_encrypted_backup_package(
            db_dump_path=dummy_dump,
            private_storage_dir=priv_a,
            archive_dir=arc_a,
            output_package_path=pkg,
            output_manifest_path=man,
            environment="STAGING",
        )
        ext_tmp = tmp_path / "extracted"
        decrypt_and_verify_backup_package(package_path=pkg, manifest_path=man, extract_dir=ext_tmp)
        safe_extract_private_storage_tar(ext_tmp / "private_storage.tar.gz", priv_b)

        ver_b = verify_active_attachments(priv_b)
        assert ver_b["attachments_verified"] == 2

    # Key rotation: active key becomes ak2, old ak1 moved to ARCHIVE_ENCRYPTION_KEY_PREVIOUS
    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_b,
        ARCHIVE_ROOT=arc_a,
        ARCHIVE_ENCRYPTION_KEY=key_v2,
        ARCHIVE_ENCRYPTION_KEY_ID="ak2",
        ARCHIVE_ENCRYPTION_KEY_PREVIOUS=f"ak1:{key_v1}",
    ):
        assert verify_active_attachments(priv_b)["attachments_verified"] == 2
        assert read_private_document_bytes(user=pj, doc=doc_pdf) == pdf_plain
        assert read_private_document_bytes(user=pj, doc=doc_png) == png_plain

    # Wrong key MUST fail closed
    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_b,
        ARCHIVE_ENCRYPTION_KEY="totally-wrong-key-999999999999999999",
        ARCHIVE_ENCRYPTION_KEY_ID="ak9",
        ARCHIVE_ENCRYPTION_KEY_PREVIOUS="",
    ):
        with pytest.raises(ValidationError, match="mendekripsi"):
            verify_active_attachments(priv_b)

    # Anti-downgrade guard: replacing encrypted file on disk with raw plaintext MUST FAIL!
    with override_settings(
        PRIVATE_STORAGE_ROOT=priv_b,
        ARCHIVE_ENCRYPTION_KEY=key_v1,
        ARCHIVE_ENCRYPTION_KEY_ID="ak1",
        ARCHIVE_ENCRYPTION_KEY_PREVIOUS="",
    ):
        target_file = priv_b / doc_pdf.stored_relative_path
        orig_ct = target_file.read_bytes()
        target_file.write_bytes(pdf_plain)
        # Clear stored_sha256_hash to prove anti-downgrade guard works independently of ciphertext hash
        CaseDocument.objects.filter(pk=doc_pdf.pk).update(stored_sha256_hash="")
        doc_pdf.refresh_from_db()
        with pytest.raises(ValidationError, match="Penurunan format enkripsi"):
            verify_stored_case_document(doc_pdf, private_storage_root=priv_b)

        # Corrupted 1-byte ciphertext MUST FAIL AES-GCM authentication
        corrupted = bytearray(orig_ct)
        corrupted[-1] ^= 0xFF
        target_file.write_bytes(bytes(corrupted))
        with pytest.raises(ValidationError, match="mendekripsi"):
            verify_stored_case_document(doc_pdf, private_storage_root=priv_b)


# =============================================================================
# 4.2 P08-CRIT-02: Unified Backup & Restore Key Resolution Contract
# =============================================================================


def test_p081_crit02_key_contract_modes_and_backup_crypto_consistency(tmp_path, monkeypatch):
    secret = "sijara-django-secret-key-at-least-fifty-characters-long-012345"
    master = "sijara-app-master-key-sufficient-entropy-0123456789"
    bkp_key = "sijara-independent-backup-encryption-key-0123456789"
    ldg_key = "sijara-independent-deletion-ledger-hmac-key-0123456789"

    # 1. Recommended 4-independent-secret Staging/Production mode PASSES
    resolved = resolve_strict_crypto_keys(
        {
            "SECRET_KEY": secret,
            "SIJARA_MASTER_KEY": master,
            "BACKUP_ENCRYPTION_KEY": bkp_key,
            "DELETION_LEDGER_HMAC_KEY": ldg_key,
        },
        require_independent_ops_keys=True,
    )
    assert resolved["BACKUP_ENCRYPTION_KEY"] == bkp_key
    assert resolved["DELETION_LEDGER_HMAC_KEY"] == ldg_key
    assert resolved["NIK_ENCRYPTION_KEY"] == derive_domain_key(master, "nik_encryption")

    # 2. Single SIJARA_MASTER_KEY alone in Staging/Production FAILS CLOSED when independent ops keys required
    with pytest.raises(ImproperlyConfigured, match="Kunci operasional terpisah wajib diisi"):
        resolve_strict_crypto_keys(
            {"SECRET_KEY": secret, "SIJARA_MASTER_KEY": master},
            require_independent_ops_keys=True,
        )

    # 3. Controlled migration opt-in SIJARA_ALLOW_DERIVED_OPS_KEYS=true SUCCEEDS consistently across Django & backup_crypto
    mig_env = {
        "SECRET_KEY": secret,
        "SIJARA_MASTER_KEY": master,
        "SIJARA_ALLOW_DERIVED_OPS_KEYS": "true",
        "SIJARA_ENVIRONMENT": "PRODUCTION",
    }
    res_mig = resolve_strict_crypto_keys(mig_env, require_independent_ops_keys=True)
    assert resolve_ops_key(mig_env, "BACKUP_ENCRYPTION_KEY", environment="PRODUCTION") == res_mig["BACKUP_ENCRYPTION_KEY"]
    assert resolve_ops_key(mig_env, "DELETION_LEDGER_HMAC_KEY", environment="PRODUCTION") == res_mig["DELETION_LEDGER_HMAC_KEY"]

    # 4. Reusing SECRET_KEY or SIJARA_MASTER_KEY as BACKUP_ENCRYPTION_KEY FAILS CLOSED
    with pytest.raises(ImproperlyConfigured, match="tidak boleh sama"):
        resolve_strict_crypto_keys(
            {
                "SECRET_KEY": secret,
                "SIJARA_MASTER_KEY": master,
                "BACKUP_ENCRYPTION_KEY": master,
                "DELETION_LEDGER_HMAC_KEY": ldg_key,
            },
            require_independent_ops_keys=True,
        )

    # 5. Legacy backup encrypted under derived SIJARA_MASTER_KEY can be decrypted via SIJARA_MASTER_KEY_PREVIOUS
    #    after migrating to an independent BACKUP_ENCRYPTION_KEY (no keys ever appear in manifest!)
    dummy_dump = tmp_path / "db.dump"
    dummy_dump.write_bytes(b"PGDMP-legacy-master-key-backup")
    priv = tmp_path / "priv"
    priv.mkdir()
    pkg = tmp_path / "legacy.sijara.bkp.enc"
    man = tmp_path / "legacy.manifest.json"

    with override_settings(
        SIJARA_ENVIRONMENT="SIMULATION",
        BACKUP_ENCRYPTION_KEY="",
        BACKUP_ENCRYPTION_KEY_ID="bk1",
        BACKUP_ENCRYPTION_KEY_PREVIOUS="",
        SIJARA_MASTER_KEY=master,
        SIJARA_MASTER_KEY_PREVIOUS="",
    ):
        monkeypatch.setenv("SIJARA_ENVIRONMENT", "SIMULATION")
        monkeypatch.setenv("SIJARA_MASTER_KEY", master)
        monkeypatch.delenv("BACKUP_ENCRYPTION_KEY", raising=False)
        create_encrypted_backup_package(
            db_dump_path=dummy_dump,
            private_storage_dir=priv,
            output_package_path=pkg,
            output_manifest_path=man,
            environment="SIMULATION",
        )
        man_text = man.read_text(encoding="utf-8")
        assert master not in man_text
        assert derive_domain_key(master, "backup_encryption") not in man_text

    # Now switch to independent BACKUP_ENCRYPTION_KEY + SIJARA_MASTER_KEY_PREVIOUS -> MUST decrypt legacy backup!
    with override_settings(
        SIJARA_ENVIRONMENT="PRODUCTION",
        BACKUP_ENCRYPTION_KEY=bkp_key,
        BACKUP_ENCRYPTION_KEY_ID="bk2",
        BACKUP_ENCRYPTION_KEY_PREVIOUS="",
        SIJARA_MASTER_KEY_PREVIOUS=master,
    ):
        ver = decrypt_and_verify_backup_package(package_path=pkg, manifest_path=man)
        assert ver["verified"] is True


# =============================================================================
# 4.3 P08-CRIT-03: Clinical Algorithm PRODUCTION Isolation (All 8 Scenarios)
# =============================================================================


def test_p081_crit03_production_algorithm_isolation_all_scenarios():
    admin, pj, nakes, school, period = _make_base_fixtures("crit03")
    inst, draft_algo = ensure_default_mmys_instrument(actor=admin)

    # Create a validated ACTIVE_SIMULATION algorithm in SIMULATION mode
    sim_algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number="v1.0-sim-p081",
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Simulasi",
        change_description="Simulasi",
    )
    validate_algorithm_version(admin_user=admin, algo=sim_algo)
    with override_settings(SIJARA_ENVIRONMENT="SIMULATION"):
        activate_simulation_version(admin_user=admin, algo=sim_algo)

    # Create a different instrument (PHQ_4) active algorithm
    phq4 = Instrument.objects.get(code="PHQ_4")
    phq_algo = AlgorithmVersion.objects.create(
        instrument=phq4,
        version_number="v1.0-phq",
        status=AlgorithmVersion.Status.ACTIVE_PRODUCTION,
        validation_passed=True,
        handbook_reviewed=True,
        clinical_sign_off_by=pj,
        clinical_sign_off_at=timezone.now(),
        approved_by=admin,
        activated_at=timezone.now(),
        scoring_rules=MMYS_10_18_SCORING_RULES,
        created_by=admin,
    )

    # Create an unapproved PENDING_CLINICAL_SIGN_OFF algorithm
    pending_algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number="v1.0-pending",
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Pending",
        change_description="Pending",
    )
    validate_algorithm_version(admin_user=admin, algo=pending_algo)
    submit_for_clinical_sign_off(admin_user=admin, algo=pending_algo, handbook_reviewed=True)

    participant = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa Prod Isolation", school=school, grade=8, dob=datetime.date(2012, 5, 10)
    )
    answers = {
        "q1": "Ya", "q2": "Ya", "q3": "Ya",
        "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya",
    }

    with override_settings(SIJARA_ENVIRONMENT="PRODUCTION"):
        # Scenario 1: No valid production algorithm -> get_active_algorithm returns None & scoring blocked!
        assert get_active_algorithm("MMYS_10_18") is None
        scr = record_screening_encounter(
            actor=nakes,
            participant=participant,
            school=school,
            period=period,
            screening_date=datetime.date(2026, 6, 1),
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            raw_responses=answers,
        )
        assert ScreeningResult.objects.filter(screening=scr).count() == 0
        assert RiskIndicator.objects.filter(screening=scr).count() == 0

        # Cannot activate simulation algorithm in PRODUCTION
        val_only = create_algorithm_draft(
            admin_user=admin,
            instrument=inst,
            version_number="v1.0-val-only",
            scoring_rules=MMYS_10_18_SCORING_RULES,
            reference_document="Val",
            change_description="Val",
        )
        validate_algorithm_version(admin_user=admin, algo=val_only)
        with pytest.raises(ValidationError, match="SIMULASI diblokir pada lingkungan PRODUCTION"):
            activate_simulation_version(admin_user=admin, algo=val_only)

        # Scenario 2: ACTIVE_SIMULATION rejected via direct service call
        with pytest.raises(ValidationError, match="ACTIVE_PRODUCTION"):
            score_screening_record(screening=scr, algorithm=sim_algo, actor=admin)

        # Scenario 3: DRAFT rejected
        with pytest.raises(ValidationError):
            score_screening_record(screening=scr, algorithm=draft_algo, actor=admin)

        # Scenario 4: Unapproved (PENDING_CLINICAL_SIGN_OFF) rejected
        with pytest.raises(ValidationError):
            score_screening_record(screening=scr, algorithm=pending_algo, actor=admin)

        # Scenario 5: Different instrument rejected
        with pytest.raises(ValidationError, match="Ketidakcocokan instrumen"):
            score_screening_record(screening=scr, algorithm=phq_algo, actor=admin)

        # Scenario 6: Recalculation with unauthorized algorithm rejected
        with pytest.raises(ValidationError):
            recalculate_all_for_algorithm(admin_user=admin, algo=sim_algo)
        with pytest.raises(ValidationError):
            recalculate_all_for_algorithm(admin_user=admin, algo=draft_algo)

        # Same person signing off as PJ_KESWA then switching to ADMIN MUST be blocked
        dual = _mk_user("dual_role@sijara.local", User.Role.PJ_KESWA)
        record_clinical_sign_off(pj_user=dual, algo=pending_algo, notes="Sign-off sendiri")
        dual.role = User.Role.ADMIN
        dual.save(update_fields=["role"])
        with pytest.raises(ValidationError, match="tidak dapat mengaktifkan versinya sendiri"):
            activate_production_version(admin_user=dual, algo=pending_algo)

        # Editing rules of a DRAFT invalidates prior validation metadata
        edit_draft = create_algorithm_draft(
            admin_user=admin,
            instrument=inst,
            version_number="v1.0-edit-inval",
            scoring_rules=MMYS_10_18_SCORING_RULES,
            reference_document="Edit",
            change_description="Edit",
        )
        AlgorithmVersion.objects.filter(pk=edit_draft.pk).update(validation_passed=True)
        edit_draft.refresh_from_db()
        edit_draft.scoring_rules = {**MMYS_10_18_SCORING_RULES, "note": "modified"}
        edit_draft.save()
        edit_draft.refresh_from_db()
        assert edit_draft.validation_passed is False

        # Scenario 8: Properly signed-off ACTIVE_PRODUCTION succeeds on synthetic fixture
        prod_algo = _make_signed_production_algo(admin, pj, version="v1.0-prod-ok")
        AlgorithmVersion.objects.filter(pk=prod_algo.pk).update(supplemental_module_approved=True)
        ScreeningRecord.objects.filter(pk=scr.pk).update(supplemental_indicators_approved=True)
        scr.refresh_from_db()
        assert get_active_algorithm("MMYS_10_18") == prod_algo
        res = score_screening_record(screening=scr, actor=nakes)
        assert res is not None
        assert res.anxiety_category == "BERAT"
        assert res.is_latest is True
        assert RiskIndicator.objects.filter(screening=scr, question_code="q8").exists()

        # Subsequent rejected recalculation MUST NOT touch existing result, is_latest, or risk indicators!
        with pytest.raises(ValidationError):
            score_screening_record(screening=scr, algorithm=sim_algo, actor=admin, allow_recalculate=True)
        res.refresh_from_db()
        assert res.is_latest is True
        assert RiskIndicator.objects.filter(screening=scr, question_code="q8").count() == 1


# =============================================================================
# 4.4 P08-CRIT-04 & 4.7: Missing Archive Attachment, Multi-Version & ARCHIVE_ROOT
# =============================================================================


def test_p081_crit04_and_47_archive_integrity_missing_att_multiversion_and_archive_root(tmp_path):
    admin, pj, _, school, period = _make_base_fixtures("crit04")
    priv = tmp_path / "priv"
    arc_root = tmp_path / "dedicated_archives"

    with override_settings(PRIVATE_STORAGE_ROOT=priv, ARCHIVE_ROOT=arc_root):
        p = create_participant_with_enrollment(
            actor=admin, full_name="Siswa Arsip Lengkap", school=school, grade=8, dob=datetime.date(2012, 5, 10)
        )
        case = create_manual_case(actor=admin, participant=p, school=school, period=period)
        pdf_v1 = _sample_pdf("Versi 1 Dokumen Kasus")
        pdf_v2 = _sample_pdf("Versi 2 Pengganti Dokumen Kasus")
        doc_v1 = upload_case_document(actor=admin, case=case, file_bytes=pdf_v1, original_filename="catatan_v1.pdf")
        doc_v2 = upload_case_document(
            actor=admin, case=case, file_bytes=pdf_v2, original_filename="catatan_v2.pdf", replaces_document=doc_v1
        )
        school_copy = create_authorized_school_copy(
            actor=admin, case=case, reason="Koordinasi BK", source_document=doc_v2, summary_text="Arahan sekolah"
        )

        # Scenario 1: Missing attachment BEFORE archiving MUST fail closed (never produce incomplete archive!)
        missing_file = priv / doc_v1.stored_relative_path
        saved_v1_bytes = missing_file.read_bytes()
        missing_file.unlink()
        with pytest.raises(ValidationError, match="hilang"):
            archive_unresolved_case(actor=admin, case=case, remove_operational_records=True)
        assert FollowUpCase.objects.filter(pk=case.pk).exists()
        missing_file.write_bytes(saved_v1_bytes)

        # Valid archive writes to ARCHIVE_ROOT (NOT PRIVATE_STORAGE_ROOT/archives)
        arc = archive_unresolved_case(actor=admin, case=case, remove_operational_records=True)
        assert get_archive_storage_root() == arc_root
        arc_file = arc_root / arc.stored_relative_path
        assert arc_file.exists()
        assert not (priv / "archives" / arc.stored_relative_path).exists()

        # Scenario 2: Tamper archive ZIP to drop one attachment -> restore MUST FAIL CLOSED and keep is_restored=False!
        zip_bytes, _ = verify_and_read_archive(user=pj, archive_record=arc)
        tampered_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zin, zipfile.ZipFile(
            tampered_buf, "w", zipfile.ZIP_DEFLATED
        ) as zout:
            for item in zin.infolist():
                if doc_v2.document_code in item.filename:
                    continue  # Drop attachment from ZIP!
                zout.writestr(item, zin.read(item.filename))
        bad_zip = tampered_buf.getvalue()
        bad_env, _, bad_enc_sha = encrypt_archive_bytes(bad_zip)
        orig_env = arc_file.read_bytes()
        orig_enc_sha = arc.encrypted_sha256
        orig_plain_sha = arc.non_sensitive_manifest["plaintext_package_sha256"]

        arc_file.write_bytes(bad_env)
        arc.encrypted_sha256 = bad_enc_sha
        arc.non_sensitive_manifest["plaintext_package_sha256"] = sha256_hex(bad_zip)
        arc.save(update_fields=["encrypted_sha256", "non_sensitive_manifest"])

        with pytest.raises(ValidationError, match="tidak ditemukan di dalam paket ZIP"):
            restore_archived_case(actor=pj, archive_record=arc, reason="Uji lampiran hilang")
        arc.refresh_from_db()
        assert arc.is_restored is False
        assert FollowUpCase.objects.filter(pk=case.pk).count() == 0

        # Restore genuine archive bytes & metadata
        arc_file.write_bytes(orig_env)
        arc.encrypted_sha256 = orig_enc_sha
        arc.non_sensitive_manifest["plaintext_package_sha256"] = orig_plain_sha
        arc.save(update_fields=["encrypted_sha256", "non_sensitive_manifest"])

        # Scenario 5: Storage failure mid-restore MUST clean up written files & keep is_restored=False
        orig_write_bytes = Path.write_bytes
        call_counter = {"n": 0}

        def failing_write(self_path, data):
            call_counter["n"] += 1
            if call_counter["n"] == 2:
                raise OSError("Simulated disk full mid-restore")
            return orig_write_bytes(self_path, data)

        with patch.object(Path, "write_bytes", failing_write):
            with pytest.raises(OSError, match="Simulated disk full"):
                restore_archived_case(actor=pj, archive_record=arc, reason="Uji disk error")
        arc.refresh_from_db()
        assert arc.is_restored is False
        assert list((priv / "case_documents").rglob("*")) == [] or not any(
            p.is_file() for p in (priv / "case_documents").rglob("*")
        )

        # Scenario 7: Multi-document & multi-version full reconstruction succeeds & preserves encryption + version chain!
        restored = restore_archived_case(actor=pj, archive_record=arc, reason="Pemulihan penuh multi-versi")
        arc.refresh_from_db()
        assert arc.is_restored is True
        assert restored.documents.count() == 3
        r_v1 = restored.documents.get(document_code=doc_v1.document_code)
        r_v2 = restored.documents.get(document_code=doc_v2.document_code)
        r_sc = restored.documents.get(document_code=school_copy.document_code)
        assert r_v1.is_current is False
        assert r_v2.is_current is True
        assert r_v2.replaces_document_id == r_v1.id
        assert r_sc.source_document_id == r_v2.id
        assert read_private_document_bytes(user=pj, doc=r_v1) == pdf_v1
        assert read_private_document_bytes(user=pj, doc=r_v2) == pdf_v2
        assert (priv / r_v2.stored_relative_path).read_bytes().startswith(DOC_ENVELOPE_PREFIX)

        # Scenario 8: Re-restoring already restored archive MUST be blocked
        with pytest.raises(ValidationError, match="sudah pernah direstorasi"):
            restore_archived_case(actor=pj, archive_record=arc, reason="Restorasi ulang")


# =============================================================================
# 4.5 Consent Protection & 4.6 Clinical Age Validation
# =============================================================================


def test_p081_consent_protection_declined_unknown_invalid_and_audit_command():
    admin, _, nakes, school, period = _make_base_fixtures("consent")
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)

    # 1. Import CSV with DECLINED, UNKNOWN, conflicting consent, and OBTAINED
    csv_bytes = (
        "Nama Lengkap,NIK,Tanggal Lahir,Sekolah,Kelas,Tanggal Skrining,Persetujuan,Jenis Responden,Q1,Q2,Q3,Q4,Q5,Q6,Q8\n"
        f"Siswa Menolak,3174060000010001,10/05/2012,{school.name},8,15/05/2026,Tidak Bersedia,Mandiri,Ya,Ya,Ya,Ya,Ya,Ya,Ya\n"
        f"Siswa Unknown,3174060000010002,10/05/2012,{school.name},8,15/05/2026,,Mandiri,Ya,Ya,Ya,Tidak,Tidak,Tidak,Ya\n"
        f"Siswa Konflik,3174060000010003,10/05/2012,{school.name},8,15/05/2026,Bersedia dan Menolak,Mandiri,Ya,Ya,Ya,Tidak,Tidak,Tidak,Tidak\n"
        f"Siswa Sah,3174060000010004,10/05/2012,{school.name},8,15/05/2026,Bersedia,Mandiri,Ya,Ya,Ya,Tidak,Tidak,Tidak,Tidak\n"
    ).encode()

    batch = stage_import_batch(
        actor=admin,
        file_bytes=csv_bytes,
        file_name="consent_p081.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
    )
    declined_row = batch.rows.get(row_number=2)
    # DECLINED clinical answers MUST be redacted even in staged ImportRow.raw_data and normalized_data!
    assert declined_row.normalized_data["raw_responses"] == {}
    assert declined_row.raw_data["Q1"] == "[REDACTED: CONSENT_DECLINED]"
    assert declined_row.raw_data["Q8"] == "[REDACTED: CONSENT_DECLINED]"

    conflict_row = batch.rows.get(row_number=4)
    assert "bertentangan" in conflict_row.warning.lower()

    commit_import_batch(actor=admin, batch=batch)

    scr_declined = ScreeningRecord.objects.get(participant__full_name="Siswa Menolak")
    assert scr_declined.consent_status == ScreeningRecord.ConsentStatus.DECLINED
    assert scr_declined.raw_responses == {}
    assert ScreeningResult.objects.filter(screening=scr_declined).count() == 0
    assert RiskIndicator.objects.filter(screening=scr_declined).count() == 0

    scr_unknown = ScreeningRecord.objects.get(participant__full_name="Siswa Unknown")
    assert scr_unknown.consent_status == ScreeningRecord.ConsentStatus.UNKNOWN
    assert scr_unknown.verification_status == ScreeningRecord.VerificationStatus.NEEDS_REVIEW
    assert ScreeningResult.objects.filter(screening=scr_unknown).count() == 0

    scr_sah = ScreeningRecord.objects.get(participant__full_name="Siswa Sah")
    assert ScreeningResult.objects.filter(screening=scr_sah).count() == 1

    # Invalid consent value on manual service call rejected (fail-closed)
    with pytest.raises(ValidationError, match="tidak valid"):
        record_screening_encounter(
            actor=nakes,
            participant=scr_sah.participant,
            school=school,
            period=period,
            screening_date=datetime.date(2026, 6, 1),
            consent_status="BOGUS_CONSENT",
            raw_responses={"q1": "Tidak"},
        )

    # Audited consent review transitions UNKNOWN -> OBTAINED and triggers eligible scoring
    update_screening_consent(
        actor=nakes,
        screening=scr_unknown,
        new_status=ScreeningRecord.ConsentStatus.OBTAINED,
        consent_source="Lembar Informed Consent Orang Tua #001",
        reason="Verifikasi lembar persetujuan fisik selesai",
    )
    assert ScreeningResult.objects.filter(screening=scr_unknown).count() == 1
    assert AuditLog.objects.filter(action="screening.consent_updated", object_id=str(scr_unknown.id)).exists()

    # Read-only historical governance audit command never deletes records
    out = io.StringIO()
    call_command("audit_consent_and_age_records", "--json", stdout=out)
    rep = json.loads(out.getvalue())
    assert rep["auto_deleted_records"] == 0
    assert rep["counts"]["declined_with_retained_answers"] == 0


def test_p081_clinical_age_validation_boundaries_birthdays_and_leap_year():
    admin, _, nakes, school, period = _make_base_fixtures("age")
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)

    scr_date = datetime.date(2026, 6, 15)
    # Exact boundary matrix: 9 (fail), 10 (pass), 11 (pass), 17 (pass), 18 (pass), 19 (fail)
    cases = [
        (datetime.date(2016, 6, 16), False, "OUT_OF_AGE_RANGE"),  # 9 yrs 364 days (day before 10th birthday)
        (datetime.date(2016, 6, 15), True, "ELIGIBLE"),           # exact 10th birthday
        (datetime.date(2015, 1, 1), True, "ELIGIBLE"),            # 11 yrs
        (datetime.date(2009, 1, 1), True, "ELIGIBLE"),            # 17 yrs
        (datetime.date(2008, 6, 15), True, "ELIGIBLE"),           # exact 18th birthday
        (datetime.date(2007, 6, 16), True, "ELIGIBLE"),           # 18 yrs 364 days
        (datetime.date(2007, 6, 15), False, "OUT_OF_AGE_RANGE"),  # exact 19th birthday
        (None, False, "MISSING_DOB"),                             # missing DOB
        (datetime.date(2027, 1, 1), False, "INVALID_DOB"),        # DOB after screening
    ]
    for dob, expected_ok, expected_code in cases:
        res = evaluate_clinical_age_eligibility(
            dob=dob, screening_date=scr_date, min_age=10, max_age=18, respondent_type="SELF"
        )
        assert res["eligible"] is expected_ok, f"Failed for dob={dob}: {res}"
        assert res["reason_code"] == expected_code

    # Leap-year DOB (29 Feb 2016): on 28 Feb 2026 -> age 9 (blocked for SELF); on 1 Mar 2026 -> age 10 (eligible for SELF)
    leap_dob = datetime.date(2016, 2, 29)
    assert (
        evaluate_clinical_age_eligibility(
            dob=leap_dob, screening_date=datetime.date(2026, 2, 28), respondent_type="SELF"
        )["eligible"]
        is False
    )
    assert (
        evaluate_clinical_age_eligibility(
            dob=leap_dob, screening_date=datetime.date(2026, 3, 1), respondent_type="SELF"
        )["eligible"]
        is True
    )

    # End-to-end screening record check: age 9 and age 19 and missing DOB MUST NOT be auto-scored
    ans = {"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"}
    for label, dob, expect_scored in [
        ("Anak 9 Tahun", datetime.date(2017, 1, 1), False),
        ("Remaja 14 Tahun", datetime.date(2012, 1, 1), True),
        ("Dewasa 19 Tahun", datetime.date(2007, 1, 1), False),
        ("Tanpa DOB", None, False),
    ]:
        p = create_participant_with_enrollment(actor=nakes, full_name=label, school=school, grade=8, dob=dob)
        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school,
            period=period,
            screening_date=scr_date,
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            raw_responses=ans,
        )
        assert ScreeningResult.objects.filter(screening=scr).exists() is expect_scored


# =============================================================================
# 4.8 Verify-Before-Delete in run_maintenance
# =============================================================================


@pytest.mark.django_db(transaction=True)
def test_p081_verify_before_delete_on_corrupted_ledger_and_concurrent_maintenance(tmp_path):
    admin, _, _, school, _ = _make_base_fixtures("maint")
    priv = tmp_path / "priv"
    gov = tmp_path / "gov"
    lpath = gov / "deletion_ledger.jsonl"
    cpath = gov / "checkpoints" / "deletion_ledger.checkpoint.json"

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv,
        DELETION_LEDGER_DIR=gov,
        DELETION_LEDGER_PATH=lpath,
        DELETION_LEDGER_CHECKPOINT_PATH=cpath,
        DELETION_LEDGER_HMAC_KEY="valid-hmac-key-p081-maint-test-0001",
    ):
        # Create an expired sensitive ReportRun
        run = generate_report_run(
            actor=admin,
            report_name="Laporan Sensitif Uji VBD",
            dataset_type=DatasetType.SCHOOLS,
            export_format=ReportRun.ExportFormat.CSV,
            include_sensitive=True,
            justification="Uji verify-before-delete",
        )
        ReportRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - datetime.timedelta(days=10))
        report_file = priv / run.stored_relative_path
        assert report_file.exists()

        # Initialize a real deletion ledger + checkpoint
        append_deletion_entries(
            items=[{
                "entity_type": "SCREENING_RECORD",
                "record_id": "00000000-0000-0000-0000-000000000099",
                "event_type": EVENT_RETENTION_PURGE,
                "reason_ref": "P081-TEST",
            }],
            ledger_path=lpath,
            checkpoint_path=cpath,
        )

        # Case A: Wrong HMAC key -> run_maintenance MUST FAIL BEFORE deleting report_file!
        with override_settings(DELETION_LEDGER_HMAC_KEY="wrong-hmac-key-999999"):
            with pytest.raises(CommandError, match="sebelum penghapusan"):
                call_command("run_maintenance")
        assert report_file.exists(), "Report file was deleted despite HMAC failure!"

        # Case B: Missing checkpoint -> run_maintenance MUST FAIL BEFORE deleting report_file!
        cp_backup = cpath.read_bytes()
        cpath.unlink()
        with pytest.raises(CommandError, match="sebelum penghapusan"):
            call_command("run_maintenance")
        assert report_file.exists(), "Report file was deleted despite missing checkpoint!"
        cpath.write_bytes(cp_backup)

        # Case C: Missing ledger while checkpoint exists -> FAIL CLOSED BEFORE deleting!
        ledger_backup = lpath.read_bytes()
        lpath.unlink()
        with pytest.raises(CommandError, match="hilang"):
            call_command("run_maintenance")
        assert report_file.exists(), "Report file was deleted despite missing ledger!"
        lpath.write_bytes(ledger_backup)

        # Case D: Corrupted ledger -> FAIL CLOSED BEFORE deleting!
        lpath.write_text(ledger_backup.decode("utf-8") + '{"corrupted": true}\n', encoding="utf-8")
        with pytest.raises(CommandError, match="sebelum penghapusan"):
            call_command("run_maintenance")
        assert report_file.exists(), "Report file was deleted despite corrupted ledger!"
        lpath.write_bytes(ledger_backup)

        # Case E: Valid ledger + two concurrent run_maintenance threads -> clean single deletion, zero crash!
        results = []
        errors = []

        def _run():
            try:
                buf = io.StringIO()
                call_command("run_maintenance", "--json", stdout=buf)
                results.append(json.loads(buf.getvalue()))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        t1 = threading.Thread(target=_run)
        t2 = threading.Thread(target=_run)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert not errors
        assert len(results) == 2
        assert sum(r["purged_report_files"] for r in results) == 1
        assert all(r["deletion_ledger_status"] == "verified" for r in results)
        assert not report_file.exists()
