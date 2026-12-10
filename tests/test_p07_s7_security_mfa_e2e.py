"""P07 Stage S7 Acceptance Suite: Privileged TOTP MFA, OWASP Hardening, CSP/Headers, /healthz/, and Integrated E2E Workflows A-I."""
import datetime

import pyotp
import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.mfa import (
    _decrypt_totp_secret,
    _encrypt_totp_secret,
    admin_reset_user_mfa,
    begin_mfa_enrollment,
    confirm_mfa_enrollment,
    verify_mfa_token,
)
from apps.accounts.models import MFADevice, MFARecoveryCode, User
from apps.accounts.services import approve_user, register_public_user
from apps.analytics.export_services import generate_report_run
from apps.analytics.models import DatasetType, ReportRun
from apps.analytics.selectors import get_teacher_school_analytics
from apps.audit.services import AuditLog
from apps.cases.models import FollowUpCase
from apps.cases.services import create_case_from_screening
from apps.core.security import resolve_safe_private_path, validate_import_magic_bytes
from apps.participants.models import ReportingPeriod, TargetSet
from apps.participants.services import (
    create_participant_with_enrollment,
    record_screening_encounter,
)
from apps.retention.archive_services import archive_unresolved_case, restore_archived_case
from apps.retention.export_services import create_retention_export, verify_retention_export
from apps.retention.policies import (
    evaluate_retention_eligibility,
    get_active_retention_policy,
)
from apps.retention.purge_services import (
    create_retention_batch,
    execute_authorized_purge,
    generate_purge_preview,
)
from apps.schools.models import School, SchoolMembership
from apps.screening.mmys_reference import MMYS_10_18_SCORING_RULES
from apps.screening.services import (
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    score_screening_record,
    validate_algorithm_version,
)


@pytest.fixture
def s7_users(db):
    school_a = School.objects.create(name="SMPN 1 Cilandak S7", npsn="20109901", kelurahan="Cilandak Barat")
    school_b = School.objects.create(name="SMPN 2 Cilandak S7", npsn="20109902", kelurahan="Pondok Labu")

    admin = User.objects.create_superuser("admin.s7@sijara.local", "S7StrongPass!123", full_name="Admin S7")
    admin2 = User.objects.create_superuser("admin2.s7@sijara.local", "S7StrongPass!123", full_name="Admin Kedua S7")
    pj = User.objects.create_user(
        email="pj.s7@sijara.local",
        password="S7StrongPass!123",
        full_name="PJ Keswa S7",
        role=User.Role.PJ_KESWA,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
    )
    nakes = User.objects.create_user(
        email="nakes.s7@sijara.local",
        password="S7StrongPass!123",
        full_name="Nakes S7",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
    )
    guru = User.objects.create_user(
        email="guru.s7@sijara.local",
        password="S7StrongPass!123",
        full_name="Guru S7",
        role=User.Role.GURU,
        approval_status=User.ApprovalStatus.APPROVED,
        assigned_school=school_a,
        is_active=True,
    )
    SchoolMembership.objects.create(user=guru, school=school_a, active_from=datetime.date(2026, 1, 1))
    return {
        "school_a": school_a,
        "school_b": school_b,
        "admin": admin,
        "admin2": admin2,
        "pj": pj,
        "nakes": nakes,
        "guru": guru,
    }


@pytest.mark.django_db
def test_s7_privileged_mfa_full_lifecycle_and_security(s7_users):
    """Test AES-256-GCM secret encryption, key rotation, replay prevention, single-use recovery codes, rate limit, and zero bypass."""
    cache.clear()
    admin = s7_users["admin"]
    admin2 = s7_users["admin2"]
    pj = s7_users["pj"]
    nakes = s7_users["nakes"]

    # 1. AES-256-GCM encryption + key rotation
    with override_settings(
        MFA_ENCRYPTION_KEY="mfa-key-old-001",
        MFA_ENCRYPTION_KEY_ID="mk1",
        MFA_ENCRYPTION_KEY_PREVIOUS="",
    ):
        env, _key_id = _encrypt_totp_secret("JBSWY3DPEHPK3PXP")
        assert env.startswith("SIJARA_MFA_V1:mk1:")
        assert "JBSWY3DPEHPK3PXP" not in env

    with override_settings(
        MFA_ENCRYPTION_KEY="mfa-key-new-002",
        MFA_ENCRYPTION_KEY_ID="mk2",
        MFA_ENCRYPTION_KEY_PREVIOUS="mfa-key-old-001",
    ):
        assert _decrypt_totp_secret(env) == "JBSWY3DPEHPK3PXP"

    tampered = env[:-4] + "AAAA"
    with pytest.raises(ValidationError):
        _decrypt_totp_secret(tampered)

    # 2. Enrollment + recovery codes hashed & never logged
    enrollment = begin_mfa_enrollment(user=pj)
    secret = enrollment["secret_display"]
    totp = pyotp.TOTP(secret)
    code_now = totp.now()
    recovery_codes = confirm_mfa_enrollment(user=pj, otp_code=code_now, ip_addr="10.0.0.1")
    assert len(recovery_codes) == 8

    db_hashes = list(MFARecoveryCode.objects.filter(user=pj).values_list("code_hash", flat=True))
    assert all(rc not in db_hashes for rc in recovery_codes)
    audit_blob = " ".join(f"{a.summary} {a.metadata}" for a in AuditLog.objects.filter(action__startswith="mfa."))
    assert secret not in audit_blob
    assert code_now not in audit_blob
    assert all(rc not in audit_blob for rc in recovery_codes)

    # 3. Replay prevention: reusing the exact same TOTP code immediately MUST fail
    with pytest.raises(ValidationError, match="sudah pernah digunakan"):
        verify_mfa_token(user=pj, token=code_now, ip_addr="10.0.0.1")

    # 4. Single-use recovery code works once, fails on second attempt
    rc0 = recovery_codes[0]
    assert verify_mfa_token(user=pj, token=rc0, ip_addr="10.0.0.1") == "recovery_code"
    with pytest.raises(ValidationError):
        verify_mfa_token(user=pj, token=rc0, ip_addr="10.0.0.1")

    # 5. Enforcement middleware blocks unverified ADMIN/PJ_KESWA on ALL endpoints when REQUIRE_PRIVILEGED_MFA=True
    with override_settings(REQUIRE_PRIVILEGED_MFA=True):
        c_pj = Client()
        c_pj.force_login(pj)
        resp_dash = c_pj.get("/dashboard/")
        assert resp_dash.status_code == 302
        assert "/mfa/verifikasi/" in resp_dash["Location"]
        assert c_pj.get("/retensi/").status_code == 302
        assert c_pj.get("/analitik/").status_code == 302
        assert c_pj.get("/kasus/").status_code == 302
        resp_api = c_pj.get("/dashboard/", HTTP_ACCEPT="application/json")
        assert resp_api.status_code == 403
        assert resp_api.json()["mfa_required"] is True

        c_nakes = Client()
        c_nakes.force_login(nakes)
        assert c_nakes.get("/dashboard/").status_code == 200

        cache.clear()
        for _ in range(5):
            r_fail = c_pj.post("/mfa/verifikasi/", {"token": "000000"})
            assert r_fail.status_code == 200
        r_429 = c_pj.post("/mfa/verifikasi/", {"token": "000000"})
        assert r_429.status_code == 429

        cache.clear()
        r_ok = c_pj.post("/mfa/verifikasi/", {"token": recovery_codes[1]})
        assert r_ok.status_code == 302
        assert c_pj.get("/dashboard/").status_code == 200

    # 6. Controlled Admin MFA reset (non-self, mandatory justification)
    with pytest.raises(PermissionDenied):
        admin_reset_user_mfa(admin_user=admin, target_user=admin, justification="Self reset must fail")
    with pytest.raises(ValidationError):
        admin_reset_user_mfa(admin_user=admin, target_user=pj, justification="pendek")
    admin_reset_user_mfa(
        admin_user=admin2,
        target_user=pj,
        justification="Perangkat autentikator PJ Keswa hilang dan sudah diverifikasi manual.",
    )
    assert not MFADevice.objects.filter(user=pj).exists()
    assert AuditLog.objects.filter(action="mfa.admin_reset", object_id=str(pj.id)).exists()


@pytest.mark.django_db
def test_s7_security_headers_csp_no_cdn_open_redirect_path_traversal_and_healthz(s7_users):
    """Verify strict CSP with nonce, zero external CDN references, open-redirect block, path traversal guard, magic-byte validation, and /healthz/."""
    c = Client()
    resp = c.get("/masuk/")
    assert resp.status_code == 200
    csp = resp["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self' 'nonce-" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert resp["X-Frame-Options"] == "DENY"
    assert "Referrer-Policy" in resp

    html = resp.content.decode("utf-8")
    assert "cdn.jsdelivr.net" not in html
    assert "unpkg.com" not in html

    r_login = c.post(
        "/masuk/?next=https://evil.example/phish",
        {"email": s7_users["nakes"].email, "password": "S7StrongPass!123"},
    )
    assert r_login.status_code == 302
    assert "evil.example" not in r_login["Location"]

    with pytest.raises(ValidationError):
        resolve_safe_private_path("../../etc/passwd")
    with pytest.raises(ValidationError):
        resolve_safe_private_path("reports/test\x00.pdf")

    with pytest.raises(ValidationError):
        validate_import_magic_bytes(file_bytes=b"MZ\x90\x00fake-exe", filename="spoofed.xlsx")
    with pytest.raises(ValidationError):
        validate_import_magic_bytes(file_bytes=b"%PDF-1.7fake", filename="spoofed.csv")
    assert validate_import_magic_bytes(file_bytes=b"nama,nik\nBudi,3174010101100001\n", filename="ok.csv") == ".csv"

    h = c.get("/healthz/")
    assert h.status_code == 200
    h_data = h.json()
    assert h_data["status"] == "ok"
    assert h_data["database"] == "ok"
    assert h_data["private_storage"] == "ok"
    assert "environment" not in h_data
    assert "version" not in h_data


@pytest.mark.django_db(transaction=True)
def test_s7_end_to_end_workflows_a_through_i(s7_users, tmp_path):
    """Integrated E2E verification across Workflows A, B, D, E, F, G, H, and I."""
    school_a = s7_users["school_a"]
    admin = s7_users["admin"]
    pj = s7_users["pj"]
    nakes = s7_users["nakes"]
    guru = s7_users["guru"]

    # Workflow A: Registration -> Admin Approval
    pending_u = register_public_user(
        email="baru.nakes@sijara.local",
        full_name="Nakes Baru S7",
        password="S7StrongPass!123",
        role=User.Role.NAKES,
        phone="08123456789",
        institution="Puskesmas Kecamatan Cilandak",
    )
    assert pending_u.approval_status == User.ApprovalStatus.PENDING
    approve_user(admin_user=admin, target_user=pending_u)
    pending_u.refresh_from_db()
    assert pending_u.is_approved

    # Workflow B: ReportingPeriod + Targets on school
    p2024 = ReportingPeriod.objects.create(
        code="S7-2024",
        year=2024,
        label="Tahun 2024",
        start_date=datetime.date(2024, 1, 1),
        end_date=datetime.date(2024, 12, 31),
    )
    p2026 = ReportingPeriod.objects.create(
        code="S7-2026",
        year=2026,
        label="Tahun 2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    TargetSet.objects.create(school=school_a, period=p2026, target_count=100, created_by=admin)

    # Workflow D: Activate MMYS v1.0 in SIMULATION + Participant + Screening + Automatic Scoring
    inst, _default_algo = ensure_default_mmys_instrument()
    algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number="1.0-s7",
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Pedoman MMYS 2026",
        change_description="Uji E2E S7",
    )
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)

    p_old = create_participant_with_enrollment(
        actor=nakes,
        full_name="Peserta Lama 2024",
        nik_plain="3174011205100091",
        dob=datetime.date(2010, 5, 12),
        sex="L",
        school=school_a,
        grade=8,
    )
    scr_old = record_screening_encounter(
        actor=nakes,
        participant=p_old,
        school=school_a,
        period=p2024,
        screening_date=datetime.date(2024, 6, 15),
        consent_status="OBTAINED",
        respondent_type="SELF",
        raw_responses={
            "q1": "Ya", "q2": "Ya", "q3": "Ya",
            "q4": "Ya", "q5": "Ya", "q6": "Tidak",
            "q7": "Tidak", "q8": "Ya", "q9": "Tidak", "q10": "Tidak", "q11": "Tidak",
        },
    )
    res_old = score_screening_record(screening=scr_old, actor=nakes)
    assert res_old.anxiety_category == "BERAT"

    # Workflow E: Open Follow-Up Case
    case_old = create_case_from_screening(
        actor=nakes,
        screening=scr_old,
        assigned_staff=nakes,
        notes="Kasus E2E 2024",
    )
    assert case_old.status == FollowUpCase.Status.PENDING_REVIEW

    # Workflow F: Teacher Portal isolation + n<5 suppression + no Q7-Q11 leakage
    analytics_guru = get_teacher_school_analytics(user=guru)
    assert analytics_guru["anxiety_suppressed"]["BERAT"]["display"] == "<5 (disamarkan demi privasi)"
    c_guru = Client()
    c_guru.force_login(guru)
    r_guru = c_guru.get("/guru/hasil-skrining/")
    assert r_guru.status_code == 200
    body_guru = r_guru.content.decode("utf-8").lower()
    assert "bunuh diri" not in body_guru
    assert "3174011205100091" not in body_guru
    assert c_guru.get(reverse("retention:dashboard")).status_code == 403

    # Workflow G, H, I: ReportRun + Retention Eligibility + Archive + Export + Locked Purge + Restore
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        run = generate_report_run(
            actor=pj,
            report_name="Laporan E2E S7",
            dataset_type=DatasetType.SCREENING_RESULTS,
            selected_columns=["screening_code", "school_name", "anxiety_category"],
            filters={"year": "2024"},
            export_format=ReportRun.ExportFormat.CSV,
            include_sensitive=False,
        )
        assert run.stored_relative_path and run.record_count >= 1

        summary = evaluate_retention_eligibility(reference_year=2026)
        assert len(summary["unresolved_cases_to_archive"]) == 1

        batch = create_retention_batch(admin_user=admin, reference_year=2026, is_dry_run=True)
        arc = archive_unresolved_case(actor=pj, case=case_old, batch=batch)
        assert arc.encrypted_sha256
        case_old.refresh_from_db()
        assert case_old.is_archived is True

        export_obj = create_retention_export(actor=admin, batch=batch)
        assert verify_retention_export(export_obj) is True

        preview = generate_purge_preview(admin_user=admin, batch=batch)
        assert preview["fingerprint"] and "snapshot" in preview

        policy = get_active_retention_policy()
        assert policy.production_purge_approved is False
        with override_settings(SIJARA_ENVIRONMENT="PRODUCTION"):
            with pytest.raises(ValidationError, match="production_purge_approved"):
                execute_authorized_purge(
                    admin_user=admin,
                    batch=batch,
                    justification="Uji kunci produksi S7 harus ditolak karena production_purge_approved=False.",
                    dry_run=False,
                )

        restored = restore_archived_case(
            actor=pj,
            archive_record=arc,
            reason="Restorasi E2E S7 untuk verifikasi integritas ID kasus asli.",
        )
        assert restored.case_code == case_old.case_code
        assert restored.is_archived is False
