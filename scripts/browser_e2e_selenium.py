#!/usr/bin/env python3
"""Real Headless Chrome/Chromium + Selenium Browser E2E Verification for SIJARA P07.3 (v0.8.3).

Guarantees:
- Uses real Django routes (/skrining/hasil/, /import/, /import/<batch_id>/, etc.) — never hardcoded 404 URLs.
- Checks actual HTTP status (via in-browser fetch/status verification + anti-404 DOM guard), page-specific
  DOM elements, and real interactive outcomes.
- Includes explicit negative self-check proving a 404 page FAILS validation (never false-green).
- Executes privileged login flow with MFA ENABLED (real TOTP verification via pyotp on /mfa/verifikasi/).
- Verifies synthetic MMYS ScreeningResult (anxiety & depression) small-cell (<5) and complementary
  suppression labels in the browser AND proves suppressed counts NEVER leak in chart JS data.
- Enforces exact browser viewports via CDP Emulation.setDeviceMetricsOverride:
  Desktop 1366x768, Tablet 768x1024, Mobile 390x844.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

import pyotp
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select

BASE_URL = os.environ.get("SIJARA_E2E_BASE_URL", "http://127.0.0.1:8765")
OUT_DIR = Path(os.environ.get("SIJARA_E2E_OUT_DIR", "ci_artifacts/screenshots_p07_3"))
ADMIN_TOTP_SECRET = os.environ.get("SIJARA_E2E_ADMIN_TOTP_SECRET", "").strip()
PJ_TOTP_SECRET = os.environ.get("SIJARA_E2E_PJ_TOTP_SECRET", "").strip()
ADMIN_RECOVERY_CODES = [c.strip() for c in os.environ.get("SIJARA_E2E_ADMIN_RECOVERY_CODES", "").split(",") if c.strip()]
IMPORT_BATCH_ID = os.environ.get("SIJARA_E2E_IMPORT_BATCH_ID", "").strip()
CASE_ID = os.environ.get("SIJARA_E2E_CASE_ID", "").strip()


def build_driver(width: int, height: int, *, mobile: bool = False) -> webdriver.Chrome:
    opts = Options()
    for candidate in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            opts.binary_location = found
            break
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--proxy-server=direct://")
    opts.add_argument("--proxy-bypass-list=*")
    opts.add_argument(f"--window-size={width},{height}")

    chromedriver_path = shutil.which("chromedriver")
    if chromedriver_path:
        driver = webdriver.Chrome(service=Service(chromedriver_path), options=opts)
    else:
        driver = webdriver.Chrome(options=opts)
    driver.set_page_load_timeout(25)

    driver.execute_cdp_cmd(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": width,
            "height": height,
            "deviceScaleFactor": 1,
            "mobile": mobile,
        },
    )
    return driver


def inspect_viewport(driver: webdriver.Chrome, expected_w: int, expected_h: int) -> dict:
    dims = driver.execute_script(
        "return {innerW: window.innerWidth, innerH: window.innerHeight, "
        "scrollW: document.documentElement.scrollWidth, clientW: document.documentElement.clientWidth};"
    )
    inner_w = int(dims["innerW"])
    inner_h = int(dims["innerH"])
    overflow_px = max(0, int(dims["scrollW"]) - int(dims["clientW"]))
    assert inner_w == expected_w, f"Expected actual viewport width {expected_w}, got {inner_w}"
    assert inner_h == expected_h, f"Expected actual viewport height {expected_h}, got {inner_h}"
    return {
        "inner_width": inner_w,
        "inner_height": inner_h,
        "scroll_width": int(dims["scrollW"]),
        "client_width": int(dims["clientW"]),
        "overflow_px": overflow_px,
    }


def fetch_http_status_in_browser(driver: webdriver.Chrome, path: str) -> int:
    """Measure the real HTTP response status for path using the browser's authenticated session."""
    status = driver.execute_async_script(
        """
        const path = arguments[0];
        const done = arguments[arguments.length - 1];
        fetch(path, { credentials: "same-origin", redirect: "follow" })
          .then(resp => done(resp.status))
          .catch(() => done(-1));
        """,
        path,
    )
    return int(status)


def navigate_and_verify_page(
    driver: webdriver.Chrome,
    *,
    path: str,
    expected_w: int,
    expected_h: int,
    required_selectors: list[str],
    required_texts: list[str],
    expected_status: int = 200,
) -> dict:
    """
    Navigate to path and strictly verify:
    1. Actual HTTP status == expected_status (rejects 404/500 even if page HTML contains words).
    2. Anti-404/500 title & template guard.
    3. Exact viewport dimensions and zero horizontal overflow.
    4. Presence of page-specific CSS selectors and known synthetic content texts.
    """
    driver.get(f"{BASE_URL}{path}")
    time.sleep(0.45)
    http_status = fetch_http_status_in_browser(driver, path)
    if http_status != expected_status:
        raise AssertionError(f"HTTP status mismatch on {path}: expected {expected_status}, got {http_status}")

    title_low = (driver.title or "").lower()
    src = driver.page_source
    if expected_status == 200 and ("page not found" in title_low or "not found (404)" in src.lower()):
        raise AssertionError(f"404 template detected on {path} despite checks")

    vp = inspect_viewport(driver, expected_w, expected_h)

    for sel in required_selectors:
        els = driver.find_elements(By.CSS_SELECTOR, sel)
        if not els:
            raise AssertionError(f"Required DOM selector '{sel}' not found on {path}")

    for txt in required_texts:
        if txt not in src:
            raise AssertionError(f"Required content '{txt}' missing on {path}")

    return {"http_status": http_status, "viewport": vp}


def login_via_browser(
    driver: webdriver.Chrome,
    email: str,
    password: str,
    *,
    totp_secret: str = "",
    mfa_token_override: str = "",
) -> dict:
    driver.get(f"{BASE_URL}/masuk/")
    time.sleep(0.35)
    email_el = driver.find_element(By.NAME, "email")
    pw_el = driver.find_element(By.NAME, "password")
    email_el.clear()
    email_el.send_keys(email)
    pw_el.clear()
    pw_el.send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "main button[type='submit']").click()
    time.sleep(0.55)

    mfa_challenged = "/mfa/verifikasi/" in driver.current_url
    if totp_secret or mfa_token_override:
        assert mfa_challenged, f"Expected privileged MFA redirect to /mfa/verifikasi/ for {email}, got {driver.current_url}"
        token = mfa_token_override or pyotp.TOTP(totp_secret).now()
        token_el = driver.find_element(By.NAME, "token")
        token_el.clear()
        token_el.send_keys(token)
        driver.find_element(By.CSS_SELECTOR, "main button[type='submit']").click()
        time.sleep(0.55)
        assert "/mfa/verifikasi/" not in driver.current_url, f"MFA TOTP verification failed for {email}"
    return {"mfa_challenged": mfa_challenged, "landed_url": driver.current_url}


def logout_via_browser(driver: webdriver.Chrome) -> None:
    driver.delete_all_cookies()
    driver.get(f"{BASE_URL}/masuk/")
    time.sleep(0.25)


def extract_teacher_chart_payload(page_source: str) -> dict:
    """Extract the json_script teacher_chart_data object rendered in templates/portal_guru/module.html."""
    match = re.search(
        r'<script[^>]*id="sijara-teacher-chart-data"[^>]*>(.*?)</script>',
        page_source,
        flags=re.DOTALL,
    )
    if not match:
        raise AssertionError("Elemen json_script '#sijara-teacher-chart-data' tidak ditemukan pada halaman Portal Guru.")
    return json.loads(match.group(1))


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict = {
        "browser": "Chrome/Chromium + Selenium (CDP exact viewport enforcement + HTTP status verification)",
        "base_url": BASE_URL,
        "viewports_verified": {"desktop": "1366x768", "tablet": "768x1024", "mobile": "390x844"},
        "checks": [],
        "screenshots": [],
    }

    # 1. DESKTOP (1366 x 768)
    d_desk = build_driver(1366, 768, mobile=False)
    try:
        # Privileged Admin login WITH active MFA (TOTP)
        mfa_res = login_via_browser(
            d_desk,
            "admin_e2e@sijara.local",
            "SijaraPass123!",
            totp_secret=ADMIN_TOTP_SECRET,
        )
        report["checks"].append({
            "name": "privileged_admin_mfa_login_desktop",
            "passed": True,
            "mfa_challenged": mfa_res["mfa_challenged"],
            "landed_url": mfa_res["landed_url"],
        })

        # Negative self-check: prove that pointing navigate_and_verify_page at a 404 route FAILS closed!
        detected_404_failure = False
        try:
            navigate_and_verify_page(
                d_desk,
                path="/rute-tidak-ada-404-uji/",
                expected_w=1366,
                expected_h=768,
                required_selectors=["body"],
                required_texts=["SIJARA"],
            )
        except AssertionError as exc:
            detected_404_failure = "404" in str(exc)
        assert detected_404_failure, "404 negative self-check MUST fail when pointed at a non-existent route!"
        report["checks"].append({"name": "negative_404_guard_fails_closed", "passed": True})

        # Verify navbar logo cleanup: Kemenkes removed, Puskesmas Cilandak & Trisakti logos preserved without text labels
        d_desk.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.35)
        nav_html = d_desk.find_element(By.CSS_SELECTOR, "header.sijara-navbar").get_attribute("innerHTML")
        assert "logo_kemenkes.png" not in nav_html and "Kemenkes RI" not in nav_html
        assert "logo_pkm_cilandak.png" in nav_html and "logo_trisakti.png" in nav_html
        report["checks"].append({"name": "navbar_branding_logos_only", "passed": True})

        desktop_pages = [
            (
                "admin_dashboard_desktop",
                "/dashboard/",
                ["nav#sijaraSidebar", "main"],
                ["Dashboard", "Portal Puskesmas"],
                "01_admin_dashboard_desktop.png",
            ),
            (
                "screening_results_desktop",
                "/skrining/hasil/",
                ["h1", "table"],
                ["Hasil Skoring MMYS", "SJR-E2E-000", "SMPN Cilandak E2E"],
                "07_screening_results.png",
            ),
            (
                "analytics_page_desktop",
                "/analitik/dashboard/",
                ["main", "canvas"],
                ["Analitik", "Ringkasan Longitudinal", "Skrining Ulang"],
                "08_analytics_page.png",
            ),
            (
                "import_center_desktop",
                "/import/",
                ["main", "table"],
                ["Import", "IMP-E2E-001", "synthetic_e2e_import.xlsx"],
                "09_import_center.png",
            ),
            (
                "case_documentation_desktop",
                "/kasus/",
                ["main", "table"],
                ["Kasus"],
                "10_case_documentation.png",
            ),
            (
                "retention_dashboard_desktop",
                "/retensi/dashboard/",
                ["main"],
                ["Retensi"],
                "12_retention_dashboard_desktop.png",
            ),
            (
                "archive_manager_desktop",
                "/retensi/arsip/",
                ["main"],
                ["Manajer Arsip"],
                "13_archive_manager_desktop.png",
            ),
        ]

        if IMPORT_BATCH_ID:
            desktop_pages.insert(
                4,
                (
                    "import_preview_batch_desktop",
                    f"/import/{IMPORT_BATCH_ID}/",
                    ["main", "table"],
                    ["Siswa Impor E2E", "SMPN Cilandak E2E"],
                    "09b_import_preview_batch.png",
                ),
            )

        for slug, path, selectors, texts, fname in desktop_pages:
            res = navigate_and_verify_page(
                d_desk,
                path=path,
                expected_w=1366,
                expected_h=768,
                required_selectors=selectors,
                required_texts=texts,
            )
            out_p = OUT_DIR / fname
            d_desk.save_screenshot(str(out_p))
            report["screenshots"].append(str(out_p))
            report["checks"].append({
                "name": slug,
                "url": path,
                "http_status": res["http_status"],
                "passed": True,
                "viewport": res["viewport"],
            })

        # Collapsible sidebar accordion click expand/collapse verification (Desktop 1366x768)
        d_desk.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.35)
        grp_btn = d_desk.find_element(By.CSS_SELECTOR, '[data-nav-group="cases"] .sijara-nav-group-btn')
        assert grp_btn.get_attribute("aria-expanded") == "false"
        grp_btn.click()
        time.sleep(0.25)
        assert grp_btn.get_attribute("aria-expanded") == "true"
        p_acc = OUT_DIR / "14_sidebar_accordion_expanded_desktop.png"
        d_desk.save_screenshot(str(p_acc))
        report["screenshots"].append(str(p_acc))
        grp_btn.click()
        time.sleep(0.25)
        assert grp_btn.get_attribute("aria-expanded") == "false"
        report["checks"].append({"name": "sidebar_accordion_toggle_desktop", "passed": True})

        # PJ Keswa login WITH active MFA (TOTP)
        logout_via_browser(d_desk)
        pj_mfa = login_via_browser(
            d_desk,
            "pj_e2e@sijara.local",
            "SijaraPass123!",
            totp_secret=PJ_TOTP_SECRET,
        )
        pj_res = navigate_and_verify_page(
            d_desk,
            path="/dashboard/",
            expected_w=1366,
            expected_h=768,
            required_selectors=["nav#sijaraSidebar", "main"],
            required_texts=["Dashboard"],
        )
        report["checks"].append({
            "name": "pj_keswa_mfa_dashboard_desktop",
            "passed": True,
            "mfa_challenged": pj_mfa["mfa_challenged"],
            "http_status": pj_res["http_status"],
            "viewport": pj_res["viewport"],
        })

        # NAKES dashboard desktop + RBAC check (403 on retention dashboard, 200 read-only on archive)
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "nakes_e2e@sijara.local", "SijaraPass123!")
        nd_res = navigate_and_verify_page(
            d_desk,
            path="/dashboard/",
            expected_w=1366,
            expected_h=768,
            required_selectors=["nav#sijaraSidebar", "main"],
            required_texts=["Dashboard"],
        )
        p_nd = OUT_DIR / "03_nakes_dashboard_desktop.png"
        d_desk.save_screenshot(str(p_nd))
        report["screenshots"].append(str(p_nd))
        report["checks"].append({
            "name": "nakes_dashboard_desktop",
            "passed": True,
            "http_status": nd_res["http_status"],
            "viewport": nd_res["viewport"],
        })

        nakes_ret_status = fetch_http_status_in_browser(d_desk, "/retensi/dashboard/")
        assert nakes_ret_status == 403, f"Expected NAKES 403 on /retensi/dashboard/, got {nakes_ret_status}"
        ar_res = navigate_and_verify_page(
            d_desk,
            path="/retensi/arsip/",
            expected_w=1366,
            expected_h=768,
            required_selectors=["main"],
            required_texts=["Manajer Arsip"],
        )
        assert 'value="restore"' not in d_desk.page_source
        report["checks"].append({
            "name": "nakes_retention_rbac_desktop",
            "passed": True,
            "retention_dashboard_status": nakes_ret_status,
            "archive_status": ar_res["http_status"],
        })

        # P09-09 + P09-02 Browser E2E: Nakes authorizes Guru BK A on case detail;
        # Guru A sees authorized student & returns referral; Guru B (same school, unassigned) sees nothing!
        if CASE_ID:
            cd_res = navigate_and_verify_page(
                d_desk,
                path=f"/kasus/{CASE_ID}/",
                expected_w=1366,
                expected_h=768,
                required_selectors=["#chkTrained", "#chkFeasible", "#chkCapacity", "#selCounselor"],
                required_texts=["Otorisasi Pendampingan Guru BK", "Guru BK E2E"],
            )
            for chk_id in ("chkTrained", "chkFeasible", "chkCapacity"):
                chk_el = d_desk.find_element(By.ID, chk_id)
                d_desk.execute_script("arguments[0].scrollIntoView({block: 'center'});", chk_el)
                time.sleep(0.1)
                chk_el.click()
            sel_el = d_desk.find_element(By.ID, "selCounselor")
            d_desk.execute_script("arguments[0].scrollIntoView({block: 'center'});", sel_el)
            sel = Select(sel_el)
            for opt in sel.options:
                if "guru_e2e@sijara.local" in opt.text:
                    sel.select_by_visible_text(opt.text)
                    break
            notes_el = d_desk.find_element(By.NAME, "sanitized_guidance_notes")
            d_desk.execute_script("arguments[0].scrollIntoView({block: 'center'});", notes_el)
            notes_el.send_keys("Panduan E2E khusus Guru A.")
            submit_el = d_desk.find_element(By.CSS_SELECTOR, "form[action*='otorisasi-sekolah'] button[type='submit']")
            d_desk.execute_script("arguments[0].scrollIntoView({block: 'center'});", submit_el)
            time.sleep(0.1)
            submit_el.click()
            time.sleep(0.5)
            assert "Panduan E2E khusus Guru A." in d_desk.page_source
            p_cd = OUT_DIR / "16_case_detail_guru_bk_auth_desktop.png"
            d_desk.save_screenshot(str(p_cd))
            report["screenshots"].append(str(p_cd))
            report["checks"].append({
                "name": "nakes_case_detail_authorize_guru_bk_desktop",
                "passed": True,
                "http_status": cd_res["http_status"],
            })

            # Unassigned Guru B (same school) MUST NOT see Siswa E2E 0 or Guru A guidance notes!
            logout_via_browser(d_desk)
            login_via_browser(d_desk, "guru_b_e2e@sijara.local", "SijaraPass123!")
            navigate_and_verify_page(
                d_desk,
                path="/guru/indikator-risiko/",
                expected_w=1366,
                expected_h=768,
                required_selectors=["main"],
                required_texts=["Portal Sekolah SIJARA"],
            )
            assert "Siswa E2E 0" not in d_desk.page_source
            assert "Panduan E2E khusus Guru A." not in d_desk.page_source
            report["checks"].append({"name": "unassigned_guru_b_isolated_same_school_desktop", "passed": True})

        # Teacher (GURU A) dashboard desktop — verify MMYS anxiety & depression primary (<5) + complementary suppression
        # AND prove suppressed values NEVER leak via chart JSON sent to the browser!
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "guru_e2e@sijara.local", "SijaraPass123!")
        if CASE_ID:
            navigate_and_verify_page(
                d_desk,
                path="/guru/indikator-risiko/",
                expected_w=1366,
                expected_h=768,
                required_selectors=["main"],
                required_texts=["Siswa E2E 0", "Panduan E2E khusus Guru A."],
            )
            p_gr = OUT_DIR / "17_guru_a_authorized_risk_view_desktop.png"
            d_desk.save_screenshot(str(p_gr))
            report["screenshots"].append(str(p_gr))
            report["checks"].append({"name": "assigned_guru_a_sees_authorized_case_desktop", "passed": True})
        gd_res = navigate_and_verify_page(
            d_desk,
            path="/guru/dashboard/",
            expected_w=1366,
            expected_h=768,
            required_selectors=["main", "canvas"],
            required_texts=[
                "&lt;5 (disamarkan demi privasi)",
                "Disamarkan demi privasi",
            ],
        )
        chart_data = extract_teacher_chart_payload(d_desk.page_source)
        # Seeded school has Anxiety={NORMAL:12, RINGAN:0, BERAT:2} and Depression={NORMAL:12, RINGAN:2, BERAT:0}
        # Primary (2) -> None, Complementary (12) -> None, Zero (0) -> 0
        assert chart_data["anxiety"] == [None, 0, None], f"Suppressed anxiety counts leaked to chart JSON: {chart_data}"
        assert chart_data["depression"] == [None, None, 0], f"Suppressed depression counts leaked to chart JSON: {chart_data}"

        p_gd = OUT_DIR / "05_teacher_dashboard_desktop.png"
        d_desk.save_screenshot(str(p_gd))
        report["screenshots"].append(str(p_gd))
        report["checks"].append({
            "name": "teacher_dashboard_mmys_suppression_and_chart_privacy_desktop",
            "passed": True,
            "http_status": gd_res["http_status"],
            "chart_payload": chart_data,
            "viewport": gd_res["viewport"],
        })
    finally:
        d_desk.quit()

    # 2. TABLET (768 x 1024)
    d_tab = build_driver(768, 1024, mobile=True)
    try:
        login_via_browser(d_tab, "admin_e2e@sijara.local", "SijaraPass123!", mfa_token_override=ADMIN_RECOVERY_CODES[0] if len(ADMIN_RECOVERY_CODES) >= 1 else "", totp_secret="" if ADMIN_RECOVERY_CODES else ADMIN_TOTP_SECRET)
        tab_res = navigate_and_verify_page(
            d_tab,
            path="/dashboard/",
            expected_w=768,
            expected_h=1024,
            required_selectors=["nav#sijaraSidebar", "main"],
            required_texts=["Dashboard"],
        )
        assert tab_res["viewport"]["overflow_px"] <= 4
        p_tab = OUT_DIR / "11_admin_dashboard_tablet_768x1024.png"
        d_tab.save_screenshot(str(p_tab))
        report["screenshots"].append(str(p_tab))
        report["checks"].append({
            "name": "admin_dashboard_tablet_768x1024",
            "passed": True,
            "http_status": tab_res["http_status"],
            "viewport": tab_res["viewport"],
        })
    finally:
        d_tab.quit()

    # 3. MOBILE (EXACT 390 x 844)
    d_mob = build_driver(390, 844, mobile=True)
    try:
        login_via_browser(d_mob, "admin_e2e@sijara.local", "SijaraPass123!", mfa_token_override=ADMIN_RECOVERY_CODES[1] if len(ADMIN_RECOVERY_CODES) >= 2 else "", totp_secret="" if len(ADMIN_RECOVERY_CODES) >= 2 else ADMIN_TOTP_SECRET)
        am_res = navigate_and_verify_page(
            d_mob,
            path="/dashboard/",
            expected_w=390,
            expected_h=844,
            required_selectors=["#sijaraDrawerOpen", "main"],
            required_texts=["Dashboard"],
        )
        assert am_res["viewport"]["overflow_px"] <= 4
        p_am = OUT_DIR / "02_admin_dashboard_mobile.png"
        d_mob.save_screenshot(str(p_am))
        report["screenshots"].append(str(p_am))
        report["checks"].append({
            "name": "admin_dashboard_mobile_390x844",
            "passed": True,
            "http_status": am_res["http_status"],
            "viewport": am_res["viewport"],
        })

        # Mobile drawer open/close verification (390x844)
        drawer_btn = d_mob.find_element(By.ID, "sijaraDrawerOpen")
        drawer_btn.click()
        time.sleep(0.3)
        assert drawer_btn.get_attribute("aria-expanded") == "true"
        p_drw = OUT_DIR / "15_sidebar_drawer_open_mobile.png"
        d_mob.save_screenshot(str(p_drw))
        report["screenshots"].append(str(p_drw))
        d_mob.find_element(By.ID, "sijaraDrawerClose").click()
        time.sleep(0.25)
        assert drawer_btn.get_attribute("aria-expanded") == "false"
        report["checks"].append({"name": "sidebar_drawer_toggle_mobile_390x844", "passed": True})

        logout_via_browser(d_mob)
        login_via_browser(d_mob, "nakes_e2e@sijara.local", "SijaraPass123!")
        nm_res = navigate_and_verify_page(
            d_mob,
            path="/dashboard/",
            expected_w=390,
            expected_h=844,
            required_selectors=["main"],
            required_texts=["Dashboard"],
        )
        assert nm_res["viewport"]["overflow_px"] <= 4
        p_nm = OUT_DIR / "04_nakes_dashboard_mobile.png"
        d_mob.save_screenshot(str(p_nm))
        report["screenshots"].append(str(p_nm))
        report["checks"].append({
            "name": "nakes_dashboard_mobile_390x844",
            "passed": True,
            "http_status": nm_res["http_status"],
            "viewport": nm_res["viewport"],
        })

        logout_via_browser(d_mob)
        login_via_browser(d_mob, "guru_e2e@sijara.local", "SijaraPass123!")
        gm_res = navigate_and_verify_page(
            d_mob,
            path="/guru/dashboard/",
            expected_w=390,
            expected_h=844,
            required_selectors=["main", "canvas"],
            required_texts=["&lt;5 (disamarkan demi privasi)", "Disamarkan demi privasi"],
        )
        assert gm_res["viewport"]["overflow_px"] <= 4
        p_gm = OUT_DIR / "06_teacher_dashboard_mobile.png"
        d_mob.save_screenshot(str(p_gm))
        report["screenshots"].append(str(p_gm))
        report["checks"].append({
            "name": "teacher_dashboard_mobile_390x844",
            "passed": True,
            "http_status": gm_res["http_status"],
            "viewport": gm_res["viewport"],
        })
    finally:
        d_mob.quit()

    all_ok = all(c["passed"] for c in report["checks"])
    report["overall_passed"] = all_ok
    (OUT_DIR / "browser_e2e_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
