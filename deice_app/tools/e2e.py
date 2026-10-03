"""End-to-end browser test: pick a site, run the Allsolve simulation from the UI, screenshot progress and results.

Usage: ../.venv/bin/python tools/e2e.py out_dir [site] [--no-run]
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

out = Path(sys.argv[1])
site = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else "Raahe"
run = "--no-run" not in sys.argv
out.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    page = b.new_page(viewport={"width": 1440, "height": 1000})
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto("http://localhost:8000", wait_until="networkidle")
    page.locator("#examples button", has_text=site).first.click()
    page.wait_for_timeout(4000)
    page.screenshot(path=str(out / "1_start.png"), full_page=True)
    if run:
        page.click("#run")
        page.wait_for_timeout(45000)
        page.screenshot(path=str(out / "2_progress.png"), full_page=True)
        page.wait_for_selector("#result-card:not(.hidden)", timeout=600000)
        # same inputs again -> must load the cached run
        page.evaluate("document.getElementById('result-card').classList.add('hidden')")
        page.click("#run")
        page.wait_for_selector("#result-card:not(.hidden)", timeout=30000)
        print("cached re-run loaded")
    else:
        page.click("#recent li")
        page.wait_for_selector("#result-card:not(.hidden)", timeout=60000)
    page.wait_for_timeout(4000)
    page.screenshot(path=str(out / "3_result.png"), full_page=True)
    # place search
    page.fill("#place", "Luleå")
    page.wait_for_selector("#place-list li[data-i]", timeout=15000)
    print("place suggestions:", page.locator("#place-list li").first.inner_text())
    page.click("#view-mode button[data-v=stopped]")
    page.wait_for_timeout(2000)
    page.locator("#result-card").screenshot(path=str(out / "4_stopped.png"))
    print("console errors:", errors)
    b.close()
