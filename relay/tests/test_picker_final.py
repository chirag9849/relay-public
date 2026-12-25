"""eval/picker_final.py (rule 236, the final picker), the fixed picker setting in picker.py and server.py, and budget's
"final" pool. Made-up messages, a fake API client, a fake plan, a fake Worker: no network, no key, no real data.
The script tests skip where relay/eval/picker_final.py is not present."""
import importlib.util
import json
import os
import random
import tempfile
import time
import unittest
from pathlib import Path

import budget
import learning
import picker

from tests.test_server_v3 import V3Case

RELAY = Path(__file__).resolve().parent.parent
SCRIPT = RELAY / "eval" / "picker_final.py"
BASE = time.time() - 7200


def _load():
    spec = importlib.util.spec_from_file_location("picker_final_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# every text is invented
SENSITIVE = "My salary is Rs 85,000 a month, how much income tax do I pay on it"
PRIVATE = "/alpha-mode plan a made-up birthday party for a friend"
FRIEND_PRIVATE = "<command-name>/asha-mode</command-name> a made-up message"
HIS = ["How many legs does a spider have", "Write a short poem about a made-up river town",
       "Add a dark mode toggle to the settings page of the made-up weather app",
       "Which ocean is the largest on Earth", "Explain compound interest with one small example"]
FRIENDS = ["Convert 30 degrees Celsius to Fahrenheit", "Plan a three day trip to a made-up hill town",
           "What is the chemical symbol for gold"]


class FakeSources:
    def __init__(self, sessions):
        self.sessions = sessions

    def code_jobs(self, session):
        return self.sessions.get(session, [])

    def chat_text(self, capture):
        return None

    def price(self, model, requests):
        return 0.0

    def excluded_sessions(self):
        return set()

    def private(self, text):
        return "/alpha-mode" in text

    def private_session(self, session):
        return False


class FakeClient:
    """Answers with a fixed line; the judge marks Haiku's answer for a redo when the message has "poem" or "trip"."""

    def __init__(self, fail_after=None):
        self.calls, self.fail_after = [], fail_after

    def ask(self, model, system, user, max_tokens, effort=None, schema=None):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise self.mod.ApiError("http_529")
        self.calls.append({"model": model, "user": user, "schema": schema})
        if schema:
            marks = {}
            for L in schema["required"]:
                block = user.split(f'<answer letter="{L}">\n', 1)[1].split("\n</answer>", 1)[0]
                marks[L] = block.startswith("haiku") and ("poem" in user or "trip" in user)
            return json.dumps(marks), {"input_tokens": 2000, "output_tokens": 30}
        return f"{model} answer", {"input_tokens": 300, "output_tokens": 500}


def fake_plan(req):
    """A stand-in plan: 7p picks Sonnet, 10p and 17p Haiku, with Opus for anything with "trip"."""
    kind = picker.current()
    model = "opus" if "trip" in req["text"] else "sonnet" if kind == "7p" else "haiku"
    return {"haiku": {"usd": 0.001 if kind == "7p" else 0.003}}, model, "medium"


@unittest.skipUnless(SCRIPT.exists(), "needs relay/eval/picker_final.py")
class Numbers(unittest.TestCase):
    def setUp(self):
        self.pf = _load()

    def counts(self, n, right, wrong, h=0, s=0, o=0, paise=0):
        return {"n": n, "right": right, "wrong": wrong, "haiku": h, "sonnet": s, "opus": o, "paise": paise}

    def test_wilson_and_metrics(self):
        lo, hi = self.pf.wilson(0, 0)
        self.assertEqual((lo, hi), (0.0, 1.0))
        lo, hi = self.pf.wilson(10, 100)
        self.assertLess(lo, 0.1)
        self.assertGreater(hi, 0.1)
        m = self.pf.metrics_from_counts(self.counts(100, 90, 10, 20, 70, 10, 700))
        self.assertEqual(m["checked"], 100)
        self.assertAlmostEqual(m["weak"], 0.1)
        mix = (20 * 0.10 + 70 * 1.85 + 10 * 3.70) / 100
        self.assertAlmostEqual(m["cost"], round(mix + 0.07 + 0.1 * 3.70, 3))
        self.assertLess(m["cost_lo"], m["cost"])
        self.assertGreater(m["cost_hi"], m["cost"])
        self.assertIsNone(self.pf.metrics_from_counts({})["cost"])

    def test_thin_is_rule_194s_bar(self):
        mets = {"7p": self.pf.metrics_from_counts(self.counts(50, 15, 5, s=50)),
                "10p": self.pf.metrics_from_counts(self.counts(49, 30, 5, s=49)),
                "17p": self.pf.metrics_from_counts(self.counts(80, 15, 4, s=80))}
        self.assertEqual(self.pf.thin(mets), ["10p", "17p"])
        self.assertEqual(self.pf.thin({}), ["7p", "10p", "17p"])

    def test_decide(self):
        def m(weak_lo, weak_hi, cost, lo, hi):
            return {"weak_lo": weak_lo, "weak_hi": weak_hi, "cost": cost, "cost_lo": lo, "cost_hi": hi}
        weaker = {"7p": m(0.05, 0.15, 2.5, 2.3, 2.7), "10p": m(0.30, 0.45, 2.0, 1.8, 2.2), "17p": m(0.31, 0.46, 2.0, 1.8, 2.2)}
        self.assertEqual(self.pf.decide(weaker)[0], "7p")
        cheaper = {"7p": m(0.1, 0.3, 2.5, 2.4, 2.6), "10p": m(0.1, 0.3, 2.0, 1.9, 2.1), "17p": m(0.1, 0.3, 2.6, 2.5, 2.7)}
        self.assertEqual(self.pf.decide(cheaper)[0], "10p")
        noise = {"7p": m(0.1, 0.3, 2.5, 2.0, 3.0), "10p": m(0.1, 0.3, 2.3, 1.8, 2.8), "17p": m(0.1, 0.3, 2.4, 1.9, 2.9)}
        self.assertEqual(self.pf.decide(noise), (None, "not separated"))
        self.assertEqual(self.pf.cheapest_for_friends(("x", noise))[0], "10p")
        self.assertEqual(self.pf.cheapest_for_friends(("x", {}))[0], "7p")

    def test_existing_pools_his_pc_and_friends(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            routes = [{"task": i, "ts": BASE + i, "first": True, "picker": "7p", "rec": "sonnet"} for i in range(1, 4)]
            (d / "v5_routes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in routes), encoding="utf-8")
            (d / "msg_stats.json").write_text(json.dumps({"rows": [{"task": 1, "pick": "sonnet", "used": "sonnet",
                                                                    "verdict": "right"}]}), encoding="utf-8")
            friend = {"7p": self.counts(60, 25, 5, s=60, paise=420), "10p": self.counts(10, 3, 1, h=10)}
            seen = []

            def get(cfg, ddir, path):
                seen.append(path)
                return {"installs": [{"who": "abcd1234", "pickers": friend}, {"who": "x", "pickers": "junk"}]}
            a = self.pf.existing(d, {}, True, get)
            self.assertEqual(seen, ["/v1/pickers"])
            self.assertEqual(a["friend_pcs"], 1)
            self.assertEqual(a["pooled"]["7p"]["n"], 63)
            self.assertEqual(a["pooled"]["7p"]["checked"], 31)
            self.assertIn("10p", a["thin"])
            self.assertIsNone(a["winner"])
            self.assertEqual(self.pf.existing(d, {}, False, get)["friend_pcs"], 0)

    def test_worker_get_needs_the_owner_key_and_https(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with self.assertRaises(self.pf.Stop) as e:
                self.pf.worker_get({"shared": {"endpoint": "https://x.example"}}, d, "/v1/pickers")
            self.assertEqual(str(e.exception), "no_owner_key")
            (d / "learning_owner.key").write_text("k" * 40, encoding="utf-8")
            with self.assertRaises(self.pf.Stop) as e:
                self.pf.worker_get({"shared": {"endpoint": "http://x.example"}}, d, "/v1/pickers")
            self.assertEqual(str(e.exception), "no_endpoint")
            sent = []

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self, n):
                    return b'{"installs": []}'

            def opener(req, timeout):
                sent.append(req)
                return Resp()
            got = self.pf.worker_get({"shared": {"endpoint": "https://x.example/"}}, d, "/v1/pickers", opener)
            self.assertEqual(got, {"installs": []})
            self.assertEqual(sent[0].full_url, "https://x.example/v1/pickers")
            self.assertEqual(sent[0].unredirected_hdrs.get("Authorization"), "Bearer " + "k" * 40)
            self.assertNotIn("Authorization", sent[0].headers)       # never passed on to a redirect

    def test_worst_case_covers_all_three_answers_and_pickers(self):
        w = self.pf.worst_usd("x" * 1000)
        self.assertGreater(w["answers"], self.pf._usd("opus", 2000, 1500))
        self.assertGreater(w["pickers"], 0)
        self.assertAlmostEqual(w["total"], w["answers"] + w["judge"] + w["pickers"])
        self.assertGreater(w["total"], self.pf.likely_usd("x" * 1000))

    def test_apply_adds_then_replaces_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            p.write_text('{\n  "_readme": "made-up settings",\n  "local": {"model": "m"}\n}\n', encoding="utf-8")
            self.pf.apply("10p", p)
            self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["picker"], {"default": "10p", "fixed": True})
            self.pf.apply("7p", p)
            text = p.read_text(encoding="utf-8")
            self.assertEqual(text.count('"picker"'), 1)
            self.assertEqual(json.loads(text)["picker"], {"default": "7p", "fixed": True})
            self.assertEqual(json.loads(text)["local"], {"model": "m"})
            with self.assertRaises(self.pf.Stop):
                self.pf.apply("9p", p)
            q = Path(tmp) / "other.json"
            q.write_text('{"local": {}}', encoding="utf-8")
            with self.assertRaises(self.pf.Stop):
                self.pf.apply("7p", q)
            self.assertEqual(q.read_text(encoding="utf-8"), '{"local": {}}')


@unittest.skipUnless(SCRIPT.exists(), "needs relay/eval/picker_final.py")
class Run(unittest.TestCase):
    def setUp(self):
        self.pf = _load()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        old = os.environ.get("RELAY_DATA_DIR")
        os.environ["RELAY_DATA_DIR"] = str(self.d)        # budget's usage.db lives here for this test only
        self.addCleanup(lambda: os.environ.__setitem__("RELAY_DATA_DIR", old) if old else os.environ.pop("RELAY_DATA_DIR"))
        clock = [BASE]
        learn = learning.Learning(self.d / "learning.db", clock=lambda: clock[0])
        sessions = {}
        for i, text in enumerate(HIS + [SENSITIVE, PRIVATE]):
            clock[0] += 60
            s = f"s{i}"
            learn.log_task("claude-code", "factual_qa", None, "ask", text, session=s)
            sessions[s] = [{"prompts": [text], "model": "claude-sonnet-5-5", "effort": "medium", "requests": {}}]
        clock[0] += 60
        learn.log_task("claude-code", "factual_qa", None, "ask", "A later made-up message in the same chat", session="s0")
        sessions["s0"][0]["prompts"].append("A later made-up message in the same chat")
        self.sources = FakeSources(sessions)
        self.now = clock[0] + 600
        self.cfg = {"api_budget": {"inr_per_usd": 88}, "shared": {"endpoint": "https://x.example"}}
        thin = {"7p": {"n": 10, "right": 5, "wrong": 1, "sonnet": 10}}
        rows = [{"id": f"m{i}", "at": 100 + i, "source": "chat", "text": t, "picker": "7p"} for i, t in enumerate(FRIENDS)]
        rows += [{"id": "p1", "at": 1, "source": "chat", "text": FRIEND_PRIVATE, "picker": "7p"},
                 {"id": "p2", "at": 2, "source": "chat", "text": SENSITIVE, "picker": "10p"},
                 {"id": "later", "at": 3, "source": "chat", "text": "a made-up later message", "picker": None}]
        self.worker = {"/v1/pickers": {"installs": [{"who": "abcd1234", "pickers": thin}]},
                       "/v1/messages": {"state": "on", "rows": rows}}

    def get(self, cfg, ddir, path):
        return self.worker[path]

    def go(self, argv, client=None, plan_fn=fake_plan):
        return self.pf.run(self.pf.parse_args(argv), cfg=self.cfg, ddir=self.d, sources=self.sources, client=client,
                           plan_fn=plan_fn, get=self.get, gate_fn=lambda d: None, now=self.now, clock=time.time)

    def written(self):
        return {p.name: p.read_text(encoding="utf-8", errors="replace") for p in self.d.iterdir()
                if p.is_file() and p.suffix in (".md", ".json")}

    def assert_no_text(self):
        for name, blob in self.written().items():
            for t in HIS + FRIENDS + [SENSITIVE, PRIVATE, "85,000", "made-up"]:
                self.assertNotIn(t, blob, f"message text in {name}")

    def client(self, **kw):
        c = FakeClient(**kw)
        c.mod = self.pf
        return c

    def test_dry_run_buys_nothing_and_counts_the_worst_case(self):
        class NoClient:
            def __getattr__(self, name):
                raise AssertionError("the API was called")

        def no_plan(req):
            raise AssertionError("a picker was called")
        res = self.go(["--dry-run"], NoClient(), no_plan)
        self.assertEqual(res["mode"], "dry run")
        self.assertIsNone(res["verdict"])
        self.assertEqual(res["planned"], 8)                  # 5 of his first messages + 3 friends'
        self.assertGreater(res["worst_inr"], res["likely_inr"])
        self.assertEqual(res["fit_at_worst"], 8)
        self.assertEqual(budget.pool_total_inr("final"), 0.0)
        report = (self.d / "picker_final.md").read_text(encoding="utf-8")
        self.assertIn("sensitive_scan 1", report)
        self.assertIn("private_chat 1", report)
        self.assertFalse((self.d / "picker_final_state.json").exists())
        self.assert_no_text()

    def test_run_scores_judges_blind_and_counts_in_its_own_pool(self):
        c = self.client()
        res = self.go([], c)
        self.assertEqual(res["done"], 8)
        sent = json.dumps(c.calls)
        for t in (SENSITIVE, PRIVATE, FRIEND_PRIVATE, "85,000"):
            self.assertNotIn(t, sent)
        judges = [x for x in c.calls if x["schema"]]
        self.assertEqual(len(judges), 8)
        for j in judges:
            self.assertNotIn("haiku", " ".join(j["schema"]["required"]))   # letters only
        self.assertEqual({x["model"] for x in judges}, {"sonnet"})
        opus = [x for x in c.calls if x["model"] == "opus"]
        self.assertEqual(len(opus), 1)                       # only the trip message had an Opus pick
        final = budget.pool_total_inr("final")
        self.assertGreater(final, 0)
        self.assertAlmostEqual(final, res["spent_inr"], places=1)
        self.assertEqual(budget.month_spend_inr(time.time()), 0.0)          # nothing in the router pool from here
        state = json.loads((self.d / "picker_final_state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["done"]), 8)
        report = (self.d / "picker_final.md").read_text(encoding="utf-8")
        self.assertIn("## (b) The test", report)
        self.assertIn("always sonnet", report)
        b10 = [line for line in report.splitlines() if line.startswith("| 10p | ")]
        self.assertTrue(b10)
        self.assertIn(res["verdict"], ("7p", "10p", "17p"))
        labels = [json.loads(x) for x in (self.d / "picker_final_labels.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(res["labels"], 5)                   # his judged first messages only, never a friend's
        self.assertTrue(all(set(x) == {"task", "ideal"} for x in labels))
        self.assertEqual(sorted(x["ideal"] for x in labels), ["haiku", "haiku", "haiku", "haiku", "sonnet"])
        self.assert_no_text()

    def test_scoring_counts_too_weak_and_too_strong(self):
        r = {"judged": True, "picks": {"7p": "sonnet", "10p": "haiku", "17p": "opus"},
             "picker_usd": {"7p": 0.001, "10p": 0.002, "17p": 0.003},
             "answer_usd": {"haiku": 0.001, "sonnet": 0.01, "opus": 0.03},
             "redo": {"haiku": True, "sonnet": False, "opus": False}}
        b = self.pf.score([r], 100)
        self.assertEqual(b["pickers"]["10p"]["redo"], 1)
        self.assertEqual(b["pickers"]["17p"]["too_strong"], 1)
        self.assertEqual(b["pickers"]["7p"]["too_strong"], 0)
        self.assertAlmostEqual(b["pickers"]["10p"]["cost"], (0.001 + 0.002 + 0.03) * 100, places=3)
        self.assertAlmostEqual(b["pickers"]["7p"]["cost"], (0.01 + 0.001) * 100, places=3)
        self.assertEqual(b["baselines"]["always_haiku"]["redo"], 1)
        self.assertEqual(self.pf.ideal_of({"haiku": True, "sonnet": False}), "sonnet")
        self.assertEqual(self.pf.ideal_of({"haiku": True, "sonnet": True}), "opus")
        self.assertEqual(self.pf.ideal_of({"haiku": False, "sonnet": True, "opus": False}), "haiku")
        self.assertIsNone(self.pf.ideal_of({}))

    def test_ceiling_stops_and_resume_carries_on(self):
        self.pf.CEILING_INR = 0.01
        res = self.go([], self.client())
        self.assertEqual(res["stopped"], "ceiling")
        self.assertEqual(res["done"], 0)
        self.assertIsNone(res["verdict"])
        with self.assertRaises(self.pf.Stop) as e:
            self.go([], self.client())
        self.assertEqual(str(e.exception), "state_exists_use_resume")
        self.pf.CEILING_INR = 400.0
        res = self.go(["--resume"], self.client())
        self.assertEqual(res["done"], 8)
        self.assertIsNone(res["stopped"])

    def test_an_api_failure_keeps_the_worst_case_counted(self):
        res = self.go([], self.client(fail_after=4))
        self.assertTrue(str(res["stopped"]).startswith("api_http_529"))
        self.assertEqual(res["done"], 1)
        pending = budget.pool_total_inr("final") - res["spent_inr"]
        self.assertGreater(pending, 0)

    def test_data_that_decides_needs_no_test(self):
        def c(weak):
            return {"n": 200, "right": 200 - weak, "wrong": weak, "sonnet": 200, "paise": 1000}
        self.worker["/v1/pickers"] = {"installs": [{"who": "a", "pickers": {"7p": c(10), "10p": c(80), "17p": c(80)}}]}
        res = self.go([], None, None)
        self.assertEqual(res["verdict"], "7p")
        self.assertNotIn("done", res)
        self.assertFalse((self.d / "picker_final_state.json").exists())


class FixedPicker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        os.environ[picker.SETTING_ENV] = str(self.d)
        self.addCleanup(os.environ.__setitem__, picker.SETTING_ENV, "off")

    def write(self, section):
        body = {"_readme": "made up"}
        if section is not None:
            body["picker"] = section
        (self.d / "config.json").write_text(json.dumps(body), encoding="utf-8")
        t = time.time() + len(picker._setting_cache) + 1
        os.utime(self.d / "config.json", (t, t))

    def test_no_section_changes_nothing(self):
        self.write(None)
        self.assertEqual(picker.setting(), {"default": picker.DEFAULT, "fixed": False})
        picker.choose("10p", self.d)
        self.assertEqual(picker.current(self.d), "10p")

    def test_fixed_wins_over_the_saved_choice(self):
        self.write(None)
        picker.choose("17p", self.d)
        self.write({"default": "10p", "fixed": True})
        self.assertTrue(picker.fixed())
        self.assertEqual(picker.current(self.d), "10p")
        with self.assertRaises(ValueError):
            picker.choose("17p", self.d)
        self.assertEqual(picker.choose("10p", self.d), "10p")
        with picker.forced("7p"):
            self.assertEqual(picker.current(self.d), "7p")    # the shadow and the final test still try each one

    def test_a_wrong_section_is_not_fixed(self):
        self.write({"default": "9p", "fixed": True})
        self.assertFalse(picker.fixed())
        self.write({"default": "17p"})
        self.assertFalse(picker.fixed())
        self.assertEqual(picker.current(self.d / "none"), "17p")


class FixedOnTheServer(V3Case):
    def setUp(self):
        super().setUp()
        self.cfgdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.cfgdir.cleanup)
        self.addCleanup(os.environ.__setitem__, picker.SETTING_ENV, "off")

    def fix(self):
        d = Path(self.cfgdir.name)
        (d / "config.json").write_text(json.dumps({"picker": {"default": "10p", "fixed": True}}), encoding="utf-8")
        os.environ[picker.SETTING_ENV] = str(d)

    def test_route_names_the_picker_only_while_a_choice_exists(self):
        body = {"text": "build me a small app", "first": True, "current": "opus", "chat_tokens": 1200, "attachments": 0}
        _s, _h, plan = self.post_json("/route", body)
        self.assertIn("picker", plan)
        self.fix()
        _s, _h, plan = self.post_json("/route", {**body, "text": "build me another small app"})
        self.assertNotIn("picker", plan)
        status, _h, raw = self.call("GET", "/api/picker")
        self.assertEqual(json.loads(raw), {"picker": "10p", "choices": ["10p"], "fixed": True})
        status, _h, _b = self.post_json("/api/picker", {"picker": "17p"})
        self.assertEqual(status, 400)


@unittest.skipUnless(SCRIPT.exists(), "needs relay/eval/picker_final.py")
class Shuffle(unittest.TestCase):
    def test_an_answer_cut_by_our_own_limit_is_never_judged(self):
        class Cut(FakeClient):
            cut = False

            def ask(self, model, *a, **k):
                got = super().ask(model, *a, **k)
                self.cut = model == "sonnet" and not k.get("schema")
                return got
        c = Cut()
        c.mod = _load()
        res = c.mod.one_message({"id": "1", "who": "his", "text": "a long plan", "files": 0, "surface": "chat"}, c,
                                fake_plan, random.Random(1))
        self.assertFalse(res["judged"])
        self.assertEqual((res["redo"], res["cut"]), ({}, "sonnet"))
        self.assertFalse([x for x in c.calls if x["schema"]])           # no judge was paid
        self.assertGreater(res["answer_usd"]["sonnet"], 0)              # what was spent still counts

    def test_letters_hide_the_models(self):
        pf = _load()
        c = FakeClient()
        c.mod = pf
        item = {"id": "t1", "who": "his", "surface": "extension", "files": 0, "text": "Plan a made-up trip"}
        seen = set()
        for seed in range(6):
            c.calls.clear()
            res = pf.one_message(item, c, fake_plan, random.Random(seed))
            judge = [x for x in c.calls if x["schema"]][0]
            order = [judge["user"].split(f'<answer letter="{L}">\n', 1)[1][:5] for L in judge["schema"]["required"]]
            seen.add(tuple(order))
            self.assertEqual(res["redo"]["haiku"], True)
            self.assertEqual(res["redo"]["sonnet"], False)
        self.assertGreater(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
