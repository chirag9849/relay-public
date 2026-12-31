"""Tests for Humanize (rule 247): humanize.py and the /humanize/* routes of server.py.

Every server here runs on a free port with a stand-in Relay and its own temp data folder. Run from the relay folder:
    python -m unittest tests.test_humanize -v
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import humanize  # noqa: E402
import pause  # noqa: E402
from tests.test_server_v3 import EXT_ORIGIN, V3Case  # noqa: E402

T0 = 1_800_000_000.0
HELPER = {"X-Relay-Client": "deskhelper"}
EXTENSION = {"X-Relay-Client": "extension"}
TEXT = "It is crucial to leverage robust tools. Caf\u00e9 \U0001F600"


class HumanizeCase(V3Case):
    def setUp(self):
        super().setUp()
        self.now = [T0]
        self.httpd.clock = lambda: self.now[0]
        self.own = f"http://127.0.0.1:{self.port}"
        self.page = {"Origin": self.own, "Sec-Fetch-Site": "same-origin"}
        self.page_get = {"Sec-Fetch-Site": "same-origin"}     # a browser sends no Origin on a same-origin GET; refused

    def req(self, method, path, body=None, headers=None):
        status, hdrs, payload = self.call(method, path, body, headers or {})
        return status, (json.loads(payload) if payload else None)

    def job(self, text=TEXT, headers=None):
        status, body = self.req("POST", "/humanize/job", {"text": text}, headers or HELPER)
        self.assertEqual(status, 200, body)
        return body

    def result(self, job_id):
        return self.req("GET", f"/humanize/result?id={job_id}", headers=HELPER)


class TestFlow(HumanizeCase):
    def test_job_gives_id_address_and_the_full_message(self):
        body = self.job()
        self.assertRegex(body["id"], r"^[A-Za-z0-9_-]{32}$")
        self.assertEqual(body["url"], "https://chatgpt.com/?model=instant#relay-humanize=" + body["id"])
        prompt = (ROOT / "ext" / "humanize_prompt.txt").read_text(encoding="utf-8")
        self.assertEqual(body["message"], prompt + TEXT)
        self.assertTrue(body["message"].endswith("Text:\n" + TEXT))
        self.assertNotEqual(self.job()["id"], body["id"])

    def test_relays_own_advice_above_an_answer_never_reaches_chatgpt(self):
        import humanize
        for line in ("Haiku would do this well; pick it in the model picker to save usage.",
                     "Relay: Haiku (low effort) would do this well, 90% sure. Pick it in the model picker to save usage.",
                     "*Relay: Sonnet would do this well.*", "**Sonnet** is enough here; choose it in the model picker."):
            job = self.job(line + "\n\nThe answer.")
            self.assertTrue(job["message"].endswith("Text:\nThe answer."), line)
            self.assertEqual(self.req("GET", f"/humanize/job?id={job['id']}", headers=EXTENSION)[1], {"text": "The answer.", "chat": ""})
        for kept in ("Haiku is a short poem.\n\nIt has three lines.", "Haiku would do this well.", "The answer.\n\nHaiku would do this well.\n\nEnd."):
            self.assertEqual(humanize.clean(kept), kept)

    def test_the_whole_way_and_the_newest_result_wins(self):
        job_id = self.job()["id"]
        self.assertEqual(self.result(job_id), (200, {"state": "waiting", "text": None, "n": 0}))
        for headers in ({"Origin": EXT_ORIGIN}, EXTENSION):
            self.assertEqual(self.req("GET", f"/humanize/job?id={job_id}", headers=headers), (200, {"text": TEXT, "chat": ""}))
        for state in ("picked", "signin", "failed", "sent"):
            self.assertEqual(self.req("POST", "/humanize/state", {"id": job_id, "state": state}, EXTENSION),
                             (200, {"ok": True}))
            self.assertEqual(self.result(job_id)[1]["state"], state)
        # already sent: the text is not handed out again
        self.assertEqual(self.req("GET", f"/humanize/job?id={job_id}", headers=EXTENSION)[0], 404)
        for n, text in enumerate(("first version", "second version"), 1):
            self.assertEqual(self.req("POST", "/humanize/result", {"id": job_id, "text": text},
                                      {"Origin": EXT_ORIGIN}), (200, {"ok": True}))
            self.assertEqual(self.result(job_id), (200, {"state": "sent", "text": text, "n": n}))

    def test_a_replaced_job_takes_no_result(self):
        """The helper asks for the newest job only: "Use in Claude" under an older answer must not say Done."""
        old, new = self.job()["id"], self.job()["id"]
        self.assertEqual(self.req("POST", "/humanize/result", {"id": old, "text": "human one"}, EXTENSION)[0], 404)
        self.assertEqual(self.result(old)[1]["n"], 0)
        self.assertEqual(self.req("POST", "/humanize/result", {"id": new, "text": "human two"}, EXTENSION), (200, {"ok": True}))

    def test_a_closed_job_and_one_the_helper_no_longer_asks_for_take_no_result(self):
        """After Close, or without the helper, nobody sends the text to Claude: ChatGPT's tab must not say Done."""
        def use(job_id):
            return self.req("POST", "/humanize/result", {"id": job_id, "text": "human"}, EXTENSION)[0]
        closed = self.job()["id"]
        self.assertEqual(self.req("POST", "/humanize/close", {"id": closed}, HELPER), (200, {"ok": True}))
        self.assertEqual((use(closed), self.result(closed)[1]["n"]), (404, 0))
        self.assertEqual(self.req("POST", "/humanize/close", {"id": closed}, HELPER)[0], 404)
        alive = self.job()["id"]
        self.assertEqual(self.req("POST", "/humanize/close", {"id": closed}, HELPER)[0], 404)      # late: the new job goes on
        self.now[0] += humanize.GONE_SECONDS - 1
        self.result(alive)
        self.now[0] += humanize.GONE_SECONDS - 1
        self.assertEqual(use(alive), 200)
        self.now[0] += 2
        self.assertEqual(use(alive), 404)

    def test_preflight_is_for_the_extension_only(self):
        status, hdrs, _ = self.call("OPTIONS", "/humanize/state", headers={"Origin": EXT_ORIGIN})
        self.assertEqual((status, hdrs.get("access-control-allow-origin")), (204, EXT_ORIGIN))
        for origin in ("https://chatgpt.com", "http://127.0.0.1:1"):
            status, hdrs, _ = self.call("OPTIONS", "/humanize/job", headers={"Origin": origin})
            self.assertEqual(status, 403)
            self.assertNotIn("access-control-allow-origin", hdrs)


class TestGates(HumanizeCase):
    def routes(self, job_id):
        return (("GET", f"/humanize/job?id={job_id}", None, ("extension",)),
                ("POST", "/humanize/state", {"id": job_id, "state": "picked"}, ("extension",)),
                ("POST", "/humanize/result", {"id": job_id, "text": "x"}, ("extension",)),
                ("GET", f"/humanize/result?id={job_id}", None, ("helper",)),
                ("POST", "/humanize/close", {"id": job_id}, ("helper",)),
                ("POST", "/humanize/job", {"text": "x"}, ("helper",)))      # last: a newer job replaces job_id

    def test_each_route_takes_only_its_own_callers(self):
        job_id = self.job()["id"]
        for method, path, body, allowed in self.routes(job_id):
            page = self.page if method == "POST" else self.page_get
            for who, headers in (("page", page), ("helper", HELPER), ("extension", EXTENSION),
                                 ("extension", {"Origin": EXT_ORIGIN})):
                with self.subTest(path=path, method=method, headers=headers):
                    status, _ = self.req(method, path, body, headers)
                    self.assertEqual(status, 200 if who in allowed else 403)

    def test_everyone_else_is_refused_and_nothing_changes(self):
        job_id = self.job()["id"]
        refused = (
            {},                                                                   # no header at all
            {"X-Relay-Client": "someone"},
            {"X-Relay-Client": "code-tab"},
            {"Origin": "https://evil.example"},
            {"Origin": "https://evil.example", "X-Relay-Client": "deskhelper"},
            {"Origin": "null", "X-Relay-Client": "extension"},
            {"Origin": f"http://127.0.0.1:{self.port + 1}"},                      # another loopback port
            {"Origin": f"http://localhost:{self.port + 1}", "X-Relay-Client": "deskhelper"},
            {"Origin": f"https://127.0.0.1:{self.port}"},
            {"Origin": "chrome-extension://" + "p" * 32, "X-Relay-Client": "extension"},   # another extension
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},                                      # another port's <img> or no-cors GET
            {"Sec-Fetch-Site": "none"},                                           # the address typed by hand
            {"Sec-Fetch-Site": "cross-site", "X-Relay-Client": "deskhelper"},
            {"Sec-Fetch-Site": "same-site", "X-Relay-Client": "extension"},
            {"Host": "evil.example", "Sec-Fetch-Site": "same-origin"},            # DNS rebinding
            {"Host": "evil.example", "Origin": self.own},
        )
        for headers in refused:
            for method, path, body, _ in self.routes(job_id):
                with self.subTest(path=path, method=method, headers=headers):
                    self.assertEqual(self.req(method, path, body, headers)[0], 403)
        self.assertEqual(len(self.httpd.humanize_jobs()._jobs), 1)
        self.assertEqual(self.result(job_id)[1], {"state": "waiting", "text": None, "n": 0})

    def test_the_own_address_opens_no_other_route(self):
        self.assertEqual(self.req("POST", "/route", {"text": "hi"}, self.page)[0], 403)
        self.assertEqual(self.req("GET", "/draft", headers={"Origin": self.own})[0], 403)

    def test_paused_refuses_every_post(self):
        job_id = self.job()["id"]
        pause.set_paused(None, now=T0, data_dir=self.httpd.data_dir)
        for path, body, headers in (("/humanize/job", {"text": "x"}, HELPER),
                                    ("/humanize/state", {"id": job_id, "state": "sent"}, EXTENSION),
                                    ("/humanize/result", {"id": job_id, "text": "x"}, EXTENSION)):
            with self.subTest(path=path):
                self.assertEqual(self.req("POST", path, body, headers), (403, {"error": pause.PAUSED_TEXT}))
        self.assertEqual(self.result(job_id)[1], {"state": "waiting", "text": None, "n": 0})

    def test_locked_refuses_everything(self):
        job_id = self.job()["id"]
        self.httpd.activation_gate = lambda: "Activate Relay first."
        for method, path, body, allowed in self.routes(job_id):
            headers = EXTENSION if "extension" in allowed else HELPER
            with self.subTest(path=path, method=method):
                self.assertEqual(self.req(method, path, body, headers), (403, {"error": "Activate Relay first."}))


class TestLimits(HumanizeCase):
    def test_empty_wrong_and_too_long_text(self):
        for body in ({}, {"text": ""}, {"text": " \n\t"}, {"text": 5}, {"text": ["x"]}, []):
            with self.subTest(body=body):
                self.assertEqual(self.req("POST", "/humanize/job", body, HELPER)[0], 400)
        status, body = self.req("POST", "/humanize/job", {"text": "x" * (humanize.MAX_CHARS + 1)}, HELPER)
        self.assertEqual(status, 413)
        self.assertIn("100,000", body["error"])
        self.job("\U0001F600" * humanize.MAX_CHARS)       # characters, not bytes or UTF-16 units
        self.job("x")

    def test_a_body_over_the_server_limit(self):
        status, _ = self.req("POST", "/humanize/job", {"text": "x" * (3 * 1024 * 1024)}, HELPER)
        self.assertEqual(status, 413)

    def test_bad_state_and_result(self):
        job_id = self.job()["id"]
        for state in ("waiting", "done", None, ["sent"]):
            with self.subTest(state=state):
                self.assertEqual(self.req("POST", "/humanize/state", {"id": job_id, "state": state}, EXTENSION)[0], 400)
        for text, status in (("", 400), (None, 400), ("x" * (humanize.MAX_RESULT_CHARS + 1), 413)):
            with self.subTest(status=status):
                got = self.req("POST", "/humanize/result", {"id": job_id, "text": text}, EXTENSION)[0]
                self.assertEqual(got, status)
        self.assertEqual(self.result(job_id)[1]["n"], 0)

    def test_unknown_ids(self):
        self.job()
        for job_id in ("nope", "", None, 5, ["a"], {"a": 1}):
            with self.subTest(job_id=job_id):
                self.assertEqual(self.req("POST", "/humanize/state", {"id": job_id, "state": "sent"}, EXTENSION)[0], 404)
                self.assertEqual(self.req("POST", "/humanize/result", {"id": job_id, "text": "x"}, EXTENSION)[0], 404)
        for path, headers in (("/humanize/job?id=nope", EXTENSION), ("/humanize/job", EXTENSION),
                              ("/humanize/result?id=nope", HELPER), ("/humanize/result", HELPER)):
            with self.subTest(path=path):
                self.assertEqual(self.req("GET", path, headers=headers)[0], 404)

    def test_a_job_lasts_thirty_minutes(self):
        job_id = self.job()["id"]
        self.now[0] = T0 + humanize.TTL_SECONDS - 1
        self.assertEqual(self.result(job_id)[0], 200)
        self.now[0] = T0 + humanize.TTL_SECONDS
        self.assertEqual(self.result(job_id)[0], 404)
        self.assertEqual(self.req("GET", f"/humanize/job?id={job_id}", headers=EXTENSION)[0], 404)
        self.assertEqual(self.req("POST", "/humanize/result", {"id": job_id, "text": "x"}, EXTENSION)[0], 404)
        self.assertEqual(self.httpd.humanize_jobs()._jobs, {})

    def test_twenty_jobs_at_most_the_oldest_goes(self):
        ids = [self.job()["id"] for _ in range(humanize.MAX_JOBS + 1)]
        self.assertEqual(self.result(ids[0])[0], 404)
        self.assertEqual([self.result(i)[0] for i in ids[1:]], [200] * humanize.MAX_JOBS)


class TestPrivacy(HumanizeCase):
    def test_no_text_or_id_in_the_log_or_on_disk(self):
        self.httpd.verbose = True
        log = io.StringIO()
        with redirect_stderr(log):
            job_id = self.job("SECRETWORDS in the answer")["id"]
            self.req("GET", f"/humanize/job?id={job_id}", headers=EXTENSION)
            self.req("POST", "/humanize/state", {"id": job_id, "state": "sent"}, EXTENSION)
            self.req("POST", "/humanize/result", {"id": job_id, "text": "SECRETWORDS rewritten"}, EXTENSION)
            self.result(job_id)
            self.req("GET", f"/humanize/result?id={job_id}", headers={"Origin": "https://evil.example"})
        said = log.getvalue()
        self.assertIn("/humanize/result?(hidden)", said)
        self.assertIn("/humanize/job?(hidden)", said)
        self.assertNotIn(job_id, said)
        self.assertNotIn("SECRETWORDS", said)
        self.assertEqual(list(Path(self.httpd.data_dir).rglob("*")), [])

    def test_a_missing_prompt_file_keeps_no_job(self):
        with mock.patch.object(humanize, "PROMPT_PATH", Path(tempfile.gettempdir()) / "no-such-prompt.txt"):
            status, body = self.req("POST", "/humanize/job", {"text": "x"}, HELPER)
        self.assertEqual(status, 500)
        self.assertIn("missing", body["error"])
        self.assertIsNone(self.httpd.__dict__.get("_humanize"))


if __name__ == "__main__":
    unittest.main()
