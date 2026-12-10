"""Regression tests for Phase 2: import rollback, in-file NIK dedup, staging privacy, encrypted CaseDocuments, download audit, cross-case FK validation, and full multi-page PDF exports."""
import datetime
import io
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from apps.accounts.models import User
from apps.analytics.export_services import _render_pdf
from apps.audit.services import AuditLog
from apps.cases.services import create_case_from_screening, create_manual_case
from apps.documentation.services import (
    DOC_ENVELOPE_PREFIX,
    create_authorized_school_copy,
    create_follow_up_record,
    read_private_document_bytes,
    upload_case_document,
)
from apps.imports.models import ImportBatch
from apps.imports.services import (
    _sanitize_raw_row_for_staging,
    commit_import_batch,
    rollback_import_batch,
    stage_import_batch,
)
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment
from apps.schools.models import School
from apps.screening.models import RiskIndicator, ScoringExecution, ScreeningResult
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    validate_algorithm_version,
)

pytestmark = pytest.mark.django_db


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


def _sample_pdf_bytes(text: str = "Catatan Klinis Rahasia P2") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(50, 750, text)
    c.save()
    return buf.getvalue()


def _setup_scoring_env(admin: User):
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    school = School.objects.create(name="SMPN Phase2 Test", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-P2-TEST",
        year=2026,
        label="2026 Phase 2",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    return school, period


def test_p2_rollback_scored_screening_batch_succeeds_and_case_blocks_cleanly():
    admin = _make_user("admin_p2_rb@sijara.local", User.Role.ADMIN)
    school, period = _setup_scoring_env(admin)

    csv_content = (
        "Nama Lengkap,NIK,Tanggal Lahir,Sekolah,Kelas,Tanggal Skrining,Persetujuan,Jenis Responden,Q1,Q2,Q3,Q4,Q5,Q6,Q8\n"
        f"Siswa Rollback 1,3174061111120091,10/05/2012,{school.name},8,15/05/2026,Bersedia,Mandiri,Ya,Ya,Ya,Ya,Ya,Ya,Ya\n"
    ).encode()

    batch = stage_import_batch(
        actor=admin,
        file_bytes=csv_content,
        file_name="scored_rollback.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
    )
    from apps.screening.models import AlgorithmVersion

    AlgorithmVersion.objects.filter(status=AlgorithmVersion.Status.ACTIVE_SIMULATION).update(
        supplemental_module_approved=True
    )
    commit_import_batch(actor=admin, batch=batch, supplemental_indicators_approved=True)
    assert ScreeningRecord.objects.filter(import_batch_code=batch.batch_code).count() == 1
    assert ScreeningResult.objects.count() == 1
    assert RiskIndicator.objects.count() == 1
    assert ScoringExecution.objects.count() == 1

    # Rollback MUST cleanly delete ScreeningResult/RiskIndicator/ScoringExecution before ScreeningRecord (no ProtectedError!)
    reverted = rollback_import_batch(actor=admin, batch=batch, reason="Koreksi batch hasil skrining")
    assert reverted >= 1
    assert ScreeningRecord.objects.filter(import_batch_code=batch.batch_code).count() == 0
    assert ScreeningResult.objects.count() == 0
    assert RiskIndicator.objects.count() == 0
    assert ScoringExecution.objects.count() == 0

    # Now re-import and open a FollowUpCase -> rollback MUST block cleanly with ValidationError (not ProtectedError)
    batch2 = stage_import_batch(
        actor=admin,
        file_bytes=csv_content,
        file_name="scored_rollback_2.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
    )
    commit_import_batch(actor=admin, batch=batch2)
    scr = ScreeningRecord.objects.get(import_batch_code=batch2.batch_code)
    create_case_from_screening(actor=admin, screening=scr)

    with pytest.raises(ValidationError, match="FollowUpCase"):
        rollback_import_batch(actor=admin, batch=batch2, reason="Harus diblokir karena sudah ada kasus")


def test_p2_in_file_duplicate_nik_in_screening_results_does_not_crash():
    admin = _make_user("admin_p2_dup@sijara.local", User.Role.ADMIN)
    school, period = _setup_scoring_env(admin)

    csv_content = (
        "Nama Lengkap,NIK,Sekolah,Kelas,Tanggal Skrining,Persetujuan,Q1,Q2,Q3,Q4,Q5,Q6\n"
        f"Siswa Dobel,3174061111120092,{school.name},7,10/05/2026,Bersedia,Tidak,Tidak,Tidak,Tidak,Tidak,Tidak\n"
        f"Siswa Dobel,3174061111120092,{school.name},7,20/05/2026,Bersedia,Ya,Tidak,Tidak,Tidak,Tidak,Tidak\n"
    ).encode()

    batch = stage_import_batch(
        actor=admin,
        file_bytes=csv_content,
        file_name="dup_nik_screening.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
    )
    from apps.screening.models import AlgorithmVersion

    AlgorithmVersion.objects.filter(status=AlgorithmVersion.Status.ACTIVE_SIMULATION).update(
        supplemental_module_approved=True
    )
    commit_import_batch(actor=admin, batch=batch, supplemental_indicators_approved=True)
    assert Participant.objects.filter(full_name="Siswa Dobel").count() == 1
    assert ScreeningRecord.objects.filter(import_batch_code=batch.batch_code).count() == 2


def test_p2_staging_masks_unmapped_nik_and_preserves_mismapped_non_nik():
    raw = {
        "Kolom_A": "Siswa Uji",
        "Kolom_Unmapped_KTP": "3174061111120099",
        "Kolom_Mismapped_NISN": "0012345678",
    }
    sanitized = _sanitize_raw_row_for_staging(raw, nik_col="Kolom_Mismapped_NISN")
    # Unmapped 16-digit NIK MUST be masked
    assert "3174061111120099" not in str(sanitized)
    assert sanitized["Kolom_Unmapped_KTP"] == "3174••••••••0099"
    # Mis-mapped non-NIK column MUST be preserved so remapping does not lose data
    assert sanitized["Kolom_Mismapped_NISN"] == "0012345678"


def test_p2_case_document_encrypted_at_rest_audited_on_download_and_cross_case_fk_blocked():
    admin = _make_user("admin_p2_doc@sijara.local", User.Role.ADMIN)
    school, period = _setup_scoring_env(admin)

    p1 = create_participant_with_enrollment(actor=admin, full_name="Peserta Kasus A", school=school, grade=8)
    p2 = create_participant_with_enrollment(actor=admin, full_name="Peserta Kasus B", school=school, grade=8)
    case_a = create_manual_case(actor=admin, participant=p1, school=school, period=period)
    case_b = create_manual_case(actor=admin, participant=p2, school=school, period=period)

    pdf_plain = _sample_pdf_bytes("RAHASIA_KLINIS_ENKRIPSI_P2")
    doc_a = upload_case_document(
        actor=admin,
        case=case_a,
        file_bytes=pdf_plain,
        original_filename="rahasia_a.pdf",
    )

    # Stored file on disk MUST be encrypted (SIJARA_DOC_V1 envelope, no %PDF- plaintext header)
    disk_bytes = (Path(settings.PRIVATE_STORAGE_ROOT) / doc_a.stored_relative_path).read_bytes()
    assert disk_bytes.startswith(DOC_ENVELOPE_PREFIX)
    assert b"%PDF-" not in disk_bytes

    # Authorized download decrypts transparently AND logs AuditLog(action='document.downloaded')
    downloaded = read_private_document_bytes(user=admin, doc=doc_a)
    assert downloaded == pdf_plain
    assert AuditLog.objects.filter(action="document.downloaded", object_id=str(doc_a.id)).exists()

    # Cross-case FK validation: FollowUpRecord from Case B cannot link to Case A document
    fu_b = create_follow_up_record(
        actor=admin, case=case_b, activity_type="INITIAL_REVIEW", description="Tindak lanjut B"
    )
    with pytest.raises(ValidationError, match="kasus yang sama"):
        upload_case_document(
            actor=admin,
            case=case_a,
            file_bytes=pdf_plain,
            original_filename="cross_fk.pdf",
            related_follow_up=fu_b,
        )

    # Cross-case FK validation: source_document from Case A cannot authorize school copy for Case B
    with pytest.raises(ValidationError, match="kasus yang sama"):
        create_authorized_school_copy(
            actor=admin,
            case=case_b,
            reason="Uji lintas kasus",
            source_document=doc_a,
            summary_text="Ringkasan",
        )


def test_p2_pdf_export_does_not_truncate_at_250_rows():
    headers = ["No", "Nama", "Sekolah"]
    rows = [[str(i), f"Peserta {i}", "SMPN Cilandak"] for i in range(1, 311)]
    pdf_bytes = _render_pdf(
        headers,
        rows,
        report_name="Uji 310 Baris",
        sim_banner="",
        report_code="RPT-P2-310",
        period_label="2026",
        denom_source="Auto",
        algo_versions=["MMYS_10_18 v1.0"],
    )
    reader = PdfReader(io.BytesIO(pdf_bytes))
    all_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert len(reader.pages) >= 7
    assert "Peserta 310" in all_text
