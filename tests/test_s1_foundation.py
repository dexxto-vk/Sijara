"""Automated test suite for SIJARA S1 — Foundation and Authentication."""
import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.services import approve_user, register_public_user, reject_user
from apps.lifecycle.models import AuditEvent
from apps.schools.models import School, SchoolAlias, SchoolMembership
from apps.schools.selectors import authorized_school_ids, visible_schools


@pytest.mark.django_db
def test_public_registration_creates_pending_user_and_audit():
    user = register_public_user(
        email="nakes.baru@sijara.local",
        full_name="Ns. Baru (Fiktif)",
        password="StrongPassword2026!",
        role=User.Role.NAKES,
        requested_unit="Puskesmas Cilandak",
    )
    assert user.approval_status == User.ApprovalStatus.PENDING
    assert AuditEvent.objects.filter(action="auth.registered", object_id=str(user.id)).exists()


@pytest.mark.django_db
def test_public_registration_blocks_admin_role():
    with pytest.raises(ValidationError):
        register_public_user(
            email="evil.admin@sijara.local",
            full_name="Tidak Sah",
            password="StrongPassword2026!",
            role=User.Role.ADMIN,
            requested_unit="Puskesmas",
        )


@pytest.mark.django_db
def test_pending_and_rejected_users_cannot_login(client):
    pending = register_public_user(
        email="pending@sijara.local",
        full_name="Pending User",
        password="StrongPassword2026!",
        role=User.Role.GURU,
        requested_unit="SMP A",
    )
    resp = client.post(
        reverse("accounts:login"),
        {"email": pending.email, "password": "StrongPassword2026!"},
    )
    assert resp.status_code == 302
    assert resp.url == reverse("accounts:pending_approval")
    assert not resp.wsgi_request.user.is_authenticated

    admin = User.objects.create_superuser(email="admin@sijara.local", full_name="Admin", password="AdminPassword2026!")
    reject_user(admin_user=admin, target_user=pending)
    resp2 = client.post(
        reverse("accounts:login"),
        {"email": pending.email, "password": "StrongPassword2026!"},
    )
    assert resp2.status_code == 200
    assert not resp2.wsgi_request.user.is_authenticated


@pytest.mark.django_db
def test_only_admin_can_approve_and_nakes_cannot_escalate(client):
    admin = User.objects.create_superuser(email="admin@sijara.local", full_name="Admin", password="AdminPassword2026!")
    nakes = User.objects.create_user(
        email="nakes@sijara.local",
        full_name="Nakes",
        password="NakesPassword2026!",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
    )
    pending = register_public_user(
        email="calon@sijara.local",
        full_name="Calon PJ",
        password="StrongPassword2026!",
        role=User.Role.PJ_KESWA,
        requested_unit="Puskesmas",
    )

    with pytest.raises(PermissionDenied):
        approve_user(admin_user=nakes, target_user=pending)

    client.force_login(nakes)
    assert client.get(reverse("accounts:admin_approvals")).status_code == 403
    assert client.post(reverse("accounts:admin_approvals"), {"user_id": str(pending.id), "decision": "approve"}).status_code == 403

    approve_user(admin_user=admin, target_user=pending)
    pending.refresh_from_db()
    assert pending.approval_status == User.ApprovalStatus.APPROVED
    assert pending.verified_by == admin


@pytest.mark.django_db
def test_guru_rbac_strict_readonly_and_school_isolation(client):
    admin = User.objects.create_superuser(email="admin@sijara.local", full_name="Admin", password="AdminPassword2026!")
    smp_a = School.objects.create(name="SMP A (Fiktif)", level=School.Level.SMP, kelurahan="Cipete Selatan")
    sma_a = School.objects.create(name="SMA A (Fiktif)", level=School.Level.SMA, kelurahan="Lebak Bulus")

    guru1 = register_public_user(email="g1@sijara.local", full_name="Guru 1", password="GuruPassword2026!", role=User.Role.GURU, requested_unit="SMP A")
    guru2 = register_public_user(email="g2@sijara.local", full_name="Guru 2", password="GuruPassword2026!", role=User.Role.GURU, requested_unit="SMP A")
    approve_user(admin_user=admin, target_user=guru1, school=smp_a)
    approve_user(admin_user=admin, target_user=guru2, school=smp_a)

    # Multiple teacher accounts allowed in one school
    assert SchoolMembership.objects.filter(school=smp_a).count() == 2
    assert authorized_school_ids(guru1) == [smp_a.id]
    assert list(visible_schools(guru1)) == [smp_a]
    assert sma_a not in visible_schools(guru1)

    client.force_login(guru1)
    # 4 Guru read-only routes succeed on GET and reject POST with 405
    for route_name in ["accounts:guru_dashboard", "accounts:guru_hasil", "accounts:guru_risiko", "accounts:guru_dokumentasi"]:
        assert client.get(reverse(route_name)).status_code == 200
        assert client.post(reverse(route_name), {}).status_code == 405

    # Puskesmas & Admin routes return 403 Forbidden for Guru
    for forbidden_route in ["accounts:puskesmas_dashboard", "schools:list", "accounts:audit_log", "accounts:admin_approvals"]:
        assert client.get(reverse(forbidden_route)).status_code == 403


@pytest.mark.django_db
def test_school_alias_normalization_and_bnba_age_fallback():
    ma = School.objects.create(name="MA Contoh (Fiktif)", level=School.Level.MA)
    sd = School.objects.create(name="SD Contoh (Fiktif)", level=School.Level.SD)
    alias = SchoolAlias.objects.create(school=ma, alias_name="  Ma.  Contoh (Fiktif) ")
    assert alias.normalized_alias == "ma contoh fiktif"
    assert sd.default_bnba_age_range() == "7-14"
    assert ma.default_bnba_age_range() == "15-18"


@pytest.mark.django_db
def test_clean_database_starts_empty_and_superuser_can_login(client):
    assert User.objects.count() == 0
    assert School.objects.count() == 0
    admin = User.objects.create_superuser(
        email="admin@pkmcilandak.go.id",
        full_name="Administrator",
        password="AdminStrongPassword2026!",
    )
    resp = client.post(
        reverse("accounts:login"),
        {"email": admin.email, "password": "AdminStrongPassword2026!"},
    )
    assert resp.status_code == 302
