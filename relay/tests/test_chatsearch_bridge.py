"""chatsearch_bridge.py: Chat tab turns handed to Chat Search, the 5-minute refresh and the status line.

Made-up text only, a temporary Chat Search home, no real command run. Run from relay/:
python -m unittest tests.test_chatsearch_bridge -v
"""
from __future__ import annotations

import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chat_capture  # noqa: E402
import chatsearch_bridge as bridge  # noqa: E402
import learning  # noqa: E402

NOW = 1_795_800_000.0
ON = {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}
OFF = {"judge": {"enabled": False}}


def body(**kw):
    b = {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": "Explain okapi migration patterns",
         "reply": "Okapi stay in the forest.", "context": "User: hi", "model": "opus", "effort": "high",
         "attachments": [], "unread_attachments": False}
    b.update(kw)
    return b


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-cs-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "data"
        self.dir.mkdir()
        self.cs = Path(self.tmp.name) / "chatsearch-home"
        self.cs.mkdir()
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.dir), "CHATSEARCH_HOME": str(self.cs)})
        env.start()
        self.addCleanup(env.stop)
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW)

    def send(self, b=None, cfg=ON, **kw):
        return chat_capture.handle(b or body(**kw), self.dir, cfg, now=NOW, learn=self.learn,
                                   pick_fn=lambda req, c, t: "sonnet")

    def inbox(self):
        p = self.cs / "inbox" / "relay_turns.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class HandOver(Case):
    def test_a_judged_turn_is_handed_over_with_its_text(self):
        self.send()
        rows = self.inbox()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["prompt"], rows[0]["reply"], rows[0]["surface"]), ("Explain okapi migration patterns", "Okapi stay in the forest.", "web"))
        self.assertEqual(rows[0]["chat"], "c" * 64)
        self.assertTrue(rows[0]["ts"].endswith("+00:00"))

    def test_judging_off_and_paused_still_hand_over(self):
        self.assertEqual(self.send(cfg=OFF)["why"], "judging is off")
        with mock.patch("pause.is_paused", return_value=True):
            self.assertEqual(self.send(turn="u" * 64)["why"], "Relay is paused")
        self.assertEqual(len(self.inbox()), 2)

    def test_someone_elses_chat_is_not_handed_over_nor_the_rest_of_it(self):
        self.send(prompt="/asha-mode please")
        self.send(turn="u" * 64, prompt="a normal question later in that chat")
        self.send(chat="d" * 64, turn="v" * 64, context="User: /meera-mode")
        self.assertEqual(self.inbox(), [])

    def test_a_temporary_chat_is_not_handed_over(self):
        self.send(temporary=True)
        self.assertEqual(self.inbox(), [])

    def test_a_missing_chat_search_home_means_nothing_is_written(self):
        with mock.patch.dict(os.environ, {"CHATSEARCH_HOME": str(self.cs / "absent")}):
            self.send()
        self.assertFalse((self.cs / "absent").exists())

    def test_a_failing_write_never_breaks_the_capture(self):
        with mock.patch("os.open", side_effect=OSError("disk")):
            out = self.send()
        self.assertTrue(out["ok"])
        with mock.patch.object(bridge, "hand_over", side_effect=RuntimeError("boom")):
            self.assertTrue(self.send(turn="w" * 64)["ok"])

    def test_one_small_append_is_fast_and_lines_stay_whole(self):
        t0 = time.perf_counter()
        for i in range(50):
            bridge.hand_over({"chat": "c", "turn": str(i), "surface": "desktop", "prompt": "p" * 2000, "reply": "r\n" * 5000}, NOW)
        self.assertLess(time.perf_counter() - t0, 2)
        self.assertEqual(len(self.inbox()), 50)


class Refresh(Case):
    def test_it_runs_chatsearch_capture_quietly_and_never_twice_at_once(self):
        calls = []

        def runner(cmd, **kw):
            calls.append((cmd, kw["creationflags"] if os.name == "nt" else 0))
            self.assertIsNone(bridge.refresh_once(runner=runner))      # a second one while this runs does nothing
            return mock.Mock(stdout="Desktop chat capture: OK, last x, 3 chats\n")

        with mock.patch.object(bridge, "_command", return_value=["chatsearch"]):
            self.assertEqual(bridge.refresh_once(runner=runner), "Desktop chat capture: OK, last x, 3 chats")
        self.assertEqual(calls[0][0], ["chatsearch", "capture", "--quiet"])
        if os.name == "nt":
            self.assertTrue(calls[0][1] & 0x08000000)

    def test_a_failing_run_or_no_chatsearch_is_quiet(self):
        with mock.patch.object(bridge, "_command", return_value=None):
            self.assertIsNone(bridge.refresh_once())
        with mock.patch.object(bridge, "_command", return_value=["x"]):
            self.assertIsNone(bridge.refresh_once(runner=mock.Mock(side_effect=OSError("gone"))))

    def test_the_loop_runs_every_round_also_while_paused_and_stops_for_a_cancelled_access(self):
        ticks, runs, blocked = [], [], [False]

        def sleep(s):
            ticks.append(s)
            if len(ticks) == 3:
                blocked[0] = True           # access cancelled from the third wait on
            if len(ticks) > 3:
                raise SystemExit            # ends the thread quietly

        env = {k: v for k, v in os.environ.items() if k not in ("RELAY_NO_SHARED", "RELAY_NO_SMART")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(bridge, "refresh_once", side_effect=lambda: runs.append(1)), \
                mock.patch("pause.is_paused", return_value=True):
            t = bridge.start(blocked=lambda: blocked[0], sleep=sleep)
            t.join(5)
        self.assertEqual(ticks[:3], [bridge.FIRST_DELAY_S, bridge.EVERY_S, bridge.EVERY_S])
        self.assertEqual(len(runs), 2)         # paused did not stop it; the cancelled access did
        self.assertEqual(bridge.EVERY_S, 300)

    def test_tests_never_start_the_loop(self):
        self.assertIsNone(bridge.start())      # RELAY_NO_SHARED is set for test runs


class Status(Case):
    def test_the_line_is_chat_searchs_own(self):
        self.assertEqual(bridge.status_line(), "Desktop chat capture: not run yet")
        d = self.cs / "archive" / "desktop"
        d.mkdir(parents=True)
        (d / "desktop_state.json").write_text(json.dumps({"line": "Desktop chat capture: OK, last t, 4 chats"}))
        self.assertEqual(bridge.status_line(), "Desktop chat capture: OK, last t, 4 chats")
        (d / "desktop_state.json").write_text("{broken")
        self.assertEqual(bridge.status_line(), "Desktop chat capture: status unreadable")
        with mock.patch.dict(os.environ, {"CHATSEARCH_HOME": str(self.cs / "absent")}):
            self.assertIsNone(bridge.status_line())


# ---- Search from the chip (J22): a fake local HTTP server stands in for Chat Search's page. Made-up chat text only.

def made_up_result(**kw):
    r = {"id": "a1", "title": "Okapi field notes", "source": "claude-web", "url": "https://claude.ai/chat/a1",
         "resume_cmd": "", "updated_at": "2026-12-04T10:00:00Z", "why_text": "words in the title", "clear": True,
         "snippets": ["find the \x02okapi\x03 and the \x02zebra\x03 here", "second snippet"]}
    r.update(kw)
    return r


class FakePage:
    """Chat Search's page on 127.0.0.1: /api/stats and /api/search. Records each path and its Origin header."""

    def __init__(self, port=0, results=None, clear=True, chats=3, stats_delay=0.0, search_delay=0.0):
        self.results, self.clear, self.chats = results or [], clear, chats
        self.stats_delay, self.search_delay = stats_delay, search_delay
        self.seen, self.queries = [], []
        page = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                page.seen.append((u.path, self.headers.get("Origin")))
                if u.path == "/api/stats":
                    time.sleep(page.stats_delay)
                    body = {"conversations": page.chats, "brand": "Relay Memory", "read_only": True}
                elif u.path == "/api/search":
                    page.queries.append(urllib.parse.parse_qs(u.query))
                    time.sleep(page.search_delay)
                    body = {"results": page.results, "total": len(page.results), "clear_total": 1,
                            "clear_match": page.clear}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass                 # the caller gave up (the slow page cases)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def closed_port() -> tuple[socket.socket, int]:
    """A port that is bound but not listening (nothing answers there), and the socket that holds it."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    return s, s.getsockname()[1]


def page_on_second_port(**kw):
    """(holder of port P, P, a FakePage on P + 1): nothing answers on the first port, the page on the second."""
    for _ in range(50):
        hold, p = closed_port()
        try:
            return hold, p, FakePage(port=p + 1, **kw)
        except OSError:
            hold.close()
    raise unittest.SkipTest("no two free ports side by side")


class PageCase(unittest.TestCase):
    def setUp(self):
        bridge.forget()
        bridge._ensure["at"] = None
        for name, value in (("_command", mock.Mock(return_value=None)),):   # never the real chatsearch
            p = mock.patch.object(bridge, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(bridge.forget)

    def use(self, first_port, ports):
        for name, value in (("PAGE_PORT", first_port), ("PAGE_PORTS", ports)):
            p = mock.patch.object(bridge, name, value)
            p.start()
            self.addCleanup(p.stop)

    def page(self, **kw):
        hold, p, page = page_on_second_port(**kw)
        self.addCleanup(hold.close)
        self.addCleanup(page.close)
        self.use(p, 2)
        return page


class PageAddress(PageCase):
    def test_found_on_the_second_port_and_remembered(self):
        page = self.page(chats=42)
        addr = bridge.page_address()
        self.assertEqual(addr, f"http://127.0.0.1:{page.port}/")
        st = bridge.memory_status()
        self.assertEqual(st, {"ok": True, "installed": True, "running": True, "chats": 42, "page": addr})
        n = len(page.seen)
        self.assertEqual(bridge.page_address(), addr)
        self.assertEqual(len(page.seen), n)                  # remembered: no new call within 60 s
        self.assertTrue(all(origin is None for _, origin in page.seen))

    def test_not_found(self):
        hold, p = closed_port()
        self.addCleanup(hold.close)
        self.use(p, 1)
        self.assertIsNone(bridge.page_address())
        self.assertEqual(bridge.memory_status(), {"ok": True, "installed": False, "running": False, "chats": 0,
                                                  "page": f"http://127.0.0.1:{p}/"})
        self.assertEqual(bridge.page_search("okapi notes"), {"ok": False, "why": "not_installed"})

    def test_a_slow_page_is_not_waited_for(self):
        page = self.page(stats_delay=1.5)
        t0 = time.monotonic()
        self.assertIsNone(bridge.page_address())
        self.assertLess(time.monotonic() - t0, 0.9)          # 0.4 s for all the ports together
        self.assertTrue(page.seen)

    def test_eleven_ports_that_are_slow_to_refuse_cost_one_wait_not_eleven(self):
        # J22 review: on Windows a closed port takes about 0.4 s to refuse, so 11 ports one by one took 4.5 s and the
        # desk helper's 2 s status call gave up. Now every port is asked at the same time.
        self.use(bridge.PAGE_PORT, 11)
        asked = []

        def slow_refusal(port, timeout):
            asked.append(port)
            time.sleep(min(timeout, 0.4))
            return None

        with mock.patch.object(bridge, "_ask", side_effect=slow_refusal):
            t0 = time.monotonic()
            self.assertIsNone(bridge.page_address())
            took = time.monotonic() - t0
        self.assertLess(took, 0.9)
        self.assertEqual(sorted(asked), list(range(bridge.PAGE_PORT, bridge.PAGE_PORT + 11)))

    def test_the_first_page_to_answer_wins_and_is_remembered(self):
        self.use(8740, 11)

        def ask(port, timeout):
            if port == 8750:                     # the last port answers quickly; the others are slow to refuse
                return 7
            time.sleep(min(timeout, 0.4))
            return None

        with mock.patch.object(bridge, "_ask", side_effect=ask):
            t0 = time.monotonic()
            self.assertEqual(bridge.page_address(), "http://127.0.0.1:8750/")
            self.assertLess(time.monotonic() - t0, 0.3)
        self.assertEqual((bridge._page["address"], bridge._page["chats"]), ("http://127.0.0.1:8750/", 7))

    def test_real_closed_ports_all_at_once_are_quick(self):
        holds = [closed_port() for _ in range(11)]
        for h, _ in holds:
            self.addCleanup(h.close)
        ports = [p for _, p in holds]
        with mock.patch.object(bridge, "PAGE_PORTS", 1):
            t0 = time.monotonic()
            self.assertIsNone(bridge._scan(ports, bridge.PROBE_S))
            self.assertLess(time.monotonic() - t0, bridge.PROBE_S + 0.5)

    def test_status_never_waits_on_a_slow_probe(self):
        self.use(bridge.PAGE_PORT, 11)
        with mock.patch.object(bridge, "_ask", side_effect=lambda port, timeout: time.sleep(3) or None):
            t0 = time.monotonic()
            st = bridge.memory_status()
            self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual((st["ok"], st["running"], st["installed"]), (True, False, False))
        with mock.patch.object(bridge, "_command", return_value=["chatsearch"]), \
                mock.patch.object(bridge, "_ask", side_effect=lambda port, timeout: time.sleep(3) or None):
            self.assertEqual(bridge.memory_status()["installed"], True)   # installed but not running: "Start it" shows

    def test_a_slow_search_is_a_timeout_and_the_page_is_forgotten(self):
        self.page(search_delay=3.5)
        t0 = time.monotonic()
        self.assertEqual(bridge.page_search("okapi notes", ensure=False), {"ok": False, "why": "timeout"})
        self.assertLess(time.monotonic() - t0, 3.4)
        self.assertIsNone(bridge._page["address"])

    def test_installed_but_not_running_starts_the_page_once_a_minute_hidden(self):
        hold, p = closed_port()
        self.addCleanup(hold.close)
        self.use(p, 1)
        calls = []

        def runner(cmd, **kw):
            calls.append((cmd, kw.get("creationflags")))
            return mock.Mock(stdout="Relay Memory is at http://127.0.0.1:%d/\n" % p)

        with mock.patch.object(bridge, "_command", return_value=["chatsearch"]):
            t0 = time.monotonic()
            self.assertEqual(bridge.page_search("okapi notes", runner=runner), {"ok": False, "why": "not_running"})
            self.assertLess(time.monotonic() - t0, bridge.ENSURE_WAIT_S + 0.5)
            self.assertEqual(bridge.page_search("okapi notes", runner=runner), {"ok": False, "why": "not_running"})
        self.assertEqual(len(calls), 1)                      # once per 60 s
        self.assertEqual(calls[0][0], ["chatsearch", "page", "start"])
        if os.name == "nt":
            self.assertTrue(calls[0][1] & 0x08000000)


class PageSearch(PageCase):
    def test_results_are_cleaned_and_marks_are_made(self):
        page = self.page(clear=False, results=[
            made_up_result(),
            made_up_result(id="b2", url="https://evil.example/chat/b2", title=5, snippets=["no marked words at all"]),
            made_up_result(id="c3", source="claude-code", url="", resume_cmd="claude --resume c3", snippets=[]),
            made_up_result(id="d4", source="something-new", url="http://claude.ai/chat/d4", updated_at=None),
            "not a result"])
        out = bridge.page_search("  okapi zebra  ", limit=5)
        base = f"http://127.0.0.1:{page.port}/"
        self.assertTrue(out["ok"])
        self.assertIs(out["clear_match"], False)
        self.assertEqual(out["total"], 5)
        a, b, c, d = out["results"]
        self.assertEqual(a, {"id": "a1", "title": "Okapi field notes", "source": "claude-web", "label": "Claude.ai",
                             "when": "2026-12-04T10:00:00Z", "snippet": "find the okapi and the zebra here",
                             "marks": [[9, 14], [23, 28]], "url": "https://claude.ai/chat/a1", "resume_cmd": "",
                             "page_url": base + "?chat=a1"})
        self.assertEqual((b["url"], b["title"], b["snippet"], b["marks"]), ("", "", "no marked words at all", []))
        self.assertEqual((c["label"], c["url"], c["resume_cmd"], c["snippet"]), ("Claude Code", "", "claude --resume c3", ""))
        self.assertEqual((d["label"], d["url"], d["when"]), ("something-new", "", ""))
        self.assertEqual(page.queries[-1], {"q": ["okapi zebra"], "limit": ["5"]})
        self.assertTrue(all(origin is None for _, origin in page.seen))

    def test_marker_bytes(self):
        self.assertEqual(bridge.snippet_marks("find the \x02okapi\x03 and the \x02zebra\x03"),
                         ("find the okapi and the zebra", [[9, 14], [23, 28]]))
        self.assertEqual(bridge.snippet_marks("no matched words"), ("no matched words", []))
        self.assertEqual(bridge.snippet_marks("open \x02end"), ("open end", [[5, 8]]))
        self.assertEqual(bridge.snippet_marks("\x02\x03empty"), ("empty", []))
        text, marks = bridge.snippet_marks("a" * 298 + "\x02okapi\x03" + "b" * 50 + "\x02late\x03")
        self.assertEqual((len(text), marks), (300, [[298, 300]]))

    def test_short_words_make_no_call_and_the_limit_is_clamped(self):
        page = self.page(results=[made_up_result()])
        for q in ("", " ", "o", " k ", None, 5):
            self.assertEqual(bridge.page_search(q), {"ok": True, "clear_match": True, "total": 0, "results": []})
        self.assertEqual(page.queries, [])
        for given, sent in ((99, "20"), (0, "1"), (-3, "1"), ("abc", "8"), ("12", "12"), (True, "8")):
            bridge.page_search("okapi", limit=given)
            self.assertEqual(page.queries[-1]["limit"], [sent], given)

    def test_a_long_snippet_is_cut_at_300(self):
        self.page(results=[made_up_result(snippets=["x" * 1000])])
        self.assertEqual(len(bridge.page_search("okapi")["results"][0]["snippet"]), 300)


if __name__ == "__main__":
    unittest.main()
