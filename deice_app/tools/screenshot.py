"""Take full-page screenshots of every tab of the running app.

Usage: ../.venv/bin/python tools/screenshot.py [out_dir] [scenario substring]
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

out = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")
scenario = sys.argv[2] if len(sys.argv) > 2 else None
out.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": int(sys.argv[3]) if len(sys.argv) > 3 else 2600}, device_scale_factor=1)
    page.goto("http://localhost:8501", wait_until="networkidle")
    page.wait_for_selector("text=Operating plan", timeout=60000)
    if scenario:
        box = page.locator("input[aria-label='Event']")
        box.click()
        box.fill(scenario)
        page.get_by_role("option").filter(has_text=scenario).first.click()
    page.wait_for_timeout(4000)
    errors = page.locator("[data-testid='stException']")
    print("exceptions on page:", errors.count())
    tabs = page.get_by_role("tab")
    for k in range(tabs.count()):
        tabs.nth(k).click()
        page.wait_for_timeout(3500)
        path = out / f"tab{k}.png"
        page.screenshot(path=str(path), full_page=True)
        print("saved", path)
    browser.close()
