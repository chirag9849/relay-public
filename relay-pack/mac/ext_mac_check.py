"""The real Relay extension loaded into Chromium on a Mac (CI VM, Playwright's Chromium, no account, no network).

claude.ai is answered locally with the extension's own test page (fixture.html, without the test script), so the
manifest's content scripts load exactly as on the real site. Checks: the extension loads, its chip appears while
typing (with no Relay server: the local pick), and Mac keys pass through untouched (Return, Command-Return,
Option-Return, Command-A, Option letters): the extension never prevents a key. Prints PASS / FAIL lines.

    python relay-pack/mac/ext_mac_check.py
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[2]
EXT = REPO / "relay" / "ext"
FAILS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS  " if ok else "FAIL  ") + name + (f" ({detail})" if detail else ""))
    if not ok:
        FAILS.append(name)


def page_html() -> str:
    html = (EXT / "test" / "fixture.html").read_text(encoding="utf-8")
    return html.replace('<script src="scenarios.js"></script>', "")


SPY = """
window.__relayKeys = [];
document.addEventListener('keydown', function (e) {
  setTimeout(function () { window.__relayKeys.push([e.key, e.metaKey, e.altKey, e.defaultPrevented]); }, 0);
}, true);
"""


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="relay-ext-"))
    ext = work / "ext"
    shutil.copytree(EXT, ext, ignore=shutil.ignore_patterns("test", "*.py", "*.zip"))
    html = page_html()
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(work / "profile"), channel="chromium", headless=True,
                args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])

            def answer(route):
                url = route.request.url
                if "/api/" in url:
                    route.fulfill(status=404, content_type="application/json", body="{}")
                else:
                    route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
            ctx.route(re.compile(r"^https://claude\.ai/.*"), answer)
            ctx.add_init_script(SPY)
            workers = ctx.service_workers or [ctx.wait_for_event("serviceworker", timeout=15000)]
            check("the extension loads in Chromium on macOS (its service worker runs)", bool(workers),
                  workers[0].url if workers else "")
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://claude.ai/new")
            box = page.locator('[data-testid="chat-input"]')
            box.click()
            page.keyboard.type("Please review this long contract clause by clause and list every legal risk you find "
                               "with a short explanation for each one.", delay=5)
            try:
                page.wait_for_selector("#relay-chip", state="attached", timeout=15000)
                check("the Relay chip appears while typing (no Relay server: the local pick)", True)
            except Exception as e:  # noqa: BLE001
                check("the Relay chip appears while typing (no Relay server: the local pick)", False, str(e)[:120])
            for key in ("Enter", "Meta+Enter", "Alt+Enter", "Meta+a", "Alt+e", "Alt+u", "Alt+g", "Shift+Enter"):
                page.keyboard.press(key)
            page.keyboard.type("café naïve ©", delay=5)
            page.wait_for_timeout(500)
            stats = page.evaluate("window.pageStats")
            keys = page.evaluate("window.__relayKeys")
            prevented = [k for k in keys if k[3]]
            check("Return, Command-Return, Option-Return, Shift-Return reach the page", stats.get("enterSeen") == 4,
                  f"enterSeen={stats.get('enterSeen')}")
            check("the extension prevents no Return key", stats.get("enterPrevented") == 0,
                  f"enterPrevented={stats.get('enterPrevented')}")
            check("the extension prevents no key at all (Command, Option and letters included)", not prevented,
                  f"{len(keys)} keys seen, prevented: {prevented[:5]}")
            check("typed accents reach the box", "café naïve ©" in box.inner_text(), box.inner_text()[-40:])
            check("nothing was sent", stats.get("sends") == 0, f"sends={stats.get('sends')}")
            ctx.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print()
    print("ALL PASSED" if not FAILS else f"{len(FAILS)} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
