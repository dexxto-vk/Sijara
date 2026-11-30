#!/usr/bin/env python3
"""Real Headless Chrome/Chromium + Selenium Browser E2E Verification for SIJARA P07.1 (v0.8.1).

Tests actual DOM rendering, form login/logout, role dashboards, RBAC (NAKES 403 on retention dashboard,
read-only archive view), Portal Guru n<5 suppression in live DOM, responsive desktop (1280x800) and
mobile (390x844) viewports, horizontal overflow checks, and captures real browser PNG screenshots.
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
OUT_DIR = Path(os.environ.get("SIJARA_E2E_OUT_DIR", "docs/screenshots_p07_1"))


def build_driver(width: int, height: int) -> webdriver.Chrome:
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
    driver.set_page_load_timeout(20)
    return driver


def check_overflow(driver: webdriver.Chrome) -> dict:
    scroll_w = driver.execute_script("return document.documentElement.scrollWidth;")
    client_w = driver.execute_script("return document.documentElement.clientWidth;")
    return {
        "scroll_width": int(scroll_w),
        "client_width": int(client_w),
        "overflow_px": max(0, int(scroll_w) - int(client_w)),
    }


def login_via_browser(driver: webdriver.Chrome, email: str, password: str) -> None:
    driver.get(f"{BASE_URL}/masuk/")
    time.sleep(0.4)
    email_el = driver.find_element(By.NAME, "email")
    pw_el = driver.find_element(By.NAME, "password")
    email_el.clear()
    email_el.send_keys(email)
    pw_el.clear()
    pw_el.send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()
    time.sleep(0.6)


def logout_via_browser(driver: webdriver.Chrome) -> None:
    driver.delete_all_cookies()
    driver.get(f"{BASE_URL}/masuk/")
    time.sleep(0.3)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict = {
        "browser": "Chrome/Chromium + Selenium",
        "base_url": BASE_URL,
        "checks": [],
        "screenshots": [],
    }

    # 1. Desktop (1280x800) E2E Journey
    d_desk = build_driver(1280, 800)
    try:
        # Login page
        d_desk.get(f"{BASE_URL}/masuk/")
        time.sleep(0.4)
        p_login = OUT_DIR / "01_login_desktop.png"
        d_desk.save_screenshot(str(p_login))
        report["screenshots"].append(str(p_login))
        report["checks"].append({
            "name": "login_page_desktop",
            "passed": "SIJARA" in d_desk.page_source,
            "overflow": check_overflow(d_desk),
        })

        # Admin login & core modules
        login_via_browser(d_desk, "admin_e2e@sijara.local", "SijaraPass123!")
        for slug, path, marker, fname in [
            ("admin_dashboard_desktop", "/dashboard/", "Dashboard", "02_admin_dashboard_desktop.png"),
            ("analytics_dashboard_desktop", "/analitik/dashboard/", "Analitik", "03_analytics_dashboard_desktop.png"),
            ("retention_dashboard_desktop", "/retensi/dashboard/", "Retensi", "04_retention_dashboard_desktop.png"),
            ("archive_manager_desktop", "/retensi/arsip/", "Manajer Arsip", "05_archive_manager_desktop.png"),
        ]:
            d_desk.get(f"{BASE_URL}{path}")
            time.sleep(0.5)
            out_p = OUT_DIR / fname
            d_desk.save_screenshot(str(out_p))
            report["screenshots"].append(str(out_p))
            ov = check_overflow(d_desk)
            passed = marker.lower() in d_desk.page_source.lower()
            report["checks"].append({
                "name": slug,
                "url": path,
                "passed": passed,
                "overflow": ov,
            })
            assert passed, f"Marker '{marker}' not found on {path}"

        # NAKES read-only archive verification + 403 on retention dashboard
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "nakes_e2e@sijara.local", "SijaraPass123!")
        d_desk.get(f"{BASE_URL}/retensi/dashboard/")
        time.sleep(0.3)
        nakes_dash_blocked = "403" in d_desk.title or "Forbidden" in d_desk.page_source or "tidak memiliki kewenangan" in d_desk.page_source.lower()
        d_desk.get(f"{BASE_URL}/retensi/arsip/")
        time.sleep(0.4)
        nakes_arc_ro = ("Manajer Arsip" in d_desk.page_source) and ('value="restore"' not in d_desk.page_source)
        report["checks"].append({
            "name": "nakes_retention_rbac_desktop",
            "passed": nakes_dash_blocked and nakes_arc_ro,
            "nakes_dash_blocked": nakes_dash_blocked,
            "nakes_archive_readonly": nakes_arc_ro,
        })
        assert nakes_dash_blocked and nakes_arc_ro, "NAKES RBAC check failed in live browser"

        # GURU Portal Dashboard — verify n < 5 suppression rendered in real DOM
        logout_via_browser(d_desk)
        login_via_browser(d_desk, "guru_e2e@sijara.local", "SijaraPass123!")
        d_desk.get(f"{BASE_URL}/guru/dashboard/")
        time.sleep(0.5)
        p_guru = OUT_DIR / "06_portal_guru_desktop.png"
        d_desk.save_screenshot(str(p_guru))
        report["screenshots"].append(str(p_guru))
        guru_src = d_desk.page_source
        guru_suppressed_ok = (
            "&lt;5 (disamarkan demi privasi)" in guru_src
            and '<div class="fs-2 fw-bold text-warning">2</div>' not in guru_src
        )
        report["checks"].append({
            "name": "portal_guru_suppression_desktop",
            "passed": guru_suppressed_ok,
            "overflow": check_overflow(d_desk),
        })
        assert guru_suppressed_ok, "Portal Guru n<5 suppression failed in real browser DOM"
    finally:
        d_desk.quit()

    # 2. Mobile (390x844) Responsive Viewport E2E Journey
    d_mob = build_driver(390, 844)
    try:
        d_mob.get(f"{BASE_URL}/masuk/")
        time.sleep(0.4)
        p_mlogin = OUT_DIR / "07_login_mobile_390x844.png"
        d_mob.save_screenshot(str(p_mlogin))
        report["screenshots"].append(str(p_mlogin))
        ov_mlogin = check_overflow(d_mob)
        report["checks"].append({
            "name": "login_mobile_390x844",
            "passed": ov_mlogin["overflow_px"] <= 2,
            "overflow": ov_mlogin,
        })

        login_via_browser(d_mob, "guru_e2e@sijara.local", "SijaraPass123!")
        d_mob.get(f"{BASE_URL}/guru/dashboard/")
        time.sleep(0.5)
        p_mguru = OUT_DIR / "08_portal_guru_mobile_390x844.png"
        d_mob.save_screenshot(str(p_mguru))
        report["screenshots"].append(str(p_mguru))
        ov_mguru = check_overflow(d_mob)
        report["checks"].append({
            "name": "portal_guru_mobile_390x844",
            "passed": ("&lt;5 (disamarkan demi privasi)" in d_mob.page_source) and ov_mguru["overflow_px"] <= 2,
            "overflow": ov_mguru,
        })
    finally:
        d_mob.quit()

    all_ok = all(c["passed"] for c in report["checks"])
    report["overall_passed"] = all_ok
    print(json.dumps(report, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
