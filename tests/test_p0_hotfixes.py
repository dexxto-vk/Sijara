"""Regression tests for P0 security, clinical consent, privacy, MFA, XSS, and Docker persistence hotfixes."""
import datetime
from pathlib import Path

import pyotp
import pytest
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse

from apps.accounts.mfa import (
    begin_mfa_enrollment,
    confirm_mfa_enrollment,
    is_mfa_throttled,
    verify_mfa_token,
)
from apps.accounts.models import User
from apps.accounts.services import clear_failed_login, is_login_throttled, record_failed_login
from apps.accounts.views import _client_ip
from apps.imports.services import _parse_consent_from_row
from apps.participants.models import ReportingPeriod, ScreeningRecord
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.schools.models import School, SchoolMembership
from apps.screening.models import RiskIndicator, ScreeningResult
from apps.screening.selectors import TEACHER_GENERALIZED_RISK_STATUS, visible_teacher_results_sanitized
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    score_screening_record,
    validate_algorithm_version,
)

pytestmark = pytest.mark.django_db


def _make_approved_user(email: str, role: str, password: str = "SijaraPass123!") -> User:
    return User.objects.create_user(
        email=email,
        password=password,
        full_name=f"User {role}",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


def test_p0_consent_parser_refusal_precedence_and_word_boundaries():
    """Explicit refusals like 'Tidak bersedia' or 'Saya menolak' must NEVER parse as OBTAINED."""
    for declined_val in (
        "Tidak bersedia",
        "tidak bersedia mengisi kuesioner",
        "Tidak setuju",
        "Saya menolak",
        "Menolak",
        "Tolak",
        "Tidak",
        "DECLINED",
        "No",
    ):
        assert _parse_consent_from_row(declined_val) == ScreeningRecord.ConsentStatus.DECLINED, declined_val

    for obtained_val in (
        "Ya, saya bersedia mengisi kuesioner",
        "Bersedia",
        "Setuju",
        "Ya",
        "Iya",
        "OBTAINED",
    ):
        assert _parse_consent_from_row(obtained_val) == ScreeningRecord.ConsentStatus.OBTAINED, obtained_val

    assert _parse_consent_from_row("") == ScreeningRecord.ConsentStatus.UNKNOWN
    assert _parse_consent_from_row("-") == ScreeningRecord.ConsentStatus.UNKNOWN


def test_p0_declined_consent_blocks_clinical_scoring():
    admin = _make_approved_user("admin_consent_p0@sijara.local", User.Role.ADMIN)
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)

    school = School.objects.create(name="SMPN Consent Test", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-P0-CONSENT",
        year=2026,
        label="2026 Consent Test",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    participant = create_participant_with_enrollment(
        actor=admin, full_name="Siswa Menolak Consent", school=school, grade=8
    )

    rec = record_screening_encounter(
        actor=admin,
        participant=participant,
        school=school,
        period=period,
        screening_date=datetime.date(2026, 5, 10),
        consent_status=ScreeningRecord.ConsentStatus.DECLINED,
        raw_responses={
            "q1": "Ya", "q2": "Ya", "q3": "Ya",
            "q4": "Ya", "q5": "Ya", "q6": "Ya",
            "q8": "Ya",
        },
    )
    assert ScreeningResult.objects.filter(screening=rec).count() == 0
    assert RiskIndicator.objects.filter(screening=rec).count() == 0
    assert score_screening_record(screening=rec, actor=admin) is None


def test_p0_client_ip_ignores_spoofed_xff_by_default():
    rf = RequestFactory()
    req = rf.get("/masuk/", REMOTE_ADDR="198.51.100.10", HTTP_X_FORWARDED_FOR="1.2.3.4, 5.6.7.8")

    with override_settings(TRUSTED_PROXY_COUNT=0):
        assert _client_ip(req) == "198.51.100.10"

    with override_settings(TRUSTED_PROXY_COUNT=1):
        assert _client_ip(req) == "5.6.7.8"

    with override_settings(TRUSTED_PROXY_COUNT=2):
        assert _client_ip(req) == "1.2.3.4"


def test_p0_mfa_and_login_rate_limits_resist_ip_rotation():
    cache.clear()
    admin = _make_approved_user("admin_rl_p0@sijara.local", User.Role.ADMIN)
    enr = begin_mfa_enrollment(user=admin)
    confirm_mfa_enrollment(user=admin, otp_code=pyotp.TOTP(enr["secret_display"]).now())

    # 5 failed MFA attempts from 5 DIFFERENT spoofed IPs must still lock out the user
    for i in range(5):
        with pytest.raises(ValidationError):
            verify_mfa_token(user=admin, token="000000", ip_addr=f"10.0.0.{i + 1}")

    assert is_mfa_throttled(admin, "203.0.113.99") is True
    with pytest.raises(ValidationError, match="Terlalu banyak percobaan"):
        verify_mfa_token(user=admin, token="000000", ip_addr="203.0.113.99")

    # Per-account login throttling resists rotating IPs (10 failures across distinct IPs)
    email = "victim_rl_p0@sijara.local"
    clear_failed_login("10.1.0.1", email)
    for i in range(10):
        record_failed_login(f"10.1.0.{i + 1}", email)
    assert is_login_throttled("192.0.2.55", email) is True


def test_p0_mfa_enroll_get_is_idempotent_and_preserves_pending_secret():
    cache.clear()
    admin = _make_approved_user("admin_mfa_idem_p0@sijara.local", User.Role.ADMIN)
    c = Client()
    c.force_login(admin)

    with override_settings(REQUIRE_PRIVILEGED_MFA=True):
        r1 = c.get(reverse("accounts:mfa_enroll"))
        assert r1.status_code == 200
        s1 = r1.context["secret_display"]

        # Second GET (refresh / tab duplicate) must return the exact same pending secret
        r2 = c.get(reverse("accounts:mfa_enroll"))
        assert r2.status_code == 200
        assert r2.context["secret_display"] == s1

        # Failed OTP POST must NOT rotate the pending secret behind the user's back
        r3 = c.post(reverse("accounts:mfa_enroll"), {"otp_code": "000000"})
        assert r3.status_code == 200
        assert r3.context["secret_display"] == s1


def test_p0_teacher_portal_hides_individual_severity_and_prevents_q7_q11_subtraction():
    admin = _make_approved_user("admin_guru_p0@sijara.local", User.Role.ADMIN)
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)

    school = School.objects.create(name="SMPN Privasi Guru", level=School.Level.SMP)
    guru = _make_approved_user("guru_priv_p0@sijara.local", User.Role.GURU)
    SchoolMembership.objects.create(user=guru, school=school, active_from=datetime.date(2026, 1, 1))

    period = ReportingPeriod.objects.create(
        code="2026-P0-PRIV",
        year=2026,
        label="2026 Privasi Test",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    # Normal Anxiety + Normal Depression, but Q8 = Ya
    p = create_participant_with_enrollment(
        actor=admin, full_name="Siswa Normal Q8", school=school, grade=9, dob=datetime.date(2011, 5, 10)
    )
    from apps.cases.services import authorize_school_support, create_case_from_screening
    from apps.screening.models import AlgorithmVersion

    AlgorithmVersion.objects.filter(status=AlgorithmVersion.Status.ACTIVE_SIMULATION).update(
        supplemental_module_approved=True
    )
    scr_q8 = record_screening_encounter(
        actor=admin,
        participant=p,
        school=school,
        period=period,
        screening_date=datetime.date(2026, 5, 12),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        supplemental_indicators_approved=True,
        raw_responses={
            "q1": "Tidak", "q2": "Tidak", "q3": "Tidak",
            "q4": "Tidak", "q5": "Tidak", "q6": "Tidak",
            "q7": "Tidak", "q8": "Ya", "q9": "Tidak", "q10": "Tidak", "q11": "Tidak",
        },
    )
    case_q8 = create_case_from_screening(actor=admin, screening=scr_q8)
    authorize_school_support(
        actor=admin,
        case=case_q8,
        guru_bk_trained_by_puskesmas=True,
        puskesmas_feasibility_assessed=True,
        school_capacity_verified=True,
        assigned_school_counselor=guru,
        sanitized_guidance_notes="Pendampingan terjadwal.",
    )

    rows = visible_teacher_results_sanitized(guru)
    assert len(rows) == 1
    assert "anxiety_label" not in rows[0]
    assert "depression_label" not in rows[0]
    assert rows[0]["generalized_risk_status"] == TEACHER_GENERALIZED_RISK_STATUS

    c = Client()
    c.force_login(guru)
    resp = c.get(reverse("accounts:guru_hasil"))
    assert resp.status_code == 200
    assert "scoring_stats" not in resp.context
    body = resp.content.decode("utf-8")
    assert "<th>Ansietas</th>" not in body
    assert "<th>Depresi</th>" not in body


def test_p0_master_dashboard_uses_json_script_preventing_script_breakout():
    admin = _make_approved_user("admin_xss_p0@sijara.local", User.Role.ADMIN)
    School.objects.create(name='SMPN </script><div id="pwn">Test</div>', level=School.Level.SMP)

    c = Client()
    c.force_login(admin)
    resp = c.get(reverse("analytics:master_dashboard"))
    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    assert 'id="sijara-master-chart-payload"' in body
    assert '</script><div id="pwn">' not in body


def test_p0_docker_compose_mounts_persistent_archive_and_ledger_volumes():
    compose_text = (Path(settings.BASE_DIR) / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ARCHIVE_ROOT: /data/archives" in compose_text
    assert "DELETION_LEDGER_DIR: /data/external_governance" in compose_text
    assert "sijara_archives:/data/archives" in compose_text
    assert "sijara_external_governance:/data/external_governance" in compose_text
