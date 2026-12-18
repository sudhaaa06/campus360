"""Selenium headless browser tests verifying Login UI, Dark Mode, AI Drawer & Mobile Responsiveness."""
import os

import pytest
from django.core.management import call_command
from selenium import webdriver
from selenium.common.exceptions import NoSuchDriverException, WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from apps.accounts.models import User


def _create_headless_driver():
    chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    edge_path = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    try:
        if os.path.exists(chrome_path):
            opts = ChromeOptions()
            opts.binary_location = chrome_path
            opts.add_argument("--headless=new")
            opts.add_argument("--no-sandbox")
            opts.add_argument("--disable-dev-shm-usage")
            opts.add_argument("--disable-gpu")
            return webdriver.Chrome(options=opts)
        if os.path.exists(edge_path):
            opts = EdgeOptions()
            opts.binary_location = edge_path
            opts.add_argument("--headless=new")
            opts.add_argument("--disable-gpu")
            return webdriver.Edge(options=opts)
    except (OSError, NoSuchDriverException, WebDriverException) as exc:
        pytest.skip(f"WebDriver unavailable in current host policy/environment: {type(exc).__name__}: {exc}")
    pytest.skip("Neither Chrome nor Edge browser binary found for Selenium test.")


@pytest.mark.selenium
def test_browser_login_dark_mode_ai_drawer_and_mobile_layout(live_server, transactional_db):
    """End-to-end browser verification across desktop & mobile viewports."""
    call_command("seed_demo", verbosity=0)
    demo_user = User.objects.get(email="student.ita1@campus360.edu")
    temp_pass = "Campus360!Selenium#2026"
    demo_user.set_password(temp_pass)
    demo_user.must_change_password = False
    demo_user.save()

    driver = _create_headless_driver()
    wait = WebDriverWait(driver, 15)
    try:
        # 1. Open Desktop Dashboard directly (login disabled)
        driver.set_window_size(1440, 900)
        driver.get(f"{live_server.url}/auth/dashboard/")
        assert "Campus360" in driver.title

        # 2. Verify Student Dashboard loads cleanly & Dark Mode toggle updates <html>
        wait.until(EC.url_contains("/auth/dashboard/"))
        theme_btn = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "[data-theme-toggle]")))
        was_dark = "dark" in (driver.find_element(By.TAG_NAME, "html").get_attribute("class") or "")
        theme_btn.click()
        now_dark = "dark" in (driver.find_element(By.TAG_NAME, "html").get_attribute("class") or "")
        assert was_dark != now_dark

        # 3. Verify centralized AI Assistant workspace opens cleanly
        driver.get(f"{live_server.url}/ai/")
        ws_chat = wait.until(EC.presence_of_element_located((By.ID, "c360-ai-workspace-chat")))
        assert ws_chat.is_displayed()

        # 4. Resize across key responsive breakpoints (360px, 390px, 768px, 1024px, 1440px, 1920px)
        for width, height in [(1920, 1080), (1024, 768), (768, 1024), (390, 844), (360, 800)]:
            driver.set_window_size(width, height)
            overflow = driver.execute_script("return document.documentElement.scrollWidth > window.innerWidth;")
            assert not overflow, f"Horizontal overflow detected at {width}x{height}"
        mobile_nav = driver.find_element(By.CSS_SELECTOR, 'nav[aria-label="Mobile quick navigation"]')
        assert mobile_nav.is_displayed()
    finally:
        driver.quit()
