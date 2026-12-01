
"""Comprehensive automated test suite for SIJARA P06 — Stage S6: Data Retention, Encrypted Archive & Governance (v0.7.0)."""
import datetime
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.export_services import generate_report_run
from apps.analytics.models import DatasetType, ReportRun
from apps.cases.models import FollowUpCase
from apps.cases.selectors import get_case_dashboard_stats
from apps.cases.services import create_case_from_screening, create_referral
from apps.documentation.models import FollowUpRecord
from apps.documentation.services import create_follow_up_record
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.retention.archive_services import (
    archive_unresolved_case,
    restore_archived_case,
    rotate_archive_record_key,
    verify_and_read_archive,
)
from apps.retention.crypto import decrypt_archive_bytes, encrypt_archive_bytes, rotate_archive_envelope
from apps.retention.export_services import create_retention_export, verify_retention_export
from apps.retention.models import (
    DeletionManifest,
    LegalHold,
    LifecycleEvent,
    LifecycleState,
    RetentionExport,
)
from apps.retention.policies import (
    classify_record_date,
    get_active_retention_policy,
    place_legal_hold,
    update_retention_policy,
)
from apps.retention.purge_services import (
    create_retention_batch,
    execute_authorized_purge,
    generate_purge_preview,
    purge_expired_report_run_files,
    reconcile_backup_restoration,
)
from apps.schools.models import School, SchoolMembership
from apps.screening.mmys_reference import MMYS_10_18_SCORING_RULES
from apps.screening.services import (
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    validate_algorithm_version,
)


def _make_user(email: str, role: str, *, school: School | None = None) -> User:
    u = User.objects.create_user(
        email=email,
        full_name=f"User {role} {email.split('@')[0]}",
        password="StrongPassword123!",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        assigned_school=school,
    )
    if school is not None:
        SchoolMembership.objects.get_or_create(user=u, school=school)
    return u


def _make_period(code: str, label: str, year: int) -> ReportingPeriod:
    return ReportingPeriod.objects.create(
        code=code,
        label=label,
        year=year,
        month=11,
        start_date=datetime.date(year, 11, 1),
        end_date=datetime.date(year, 11, 30),
    )


def _activate_sim_mmys(admin: User):
    inst, _ = ensure_default_mmys_instrument()
    algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number="v1.0-s6",
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Buku Saku 2026",
        change_description="Simulasi S6",
    )
    validate_algorithm_version(admin_user=admin, algo=algo)
    return activate_simulation_version(admin_user=admin, algo=algo)


def test_p06_archive_aes256gcm_encryption_tamper_and_key_rotation(settings):
    """Verify dedicated ARCHIVE_ENCRYPTION_KEY separate from NIK key, tamper rejection, and versioned key rotation."""
    assert settings.ARCHIVE_ENCRYPTION_KEY != settings.NIK_ENCRYPTION_KEY
    settings.ARCHIVE_ENCRYPTION_KEY = "archive-key-v1-secret"
    settings.ARCHIVE_ENCRYPTION_KEY_ID = "ak1"
    settings.ARCHIVE_ENCRYPTION_KEY_PREVIOUS = ""

    raw = b"SIJARA encrypted archive package synthetic bytes"
    env, kid, enc_sha = encrypt_archive_bytes(raw)
    assert kid == "ak1"
    assert raw not in env

    pt, used_kid = decrypt_archive_bytes(env, expected_encrypted_sha256=enc_sha)
    assert pt == raw
    assert used_kid == "ak1"

    # Tampered ciphertext fails SHA-256 and AES-GCM tag verification
    tampered = env[:-1] + bytes([env[-1] ^ 0xFF])
    with pytest.raises(ValidationError):
        decrypt_archive_bytes(tampered, expected_encrypted_sha256=enc_sha)
    with pytest.raises(ValidationError):
        decrypt_archive_bytes(tampered)

    # Rotate to ak2 while keeping ak1 in PREVIOUS
    settings.ARCHIVE_ENCRYPTION_KEY = "archive-key-v2-secret"
    settings.ARCHIVE_ENCRYPTION_KEY_ID = "ak2"
    settings.ARCHIVE_ENCRYPTION_KEY_PREVIOUS = "ak1:archive-key-v1-secret"

    new_env, new_kid, new_sha = rotate_archive_envelope(env, expected_encrypted_sha256=enc_sha)
    assert new_kid == "ak2"
    pt2, kid2 = decrypt_archive_bytes(new_env, expected_encrypted_sha256=new_sha)
    assert pt2 == raw
    assert kid2 == "ak2"


def test_p06_retention_date_classification_calendar_rollover_and_leap_year():
    """Verify 2-year operational window (2026 & 2025 active, <=2024 expired, leap year, missing/invalid -> REVIEW_REQUIRED)."""
    assert classify_record_date(datetime.date(2026, 5, 1), reference_year=2026) == LifecycleState.ACTIVE
    assert classify_record_date(datetime.date(2025, 1, 1), reference_year=2026) == LifecycleState.ACTIVE
    assert classify_record_date(datetime.date(2024, 12, 31), reference_year=2026) == "EXPIRED"
    assert classify_record_date(datetime.date(2024, 2, 29), reference_year=2026) == "EXPIRED"  # Leap year
    assert classify_record_date(datetime.date(2022, 6, 15), reference_year=2026) == "EXPIRED"
    assert classify_record_date(None, reference_year=2026) == LifecycleState.REVIEW_REQUIRED
    assert classify_record_date(datetime.date(1899, 1, 1), reference_year=2026) == LifecycleState.REVIEW_REQUIRED


@pytest.mark.django_db
def test_p06_unresolved_case_archive_integrity_rotation_and_controlled_restoration(tmp_path, settings):
    """Archive unresolved 2024 case encrypted with AES-256-GCM, hide from active counts, rotate key, and restore by PJ Keswa only."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"
    settings.ARCHIVE_ENCRYPTION_KEY = "arc-test-k1"
    settings.ARCHIVE_ENCRYPTION_KEY_ID = "ak1"
    settings.ARCHIVE_ENCRYPTION_KEY_PREVIOUS = ""

    admin = _make_user("admin.arc@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj.arc@sijara.local", User.Role.PJ_KESWA)
    nakes = _make_user("nakes.arc@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    guru = _make_user("guru.arc@sijara.local", User.Role.GURU, school=school)
    p2024 = _make_period("NOV-2024", "November 2024", 2024)
    _activate_sim_mmys(admin)

    pt = create_participant_with_enrollment(
        actor=admin, full_name="Siswa Kasus 2024", school=school, grade=8, nik_plain="3174060101100088"
    )
    scr = record_screening_encounter(
        actor=admin, participant=pt, school=school, period=p2024, screening_date=datetime.date(2024, 11, 10),
        raw_responses={"Q1": "Ya", "Q2": "Ya", "Q3": "Ya", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak", "Q8": "Ya"},
    )
    case = create_case_from_screening(actor=admin, screening=scr, notes="Catatan klinis rahasia sintetis")
    create_follow_up_record(actor=admin, case=case, activity_type=FollowUpRecord.ActivityType.PARENT_CONTACT, description="Kontak keluarga 2024")
    create_referral(actor=admin, case=case, destination_facility="RSUD Pasar Minggu", referral_reason="Evaluasi")

    # Archive unresolved 2024 case (idempotent on second call)
    arc = archive_unresolved_case(actor=admin, case=case)
    arc_dup = archive_unresolved_case(actor=admin, case=case)
    assert arc.id == arc_dup.id
    assert arc.archive_code.startswith("ARC-")
    assert arc.original_case_code == case.case_code
    assert arc.original_screening_code == scr.screening_code
    # Non-sensitive manifest must NEVER leak plaintext NIK or clinical notes
    manifest_str = str(arc.non_sensitive_manifest)
    assert "3174060101100088" not in manifest_str
    assert "Catatan klinis rahasia" not in manifest_str

    # Archived case is excluded from ordinary active-case counts, and status is NOT auto-closed
    case.refresh_from_db()
    assert case.is_archived is True
    assert case.status == FollowUpCase.Status.PENDING_REVIEW
    assert get_case_dashboard_stats(user=admin)["active_cases"] == 0

    # NAKES can read-only verify/inspect archive; GURU is blocked
    zip_bytes, bundle = verify_and_read_archive(user=nakes, archive_record=arc)
    assert len(zip_bytes) > 0
    assert bundle["case"]["case_code"] == case.case_code
    with pytest.raises(PermissionDenied):
        verify_and_read_archive(user=guru, archive_record=arc)

    # Rotate key on stored archive file
    settings.ARCHIVE_ENCRYPTION_KEY = "arc-test-k2"
    settings.ARCHIVE_ENCRYPTION_KEY_ID = "ak2"
    settings.ARCHIVE_ENCRYPTION_KEY_PREVIOUS = "ak1:arc-test-k1"
    rotate_archive_record_key(admin_user=admin, archive_record=arc)
    arc.refresh_from_db()
    assert arc.encryption_key_id == "ak2"

    # Restoration RBAC: NAKES & GURU blocked; PJ_KESWA allowed with mandatory reason; duplicate restore blocked
    with pytest.raises(PermissionDenied):
        restore_archived_case(actor=nakes, archive_record=arc, reason="Nakes tidak boleh restorasi")
    with pytest.raises(PermissionDenied):
        restore_archived_case(actor=guru, archive_record=arc, reason="Guru dilarang")
    with pytest.raises(ValidationError):
        restore_archived_case(actor=pj, archive_record=arc, reason="")

    restored_case = restore_archived_case(actor=pj, archive_record=arc, reason="Evaluasi lanjutan orang tua di 2026")
    assert restored_case.id == case.id
    assert restored_case.case_code == case.case_code
    assert restored_case.is_archived is False
    assert restored_case.source_screening_id == scr.id

    with pytest.raises(ValidationError):
        restore_archived_case(actor=admin, archive_record=arc, reason="Coba duplikat restorasi")


@pytest.mark.django_db(transaction=True)
def test_p06_two_layer_purge_dry_run_legal_hold_corrupt_export_and_backup_reconciliation(tmp_path, settings):
    """Enforce 2-layer purge safeguards, dependency preservation for multi-year participant, legal hold, corrupt export block, and backup reconciliation."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"

    admin = _make_user("admin.prg@sijara.local", User.Role.ADMIN)
    nakes = _make_user("nakes.prg@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMPN 68 Jakarta", level=School.Level.SMP, kelurahan="Cipete Selatan")
    p2024 = _make_period("NOV-2024", "November 2024", 2024)
    p2026 = _make_period("NOV-2026", "November 2026", 2026)
    _activate_sim_mmys(admin)

    # Policy defaults: production_purge_approved MUST be False; non-admin cannot edit policy
    pol = get_active_retention_policy()
    assert pol.production_purge_approved is False
    with pytest.raises(PermissionDenied):
        update_retention_policy(admin_user=nakes, operational_years_retained=3)

    # Multi-year participant: has BOTH 2024 expired AND 2026 active screening
    pt_multi = create_participant_with_enrollment(actor=admin, full_name="Peserta Multi Tahun", school=school, grade=8)
    scr_2024_purgeable = record_screening_encounter(
        actor=admin, participant=pt_multi, school=school, period=p2024, screening_date=datetime.date(2024, 11, 5),
        raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
    )
    scr_2026_active = record_screening_encounter(
        actor=admin, participant=pt_multi, school=school, period=p2026, screening_date=datetime.date(2026, 11, 5),
        raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
    )

    # Second 2024 screening placed under LegalHold -> MUST NOT be purged
    pt_held = create_participant_with_enrollment(actor=admin, full_name="Peserta Legal Hold", school=school, grade=8)
    scr_2024_held = record_screening_encounter(
        actor=admin, participant=pt_held, school=school, period=p2024, screening_date=datetime.date(2024, 11, 6),
        raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
    )
    place_legal_hold(admin_user=admin, target_type=LegalHold.TargetType.SCREENING, target_id=str(scr_2024_held.id), reason="Audit hukum aktif")

    batch = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=True)

    # Purge blocked before export & preview
    with pytest.raises(ValidationError):
        execute_authorized_purge(admin_user=admin, batch=batch, justification="Belum export")

    # Export & verify SHA-256
    exp = create_retention_export(actor=admin, batch=batch, export_format=RetentionExport.Format.PACKAGE)
    assert exp.verified is True
    assert verify_retention_export(exp) is True

    # Generate Purge Preview
    prev = generate_purge_preview(admin_user=admin, batch=batch)
    assert str(scr_2024_purgeable.id) in prev["snapshot"]["screening_ids"]
    assert str(scr_2024_held.id) not in prev["snapshot"]["screening_ids"]

    # Production purge gate check (authoritative SIJARA_ENVIRONMENT=PRODUCTION while policy.production_purge_approved=False)
    with override_settings(SIJARA_ENVIRONMENT="PRODUCTION"):
        with pytest.raises(ValidationError):
            execute_authorized_purge(admin_user=admin, batch=batch, justification="Coba purge produksi terkunci", dry_run=False)

    # Corrupt export file on disk -> purge MUST be blocked!
    exp_path = Path(settings.PRIVATE_STORAGE_ROOT) / exp.stored_relative_path
    orig_bytes = exp_path.read_bytes()
    exp_path.write_bytes(b"corrupted_data")
    with pytest.raises(ValidationError):
        execute_authorized_purge(admin_user=admin, batch=batch, justification="File rusak", dry_run=False)
    exp_path.write_bytes(orig_bytes)

    # Dry-run MUST NOT delete anything
    dry_res = execute_authorized_purge(admin_user=admin, batch=batch, justification="Uji dry-run", dry_run=True)
    assert dry_res["dry_run"] is True
    assert ScreeningRecord.objects.filter(id=scr_2024_purgeable.id).exists()

    # Non-admin cannot execute purge
    with pytest.raises(PermissionDenied):
        execute_authorized_purge(admin_user=nakes, batch=batch, justification="Nakes dilarang", dry_run=False)

    # Execute authorized simulation purge
    purged_id = str(scr_2024_purgeable.id)
    with override_settings(DELETION_LEDGER_PATH=tmp_path / "p06_ledger.jsonl", DELETION_LEDGER_CHECKPOINT_PATH=tmp_path / "p06_cp.json"):
        res = execute_authorized_purge(admin_user=admin, batch=batch, justification="Purge simulasi terotorisasi", dry_run=False)
    assert res["deleted_screenings"] == 1
    assert not ScreeningRecord.objects.filter(id=purged_id).exists()
    # Multi-year participant, 2026 active screening, and held 2024 screening MUST ALL REMAIN INTACT!
    assert Participant.objects.filter(id=pt_multi.id).exists()
    assert ScreeningRecord.objects.filter(id=scr_2026_active.id).exists()
    assert ScreeningRecord.objects.filter(id=scr_2024_held.id).exists()
    assert DeletionManifest.objects.filter(manifest_code=res["deletion_manifest_code"]).exists()

    # Duplicate purge blocked
    with pytest.raises(ValidationError):
        execute_authorized_purge(admin_user=admin, batch=batch, justification="Ulang purge", dry_run=False)

    # Backup reconciliation prevents reintroducing permanently purged IDs
    recon = reconcile_backup_restoration(admin_user=admin, candidate_screening_ids=[purged_id, str(scr_2026_active.id)])
    assert purged_id in recon["blocked_reintroduction_ids"]
    assert str(scr_2026_active.id) in recon["allowed_restore_ids"]


@pytest.mark.django_db
def test_p06_report_run_file_expiry_and_rbac_routes(client, tmp_path, settings):
    """Verify ReportRun physical file expiry (7d sensitive / 90d non-sensitive) preserves metadata & blocks GURU on all retention routes."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"

    admin = _make_user("admin.rr@sijara.local", User.Role.ADMIN)
    nakes = _make_user("nakes.rr@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMAN 34 Jakarta", level=School.Level.SMA, kelurahan="Pondok Labu")
    guru = _make_user("guru.rr@sijara.local", User.Role.GURU, school=school)
    _activate_sim_mmys(admin)

    run_sens = generate_report_run(
        actor=admin, report_name="Sensitif 7h", dataset_type=DatasetType.PARTICIPANTS,
        export_format=ReportRun.ExportFormat.CSV, include_sensitive=True, justification="Uji expiry 7 hari",
    )
    run_std = generate_report_run(
        actor=admin, report_name="Standar 90h", dataset_type=DatasetType.SCHOOLS,
        export_format=ReportRun.ExportFormat.CSV, include_sensitive=False,
    )
    sens_path = Path(settings.PRIVATE_STORAGE_ROOT) / run_sens.stored_relative_path
    std_path = Path(settings.PRIVATE_STORAGE_ROOT) / run_std.stored_relative_path
    assert sens_path.exists() and std_path.exists()

    # After 10 days: sensitive file MUST expire & be deleted, non-sensitive file stays; metadata remains intact!
    res10 = purge_expired_report_run_files(actor=admin, now=timezone.now() + datetime.timedelta(days=10))
    assert run_sens.report_code in res10["report_codes"]
    assert not sens_path.exists()
    assert std_path.exists()
    assert ReportRun.objects.filter(id=run_sens.id).exists()
    assert LifecycleEvent.objects.filter(event_type="report_file.expired_purged", object_id=str(run_sens.id)).exists()

    # After 95 days: non-sensitive file also expires
    res95 = purge_expired_report_run_files(actor=admin, now=timezone.now() + datetime.timedelta(days=95))
    assert run_std.report_code in res95["report_codes"]
    assert not std_path.exists()

    # HTTP RBAC checks
    client.force_login(admin)
    for url in (reverse("retention:dashboard"), reverse("retention:archives"), reverse("retention:policy")):
        assert client.get(url).status_code == 200

    client.force_login(nakes)
    assert client.get(reverse("retention:archives")).status_code == 200
    assert client.get(reverse("retention:policy")).status_code == 403

    client.force_login(guru)
    for url in (reverse("retention:dashboard"), reverse("retention:archives"), reverse("retention:policy")):
        assert client.get(url).status_code == 403
