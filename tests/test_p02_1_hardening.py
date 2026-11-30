"""P02.1 Hardening & Audit Verification Test Suite (Section 13)."""
import datetime
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
import openpyxl
import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
from apps.accounts.models import User
from apps.audit.services import AuditLog
from apps.imports.models import ImportBatch, ImportBatchEffect, ImportRow
from apps.imports.services import (
    cancel_import_batch,
    commit_import_batch,
    resolve_review_row,
    rollback_import_batch,
    stage_import_batch,
    update_batch_mapping,
)
from apps.participants.models import Enrollment, Participant, ReportingPeriod, ScreeningRecord, TargetMember, TargetSet
from apps.participants.security import decrypt_nik, encrypt_nik, hash_nik
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.schools.models import School, SchoolAlias


@pytest.fixture
def staff_user(db):
    return User.objects.create_user(
        email="pj.audit@sijara.local",
        full_name="PJ Audit",
        password="StrongPassword2026!",
        role=User.Role.PJ_KESWA,
        approval_status=User.ApprovalStatus.APPROVED,
    )


@pytest.mark.django_db
def test_p02_1_nik_aes256gcm_tamper_wrong_key_and_rotation(staff_user):
    nik = "3174061205120001"
    token = encrypt_nik(nik)
    assert token.startswith("v2:k1:")
    assert nik not in token
    assert decrypt_nik(token) == nik

    # Tampered ciphertext must fail authentication tag
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(ValueError):
        decrypt_nik(tampered)

    # Wrong key fails safely
    with override_settings(NIK_ENCRYPTION_KEY="completely-different-wrong-key-32bytes"):
        with pytest.raises(ValueError):
            decrypt_nik(token)

    # Key rotation: rotate from k1 -> k2 while keeping k1 in NIK_ENCRYPTION_KEY_PREVIOUS
    p = create_participant_with_enrollment(
        actor=staff_user,
        full_name="Peserta Rotasi (Fiktif)",
        school=School.objects.create(name="SMP Rotasi", level=School.Level.SMP),
        grade=8,
        nik_plain=nik,
    )
    old_token = p.nik_encrypted
    with override_settings(
        NIK_ENCRYPTION_KEY="new-key-k2-material-32-bytes-minimum",
        NIK_ENCRYPTION_KEY_ID="k2",
        NIK_ENCRYPTION_KEY_PREVIOUS=staff_user._meta.app_label and "django-insecure-sijara-local-dev-only-change-in-production",
        NIK_HASH_PEPPER="new-pepper-v2-32-bytes-minimum-key",
    ):
        # Set previous key explicitly to default base SECRET_KEY used during encrypt_nik above
        from django.conf import settings
        with override_settings(NIK_ENCRYPTION_KEY_PREVIOUS=settings.SECRET_KEY):
            call_command("rotate_nik_keys")
            p.refresh_from_db()
            assert p.nik_encrypted.startswith("v2:k2:")
            assert p.nik_encrypted != old_token
            assert p.get_nik() == nik
            assert p.nik_hash == hash_nik(nik)


@pytest.mark.django_db
def test_p02_1_no_plaintext_nik_in_import_staging_or_audit(staff_user):
    School.objects.create(name="SMP A (Fiktif)", level=School.Level.SMP)
    nik = "3174069988776655"
    csv_bytes = (
        "Nama Siswa,NIK,Sekolah,Kelas\n"
        f"Siswa Rahasia,{nik},SMP A (Fiktif),8\n"
    ).encode("utf-8")
    batch = stage_import_batch(
        actor=staff_user,
        file_bytes=csv_bytes,
        file_name="nik_staging.csv",
        dataset_type=ImportBatch.DatasetType.PARTICIPANTS,
    )
    row = batch.rows.first()
    assert nik not in str(row.raw_data)
    assert nik not in str(row.normalized_data)
    assert "3174••••••••6655" in str(row.raw_data)
    commit_import_batch(actor=staff_user, batch=batch)
    p = Participant.objects.get(full_name="Siswa Rahasia")
    # Plaintext NIK recoverable ONLY via authorized get_nik() for export
    assert p.get_nik() == nik
    assert not AuditLog.objects.filter(summary__icontains=nik).exists()


@pytest.mark.django_db
def test_p02_1_school_import_individual_targets_and_rollback(staff_user):
    # 1. School import + rollback
    sch_csv = (
        "Nama Sekolah,NPSN,Jenjang,Kelurahan,Alamat\n"
        "SMP Baru (Fiktif),20109999,SMP,Cipete Selatan,Jl. Baru 1\n"
    ).encode("utf-8")
    b_sch = stage_import_batch(
        actor=staff_user, file_bytes=sch_csv, file_name="sekolah.csv", dataset_type=ImportBatch.DatasetType.SCHOOLS
    )
    assert commit_import_batch(actor=staff_user, batch=b_sch) == 1
    sch = School.objects.get(npsn="20109999")
    assert rollback_import_batch(actor=staff_user, batch=b_sch, reason="Uji rollback sekolah") == 1
    assert not School.objects.filter(id=sch.id).exists()

    # Re-create school for individual target test
    sch = School.objects.create(name="SMP Target (Fiktif)", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-IND", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )
    existing = create_participant_with_enrollment(
        actor=staff_user, full_name="Peserta Lama", school=sch, grade=8, nik_plain="3174061111222233"
    )

    # 2. Individual target import for EXISTING participant (must NOT skip or duplicate!)
    ind_csv = (
        "Nama Siswa,NIK,Sekolah,Kelas\n"
        "Peserta Lama,3174061111222233,SMP Target (Fiktif),8\n"
    ).encode("utf-8")
    b_ind = stage_import_batch(
        actor=staff_user, file_bytes=ind_csv, file_name="ind_target.csv",
        dataset_type=ImportBatch.DatasetType.INDIVIDUAL_TARGETS, period=period,
    )
    assert b_ind.valid_rows == 1
    commit_import_batch(actor=staff_user, batch=b_ind)
    assert Participant.objects.filter(id=existing.id).count() == 1
    assert TargetMember.objects.filter(participant=existing).count() == 1

    # Rollback removes only TargetMember, preserving existing participant!
    rollback_import_batch(actor=staff_user, batch=b_ind, reason="Batal target individu")
    assert TargetMember.objects.filter(participant=existing).count() == 0
    assert Participant.objects.filter(id=existing.id).exists()


@pytest.mark.django_db
def test_p02_1_aggregate_target_update_and_enrichment_rollback(staff_user):
    sch = School.objects.create(name="SMP Enrich", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-AGG", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )
    ts = TargetSet.objects.create(school=sch, period=period, instrument_code="MMYS_10_18", target_count=100, source_info="Awal")

    agg_csv = "Sekolah,Jumlah Sasaran\nSMP Enrich,250\n".encode("utf-8")
    b_agg = stage_import_batch(
        actor=staff_user, file_bytes=agg_csv, file_name="agg.csv",
        dataset_type=ImportBatch.DatasetType.AGGREGATE_TARGETS, period=period,
    )
    commit_import_batch(actor=staff_user, batch=b_agg)
    ts.refresh_from_db()
    assert ts.target_count == 250
    rollback_import_batch(actor=staff_user, batch=b_agg, reason="Kembalikan target awal")
    ts.refresh_from_db()
    assert ts.target_count == 100
    assert ts.source_info == "Awal"


@pytest.mark.django_db
def test_p02_1_idempotency_q1_q11_and_consent_unknown(staff_user):
    sch = School.objects.create(name="SMP Q11", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-Q11", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )
    # Note: NO consent column -> must remain UNKNOWN (never OBTAINED)! Preserves Q1..Q11!
    csv_bytes = (
        "Nama Siswa,NIK,Sekolah,Kelas,Tanggal Skrining,Q1,Q7,Q8,Q11\n"
        "Anak Q11,3174060000111122,SMP Q11,8,30/11/2026,Ya,Tidak,Ya,Tidak\n"
    ).encode("utf-8")
    b1 = stage_import_batch(
        actor=staff_user, file_bytes=csv_bytes, file_name="q11.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS, period=period,
    )
    commit_import_batch(actor=staff_user, batch=b1)
    scr = ScreeningRecord.objects.get(import_batch_code=b1.batch_code)
    assert scr.consent_status == ScreeningRecord.ConsentStatus.UNKNOWN
    assert scr.consent_given is False
    assert scr.raw_responses["q1"] == "Ya"
    assert scr.raw_responses["q7"] == "Tidak"
    assert scr.raw_responses["q8"] == "Ya"
    assert scr.raw_responses["q11"] == "Tidak"

    # Re-importing identical file is blocked by default
    b2 = stage_import_batch(
        actor=staff_user, file_bytes=csv_bytes, file_name="q11.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS, period=period,
    )
    assert b2.duplicate_of_batch_code == b1.batch_code
    with pytest.raises(ValidationError):
        commit_import_batch(actor=staff_user, batch=b2)

    # Explicit override succeeds and logs audit
    commit_import_batch(actor=staff_user, batch=b2, override_duplicate=True, override_reason="Re-import terotorisasi")
    assert AuditLog.objects.filter(action="import.duplicate_override").exists()


@pytest.mark.django_db
def test_p02_1_rollback_blocks_participant_with_subsequent_screening(staff_user):
    sch = School.objects.create(name="SMP Dep", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-DEP", year=2026, label="2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31)
    )
    csv_bytes = "Nama Siswa,Sekolah,Kelas\nPeserta Dep,SMP Dep,8\n".encode("utf-8")
    b = stage_import_batch(actor=staff_user, file_bytes=csv_bytes, file_name="dep.csv")
    commit_import_batch(actor=staff_user, batch=b)
    p = Participant.objects.get(full_name="Peserta Dep")

    # Add a subsequent screening outside this batch -> rollback MUST be blocked automatically!
    record_screening_encounter(
        actor=staff_user, participant=p, school=sch, period=period, screening_date=datetime.date(2026, 11, 30)
    )
    with pytest.raises(ValidationError):
        rollback_import_batch(actor=staff_user, batch=b, reason="Coba hapus")
    assert Participant.objects.filter(id=p.id).exists()


@pytest.mark.django_db
def test_p02_1_state_machine_and_file_validation_limits(staff_user):
    # ZIP bomb / oversized uncompressed check
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/workbook.xml", b"0" * (51 * 1024 * 1024))
    with pytest.raises(ValidationError):
        stage_import_batch(actor=staff_user, file_bytes=buf.getvalue(), file_name="bomb.xlsx")

    # Invalid worksheet / invalid header row
    wb = openpyxl.Workbook()
    wb.active.append(["Nama", "Sekolah"])
    wb.active.append(["A", "B"])
    b_xlsx = io.BytesIO()
    wb.save(b_xlsx)
    with pytest.raises(ValidationError):
        stage_import_batch(actor=staff_user, file_bytes=b_xlsx.getvalue(), file_name="ok.xlsx", sheet_name="TidakAda")
    with pytest.raises(ValidationError):
        stage_import_batch(actor=staff_user, file_bytes=b_xlsx.getvalue(), file_name="ok.xlsx", header_row=99)

    # Cancelled batch cannot commit or remap
    School.objects.create(name="SMP State", level=School.Level.SMP)
    b = stage_import_batch(actor=staff_user, file_bytes="Nama,Sekolah\nX,SMP State\n".encode("utf-8"), file_name="s.csv")
    cancel_import_batch(actor=staff_user, batch=b)
    with pytest.raises(ValidationError):
        commit_import_batch(actor=staff_user, batch=b)
    with pytest.raises(ValidationError):
        update_batch_mapping(actor=staff_user, batch=b, column_map={})


@pytest.mark.django_db
def test_p02_1_unique_sijara_id_sequence_generation(staff_user):
    sch = School.objects.create(name="SMP Seq", level=School.Level.SMP)
    ids = set()
    for i in range(10):
        p = create_participant_with_enrollment(actor=staff_user, full_name=f"Seq {i}", school=sch, grade=7)
        ids.add(p.sijara_id)
    assert len(ids) == 10
