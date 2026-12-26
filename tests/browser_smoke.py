"""Optional browser smoke test. Requires Playwright and a local Chromium install.

Run from the project root:
  pip install playwright
  playwright install chromium
  python tests/browser_smoke.py
Alternatively set CHROME_EXECUTABLE to an installed Chrome binary.
Uses simulated replies and two localhost servers; never calls WVMA or Gemini.
"""
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WVMA_BACKGROUND_REFRESH"] = "0"
os.environ["GEMINI_API_KEY"] = ""
os.environ["WVMA_ENV"] = "test"
os.environ["PUBLIC_BASE_URL"] = "http://127.0.0.1:5001"
os.environ["RATE_LIMIT_STORAGE_URI"] = "memory://"

from flask import Flask
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

import app


def serve(application):
    server = make_server("127.0.0.1", 0, application, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def main():
    calls = []
    error_count = 0
    def synthetic(message, history):
        nonlocal error_count
        calls.append((message, history))
        if message == "Simulated retry" and not error_count:
            error_count += 1
            raise RuntimeError("Synthetic failure")
        return (
            '<div class="reply-card"><div class="reply-title">Sample timetable</div>'
            '<table class="prayer-table"><tr><th>Prayer</th><th>Time</th></tr>'
            '<tr><td>Fajr</td><td>6:00 AM</td></tr></table>'
            '<a href="https://wvmuslim.org/prayer/">Official prayer page</a></div>',
            "prayer",
        )
    app.route_message = synthetic
    api_server, api = serve(app.app)
    host = Flask("wordpress-simulation")
    @host.route("/")
    def index():
        return f'<!doctype html><html lang="en"><meta name="viewport" content="width=device-width"><h1>Example mosque website</h1><script src="{api}/embed.js" data-api="{api}" defer></script></html>'
    host_server, parent = serve(host)
    app.SETTINGS = replace(app.SETTINGS, origins=app.SETTINGS.origins | {api, parent})
    errors = []
    screenshot_dir = os.getenv("WVMA_SMOKE_SCREENSHOTS")
    try:
        with sync_playwright() as p:
            executable = os.getenv("CHROME_EXECUTABLE")
            browser = p.chromium.launch(headless=True, **({"executable_path": executable} if executable else {}))
            desktop = browser.new_page(viewport={"width": 1200, "height": 820})
            desktop.on("pageerror", lambda error: errors.append(str(error)))
            desktop.goto(api)
            expect(desktop.get_by_role("heading", name="Ask WVMA")).to_be_visible()
            if screenshot_dir:
                desktop.screenshot(path=f"{screenshot_dir}/wvma-desktop.png")
            desktop.get_by_role("button", name="Prayer times", exact=False).click()
            expect(desktop.get_by_text("Fajr", exact=True)).to_be_visible()
            expect(desktop.get_by_role("link", name="Official prayer page")).to_have_attribute("href", "https://wvmuslim.org/prayer/")
            desktop.get_by_role("textbox", name="Your question").fill("And Asr?")
            desktop.get_by_role("textbox", name="Your question").press("Enter")
            expect(desktop.get_by_text("Fajr", exact=True)).to_have_count(2)
            assert calls[-1][0] == "And Asr?" and calls[-1][1][0]["sender"] == "user"
            desktop.get_by_role("button", name="Clear chat").click()
            expect(desktop.get_by_role("button", name="Prayer times", exact=False)).to_be_visible()
            expect(desktop.get_by_text("Fajr", exact=True)).to_have_count(0)
            desktop.get_by_role("textbox", name="Your question").fill("Simulated retry")
            desktop.get_by_role("button", name="Send question").click()
            desktop.get_by_role("button", name="Try again").click()
            expect(desktop.get_by_text("Fajr", exact=True)).to_be_visible()
            assert desktop.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
            mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            mobile.on("pageerror", lambda error: errors.append(str(error)))
            mobile.goto(api)
            expect(mobile.get_by_role("heading", name="Ask WVMA")).to_be_visible()
            assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if screenshot_dir:
                mobile.screenshot(path=f"{screenshot_dir}/wvma-mobile.png")
            mobile.goto(parent)
            launcher = mobile.get_by_role("button", name="Ask WVMA")
            launcher.click()
            frame = mobile.frame_locator("iframe[title='WVMA chatbot']")
            expect(frame.get_by_role("heading", name="Ask WVMA")).to_be_visible()
            expect(frame.get_by_role("textbox", name="Your question")).to_be_focused()
            if screenshot_dir:
                mobile.screenshot(path=f"{screenshot_dir}/wvma-embed.png")
            frame.get_by_role("button", name="Prayer times", exact=False).click()
            expect(frame.get_by_text("Fajr", exact=True)).to_be_visible()
            frame.get_by_role("button", name="Close chat").click()
            expect(launcher).to_have_attribute("aria-expanded", "false")
            expect(launcher).to_be_focused()
            assert not errors, errors
            browser.close()
            print("Browser smoke passed: desktop, mobile, cross-origin embed, suggestions, send, history, retry, clear, close, focus, no persistent chat storage.")
    finally:
        host_server.shutdown()
        api_server.shutdown()


if __name__ == "__main__":
    main()
