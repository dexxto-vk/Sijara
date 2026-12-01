#!/usr/bin/env python3
"""Real Headless Chrome/Chromium + Selenium Browser E2E Verification for SIJARA P07.2 (v0.8.2).

Enforces exact browser viewports via CDP Emulation.setDeviceMetricsOverride and verifies actual
window.innerWidth / window.innerHeight via JavaScript:
- Desktop: 1366 x 768
- Tablet:   768 x 1024
- Mobile:   390 x 844

Captures all 10 required synthetic Chromium screenshots + Tablet screenshot into OUT_DIR.
"""
import json
import os
import shutil
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By

BASE_URL = os.environ.get("SIJARA_E2E_BASE_URL", "http://127.0.0.1:8765")
OUT_DIR = Path(os.environ.get("SIJARA_E2E_OUT_DIR", "ci_artifacts/screenshots_p07_2"))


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

    # Guarantee exact innerWidth/innerHeight (never 485px minimum Chrome window width on mobile!)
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


def login_via_browser(driver: webdriver.Chrome, email: str, password: str) -> None:
    driver.get(f"{BASE_URL}/masuk/")
    time.sleep(0.35)
    email_el = driver.find_element(By.NAME, "email")
    pw_el = driver.find_element(By.NAME, "password")
    email_el.clear()
    email_el.send_keys(email)
    pw_el.clear()
    pw_el.send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()
    time.sleep(0.55)


def logout_via_browser(driver: webdriver.Chrome) -> None:
    driver.delete_all_cookies()
    driver.get(f"{BASE_URL}/masuk/")
    time.sleep(0.25)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict = {
        "browser": "Chrome/Chromium + Selenium (CDP exact viewport enforcement)",
        "base_url": BASE_URL,
        "viewports_verified": {"desktop": "1366x768", "tablet": "768x1024", "mobile": "390x844"},
        "checks": [],
        "screenshots": [],
    }

    # 1. DESKTOP (1366 x 768)
    d_desk = build_driver(1366, 768, mobile=False)
    try:
        login_via_browser(d_desk, "admin_e2e@sijara.local", "SijaraPass123!")
        desktop_pages = [
            ("admin_dashboard_desktop", "/dashboard/", "Dashboard", "01_admin_dashboard_desktop.png"),
            ("screening_results_desktop", "/skrining/", "Skrining", "07_screening_results.png"),
            ("analytics_page_desktop", "/analitik/dashboard/", "Analitik", "08_analytics_page.png"),
            ("import_preview_desktop", "/impor/", "Impor", "09_import_preview.png"),
            ("case_documentation_desktop", "/kasus/", "Kasus", "10_case_documentation.png"),
            ("retention_dashboard_desktop", "/retensi/dashboard/", "Retensi", "12_retention_dashboard_desktop.png"),
            ("archive_manager_desktop", "/retensi/arsip/", "Manajer Arsip", "13_archive_manager_desktop.png"),
        ]
        for slug, path, marker, fname in desktop_pages:
            d_desk.get(f"{BASE_URL}{path}")
            time.sleep(0.45)
            vp = inspect_viewport(d_desk, 1366, 768)
            out_p = OUT_DIR / fname
            d_desk.save_screenshot(str(out_p))
            report["screenshots"].append(str(out_p))
            passed = marker.lower() in d_desk.page_source.lower()
            report["checks"].append({"name": slug, "url": path, "passed": passed, "viewport": vp})
            assert passed, f"Marker '{marker}' missing on {path}"

        # Collapsible sidebar accordion click expand/collapse verification (Desktop 1366x768)
        d_desk.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.35)
        grp_btn = d_desk.find_element(By.CSS_SELECTOR, '[data-nav-group="cases"] .sijara-nav-group-btn')
        assert grp_btn.get_attribute("aria-expanded") == "false"
        grp_btn.click()
        time.sleep(0.25)
        assert grp_btn.get_attribute("aria-expanded") == "true"
        d_desk.save_screenshot(str(OUT_DIR / "14_sidebar_accordion_expanded_desktop.png"))
        grp_btn.click()
        time.sleep(0.25)
        assert grp_btn.get_attribute("aria-expanded") == "false"
        report["checks"].append({"name": "sidebar_accordion_toggle_desktop", "passed": True})

        # PJ Keswa dashboard check
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "pj_e2e@sijara.local", "SijaraPass123!")
        d_desk.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.4)
        vp_pj = inspect_viewport(d_desk, 1366, 768)
        report["checks"].append({"name": "pj_keswa_dashboard_desktop", "passed": "Dashboard" in d_desk.page_source, "viewport": vp_pj})

        # NAKES dashboard desktop + RBAC check (403 on retention dashboard, read-only on archive)
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "nakes_e2e@sijara.local", "SijaraPass123!")
        d_desk.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.45)
        vp_nd = inspect_viewport(d_desk, 1366, 768)
        p_nd = OUT_DIR / "03_nakes_dashboard_desktop.png"
        d_desk.save_screenshot(str(p_nd))
        report["screenshots"].append(str(p_nd))
        report["checks"].append({"name": "nakes_dashboard_desktop", "passed": "Dashboard" in d_desk.page_source, "viewport": vp_nd})

        d_desk.get(f"{BASE_URL}/retensi/dashboard/")
        time.sleep(0.3)
        nakes_blocked = "403" in d_desk.title or "Forbidden" in d_desk.page_source or "tidak memiliki kewenangan" in d_desk.page_source.lower()
        d_desk.get(f"{BASE_URL}/retensi/arsip/")
        time.sleep(0.35)
        nakes_ro = ("Manajer Arsip" in d_desk.page_source) and ('value="restore"' not in d_desk.page_source)
        report["checks"].append({"name": "nakes_retention_rbac_desktop", "passed": nakes_blocked and nakes_ro})
        assert nakes_blocked and nakes_ro

        # Teacher (GURU) dashboard desktop — verify n < 5 suppression rendered in DOM
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "guru_e2e@sijara.local", "SijaraPass123!")
        d_desk.get(f"{BASE_URL}/guru/dashboard/")
        time.sleep(0.45)
        vp_gd = inspect_viewport(d_desk, 1366, 768)
        p_gd = OUT_DIR / "05_teacher_dashboard_desktop.png"
        d_desk.save_screenshot(str(p_gd))
        report["screenshots"].append(str(p_gd))
        guru_src = d_desk.page_source
        guru_ok = "&lt;5 (disamarkan demi privasi)" in guru_src and '<div class="fs-2 fw-bold text-warning">2</div>' not in guru_src
        report["checks"].append({"name": "teacher_dashboard_desktop", "passed": guru_ok, "viewport": vp_gd})
        assert guru_ok
    finally:
        d_desk.quit()

    # 2. TABLET (768 x 1024)
    d_tab = build_driver(768, 1024, mobile=True)
    try:
        login_via_browser(d_tab, "admin_e2e@sijara.local", "SijaraPass123!")
        d_tab.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.45)
        vp_tab = inspect_viewport(d_tab, 768, 1024)
        p_tab = OUT_DIR / "11_admin_dashboard_tablet_768x1024.png"
        d_tab.save_screenshot(str(p_tab))
        report["screenshots"].append(str(p_tab))
        report["checks"].append({"name": "admin_dashboard_tablet_768x1024", "passed": vp_tab["overflow_px"] <= 4, "viewport": vp_tab})
    finally:
        d_tab.quit()

    # 3. MOBILE (EXACT 390 x 844)
    d_mob = build_driver(390, 844, mobile=True)
    try:
        # Admin dashboard mobile
        login_via_browser(d_mob, "admin_e2e@sijara.local", "SijaraPass123!")
        d_mob.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.45)
        vp_am = inspect_viewport(d_mob, 390, 844)
        p_am = OUT_DIR / "02_admin_dashboard_mobile.png"
        d_mob.save_screenshot(str(p_am))
        report["screenshots"].append(str(p_am))
        report["checks"].append({"name": "admin_dashboard_mobile_390x844", "passed": vp_am["overflow_px"] <= 4, "viewport": vp_am})

        # Mobile drawer open/close verification (390x844)
        drawer_btn = d_mob.find_element(By.ID, "sijaraDrawerOpen")
        drawer_btn.click()
        time.sleep(0.3)
        assert drawer_btn.get_attribute("aria-expanded") == "true"
        d_mob.save_screenshot(str(OUT_DIR / "15_sidebar_drawer_open_mobile.png"))
        d_mob.find_element(By.ID, "sijaraDrawerClose").click()
        time.sleep(0.25)
        assert drawer_btn.get_attribute("aria-expanded") == "false"
        report["checks"].append({"name": "sidebar_drawer_toggle_mobile_390x844", "passed": True})

        # NAKES dashboard mobile
        logout_via_browser(d_mob)
        login_via_browser(d_mob, "nakes_e2e@sijara.local", "SijaraPass123!")
        d_mob.get(f"{BASE_URL}/dashboard/")
        time.sleep(0.45)
        vp_nm = inspect_viewport(d_mob, 390, 844)
        p_nm = OUT_DIR / "04_nakes_dashboard_mobile.png"
        d_mob.save_screenshot(str(p_nm))
        report["screenshots"].append(str(p_nm))
        report["checks"].append({"name": "nakes_dashboard_mobile_390x844", "passed": vp_nm["overflow_px"] <= 4, "viewport": vp_nm})

        # Teacher dashboard mobile
        logout_via_browser(d_mob)
        login_via_browser(d_mob, "guru_e2e@sijara.local", "SijaraPass123!")
        d_mob.get(f"{BASE_URL}/guru/dashboard/")
        time.sleep(0.45)
        vp_gm = inspect_viewport(d_mob, 390, 844)
        p_gm = OUT_DIR / "06_teacher_dashboard_mobile.png"
        d_mob.save_screenshot(str(p_gm))
        report["screenshots"].append(str(p_gm))
        mob_guru_ok = ("&lt;5 (disamarkan demi privasi)" in d_mob.page_source) and vp_gm["overflow_px"] <= 4
        report["checks"].append({"name": "teacher_dashboard_mobile_390x844", "passed": mob_guru_ok, "viewport": vp_gm})
        assert mob_guru_ok
    finally:
        d_mob.quit()

    all_ok = all(c["passed"] for c in report["checks"])
    report["overall_passed"] = all_ok
    (OUT_DIR / "browser_e2e_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
