"""P01 Stage S1 Acceptance Test Suite covering all 17 verification requirements."""
import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.services import approve_user, deactivate_user, register_public_user
from apps.participants.models import Participant
from apps.schools.models import School


@pytest.mark.django_db
def test_p01_registration_nakes_pj_guru_and_block_admin(client):
    smp = School.objects.create(name="SMP Uji (Fiktif)", level=School.Level.SMP)
    # 1. Nakes registration
    r1 = client.post(
        reverse("accounts:register"),
        {
            "full_name": "Nakes Uji",
            "email": "nakes.uji@sijara.local",
            "phone": "0812000001",
            "role": User.Role.NAKES,
            "institution": "Puskesmas Kecamatan Cilandak",
            "password1": "StrongPass2026!",
            "password2": "StrongPass2026!",
        },
    )
    assert r1.status_code == 302
    assert r1.url == reverse("accounts:pending_approval")

    # 2. Guru registration with school
    r2 = client.post(
        reverse("accounts:register"),
        {
            "full_name": "Guru Uji",
            "email": "guru.uji@sijara.local",
            "phone": "0812000002",
            "role": User.Role.GURU,
            "assigned_school": str(smp.id),
            "password1": "StrongPass2026!",
            "password2": "StrongPass2026!",
        },
    )
    assert r2.status_code == 302
    assert User.objects.get(email="guru.uji@sijara.local").assigned_school == smp

    # 3. Public ADMIN registration rejected
    r3 = client.post(
        reverse("accounts:register"),
        {
            "full_name": "Fake Admin",
            "email": "fake.admin@sijara.local",
            "phone": "0812000003",
            "role": User.Role.ADMIN,
            "institution": "Puskesmas",
            "password1": "StrongPass2026!",
            "password2": "StrongPass2026!",
        },
    )
    assert r3.status_code == 200
    assert not User.objects.filter(email="fake.admin@sijara.local").exists()


@pytest.mark.django_db
def test_p01_login_throttling_and_password_reset_non_enumeration(client):
    cache.clear()
    for _ in range(5):
        resp = client.post(reverse("accounts:login"), {"email": "nobody@sijara.local", "password": "WrongPassword!"})
        assert resp.status_code == 200
    # 6th attempt must be throttled (HTTP 429)
    throttled = client.post(reverse("accounts:login"), {"email": "nobody@sijara.local", "password": "WrongPassword!"})
    assert throttled.status_code == 429

    # Password reset returns identical redirect for non-existent email (no account enumeration)
    pr = client.post(reverse("accounts:password_reset"), {"email": "tidak.ada@sijara.local"})
    assert pr.status_code == 302
    assert pr.url == reverse("accounts:password_reset_done")


@pytest.mark.django_db
def test_p01_deactivate_self_approval_prevention_and_logout_invalidation(client):
    cache.clear()
    admin = User.objects.create_superuser(email="admin@sijara.local", full_name="Admin", password="AdminPassword2026!")
    nakes = register_public_user(
        email="nakes@sijara.local", full_name="Nakes", password="NakesPassword2026!",
        role=User.Role.NAKES, institution="Puskesmas",
    )
    # Self-approval / self-deactivation blocked
    with pytest.raises(PermissionDenied):
        approve_user(admin_user=admin, target_user=admin)
    with pytest.raises(PermissionDenied):
        deactivate_user(admin_user=admin, target_user=admin)

    # Approve, login, view profile, then logout invalidates session
    approve_user(admin_user=admin, target_user=nakes)
    client.force_login(nakes)
    assert client.get(reverse("accounts:profile")).status_code == 200
    assert client.post(reverse("accounts:logout")).status_code == 302
    assert client.get(reverse("accounts:puskesmas_dashboard")).status_code == 302

    # Deactivate blocks future login
    deactivate_user(admin_user=admin, target_user=nakes)
    resp = client.post(reverse("accounts:login"), {"email": nakes.email, "password": "NakesPassword2026!"})
    assert resp.status_code == 200
    assert not resp.wsgi_request.user.is_authenticated


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_p01_seed_s1_demo_meets_section10_counts():
    call_command("seed_s1_demo")
    assert User.objects.filter(role=User.Role.ADMIN).count() >= 1
    assert User.objects.filter(role=User.Role.NAKES).count() >= 2
    assert User.objects.filter(role=User.Role.PJ_KESWA).count() >= 1
    assert User.objects.filter(role=User.Role.GURU, approval_status=User.ApprovalStatus.APPROVED).count() >= 3
    assert User.objects.filter(approval_status=User.ApprovalStatus.PENDING).count() >= 1
    assert User.objects.filter(approval_status=User.ApprovalStatus.REJECTED).count() >= 1
    assert School.objects.count() >= 5
    assert Participant.objects.count() >= 30
    assert Participant.objects.filter(nik_status=Participant.NikStatus.TIDAK_ADA).exists()
    assert Participant.objects.filter(address_text="").exists()
