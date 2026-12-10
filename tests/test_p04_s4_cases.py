"""Comprehensive automated test suite for SIJARA P04 — Stage S4: Case Tracking & Documentation Management (v0.5.0)."""
import datetime
import io

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from openpyxl import load_workbook
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from apps.accounts.models import User
from apps.audit.services import AuditLog
from apps.cases.exports import export_cases_dataset
from apps.cases.models import CaseStatusTransition, FollowUpCase, ReferralRecord
from apps.cases.selectors import get_case_dashboard_stats, get_case_timeline, search_cases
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
from apps.documentation.models import FollowUpRecord, Visibility
from apps.documentation.services import (
    create_authorized_school_copy,
    create_follow_up_record,
    read_private_document_bytes,
    upload_case_document,
    validate_attachment_file,
)
from apps.notifications.models import Notification
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.schools.models import School, SchoolMembership
from apps.screening.mmys_reference import MMYS_10_18_SCORING_RULES
from apps.screening.services import (
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    recalculate_all_for_algorithm,
    validate_algorithm_version,
)


def _make_user(email: str, role: str, *, school: School | None = None) -> User:
    u = User.objects.create_user(
        email=email,
        full_name=f"Staf {role} {email.split('@')[0]}",
        password="StrongPassword123!",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        assigned_school=school,
    )
    if school is not None:
        SchoolMembership.objects.get_or_create(user=u, school=school)
    return u


def _make_period() -> ReportingPeriod:
    return ReportingPeriod.objects.create(
        label="November 2026",
        year=2026,
        month=11,
        start_date=datetime.date(2026, 11, 1),
        end_date=datetime.date(2026, 11, 30),
    )


def _activate_sim_mmys(admin: User, version: str = "v1.0-s4"):
    inst, _ = ensure_default_mmys_instrument()
    algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number=version,
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Buku Saku 2026",
        change_description=f"Simulasi {version}",
    )
    validate_algorithm_version(admin_user=admin, algo=algo)
    return activate_simulation_version(admin_user=admin, algo=algo)


def _sample_png_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (40, 40), color=(19, 93, 83))
    img.save(buf, format="PNG")
    return buf.getvalue()


def _sample_pdf_bytes(text: str = "Dokumen Sintetis SIJARA") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(50, 750, text)
    c.save()
    return buf.getvalue()


@pytest.mark.django_db
def test_p04_case_creation_q7_q11_snapshot_dedup_and_historical_preservation():
    """Create 1 case linking all Q7-Q11 states, block accidental duplicate, preserve history across recalculation."""
    admin = _make_user("admin.c1@sijara.local", User.Role.ADMIN)
    nakes = _make_user("nakes.c1@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    period = _make_period()
    from apps.screening.models import AlgorithmVersion

    algo_s4 = _activate_sim_mmys(admin, "v1.0-s4")
    AlgorithmVersion.objects.filter(pk=algo_s4.pk).update(supplemental_module_approved=True)

    p = create_participant_with_enrollment(
        actor=nakes, full_name="Siswa Kasus S4", school=school, grade=8, dob=datetime.date(2012, 5, 10), nik_plain="3174060101120011"
    )
    scr = record_screening_encounter(
        actor=nakes,
        participant=p,
        school=school,
        period=period,
        screening_date=datetime.date(2026, 11, 15),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        supplemental_indicators_approved=True,
        raw_responses={
            "Q1": "Ya", "Q2": "Ya", "Q3": "Ya",
            "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak",
            "Q7": "Tidak",       # NEGATIVE
            "Q8": "Ya",          # POSITIVE (triggers safety_assessment_flag)
            "Q9": "",            # MISSING
            "Q10": "Mungkin",    # INVALID
            "Q11": "Ya",         # POSITIVE
        },
    )

    case = create_case_from_screening(actor=nakes, screening=scr)
    assert case.case_code.startswith("CASE-")
    assert case.status == FollowUpCase.Status.PENDING_REVIEW
    assert case.priority == FollowUpCase.Priority.UNASSIGNED_REVIEW
    assert case.get_priority_display() == "Menunggu Penilaian Prioritas Staf"
    assert case.requires_human_priority_review is True
    assert case.safety_assessment_flag is True
    assert case.next_follow_up_date is None  # Never invents clinical deadline
    assert case.source_q7_q11_snapshot["q7"]["state"] == "NEGATIVE"
    assert case.source_q7_q11_snapshot["q8"]["state"] == "POSITIVE"
    assert case.source_q7_q11_snapshot["q9"]["state"] == "MISSING"
    assert case.source_q7_q11_snapshot["q10"]["state"] == "INVALID"
    assert case.source_q7_q11_snapshot["q11"]["state"] == "POSITIVE"
    assert set(case.linked_risk_indicators.values_list("question_code", flat=True)) == {"q8", "q11"}

    # Accidental duplicate blocked
    with pytest.raises(ValidationError):
        create_case_from_screening(actor=nakes, screening=scr)

    # Explicit additional episode requires reason
    with pytest.raises(ValidationError):
        create_case_from_screening(actor=nakes, screening=scr, allow_additional_episode=True, additional_episode_reason="")

    case2 = create_case_from_screening(
        actor=nakes,
        screening=scr,
        allow_additional_episode=True,
        additional_episode_reason="Episode lanjutan setelah evaluasi ulang orang tua",
    )
    assert case2.episode_number == 2

    # Recalculation under a newer algorithm version does NOT overwrite original case historical snapshot
    algo_v2 = _activate_sim_mmys(admin, "v1.1-s4")
    recalculate_all_for_algorithm(admin_user=admin, algo=algo_v2)
    case.refresh_from_db()
    assert "v1.0-s4" in case.source_algorithm_version_label
    assert case.source_anxiety_category == "BERAT"


@pytest.mark.django_db
def test_p04_workflow_closure_guard_reopening_and_pj_keswa_notification():
    """Enforce valid transitions, mandatory FollowUpRecord+closure_reason, and PJ Keswa notification on NAKES reopen."""
    admin = _make_user("admin.wf@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj.wf@sijara.local", User.Role.PJ_KESWA)
    nakes1 = _make_user("nakes1.wf@sijara.local", User.Role.NAKES)
    nakes2 = _make_user("nakes2.wf@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMPN 68 Jakarta", level=School.Level.SMP, kelurahan="Cipete Selatan")
    period = _make_period()

    p = create_participant_with_enrollment(actor=nakes1, full_name="Siswa Alur Kasus", school=school, grade=9)
    case = create_manual_case(actor=nakes1, participant=p, school=school, period=period, assigned_staff=nakes1)

    # Assign operational priority by staff
    assign_case_priority(actor=nakes1, case=case, priority=FollowUpCase.Priority.PRIORITY, reason="Perlu pemantauan terjadwal")
    assert case.requires_human_priority_review is False

    # Invalid transition directly from PENDING_REVIEW to COMPLETED blocked
    with pytest.raises(ValidationError):
        transition_case_status(actor=nakes1, case=case, new_status=FollowUpCase.Status.COMPLETED, reason="Langsung tutup")

    # Move to UNDER_ASSESSMENT
    transition_case_status(actor=nakes1, case=case, new_status=FollowUpCase.Status.UNDER_ASSESSMENT, reason="Asesmen dimulai")

    # Closure blocked without FollowUpRecord
    with pytest.raises(ValidationError):
        transition_case_status(actor=nakes1, case=case, new_status=FollowUpCase.Status.COMPLETED, reason="Belum ada FU")

    # Add FollowUpRecord -> now closure succeeds
    fu = create_follow_up_record(
        actor=nakes1,
        case=case,
        activity_type=FollowUpRecord.ActivityType.COUNSELING,
        description="Konseling awal dengan siswa dan orang tua (data sintetis).",
        outcome="Kondisi stabil, jadwal evaluasi disepakati.",
    )
    assert fu.follow_up_code.startswith("FU-")
    transition_case_status(actor=nakes1, case=case, new_status=FollowUpCase.Status.COMPLETED, reason="Tindak lanjut tahap awal selesai")
    assert case.status == FollowUpCase.Status.COMPLETED
    assert case.resolution_date is not None

    # Another NAKES not assigned to this case cannot reopen it
    with pytest.raises(PermissionDenied):
        reopen_closed_case(actor=nakes2, case=case, reason="Bukan kasus saya")

    # Assigned NAKES reopens -> succeeds AND notifies PJ KESWA
    reopen_closed_case(actor=nakes1, case=case, reason="Orang tua meminta sesi evaluasi lanjutan")
    case.refresh_from_db()
    assert case.status == FollowUpCase.Status.UNDER_ASSESSMENT
    assert CaseStatusTransition.objects.filter(case=case, is_reopen=True).exists()
    assert Notification.objects.filter(
        recipient=pj, category=Notification.Category.CASE_REOPENED, related_case_code=case.case_code
    ).exists()

    # Reassignment notifies new staff
    assign_case_staff(actor=admin, case=case, new_staff=nakes2, notes="Pengalihan beban kerja")
    assert Notification.objects.filter(
        recipient=nakes2, category=Notification.Category.CASE_REASSIGNED, related_case_code=case.case_code
    ).exists()


@pytest.mark.django_db
def test_p04_private_attachments_validation_sanitized_school_copy_and_teacher_isolation(client, tmp_path, settings):
    """Validate Pillow/pypdf attachments, block direct clinical sharing, enforce separate sanitized school copies & IDOR protection."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"

    _make_user("admin.doc@sijara.local", User.Role.ADMIN)
    nakes = _make_user("nakes.doc@sijara.local", User.Role.NAKES)
    nakes_other = _make_user("nakes2.doc@sijara.local", User.Role.NAKES)
    school_a = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    school_b = School.objects.create(name="SMPN 68 Jakarta", level=School.Level.SMP, kelurahan="Cipete Selatan")
    guru_a = _make_user("guru.a.doc@sijara.local", User.Role.GURU, school=school_a)
    guru_b = _make_user("guru.b.doc@sijara.local", User.Role.GURU, school=school_b)
    period = _make_period()

    p = create_participant_with_enrollment(actor=nakes, full_name="Siswa Dokumen A", school=school_a, grade=8)
    case = create_manual_case(actor=nakes, participant=p, school=school_a, period=period, assigned_staff=nakes)

    # Disguised / executable / malformed files MUST be rejected
    with pytest.raises(ValidationError):
        validate_attachment_file(file_bytes=b"MZfake_exe", original_filename="malware.exe")
    with pytest.raises(ValidationError):
        validate_attachment_file(file_bytes=b"not a real png", original_filename="fake.png")
    with pytest.raises(ValidationError):
        validate_attachment_file(file_bytes=b"%PDF-1.4 corrupted garbage", original_filename="broken.pdf")

    # Valid PNG and PDF uploads default to HEALTHCARE_ONLY
    doc_img = upload_case_document(
        actor=nakes, case=case, file_bytes=_sample_png_bytes(), original_filename="foto_kegiatan.png", description="Foto klinis"
    )
    doc_pdf = upload_case_document(
        actor=nakes, case=case, file_bytes=_sample_pdf_bytes("Catatan Klinis Rahasia"), original_filename="asesmen.pdf"
    )
    assert doc_img.visibility == Visibility.HEALTHCARE_ONLY
    assert doc_pdf.visibility == Visibility.HEALTHCARE_ONLY

    # Replacement preserves previous version
    doc_pdf_v2 = upload_case_document(
        actor=nakes,
        case=case,
        file_bytes=_sample_pdf_bytes("Catatan Klinis Revisi"),
        original_filename="asesmen_v2.pdf",
        replaces_document=doc_pdf,
    )
    doc_pdf.refresh_from_db()
    assert doc_pdf.is_current is False
    assert doc_pdf_v2.replaces_document_id == doc_pdf.id

    # Original clinical document CANNOT be directly flipped to AUTHORIZED_SCHOOL_VIEW
    doc_pdf_v2.visibility = Visibility.AUTHORIZED_SCHOOL_VIEW
    with pytest.raises(ValidationError):
        doc_pdf_v2.save()
    doc_pdf_v2.refresh_from_db()
    assert doc_pdf_v2.visibility == Visibility.HEALTHCARE_ONLY

    # Unassigned NAKES cannot authorize school copy
    with pytest.raises(PermissionDenied):
        create_authorized_school_copy(actor=nakes_other, case=case, reason="Tidak ditugaskan", summary_text="Arahan")

    # Assigned NAKES publishes separate sanitized school copy (PDF derivative)
    school_doc = create_authorized_school_copy(
        actor=nakes,
        case=case,
        source_document=doc_pdf_v2,
        reason="Koordinasi dukungan belajar di sekolah",
        summary_text="Mohon pendampingan rutin guru BK dan komunikasi jadwal konseling.",
    )
    assert school_doc.is_sanitized_school_copy is True
    assert school_doc.visibility == Visibility.AUTHORIZED_SCHOOL_VIEW
    assert school_doc.source_document_id == doc_pdf_v2.id
    assert doc_pdf_v2.visibility == Visibility.HEALTHCARE_ONLY  # Original untouched!

    # Download authorization checks (IDOR protection)
    assert len(read_private_document_bytes(user=nakes, doc=doc_pdf_v2)) > 0
    assert len(read_private_document_bytes(user=guru_a, doc=school_doc)) > 0
    with pytest.raises(PermissionDenied):
        read_private_document_bytes(user=guru_a, doc=doc_pdf_v2)  # Clinical doc blocked for Guru A
    with pytest.raises(PermissionDenied):
        read_private_document_bytes(user=guru_b, doc=school_doc)  # Other school's doc blocked for Guru B

    # HTTP endpoint checks for Guru A
    client.force_login(guru_a)
    assert client.get(reverse("documentation:download", args=[school_doc.id])).status_code == 200
    assert client.get(reverse("documentation:download", args=[doc_pdf_v2.id])).status_code == 403
    resp_guru_doc = client.get(reverse("accounts:guru_dokumentasi"))
    assert resp_guru_doc.status_code == 200
    body = resp_guru_doc.content.decode("utf-8")
    assert school_doc.document_code in body
    assert "Catatan Klinis Rahasia" not in body


@pytest.mark.django_db
def test_p04_referrals_search_export_rbac_and_all_11_pages(client, tmp_path, settings):
    """Verify referral progression, combined search, CSV/XLSX export + formula protection + RBAC, and all 11 pages."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"

    admin = _make_user("admin.exp@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj.exp@sijara.local", User.Role.PJ_KESWA)
    nakes = _make_user("nakes.exp@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMAN 34 Jakarta", level=School.Level.SMA, kelurahan="Pondok Labu")
    guru = _make_user("guru.exp@sijara.local", User.Role.GURU, school=school)
    period = _make_period()

    # Participant name with CSV formula injection payload
    p = create_participant_with_enrollment(
        actor=admin, full_name="=SUM(A1:A2) Siswa Uji", school=school, grade=10, nik_plain="3174060909100099"
    )
    case = create_manual_case(actor=admin, participant=p, school=school, period=period, assigned_staff=nakes)

    # Referral lifecycle
    ref = create_referral(
        actor=nakes, case=case, destination_facility="Poli Jiwa RSUD Pasar Minggu", referral_reason="Evaluasi lanjutan"
    )
    with pytest.raises(ValidationError):
        update_referral_status(actor=nakes, referral=ref, new_status=ReferralRecord.Status.COMPLETED)
    update_referral_status(
        actor=nakes,
        referral=ref,
        new_status=ReferralRecord.Status.COMPLETED,
        follow_up_result="Pasien hadir dan mendapatkan rencana tindak lanjut.",
        mark_family_contacted=True,
        mark_facility_received=True,
    )
    ref.refresh_from_db()
    assert ref.family_contacted_at is not None
    assert ref.facility_received_at is not None
    assert ref.completion_status == "COMPLETED"

    # Combined search & timeline & dashboard stats
    qs = search_cases(user=admin, query="Siswa Uji", school_id=str(school.id), referral_status=ReferralRecord.Status.COMPLETED)
    assert qs.count() == 1
    assert len(get_case_timeline(user=admin, case=case)) >= 3
    stats = get_case_dashboard_stats(user=admin)
    assert stats["total_cases"] == 1

    # Export RBAC & formula injection & sensitive justification
    with pytest.raises(PermissionDenied):
        export_cases_dataset(actor=guru, cases_qs=qs, export_format="csv")
    with pytest.raises(PermissionDenied):
        export_cases_dataset(actor=nakes, cases_qs=qs, export_format="csv", include_sensitive=True, justification="Coba")
    with pytest.raises(ValidationError):
        export_cases_dataset(actor=pj, cases_qs=qs, export_format="csv", include_sensitive=True, justification="")

    # Standard CSV by NAKES: neutralizes formula, excludes NIK
    csv_bytes, _, _ = export_cases_dataset(actor=nakes, cases_qs=qs, export_format="csv")
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "'=SUM(A1:A2) Siswa Uji" in csv_text
    assert "3174060909100099" not in csv_text

    # Sensitive XLSX by PJ KESWA with justification: decrypts NIK explicitly and logs audit
    xlsx_bytes, _, _ = export_cases_dataset(
        actor=pj,
        cases_qs=qs,
        export_format="xlsx",
        selected_columns=["case_code", "participant_name", "nik"],
        include_sensitive=True,
        justification="Pelaporan resmi bulanan Puskesmas Kecamatan Cilandak",
    )
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws.cell(2, 3).value == "3174060909100099"
    wb.close()
    assert AuditLog.objects.filter(action="cases.exported_sensitive", actor=pj).exists()

    # All 11 UI pages return 200 for Admin; GURU gets 403 on all staff pages
    staff_urls = [
        reverse("cases:dashboard"),
        reverse("cases:list"),
        reverse("cases:detail", args=[case.id]),
        reverse("cases:timeline", args=[case.id]),
        reverse("cases:assignments"),
        reverse("documentation:case_followups", args=[case.id]),
        reverse("documentation:list"),
        reverse("cases:referrals"),
        reverse("cases:search"),
        reverse("cases:export"),
        reverse("notifications:center"),
    ]
    client.force_login(admin)
    for url in staff_urls:
        assert client.get(url).status_code == 200, f"Expected 200 on {url}"

    client.force_login(guru)
    for url in staff_urls:
        assert client.get(url).status_code == 403, f"Expected 403 for GURU on {url}"
