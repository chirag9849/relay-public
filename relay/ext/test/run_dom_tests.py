"""DOM tests for the Relay Brave extension, run in headless Brave (no network, no real account).

    python ext/test/run_dom_tests.py [--brave PATH] [--only NAME] [--part K/N] [--repeat N]

Each scenario is one page load of fixture.html (a stand-in for claude.ai, from a temp folder) with the real
engine.js, logic.js and content.js, the real policy pack, a fake service worker and a fake conversation API.
scenarios.js writes its checks into the DOM; this runner reads them through the Chrome DevTools protocol on a
loopback-only debugging port (Brave's --dump-dom does not return, so it is not used). Exit code 0 only if every
scenario passes in every repeat. The Brave it starts is headless, has its own temporary profile, and is stopped
(with any leftover child) in a finally block; his own Brave is never touched.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote

HERE = Path(__file__).resolve().parent
EXT = HERE.parent
WIN_BRAVE = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
MAC_BRAVE = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"


def default_browser() -> str:
    """$BRAVE if set, else Brave where it usually is, else a Chromium-family browser on the PATH (Linux, CI)."""
    if os.environ.get("BRAVE"):
        return os.environ["BRAVE"]
    if os.name == "nt":
        return WIN_BRAVE
    if sys.platform == "darwin" and Path(MAC_BRAVE).exists():
        return MAC_BRAVE
    for name in ("brave-browser", "brave", "chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    return MAC_BRAVE if sys.platform == "darwin" else "brave-browser"


BRAVE = default_browser()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# scenario name -> extra query string for the fixture page
SCENARIOS = {
    "chip_appears": "",
    "chip_hidden_when_current_fits": "",
    "auto_new_chat": "",
    "auto_project_page": "",
    "no_auto_low_conf": "",
    "one_click_midchat": "",
    "undo": "",
    "fail_missing_item": "&missing=Sonnet",
    "fail_label_stuck": "&stuck=1",
    "more_models": "&moreOnly=Sonnet",
    "paused_no_picker": "&nopicker=1",
    "paused_slow_page": "&nopicker=1",
    "enter_untouched": "",
    "server_down_local": "",
    "relay_closed": "",
    "relay_closed_at_open": "",
    "relay_closed_route": "",
    "stuck_midchat_local": "&model=Sonnet",
    "follow_up_quiet_local": "",
    "server_hang_local": "",
    "long_chat_server": "",
    "long_chat_quiet": "",
    "long_chat_quiet_remembered": "",
    "long_chat_other_still_shows": "",
    "should_switch_quiet": "",
    "pending_applied": "",
    "long_chat_fallback": "",
    "long_chat_fallback_unreachable": "",
    "cost_and_effort_shown": "",
    "cost_missing_omitted": "",
    "cost_only_options": "",
    "paused_hides": "",
    "draft_posted_once": "",
    "incognito_no_route_no_draft": "",
    "route_history": "",
    "cancel_gives_back": "",
    "cancel_empty_box": "",
    "temporary_summary_in_memory": "",
    "undo_failed_keeps_offer": "",
    "left_on_model_own_pick": "",
    "cancel_unknown_model_keeps_message": "",
    "temporary_summary_stays_private": "",
    "temporary_summary_unsent": "",
    "temporary_summary_left_while_read": "",
    "temporary_cancel_stays_cancelled": "",
    "left_on_offer_follows_his_pick": "",
    "closed_keeps_summary": "",
    "missing_model": "&missing=Sonnet",
    "temporary_footer": "",
    "claude_prefix_in_menu": "",
    "unknown_model": "",
    "left_on_model": "",
    "incognito_no_picker": "&nopicker=1",
    "no_dislike_line": "",
    "update_line": "",
    "update_line_none": "",
    # rule 274: the tour inside the box
    "tour_card": "",
    "tour_skip": "",
    "tour_box": "",
    "tour_stays": "",
    "tour_text": "",
    "tour_low_window": "&w=1280&h=700",
    # v4.1 and v4.2
    "spinner_and_settle": "",
    "settle_from_storage": "",
    "settle_default_2000": "",
    "grid_and_greyed": "",
    "free_answer": "",   # rule 237
    "free_answer_refused": "",
    "free_follow_up": "",    # owner options 1, 2, 5 (14 Dec 2026)
    "free_continue": "",
    "free_follow_judged": "",
    "free_side_panel": "",
    "free_brain": "",        # rule 237 addition: the free brain's word
    "free_brain_absent": "",
    "free_waits_for_the_word": "",
    "grid_effort_only_change": "&model=Sonnet&effort=Medium",
    "grid_after_auto_switch": "",
    "grid_when_already_on_rec": "",
    "fable_not_auto": "",
    "click_only_new_chat": "",
    "code_web_new": "",
    "code_web_project": "",
    "code_web_humanize": "",
    "code_web_humanize_bare": "",
    "code_web_session": "",
    "code_web_stop": "",
    "effort_fail_cursor": "&noEffort=1",
    "should_switch_line": "",
    "attachments_pasted_and_files": "",
    "attachments_lines_only_and_failsoft": "",
    "attachments_none": "",
    "attachments_without_words": "",
    "draft_without_input_event": "",
    "stop_hatch": "",
    "stop_hatch_steady": "",
    "attachments_restart_settle": "",
    "thumb_selector_override": "",
    "split_card": "",
    "split_card_alone_and_gone": "",
    "server_down_no_grid": "&model=Sonnet",
    "server_down_spinner_ends": "",
    # v6
    "footer_and_info": "",
    "pause_button": "",
    "footer_without_short": "",
    "router_rules_no_cost": "",
    "router_cached_costs_nothing": "",
    "index_over_100_no_score_line": "",
    "effort_sent_with_the_route": "",
    "quick_first_paint": "",
    # 28 Nov: the table always on screen, loading words, close, drag and placement
    "late_full_answer_keeps_table": "",
    "close_chip": "",
    "hand_change_moves_now": "",
    "late_opus_asks_once_more": "",
    "plan_starting_asks_once_more": "",
    "plan_reasons_show_a_rules_pick": "",
    "cleared_box": "",
    "drag_chip": "",
    "drag_while_loading": "",
    "drag_saved_place": "",
    "chip_on_screen": "",
    "best_words": "",
    "best_words_in_chat": "",
    "no_clipping_box_on_the_right": "",
    "server_effort_words": "",
    # finished chat turns sent for learning
    "learn_send": "",
    "learn_shown_pick": "",
    "learn_context_cap": "",
    "learn_long_non_latin": "",
    "learn_old_messages": "",
    "learn_retry_and_edit": "",
    "learn_switch_mid_reply": "",
    "learn_new_chat": "",
    "learn_temporary": "",
    "learn_off_and_paused": "",
    "learn_attachments": "",
    "learn_thinking": "",
    "learn_signals": "", "learn_incognito": "",
    "learn_quick_follow_up": "",
    "learn_cheap": "",
    # J22: the Relay Memory search panel
    "mem_opens_on_button": "",
    "mem_alt_m": "",
    "mem_typing_rows": "",
    "mem_old_answer_dropped": "",
    "mem_keys": "",
    "mem_escape": "",
    "mem_not_running": "",
    "mem_hidden_when_not_installed": "",
    "mem_fits 390": "&w=390&h=800",
    "mem_fits 1920": "&w=1920&h=1000",
    "dock_default_place 1920": "&w=1920&h=1000",
    "dock_default_place 390": "&w=390&h=800",
    "dock_drag_and_reset": "",
    "dock_saved_place": "",
    "dock_panel_anchored 1920": "&w=1920&h=1000",
    "dock_panel_anchored 390": "&w=390&h=800",
}
# Nothing outside its box (28 Nov 2026): every chip state at these window widths and text scales. w and h set the
# headless window; font scales every font in the chip.
for _w in (1280, 700, 521, 520, 375, 320):
    for _f in ("1", "1.3", "1.6"):
        SCENARIOS[f"text_fits {_w} x{_f}"] = f"&w={_w}&h=1800&font={_f}"
# short windows: the chip scrolls up and down, and its scrollbar takes some of the width
for _w, _f in ((1280, "1.6"), (521, "1"), (375, "1.3")):
    SCENARIOS[f"text_fits {_w} x{_f} short"] = f"&w={_w}&h=420&font={_f}"

# 29 Nov 2026: the chip sits at the box's top right, three widths.
for _w, _h in ((1440, 900), (768, 1024), (375, 812)):
    SCENARIOS[f"chip_top_right {_w}"] = f"&w={_w}&h={_h}&strip=roomy"
SCENARIOS["chip_place_from_other_tab"] = "&w=1440&h=900&strip=roomy"
# Humanize (rule 247): on claude.ai (fixture.html), then on ChatGPT (chatgpt.html, every name that starts with gpt_).
for _n in ("hz_button", "hz_text", "hz_first_click", "hz_secret", "hz_result", "hz_result 390", "hz_part", "hz_part 390", "hz_part_lines", "hz_card_seen 1920", "hz_card_seen 390", "hz_sent_list", "learn_humanized", "hz_send_doubt", "hz_send_waits", "hz_send_limit", "hz_doc_choice", "hz_doc_round",
           "gpt_no_job", "gpt_types_and_sends", "gpt_long_text", "gpt_page_starts_slowly", "gpt_starter_page", "gpt_starter_late", "gpt_starter_between", "gpt_old_request", "gpt_same_chat", "gpt_same_chat_twice", "gpt_same_chat_deleted",
           "gpt_sign_in","gpt_sign_in_page", "gpt_draft",
           "gpt_no_typing", "gpt_not_taken", "gpt_reload_sent", "gpt_reload_not_sent", "gpt_use_in_claude", "gpt_use_no_tab",
           "gpt_use_server", "gpt_copies_itself", "gpt_only_his_click", "gpt_own_prompt", "gpt_opened_again", "gpt_old_marks", "gpt_line_fits 390"):
    SCENARIOS[_n] = "&w=390&h=800" if _n.endswith(" 390") else "&w=1920&h=950" if _n.endswith(" 1920") else ""


# ---------------------------------------------------------------- a tiny WebSocket client (stdlib only)

class WS:
    def __init__(self, url: str, timeout: float = 20.0):
        assert url.startswith("ws://127.0.0.1:") or url.startswith("ws://localhost:")
        hostport, _, path = url[len("ws://"):].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            buf += chunk
        if b" 101 " not in buf.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket handshake refused: " + buf.split(b"\r\n", 1)[0].decode("latin1"))
        self.rest = buf.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0

    def _read(self, n: int) -> bytes:
        while len(self.rest) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode()
        head = bytearray([0x81])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        payload = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            data = self._read(n)
            op = b0 & 0x0F
            if op == 0x8:
                raise ConnectionError("websocket closed by the browser")
            if op in (0x9, 0xA):
                continue
            payload += data
            if b0 & 0x80:
                return payload.decode("utf-8", "replace")

    def call(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        mid = self.next_id
        self.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.recv())
            if msg.get("id") == mid:
                return msg

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- the browser

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_json(url: str, method: str = "GET", timeout: float = 5.0):
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip().startswith(("{", "[")) else body


def start_browser(brave: str, profile: Path, port: int) -> subprocess.Popen:
    cmd = [brave, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
           "--disable-backgrounding-occluded-windows", "--allow-file-access-from-files",
           f"--user-data-dir={profile}", f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
           "about:blank"]
    if sys.platform.startswith("linux") and (os.geteuid() == 0 or os.environ.get("CI")):   # Chromium's sandbox starts neither as root nor on GitHub's runners
        cmd.insert(1, "--no-sandbox")
    extra = {"creationflags": NO_WINDOW} if os.name == "nt" else {"start_new_session": True}   # own process group
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **extra)
    end = time.time() + 40
    while time.time() < end:
        try:
            http_json(f"http://127.0.0.1:{port}/json/version", timeout=2)
            return proc
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("Brave exited at start")
            time.sleep(0.3)
    raise RuntimeError("Brave did not open its debugging port")


def stop_browser(proc: subprocess.Popen | None, work: Path) -> None:
    """Stop the headless Brave and any child still using this run's temp profile (never his own Brave)."""
    if os.name != "nt":                   # Linux and Mac: the browser runs in its own process group (start_browser)
        if proc is not None:
            import signal
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    proc.wait(timeout=10)
                    break
                except subprocess.TimeoutExpired:
                    continue
        # Some launchers (a wrapper script, a setsid) move the browser out of that group: also stop anything still
        # using this run's temp profile, found by its unique folder name (never his own browser).
        subprocess.run(["pkill", "-KILL", "-f", "--", work.name], capture_output=True)
        return
    if proc is not None and proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    marker = work.name.replace("'", "''")
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='brave.exe'\" | "
          f"Where-Object {{ $_.CommandLine -like '*{marker}*' }} | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                       timeout=60, creationflags=NO_WINDOW)
    except Exception:
        pass


def build_site(dest: Path) -> None:
    """Copy exactly the shipped files plus the fixture, and the real policy as policy.js."""
    for name in ("engine.js", "logic.js", "content.js", "stopguard.js", "humanize.js", "humanize_prompt.txt", "chip.css"):
        shutil.copy2(EXT / name, dest / name)
    for name in ("fixture.html", "chatgpt.html", "scenarios.js"):
        shutil.copy2(HERE / name, dest / name)
    policy = json.loads((EXT / "policy.json").read_text(encoding="utf-8"))
    (dest / "policy.js").write_text("window.TEST_POLICY = " + json.dumps(policy) + ";\n", encoding="utf-8")
    # the pages do not link the stylesheet themselves; link it like the manifest would
    for name in ("fixture.html", "chatgpt.html"):
        html = (dest / name).read_text(encoding="utf-8")
        html = html.replace("</head>", '<link rel="stylesheet" href="chip.css">\n</head>', 1)
        (dest / name).write_text(html, encoding="utf-8")


def run_one(port: int, site: Path, name: str, extra: str, timeout: float = 45.0) -> dict:
    url = (site / ("chatgpt.html" if name.startswith("gpt_") else "fixture.html")).as_uri() + "?scenario=" + quote(name.split()[0]) + extra
    size = parse_qs(extra)
    first = "about:blank" if "w" in size else url
    target = http_json(f"http://127.0.0.1:{port}/json/new?{quote(first, safe='')}", method="PUT")
    ws = None
    try:
        ws = WS(target["webSocketDebuggerUrl"])
        if "w" in size:   # the window size first, then the page, so it loads at that size
            ws.call("Emulation.setDeviceMetricsOverride", {"width": int(size["w"][0]), "height": int(size["h"][0]),
                                                           "deviceScaleFactor": 1, "mobile": False})
            ws.call("Page.navigate", {"url": url})
        end = time.time() + timeout
        expr = ("(function(){var p=document.getElementById('result');return p?p.textContent:"
                "window.__mouse?'MOUSE '+window.__mouse.join(' '):'';})()")
        while time.time() < end:
            r = ws.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            val = (r.get("result", {}).get("result", {}) or {}).get("value") or ""
            if val.startswith("RESULT "):
                try:
                    return json.loads(val[len("RESULT "):])
                except ValueError:
                    return {"scenario": name, "pass": False, "error": "unreadable result", "checks": []}
            if val.startswith("MOUSE "):   # a real mouse move for a scenario that tests :hover, or "x y click"
                x, y = map(float, val.split()[1:3])
                ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
                for kind in ("mousePressed", "mouseReleased") if val.endswith("click") else ():
                    ws.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})
                ws.call("Runtime.evaluate", {"expression": "window.__mouse=null"})
            time.sleep(0.25)
        return {"scenario": name, "pass": False, "error": "no result in the page", "checks": []}
    except Exception as e:  # noqa: BLE001 - any driver failure is a failed scenario, not a crash
        return {"scenario": name, "pass": False, "error": f"driver: {e}", "checks": []}
    finally:
        if ws:
            ws.close()
        try:
            http_json(f"http://127.0.0.1:{port}/json/close/{target['id']}", timeout=5)
        except Exception:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brave", default=BRAVE)
    ap.add_argument("--only")
    ap.add_argument("--part", default="1/1", help="2/4: the second of four parts, to run side by side")
    ap.add_argument("--repeat", type=int, default=1)
    args = ap.parse_args()
    if not Path(args.brave).exists():
        print("Brave not found: " + args.brave)
        return 2
    names = [n for n in SCENARIOS if args.only in (n, n.split()[0])] if args.only else list(SCENARIOS)
    part, parts = map(int, args.part.split("/"))
    names = names[part - 1::parts]
    bad = 0
    work = Path(tempfile.mkdtemp(prefix="relay-dom-"))
    proc = None
    try:
        site = work / "site"
        site.mkdir()
        build_site(site)
        port = free_port()
        proc = start_browser(args.brave, work / "profile", port)
        for rep in range(1, args.repeat + 1):
            passed = 0
            t0 = time.time()
            for name in names:
                res = run_one(port, site, name, SCENARIOS[name])
                if res.get("pass"):
                    passed += 1
                    print(f"  ok    {name}")
                else:
                    bad += 1
                    print(f"  FAIL  {name}  {res.get('error') or ''}")
                    for label, ok, detail in res.get("checks", []):
                        if not ok:
                            print(f"        - {label}: {detail}")
            print(f"run {rep}: {passed}/{len(names)} scenarios passed in {time.time() - t0:.0f}s")
    finally:
        stop_browser(proc, work)
        shutil.rmtree(work, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
