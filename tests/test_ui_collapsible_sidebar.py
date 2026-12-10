"""Acceptance tests for SIJARA Collapsible Accordion Sidebar Navigation (v0.8.2 UI Refinement)."""
import pytest
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.models import User

pytestmark = pytest.mark.django_db


def _make_user(email: str, role: str) -> User:
    return User.objects.create_user(
        email=email,
        password="SijaraPass123!",
        full_name=f"Sidebar {role}",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


@override_settings(REQUIRE_PRIVILEGED_MFA=False)
def test_sidebar_groups_auto_expand_active_parent_and_preserve_all_urls():
    admin = _make_user("admin_sb@sijara.local", User.Role.ADMIN)
    c = Client()
    assert c.login(email=admin.email, password="SijaraPass123!")

    # 1. Dashboard Utama page -> all 5 accordion groups present, none expanded, mobile drawer toggle present
    r_dash = c.get(reverse("accounts:puskesmas_dashboard"))
    assert r_dash.status_code == 200
    html_dash = r_dash.content.decode("utf-8")
    for label in (
        "Dashboard Utama",
        "Data Master &amp; Sasaran",
        "Skrining &amp; Penilaian",
        "Manajemen Kasus",
        "Analitik &amp; Pelaporan",
        "Pengaturan &amp; Administrasi",
    ):
        assert label in html_dash
    assert 'id="sijaraDrawerOpen"' in html_dash
    assert 'id="sijaraSidebarCollapse"' in html_dash
    assert 'aria-controls="sijaraSidebar"' in html_dash
    assert 'data-nav-group="master"' in html_dash
    assert 'static/js/sidebar.js' in html_dash

    # 2. Active page in Data Master -> parent group 'master' auto-expands (is-open + aria-expanded="true")
    r_sch = c.get(reverse("schools:list"))
    assert r_sch.status_code == 200
    html_sch = r_sch.content.decode("utf-8")
    assert 'class="sijara-nav-group is-open" data-nav-group="master"' in html_sch
    assert 'class="sijara-nav-group " data-nav-group="cases"' in html_sch

    # 3. Active page in Manajemen Kasus -> parent group 'cases' auto-expands
    r_cases = c.get(reverse("cases:dashboard"))
    assert r_cases.status_code == 200
    html_cases = r_cases.content.decode("utf-8")
    assert 'class="sijara-nav-group is-open" data-nav-group="cases"' in html_cases
    assert 'class="sijara-nav-group " data-nav-group="master"' in html_cases

    # 4. Active page in Analitik & Pelaporan -> parent group 'analytics' auto-expands
    r_ana = c.get(reverse("analytics:master_dashboard"))
    assert r_ana.status_code == 200
    html_ana = r_ana.content.decode("utf-8")
    assert 'class="sijara-nav-group is-open" data-nav-group="analytics"' in html_ana

    # 5. Active page in Pengaturan & Administrasi -> parent group 'admin' auto-expands
    r_ret = c.get(reverse("retention:dashboard"))
    assert r_ret.status_code == 200
    html_ret = r_ret.content.decode("utf-8")
    assert 'class="sijara-nav-group is-open" data-nav-group="admin"' in html_ret


@override_settings(REQUIRE_PRIVILEGED_MFA=False)
def test_sidebar_rbac_strictly_preserved_for_admin_pj_nakes_and_guru():
    admin = _make_user("admin_sb_rbac@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj_sb_rbac@sijara.local", User.Role.PJ_KESWA)
    nakes = _make_user("nakes_sb_rbac@sijara.local", User.Role.NAKES)
    guru = _make_user("guru_sb_rbac@sijara.local", User.Role.GURU)

    # ADMIN sees all admin items
    c_admin = Client()
    c_admin.login(email=admin.email, password="SijaraPass123!")
    h_admin = c_admin.get(reverse("accounts:puskesmas_dashboard")).content.decode("utf-8")
    assert "Persetujuan Akun" in h_admin
    assert "Kebijakan Retensi" in h_admin
    assert "Retensi Data" in h_admin
    assert "Manajemen Algoritma" in h_admin

    # PJ_KESWA sees Retensi Data & Manajemen Algoritma, NOT Persetujuan Akun or Kebijakan Retensi
    c_pj = Client()
    c_pj.login(email=pj.email, password="SijaraPass123!")
    h_pj = c_pj.get(reverse("accounts:puskesmas_dashboard")).content.decode("utf-8")
    assert "Retensi Data" in h_pj
    assert "Manajemen Algoritma" in h_pj
    assert "Persetujuan Akun" not in h_pj
    assert "Kebijakan Retensi" not in h_pj

    # NAKES sees Manajer Arsip (read-only), NOT Retensi Data, Kebijakan Retensi, Persetujuan Akun, or Manajemen Algoritma
    c_nakes = Client()
    c_nakes.login(email=nakes.email, password="SijaraPass123!")
    h_nakes = c_nakes.get(reverse("accounts:puskesmas_dashboard")).content.decode("utf-8")
    assert "Manajer Arsip" in h_nakes
    assert "Retensi Data" not in h_nakes
    assert "Kebijakan Retensi" not in h_nakes
    assert "Persetujuan Akun" not in h_nakes
    assert "Manajemen Algoritma" not in h_nakes

    # GURU retains separate restricted Portal Sekolah navigation and ZERO Puskesmas accordion groups
    c_guru = Client()
    c_guru.login(email=guru.email, password="SijaraPass123!")
    h_guru = c_guru.get(reverse("accounts:guru_dashboard")).content.decode("utf-8")
    assert "Portal Sekolah" in h_guru
    assert "Dashboard Sekolah" in h_guru
    assert "data-nav-group=" not in h_guru
    assert "Manajemen Kasus" not in h_guru
    assert "Pengaturan &amp; Administrasi" not in h_guru
