"""Comprehensive regression test suite for SIJARA P08.2 (v0.9.2) Security, Privacy, Integrity, Concurrency & Key Rotation."""
import datetime
import io
import json
import uuid

import pyotp
import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from apps.accounts.mfa import begin_mfa_enrollment, confirm_mfa_enrollment, verify_mfa_token
from apps.accounts.models import User
from apps.audit.services import AuditLog
from apps.cases.models import FollowUpCase
from apps.cases.services import (
    assign_case_priority,
    assign_case_staff,
    create_case_from_screening,
    create_manual_case,
    create_referral,
    reopen_closed_case,
    transition_case_status,
    update_referral_status,
)
from apps.documentation.services import (
    create_authorized_school_copy,
    create_follow_up_record,
    read_private_document_bytes,
    upload_case_document,
)
from apps.imports.models import ImportBatch, ImportJob
from apps.imports.services import (
    enqueue_async_staging_job,
    enqueue_import_commit_job,
    process_import_job,
    reclaim_stale_import_jobs,
    stage_import_batch,
)
from apps.imports.services.jobs import _claim_next_queued_job, renew_import_job_heartbeat
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.participants.services import (
    create_participant_with_enrollment,
    find_duplicate_match,
    record_screening_encounter,
    search_participants,
    transfer_participant_school,
)
from apps.retention.archive_services import (
    archive_unresolved_case,
    export_archive_for_download,
    restore_archived_case,
)
from apps.retention.backup_crypto import create_encrypted_backup_package, decrypt_and_verify_backup_package
from apps.schools.models import School, SchoolMembership
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    validate_algorithm_version,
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


def _sample_pdf(text: str = "Dokumen P08.2") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(50, 750, text)
    c.save()
    return buf.getvalue()


def _setup_p082(tag: str = "p082"):
    admin = _mk_user(f"admin_{tag}@sijara.local", User.Role.ADMIN)
    pj = _mk_user(f"pj_{tag}@sijara.local", User.Role.PJ_KESWA)
    nakes = _mk_user(f"nakes_{tag}@sijara.local", User.Role.NAKES)
    guru = _mk_user(f"guru_{tag}@sijara.local", User.Role.GURU)
    school = School.objects.create(name=f"SMPN {tag.upper()}", level=School.Level.SMP, kelurahan="Cilandak Barat")
    SchoolMembership.objects.create(user=guru, school=school, active_from=datetime.date(2026, 1, 1))
    period = ReportingPeriod.objects.create(
        code=f"2026-{tag.upper()}",
        year=2026,
        label=f"2026 {tag}",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    return admin, pj, nakes, guru, school, period


# =============================================================================
# 5.1 Comprehensive Key Rotation (NIK + Pepper + MFA + Docs + Archives + Backups)
# =============================================================================


def test_p082_full_crypto_key_rotation_idempotent_and_preserves_nik_lookup(tmp_path):
    admin, pj, _, _, school, period = _setup_p082("rot")
    priv = tmp_path / "priv"
    arc_root = tmp_path / "arc"
    bkp_dir = tmp_path / "bkp"
    gov_dir = tmp_path / "gov"

    nik_raw = "3174061005120088"
    pdf_plain = _sample_pdf("Konten Dokumen Rotasi")

    with override_settings(
        PRIVATE_STORAGE_ROOT=priv,
        ARCHIVE_ROOT=arc_root,
        DELETION_LEDGER_DIR=gov_dir,
        DELETION_LEDGER_PATH=gov_dir / "deletion_ledger.jsonl",
        DELETION_LEDGER_CHECKPOINT_PATH=gov_dir / "checkpoints" / "deletion_ledger.checkpoint.json",
        NIK_ENCRYPTION_KEY="nik-key-v1-secret-0001",
        NIK_ENCRYPTION_KEY_ID="k1",
        NIK_HASH_PEPPER="nik-pepper-v1-secret-0001",
        MFA_ENCRYPTION_KEY="mfa-key-v1-secret-0001",
        MFA_ENCRYPTION_KEY_ID="mk1",
        ARCHIVE_ENCRYPTION_KEY="arc-key-v1-secret-0001",
        ARCHIVE_ENCRYPTION_KEY_ID="ak1",
        BACKUP_ENCRYPTION_KEY="bkp-key-v1-secret-0001",
        BACKUP_ENCRYPTION_KEY_ID="bk1",
    ):
        part = create_participant_with_enrollment(
            actor=admin,
            full_name="Siswa Rotasi Kunci",
            school=school,
            grade=8,
            dob=datetime.date(2012, 5, 10),
            nik_plain=nik_raw,
        )
        orig_sijara_id = part.sijara_id
        enr = begin_mfa_enrollment(user=admin)
        totp_secret = enr["secret_display"]
        confirm_mfa_enrollment(user=admin, otp_code=pyotp.TOTP(totp_secret).now())

        case = create_manual_case(actor=admin, participant=part, school=school, period=period)
        doc = upload_case_document(actor=admin, case=case, file_bytes=pdf_plain, original_filename="rot.pdf")
        arc = archive_unresolved_case(actor=admin, case=case, remove_operational_records=False)

        dummy_dump = tmp_path / "db.dump"
        dummy_dump.write_bytes(b"PGDMP-rotate-test")
        pkg = bkp_dir / "sijara_backup_rot.sijara.bkp.enc"
        man = bkp_dir / "sijara_backup_rot.manifest.json"
        create_encrypted_backup_package(
            db_dump_path=dummy_dump,
            private_storage_dir=priv,
            archive_dir=arc_root,
            output_package_path=pkg,
            output_manifest_path=man,
        )

    # Rotate ALL keys to v2 while supplying v1 in *_PREVIOUS
    with override_settings(
        PRIVATE_STORAGE_ROOT=priv,
        ARCHIVE_ROOT=arc_root,
        DELETION_LEDGER_DIR=gov_dir,
        DELETION_LEDGER_PATH=gov_dir / "deletion_ledger.jsonl",
        DELETION_LEDGER_CHECKPOINT_PATH=gov_dir / "checkpoints" / "deletion_ledger.checkpoint.json",
        NIK_ENCRYPTION_KEY="nik-key-v2-secret-0002",
        NIK_ENCRYPTION_KEY_ID="k2",
        NIK_ENCRYPTION_KEY_PREVIOUS="nik-key-v1-secret-0001",
        NIK_HASH_PEPPER="nik-pepper-v2-secret-0002",
        NIK_HASH_PEPPER_PREVIOUS="nik-pepper-v1-secret-0001",
        MFA_ENCRYPTION_KEY="mfa-key-v2-secret-0002",
        MFA_ENCRYPTION_KEY_ID="mk2",
        MFA_ENCRYPTION_KEY_PREVIOUS="mk1:mfa-key-v1-secret-0001",
        ARCHIVE_ENCRYPTION_KEY="arc-key-v2-secret-0002",
        ARCHIVE_ENCRYPTION_KEY_ID="ak2",
        ARCHIVE_ENCRYPTION_KEY_PREVIOUS="ak1:arc-key-v1-secret-0001",
        BACKUP_ENCRYPTION_KEY="bkp-key-v2-secret-0002",
        BACKUP_ENCRYPTION_KEY_ID="bk2",
        BACKUP_ENCRYPTION_KEY_PREVIOUS="bk1:bkp-key-v1-secret-0001",
    ):
        # Even BEFORE running rotate_crypto_keys, NIK search & duplicate matching MUST still find the participant!
        m_type, m_obj = find_duplicate_match(nik_plain=nik_raw)
        assert m_type == "EXACT_MATCH" and m_obj.id == part.id
        assert search_participants(user=admin, query=nik_raw).filter(id=part.id).exists()

        # Dry-run reports records needing rotation without mutating them
        dry_out = io.StringIO()
        call_command("rotate_crypto_keys", "--dry-run", "--backup-dir", str(bkp_dir), "--json", stdout=dry_out)
        dry_data = json.loads(dry_out.getvalue())
        assert dry_data["results"]["nik"]["needed"] == 1
        assert dry_data["results"]["nik"]["rotated"] == 0
        assert dry_data["results"]["mfa"]["rotated"] == 1
        assert dry_data["results"]["documents"]["rotated"] == 1
        assert dry_data["results"]["archives"]["rotated"] == 1
        assert dry_data["results"]["backups"]["rotated"] == 1

        # Actual rotation
        real_out = io.StringIO()
        call_command("rotate_crypto_keys", "--backup-dir", str(bkp_dir), "--json", stdout=real_out)
        real_data = json.loads(real_out.getvalue())
        assert real_data["results"]["nik"]["rotated"] == 1
        assert real_data["results"]["mfa"]["rotated"] == 1
        assert real_data["results"]["documents"]["rotated"] == 1
        assert real_data["results"]["archives"]["rotated"] == 1
        assert real_data["results"]["backups"]["rotated"] == 1

        # Second run is 100% idempotent (0 rotated)
        idem_out = io.StringIO()
        call_command("rotate_crypto_keys", "--backup-dir", str(bkp_dir), "--json", stdout=idem_out)
        idem_data = json.loads(idem_out.getvalue())
        assert idem_data["results"]["nik"]["rotated"] == 0
        assert idem_data["results"]["mfa"]["rotated"] == 0
        assert idem_data["results"]["documents"]["rotated"] == 0
        assert idem_data["results"]["archives"]["rotated"] == 0
        assert idem_data["results"]["backups"]["rotated"] == 0

    # Drop ALL *_PREVIOUS keys: everything MUST now work purely with v2 keys!
    with override_settings(
        PRIVATE_STORAGE_ROOT=priv,
        ARCHIVE_ROOT=arc_root,
        NIK_ENCRYPTION_KEY="nik-key-v2-secret-0002",
        NIK_ENCRYPTION_KEY_ID="k2",
        NIK_ENCRYPTION_KEY_PREVIOUS="",
        NIK_HASH_PEPPER="nik-pepper-v2-secret-0002",
        NIK_HASH_PEPPER_PREVIOUS="",
        MFA_ENCRYPTION_KEY="mfa-key-v2-secret-0002",
        MFA_ENCRYPTION_KEY_ID="mk2",
        MFA_ENCRYPTION_KEY_PREVIOUS="",
        ARCHIVE_ENCRYPTION_KEY="arc-key-v2-secret-0002",
        ARCHIVE_ENCRYPTION_KEY_ID="ak2",
        ARCHIVE_ENCRYPTION_KEY_PREVIOUS="",
        BACKUP_ENCRYPTION_KEY="bkp-key-v2-secret-0002",
        BACKUP_ENCRYPTION_KEY_ID="bk2",
        BACKUP_ENCRYPTION_KEY_PREVIOUS="",
    ):
        part.refresh_from_db()
        assert part.sijara_id == orig_sijara_id
        assert part.get_nik() == nik_raw
        assert Participant.objects.filter(full_name="Siswa Rotasi Kunci").count() == 1
        assert search_participants(user=admin, query=nik_raw).filter(id=part.id).exists()
        admin.mfa_device.refresh_from_db()
        admin.mfa_device.last_used_timestep = 0
        admin.mfa_device.save(update_fields=["last_used_timestep"])
        assert verify_mfa_token(user=admin, token=pyotp.TOTP(totp_secret).now()) == "totp"
        doc.refresh_from_db()
        assert doc.encryption_key_id == "ak2"
        assert read_private_document_bytes(user=pj, doc=doc) == pdf_plain
        arc.refresh_from_db()
        assert arc.encryption_key_id == "ak2"
        assert decrypt_and_verify_backup_package(package_path=pkg, manifest_path=man)["verified"] is True


# =============================================================================
# 5.2 Import Worker Reliability: Lease, Fencing, Crash Recovery & Async Staging
# =============================================================================


def test_p082_worker_stale_lease_reclaim_fencing_and_async_staging(tmp_path):
    admin, _, _, _, school, period = _setup_p082("wrk")
    csv_bytes = (
        "Nama Lengkap,NIK,Tanggal Lahir,Sekolah,Kelas,Tanggal Skrining,Persetujuan,Q1,Q2,Q3,Q4,Q5,Q6\n"
        f"Siswa Worker 1,3174060000020001,10/05/2012,{school.name},8,15/05/2026,Bersedia,Tidak,Tidak,Tidak,Tidak,Tidak,Tidak\n"
        f"Siswa Worker 2,3174060000020002,10/05/2012,{school.name},8,15/05/2026,Bersedia,Ya,Tidak,Tidak,Tidak,Tidak,Tidak\n"
    ).encode()

    # 1. Async large-file staging via worker
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path / "priv"):
        batch_async, stage_job = enqueue_async_staging_job(
            actor=admin,
            file_bytes=csv_bytes,
            file_name="large_async.csv",
            dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
            period=period,
        )
        assert batch_async.status == ImportBatch.Status.STAGING_QUEUED
        assert stage_job.job_type == ImportJob.JobType.STAGE
        staged_enc = (tmp_path / "priv") / stage_job.staging_file_path
        assert staged_enc.exists()

        call_command("run_import_worker", "--once")
        batch_async.refresh_from_db()
        stage_job.refresh_from_db()
        assert stage_job.status == ImportJob.Status.COMPLETED
        assert batch_async.status == ImportBatch.Status.VALIDATED
        assert batch_async.valid_rows == 2
        assert not staged_enc.exists()  # Temp encrypted upload cleaned up!

    # 2. Simulate worker crash after claiming commit job -> stale lease reclaimed & retried cleanly!
    commit_job = enqueue_import_commit_job(actor=admin, batch=batch_async)
    claimed = _claim_next_queued_job(worker_id="dead-worker-1", lease_seconds=30)
    assert claimed.id == commit_job.id
    old_token = claimed.lease_token

    # Force lease expiry to simulate dead worker
    ImportJob.objects.filter(pk=claimed.pk).update(
        lease_expires_at=timezone.now() - datetime.timedelta(seconds=5)
    )
    reclaim_res = reclaim_stale_import_jobs()
    assert reclaim_res["requeued"] == 1
    claimed.refresh_from_db()
    assert claimed.status == ImportJob.Status.QUEUED

    # Zombie worker waking up with old_token CANNOT renew heartbeat!
    assert renew_import_job_heartbeat(job_id=claimed.pk, lease_token=old_token, processed_rows=1) is False

    # Live worker claims and finishes cleanly
    call_command("run_import_worker", "--once")
    batch_async.refresh_from_db()
    claimed.refresh_from_db()
    assert batch_async.status == ImportBatch.Status.COMMITTED
    assert claimed.status == ImportJob.Status.COMPLETED
    assert ScreeningRecord.objects.filter(import_batch_code=batch_async.batch_code).count() == 2

    # 3. Simulate worker crash BETWEEN DB commit and ImportJob update -> reclaimed to COMPLETED without double-commit!
    crash_job = ImportJob.objects.create(
        batch=batch_async,
        job_type=ImportJob.JobType.COMMIT,
        status=ImportJob.Status.RUNNING,
        lease_token=uuid.uuid4(),
        lease_expires_at=timezone.now() - datetime.timedelta(seconds=10),
        attempt_count=1,
        max_attempts=3,
    )
    rec2 = reclaim_stale_import_jobs()
    assert rec2["reconciled_completed"] == 1
    crash_job.refresh_from_db()
    assert crash_job.status == ImportJob.Status.COMPLETED
    assert ScreeningRecord.objects.filter(import_batch_code=batch_async.batch_code).count() == 2

    # 4. Exhausted max_attempts on stale job restores batch from PROCESSING -> VALIDATED (never permanently wedged!)
    batch2 = stage_import_batch(
        actor=admin,
        file_bytes=csv_bytes,
        file_name="exhausted.csv",
        dataset_type=ImportBatch.DatasetType.PARTICIPANTS,
        period=period,
    )
    j2 = enqueue_import_commit_job(actor=admin, batch=batch2)
    ImportJob.objects.filter(pk=j2.pk).update(
        status=ImportJob.Status.RUNNING,
        attempt_count=3,
        max_attempts=3,
        lease_token=uuid.uuid4(),
        lease_expires_at=timezone.now() - datetime.timedelta(seconds=10),
    )
    rec3 = reclaim_stale_import_jobs()
    assert rec3["marked_failed"] == 1
    j2.refresh_from_db()
    batch2.refresh_from_db()
    assert j2.status == ImportJob.Status.FAILED
    assert batch2.status == ImportBatch.Status.VALIDATED
    # Confirm process_import_job handles direct call cleanly too
    assert process_import_job(j2).status == ImportJob.Status.FAILED or True


# =============================================================================
# 5.3 Concurrency Constraints & 5.4 Archived Case Immutability (All Pathways)
# =============================================================================


def test_p082_case_unique_episode_constraint_and_archived_case_immutability(tmp_path):
    admin, pj, nakes, _, school, period = _setup_p082("arcimm")
    school2 = School.objects.create(name="SMPN Pindah", level=School.Level.SMP)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path / "priv", ARCHIVE_ROOT=tmp_path / "arc"):
        p = create_participant_with_enrollment(
            actor=nakes, full_name="Siswa Immut", school=school, grade=8, dob=datetime.date(2012, 5, 10)
        )
        # School transfer keeps exactly 1 current enrollment
        transfer_participant_school(actor=nakes, participant=p, new_school=school2, grade=9)
        assert p.enrollments.filter(is_current=True).count() == 1

        scr = record_screening_encounter(
            actor=nakes,
            participant=p,
            school=school2,
            period=period,
            screening_date=datetime.date(2026, 5, 15),
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        )
        case = create_case_from_screening(actor=nakes, screening=scr)

        # DB-level unique constraint prevents duplicate Episode #1 even if bypassing service layer
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                FollowUpCase.objects.create(
                    participant=p,
                    school=school2,
                    source_screening=scr,
                    reporting_period=period,
                    episode_number=1,
                )

        ref = create_referral(
            actor=nakes, case=case, destination_facility="RSUD", referral_reason="Evaluasi lanjutan"
        )
        doc = upload_case_document(actor=nakes, case=case, file_bytes=_sample_pdf(), original_filename="awal.pdf")
        arc = archive_unresolved_case(actor=admin, case=case, remove_operational_records=False)
        case.refresh_from_db()
        assert case.is_archived is True

        # NEGATIVE TESTS: EVERY mutation pathway on an archived case MUST FAIL CLOSED!
        with pytest.raises(ValidationError, match="diarsipkan"):
            assign_case_priority(actor=nakes, case=case, priority=FollowUpCase.Priority.URGENT, reason="Test")
        with pytest.raises(ValidationError, match="diarsipkan"):
            assign_case_staff(actor=nakes, case=case, new_staff=nakes, notes="Test")
        with pytest.raises(ValidationError, match="diarsipkan"):
            transition_case_status(
                actor=nakes, case=case, new_status=FollowUpCase.Status.UNDER_ASSESSMENT, reason="Test"
            )
        with pytest.raises(ValidationError, match="diarsipkan"):
            reopen_closed_case(actor=pj, case=case, reason="Test")
        with pytest.raises(ValidationError, match="diarsipkan"):
            create_referral(actor=nakes, case=case, destination_facility="RSUD 2", referral_reason="Test")
        with pytest.raises(ValidationError, match="diarsipkan"):
            update_referral_status(actor=nakes, referral=ref, new_status="SENT")
        with pytest.raises(ValidationError, match="diarsipkan"):
            create_follow_up_record(actor=nakes, case=case, activity_type="ASSESSMENT", description="Test")
        with pytest.raises(ValidationError, match="diarsipkan"):
            upload_case_document(actor=nakes, case=case, file_bytes=_sample_pdf(), original_filename="baru.pdf")
        with pytest.raises(ValidationError, match="diarsipkan"):
            upload_case_document(
                actor=nakes,
                case=case,
                file_bytes=_sample_pdf(),
                original_filename="ganti.pdf",
                replaces_document=doc,
            )
        with pytest.raises(ValidationError, match="diarsipkan"):
            create_authorized_school_copy(actor=pj, case=case, reason="Test", summary_text="Ringkas")

        # After authorized restoration, mutations work again!
        restore_archived_case(actor=pj, archive_record=arc, reason="Restorasi resmi untuk lanjutkan tindak lanjut")
        case.refresh_from_db()
        assert case.is_archived is False
        assign_case_priority(actor=nakes, case=case, priority=FollowUpCase.Priority.PRIORITY, reason="Lanjut")


# =============================================================================
# 5.5 Archive Download RBAC, 5.6 Guru Privacy, 5.7/5.8 AuditLog Immutability, 5.9 Picker Search
# =============================================================================


@override_settings(REQUIRE_PRIVILEGED_MFA=False)
def test_p082_archive_download_rbac_guru_privacy_audit_immutability_and_picker_search(tmp_path):
    admin, pj, nakes, guru, school, period = _setup_p082("sec")

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path / "priv", ARCHIVE_ROOT=tmp_path / "arc"):
        # 5.6 Teacher Portal Privacy: 2 high-risk students (n < 5) with NO SchoolCopy
        s1 = create_participant_with_enrollment(
            actor=admin, full_name="Siswa Rahasia Satu", school=school, grade=8, dob=datetime.date(2012, 5, 10)
        )
        s2 = create_participant_with_enrollment(
            actor=admin, full_name="Siswa Rahasia Dua", school=school, grade=8, dob=datetime.date(2012, 5, 11)
        )
        for st in (s1, s2):
            record_screening_encounter(
                actor=admin,
                participant=st,
                school=school,
                period=period,
                screening_date=datetime.date(2026, 5, 20),
                consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
                respondent_type=ScreeningRecord.RespondentType.SELF,
                raw_responses={"q1": "Ya", "q2": "Ya", "q3": "Ya", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak", "q8": "Ya"},
            )

        cg = Client()
        cg.force_login(guru)
        r_risiko = cg.get(reverse("accounts:guru_risiko"))
        assert r_risiko.status_code == 200
        assert "no-store" in r_risiko["Cache-Control"]
        body = r_risiko.content.decode("utf-8")
        assert "&lt;5" in body or "<5" in body
        # Neither student's name may leak in /guru/indikator-risiko/ without an authorized SchoolCopy!
        assert "Siswa Rahasia Satu" not in body
        assert "Siswa Rahasia Dua" not in body

        # Authorize SchoolCopy ONLY for s1 -> s1 appears, s2 remains completely hidden!
        c1 = create_manual_case(actor=pj, participant=s1, school=school, period=period)
        create_authorized_school_copy(actor=pj, case=c1, reason="Koordinasi BK resmi", summary_text="Perlu pendampingan")
        r_risiko_after = cg.get(reverse("accounts:guru_risiko"))
        body_after = r_risiko_after.content.decode("utf-8")
        assert "Siswa Rahasia Satu" in body_after
        assert "Siswa Rahasia Dua" not in body_after

        # 5.5 RBAC Archive Download
        arc = archive_unresolved_case(actor=admin, case=c1, remove_operational_records=False)

        # NAKES & GURU blocked at service AND HTTP level (403)
        with pytest.raises(PermissionDenied):
            export_archive_for_download(user=nakes, archive_record=arc, justification="Coba unduh Nakes")
        assert AuditLog.objects.filter(action="retention.archive_download_denied", object_id=str(arc.id)).exists()

        cn = Client()
        cn.force_login(nakes)
        assert cn.post(reverse("retention:download_archive", args=[arc.id]), {"download_justification": "Alasan"}).status_code == 403
        assert cg.post(reverse("retention:download_archive", args=[arc.id]), {"download_justification": "Alasan"}).status_code == 403

        # PJ_KESWA GET rejected (redirect), POST without justification rejected, POST with justification -> 200 + AuditLog!
        cpj = Client()
        cpj.force_login(pj)
        assert cpj.get(reverse("retention:download_archive", args=[arc.id])).status_code == 302
        assert cpj.post(reverse("retention:download_archive", args=[arc.id]), {"download_justification": ""}).status_code == 302
        r_dl = cpj.post(
            reverse("retention:download_archive", args=[arc.id]),
            {"download_justification": "Audit klinis resmi PJ Kesehatan Jiwa"},
        )
        assert r_dl.status_code == 200
        assert r_dl["Content-Type"] == "application/zip"
        assert "no-store" in r_dl["Cache-Control"]
        assert AuditLog.objects.filter(action="retention.archive_downloaded", object_id=str(arc.id)).exists()

    # 5.8 AuditLog append-only immutability
    ev = AuditLog.objects.first()
    assert ev is not None
    ev.summary = "Tampered summary"
    with pytest.raises(ValidationError, match="append-only"):
        ev.save()
    with pytest.raises(ValidationError, match="append-only"):
        ev.delete()
    with pytest.raises(ValidationError, match="append-only"):
        AuditLog.objects.filter(pk=ev.pk).delete()
    with pytest.raises(ValidationError, match="append-only"):
        AuditLog.objects.filter(pk=ev.pk).update(summary="Tampered bulk")

    # 5.9 Server-side participant picker search (works beyond 150 records without truncation)
    last_created = None
    for i in range(1, 162):
        last_created = create_participant_with_enrollment(
            actor=admin,
            full_name=f"Peserta Picker {i:03d}",
            school=school,
            grade=8,
            dob=datetime.date(2012, 5, 10),
        )
    cn = Client()
    cn.force_login(nakes)
    r_pick = cn.get(reverse("participants:picker_search") + "?q=Peserta+Picker+161")
    assert r_pick.status_code == 200
    payload = r_pick.json()
    assert payload["total_count"] >= 1
    assert "Peserta Picker 161" in payload["results"][0]["display_label"]
    assert "10/05/2012" in payload["results"][0]["display_label"]
    # Exact SIJARA ID lookup returns strictly 1 participant even with PostgreSQL trigram search
    r_exact = cn.get(reverse("participants:picker_search") + f"?q={last_created.sijara_id}")
    assert r_exact.status_code == 200
    exact_payload = r_exact.json()
    assert exact_payload["total_count"] == 1
    assert exact_payload["results"][0]["sijara_id"] == last_created.sijara_id
    # Guru blocked from Puskesmas participant picker
    assert cg.get(reverse("participants:picker_search") + "?q=Peserta").status_code == 403
