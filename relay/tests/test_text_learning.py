"""eval/text_learning.py, the last learning round, with made-up messages and a fake Batches client (no network, no
key: tests/__init__.py removes every *_API_KEY). Skips where the owner's eval/ folder is not present."""
import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path

import budget
import learning
import pick_record

RELAY = Path(__file__).resolve().parent.parent
SCRIPT = RELAY / "eval" / "text_learning.py"
BASE = time.time() - 7200          # this month, so the spend rows land in the month budget.py counts


def _load():
    spec = importlib.util.spec_from_file_location("text_learning_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# every text is invented
SENSITIVE = ["Mail the summary to someone.fake@example.com before noon please",
             "My salary is Rs 85,000 a month, how much income tax do I pay"]
PATHY = "Read the log at C:\\Users\\someone\\Documents\\notes.txt and list the errors in it"
FACTS = ["How many legs does a spider have", "What year did the first moon landing happen",
         "Convert 30 degrees Celsius to Fahrenheit", "Which ocean is the largest on Earth",
         "What is the chemical symbol for gold", "How many minutes are there in a full day",
         "Who wrote the play about a Danish prince", "What is the square root of 144 exactly",
         "Which gas do plants take in from the air", "How far is the Moon from the Earth roughly"]


class FakeSources:
    def __init__(self, sessions):
        self.sessions = sessions

    def code_jobs(self, session):
        return self.sessions.get(session, [])

    def chat_text(self, capture):
        return None

    def price(self, model, requests):
        per = {"haiku": 0.5, "sonnet": 10.0, "opus": 20.0}[model]
        return sum(u["output_tokens"] for u in requests.values()) * per / 1e6

    def excluded_sessions(self):
        return set()

    def private(self, text):
        return "/alpha-mode" in text

    def private_session(self, session):
        return session == "s-private"


class FakeClient:
    def __init__(self, labels):
        self.labels, self.sent, self.deleted = labels, [], []

    def create(self, requests):
        self.sent += json.loads(json.dumps(requests))
        return {"id": "batch_1"}

    def get(self, batch_id):
        return {"id": batch_id, "processing_status": "ended"}

    def results(self, batch):
        out = []
        for r in self.sent:
            lab = self.labels(int(r["custom_id"][1:]))
            out.append({"custom_id": r["custom_id"], "result": {"type": "succeeded", "message": {
                "content": [{"type": "text", "text": json.dumps(lab)}],
                "usage": {"input_tokens": 900, "output_tokens": 40}}}})
        return out

    def delete(self, batch_id):
        self.deleted.append(batch_id)


class NoClient:
    def __getattr__(self, name):
        raise AssertionError("the API was called")


@unittest.skipUnless(SCRIPT.exists(), "needs relay/eval/text_learning.py (the owner's eval folder)")
class TextLearningTest(unittest.TestCase):
    def setUp(self):
        self.tl = _load()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.clock = [BASE]
        learn = learning.Learning(self.d / "learning.db", clock=lambda: self.clock[0])
        self.ids, sessions = {}, {}

        def code(name, text, session, pick, effort, used, used_effort="high", sensitive=False):
            self.clock[0] += 60
            tid = learn.log_task("claude-code", "factual_qa", None, "ask", text, session=session, sensitive=sensitive)
            pick_record.record(learn, tid, "code", pick, effort, shown=True, source="mod")
            sessions.setdefault(session, []).append({"prompts": [text], "model": f"claude-{used}-5-5",
                                                     "effort": used_effort,
                                                     "requests": {f"m{tid}": {"output_tokens": 1000}}})
            self.ids[name] = tid
            return tid

        code("dark", "Add a dark mode toggle to the settings page of the made-up weather app", "s1", "opus", "high",
             "opus")
        code("remember", "Now make that toggle remember the choice after a restart of the app", "s1", "sonnet",
             "medium", "sonnet", "medium")
        learn.record_outcome(self.ids["remember"], "user", "bad", candidate="sonnet")
        code("mail", SENSITIVE[0], "s1", "haiku", "low", "haiku", "low")
        code("salary", SENSITIVE[1], "s2", "sonnet", "medium", "sonnet", "medium")
        code("flagged", "A made-up message the hook marked sensitive before it was sent", "s2", "sonnet", "medium",
             "sonnet", "medium", sensitive=True)
        code("path", PATHY, "s2", "sonnet", "medium", "sonnet", "medium")
        self.clock[0] += 1
        code("path_again", PATHY, "s3", "sonnet", "medium", "sonnet", "medium")
        for i, text in enumerate(FACTS):
            code(f"fact{i}", text, "s9", "opus", "high", "opus")
        self.clock[0] += 60
        chat = learn.log_task("chat-web", "explain_concept", None, "ask", "", session="chat-1", words=9, effort="low")
        learn.update_task(chat, model="claude-haiku-5-5")
        pick_record.record(learn, chat, "extension", "haiku", "low", shown=True, source="sender")
        self.ids["chat"] = chat
        (self.d / "later_turns.jsonl").write_text(json.dumps(
            {"task": chat, "ts": self.clock[0], "case": {"text": "Explain compound interest with one small example",
                                                         "context": ""}}) + "\n", encoding="utf-8")
        self.sources = FakeSources(sessions)
        self.cfg = {"api_budget": {"inr_per_usd": 88}, "learning": {"closed": False}}
        self.now = self.clock[0] + 600
        self.trained = []

    def labels(self, tid):
        if tid in [self.ids[f"fact{i}"] for i in range(10)]:
            return {"model": "haiku", "effort": "low", "reason": "short_factual"}
        if tid == self.ids["remember"]:
            return {"model": "sonnet", "effort": "medium", "reason": "followup_needs_chat"}
        return {"model": "sonnet", "effort": "medium", "reason": "code_small"}

    def trainer(self, ddir):
        self.trained.append((Path(ddir) / self.tl.LABELS_NAME).read_text(encoding="utf-8"))
        return {"result": "adopted"}

    def go(self, argv, client=None, cfg=None):
        return self.tl.run(self.tl.parse_args(argv), cfg=cfg or self.cfg, ddir=self.d, sources=self.sources,
                           client=client, trainer=self.trainer, gate_fn=lambda c, d: None, now=self.now,
                           sleep=lambda s: None)

    def every_text(self):
        return SENSITIVE + [PATHY] + FACTS + ["Explain compound interest", "dark mode toggle", "remember the choice",
                                              "someone", "someone.fake", "85,000"]

    def written(self):
        out = {}
        for p in self.d.iterdir():
            if p.is_file() and p.name not in ("learning.db", "later_turns.jsonl") and not p.name.startswith("learning.db"):
                out[p.name] = p.read_text(encoding="utf-8", errors="replace")
        return out

    def assert_no_text(self, blobs):
        for name, blob in blobs.items():
            for t in self.every_text():
                self.assertNotIn(t, blob, f"message text in {name}")

    # ---- privacy

    def test_strip(self):
        text, found = self.tl.strip("see C:\\Users\\someone\\x.txt and /home/someone/y.log and ~/z.txt, key "
                                    "sk-abcdefghijklmnopqrstuvwx1234, call 020 7946 0958 on 2026-12-05, version 1.2.3, "
                                    "\\\\server\\share\\f.doc, token: aaaa1111bbbb")
        for gone in ("someone", "sk-abc", "7946", "server\\share", "aaaa1111bbbb"):
            self.assertNotIn(gone, text)
        for kept in ("2026-12-05", "1.2.3", "token:"):
            self.assertIn(kept, text)
        self.assertGreaterEqual(found["path"], 4)
        self.assertGreaterEqual(found["key"], 2)
        self.assertEqual(found["phone"], 1)

    def test_sensitive_never_sent_and_counted(self):
        client = FakeClient(self.labels)
        res = self.go([], client)
        sent = json.dumps(client.sent)
        for t in SENSITIVE + ["someone", "A made-up message the hook marked"]:
            self.assertNotIn(t, sent)
        self.assertIn("[path]", sent)
        self.assertEqual(res["never_sent_private_or_sensitive"], 3)
        report = (self.d / self.tl.REPORT_NAME).read_text(encoding="utf-8")
        self.assertIn("| sensitive_scan | 2 |", report)
        self.assertIn("| sensitive_task | 1 |", report)

    def test_private_chat_found_in_its_transcript(self):
        """The mode command is not a message msg_stats returns: the real Sources reads the transcript for it."""
        folder = self.d / "projects" / "p"
        folder.mkdir(parents=True)
        for name, content in (("a", "<command-name>/asha-mode</command-name>"), ("b", "How tall is a giraffe")):
            (folder / f"{name}.jsonl").write_text(json.dumps({"type": "user", "message": {"content": content}}) + "\n",
                                                  encoding="utf-8")
        real = self.tl.Sources(self.d, self.d / "projects")
        self.assertTrue(real.private_session("a"))
        self.assertFalse(real.private_session("b"))

    def test_strip_spaced_paths_and_final_full_stop(self):
        text, _found = self.tl.strip("open E:\\Example Made Up Folder\\inner\\x.txt or \"C:\\Users\\Your Name\" or "
                                     "/c/Users/someone/y.txt then ring 020 7946 0958.")
        for gone in ("Made", "Folder", "inner", "Nobody", "Here", "someone", "7946"):
            self.assertNotIn(gone, text)

    # ---- money

    def test_dry_run_sends_and_spends_nothing(self):
        before = budget.month_spend_inr(pool="text")
        res = self.go(["--dry-run"], NoClient())
        self.assertEqual(res["result"], "dry_run")
        self.assertGreater(res["to_send"], 10)
        self.assertGreater(res["estimate_usd"], 0)
        self.assertEqual(budget.month_spend_inr(pool="text"), before)
        self.assertFalse((self.d / self.tl.LABELS_NAME).exists())
        self.assert_no_text({**self.written(), "summary": json.dumps(res)})

    def test_cap_stops_before_sending(self):
        before = budget.month_spend_inr(pool="text")
        with self.assertRaises(self.tl.Stop) as got:
            self.go(["--max-usd", "0.001"], NoClient())
        self.assertEqual(str(got.exception), "over_cap")
        self.assertEqual(budget.month_spend_inr(pool="text"), before)
        self.assertIn("STOPPED", (self.d / self.tl.REPORT_NAME).read_text(encoding="utf-8"))

    def test_cap_is_the_worst_case(self):
        high = self.go(["--dry-run"], NoClient())
        self.assertGreater(high["worst_usd"], high["estimate_usd"])
        for cap in (str((high["worst_usd"] + high["estimate_usd"]) / 2), "nan"):
            with self.assertRaises(self.tl.Stop):
                self.go(["--max-usd", cap], NoClient())

    def test_waiting_batch_is_not_bought_twice(self):
        (self.d / self.tl.BATCH_NAME).write_text("{}", encoding="utf-8")
        with self.assertRaises(self.tl.Stop) as got:
            self.go([], NoClient())
        self.assertEqual(str(got.exception), "batch_waiting_use_resume")

    def test_closed_refuses_to_spend(self):
        cfg = {**self.cfg, "learning": {"closed": True}}
        with self.assertRaises(self.tl.Stop) as got:
            self.tl.run(self.tl.parse_args([]), cfg=cfg, ddir=self.d, sources=self.sources, client=NoClient(),
                        now=self.now)
        self.assertEqual(str(got.exception), "learning_closed")
        self.assertEqual(self.tl.run(self.tl.parse_args(["--dry-run"]), cfg=cfg, ddir=self.d, sources=self.sources,
                                     client=NoClient(), now=self.now)["result"], "dry_run")

    # ---- the whole round

    def test_full_round(self):
        router, text, total = budget.month_spend_inr(), budget.month_spend_inr(pool="text"), budget.total_spend_inr()
        client = FakeClient(self.labels)
        res = self.go([], client)
        self.assertEqual(res["result"], "done")
        self.assertEqual(client.deleted, ["batch_1"])
        self.assertFalse((self.d / self.tl.BATCH_NAME).exists())
        # spend: its own pool, real cost from the usage, not the picker budget, inside all spend
        self.assertAlmostEqual(budget.month_spend_inr(), router)
        spent = budget.month_spend_inr(pool="text") - text
        per = (900 * 2.0 + 40 * 10.0) / 1e6 * 0.5                                # the fake usage at Sonnet batch prices
        self.assertAlmostEqual(spent, len(client.sent) * per * 88, places=6)
        self.assertAlmostEqual(budget.total_spend_inr() - total, spent, places=6)
        # (b) training rows: no text; the label his own bad mark contradicts is left out; the trainer saw them
        rows = [json.loads(x) for x in (self.d / self.tl.LABELS_NAME).read_text(encoding="utf-8").splitlines()]
        tasks = {r["task"] for r in rows}
        self.assertNotIn(self.ids["remember"], tasks)
        self.assertIn(self.ids["fact0"], tasks)
        self.assertTrue(all(set(r) >= {"task", "ideal", "effort", "reason"} and "text" not in r for r in rows))
        self.assertEqual(len(self.trained), 1)
        self.assertIn("ADOPTED", res["train"])
        # (a) table: the ten facts were picked too high
        report = (self.d / self.tl.REPORT_NAME).read_text(encoding="utf-8")
        self.assertIn("| short_factual | 10 | 0 | 0 | 0 (0) | 10 (10) |", report)
        # (c) proposals: invented examples only
        props = (self.d / self.tl.PROPOSALS_NAME).read_text(encoding="utf-8")
        self.assertIn("short_factual: lower to haiku / low", props)
        self.assertIn(self.tl.EXAMPLES["short_factual"][0], props)
        self.assertIn("Verdict:", props)
        self.assert_no_text({**self.written(), "summary": json.dumps(res)})

    def test_signals(self):
        msgs, counts = self.tl.collect(self.d, self.sources, self.now, 21)
        by = {m["task"]: m for m in msgs}
        self.assertEqual(by[self.ids["dark"]]["sig"]["switch"], "down")          # the next message ran on Sonnet
        self.assertTrue(by[self.ids["remember"]]["sig"]["bad"])
        self.assertTrue(by[self.ids["path"]]["sig"]["retry"])                   # the same ask again a minute later
        self.assertFalse(by[self.ids["fact0"]]["sig"]["retry"])                 # similar, but another question
        self.assertEqual(by[self.ids["chat"]]["text_from"], "later_turns")
        self.assertEqual(by[self.ids["dark"]]["used"], "opus")
        self.assertEqual(counts["with_pick"], counts["messages"])


if __name__ == "__main__":
    unittest.main()
