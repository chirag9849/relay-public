"""Tests for learning.py (categories, default policy, outcome store, recommendations).

    python -m unittest tests.test_learning -v

Deterministic: time comes from a fake clock, every database lives in a temporary directory
(never relay/data), and nothing touches the network.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import multiprocessing
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import learning  # noqa: E402
from learning import CATEGORIES, Learning, categorize  # noqa: E402
from tests import CI_SLOW  # noqa: E402

# Seconds per call the two test_fast checks allow. His Windows PC keeps the tight limit; a shared build
# machine (GitHub sets CI=true) and slower macOS / Linux boxes get headroom, since their clock speed varies.
FAST_LIMIT_S = 0.002 if sys.platform == "win32" and not os.environ.get("CI") else 0.01 * CI_SLOW

NOON = _dt.datetime(2026, 11, 27, 12, 0, 0).timestamp()     # local noon, so the date is unambiguous


class Clock:
    def __init__(self, t=NOON):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


# (text, expected category): phrased like a student MBA/finance person who also builds apps
LABELLED = [
    # chat
    ("hey", "chat"), ("hi there", "chat"), ("thanks!", "chat"), ("good morning", "chat"),
    ("how are you", "chat"), ("lol ok", "chat"), ("ok cool thanks", "chat"), ("yo whats up", "chat"),
    # rewrite_edit
    ("rewrite this to sound more professional: hey guys wanted to ask if the meeting got moved", "rewrite_edit"),
    ("can u fix the grammar in this paragraph", "rewrite_edit"),
    ("make this shorter and punchier", "rewrite_edit"),
    ("proofread my linkedin headline pls", "rewrite_edit"),
    ("reword this sentence so its less awkward", "rewrite_edit"),
    # summarise_extract
    ("summarise this article in 5 bullets: The central bank held rates steady on Friday", "summarise_extract"),
    ("tldr of the text below", "summarise_extract"),
    ("pull out all the dates and names from this paragraph", "summarise_extract"),
    ("give me the key takeaways from this email thread", "summarise_extract"),
    ("extract the action items from my meeting notes", "summarise_extract"),
    # translate
    ("translate this to hindi", "translate"),
    ("how do you say where is the station in french", "translate"),
    ("translate into spanish: see you tomorrow", "translate"),
    ("convert this paragraph from german to english", "translate"),
    ("whats the japanese for thank you", "translate"),
    # explain_concept
    ("explain what WACC is like im 5", "explain_concept"),
    ("can you explain what an API is", "explain_concept"),
    ("what does EBITDA mean and why do people use it", "explain_concept"),
    ("eli5 how compound interest works", "explain_concept"),
    ("what is a hash map and how does it work", "explain_concept"),
    # factual_qa
    ("what is the capital of australia", "factual_qa"),
    ("who wrote the great gatsby", "factual_qa"),
    ("how many ml in a cup", "factual_qa"),
    ("when did the berlin wall fall", "factual_qa"),
    ("how tall is mount everest", "factual_qa"),
    # brainstorm
    ("give me 10 name ideas for my budgeting app", "brainstorm"),
    ("brainstorm startup ideas in edtech", "brainstorm"),
    ("need some ideas for a club event for mba freshers", "brainstorm"),
    ("suggest some catchy taglines for my coffee brand", "brainstorm"),
    ("what are some fun things i could build over the weekend", "brainstorm"),
    # writing_long
    ("write a cover letter for a summer internship at goldman", "writing_long"),
    ("draft an email to my professor asking for a deadline extension", "writing_long"),
    ("write a 800 word essay on the impact of AI on jobs", "writing_long"),
    ("write a linkedin post about my internship experience", "writing_long"),
    ("write a blog post about how i learned to code", "writing_long"),
    # simple_code
    ("write a regex to match indian phone numbers", "simple_code"),
    ("python function to reverse a string", "simple_code"),
    ("give me a small script that renames all files in a folder", "simple_code"),
    ("how do i sort a list of dicts by key in python", "simple_code"),
    ("write a sql query to get top 5 customers by revenue", "simple_code"),
    # coding_agentic
    ("build me an app that tracks my expenses with a login page and database", "coding_agentic"),
    ("refactor the whole auth module across the repo", "coding_agentic"),
    ("help me build a fruit ninja clone game for me to play", "coding_agentic"),
    ("make me a habit tracker", "coding_agentic"),
    ("add dark mode to my react project and update all the components", "coding_agentic"),
    ("set up a new next.js project with supabase and deploy it", "coding_agentic"),
    ("implement this feature in my codebase, run the tests and commit", "coding_agentic"),
    # debugging
    ("my code is throwing a keyerror and idk why", "debugging"),
    ("getting this traceback: TypeError: undefined is not a function", "debugging"),
    ("why is my app crashing on startup", "debugging"),
    ("this function returns none instead of the list, fix the bug", "debugging"),
    ("npm run build fails with module not found error", "debugging"),
    # analysis_reasoning
    ("compare option a and option b and tell me which is better, step by step", "analysis_reasoning"),
    ("if a train leaves at 3pm going 60mph and another leaves at 4pm going 80mph when do they meet", "analysis_reasoning"),
    ("solve this probability problem: two dice, what is the chance of a sum of 9", "analysis_reasoning"),
    ("analyse the pros and cons of taking a loan vs using savings", "analysis_reasoning"),
    ("calculate the expected value of this bet and explain the logic", "analysis_reasoning"),
    # research_current
    ("whats the latest news on the rbi rate decision", "research_current"),
    ("current price of bitcoin today", "research_current"),
    ("what happened in the markets this week", "research_current"),
    ("latest iphone release date", "research_current"),
    ("who won the match last night", "research_current"),
    # finance_valuation
    ("build a dcf for tata motors with 5 year projections", "finance_valuation"),
    ("write an investment memo on zomato", "finance_valuation"),
    ("is this stock overvalued? check pe and ev/ebitda", "finance_valuation"),
    ("how should i value a saas startup, use comps", "finance_valuation"),
    ("case comp: how would you price the acquisition of this target", "finance_valuation"),
    # legal_medical
    ("is this non compete clause enforceable in india", "legal_medical"),
    ("i have had a fever and sore throat for 3 days what medicine should i take", "legal_medical"),
    ("can my landlord keep my deposit legally", "legal_medical"),
    ("what are the side effects of taking ibuprofen with alcohol", "legal_medical"),
    ("review this contract clause for liability risks", "legal_medical"),
    # planning_personal
    ("plan my week, i have 3 assignments and a gym routine", "planning_personal"),
    ("make a study schedule for my finals in 2 weeks", "planning_personal"),
    ("help me plan a 4 day trip to goa on a budget", "planning_personal"),
    ("i need a morning routine plan", "planning_personal"),
    ("how should i organise my placement prep timeline", "planning_personal"),
    # file_document
    ("summarise this pdf", "file_document"),
    ("go through the attached excel and tell me the main trends", "file_document"),
    ("read this deck and give me feedback on each slide", "file_document"),
    ("here's the 10-k pdf, summarise the risk factors", "file_document"),
    ("what does the attached docx say about the termination clause", "file_document"),
    # deliverable (27 Nov layer-3 test: decks, assignments and case answers he hands in)
    ("Make a consulting-style deck, 8 slides, on how a quick commerce company can grow in tier-2 cities.",
     "deliverable"),
    ("@\"C:\\path\\to\\Brief.pdf\" Do this assignment. It's a group submission, 1500 words.", "deliverable"),
    ("Help me answer this case question for my strategy class: should a D2C coffee brand open cafes?",
     "deliverable"),
    ("turn my notes into a case comp deck: falling repeat purchase, weak onboarding, no loyalty program",
     "deliverable"),
    # more classes from the layer-3 test
    ("q what does ephemeral mean", "factual_qa"),
    ("How do I take a scrolling screenshot on Windows 11?", "factual_qa"),
    ("Mock interview me for a consulting case, profitability case, one question at a time.", "explain_concept"),
    ("Give me 10 questions a VC would ask in a first-round interview for an analyst role", "brainstorm"),
    ("Decode this JD for me. Associate, Strategy and Investments at a fintech, M&A screening, board decks",
     "analysis_reasoning"),
    ("Should we invest in this startup's Series A? Write me an investment note with risks.", "finance_valuation"),
    ("What's the EV/EBITDA of a company with market cap Rs 5,000 Cr, debt Rs 1,200 Cr, cash Rs 300 Cr and "
     "EBITDA Rs 700 Cr?", "analysis_reasoning"),
    ("Write a short email to my professor asking for a 2-day extension on the assignment.", "writing_long"),
]


class CategorizeTests(unittest.TestCase):
    def test_categories_are_plain_names(self):
        self.assertGreaterEqual(len(CATEGORIES), 16)
        self.assertEqual(len(CATEGORIES), len(set(CATEGORIES)))
        for c in ("chat", "rewrite_edit", "coding_agentic", "finance_valuation", "file_document"):
            self.assertIn(c, CATEGORIES)

    def test_labelled_set_is_big_enough_and_covers_every_category(self):
        self.assertGreaterEqual(len(LABELLED), 60)
        self.assertEqual({c for _, c in LABELLED}, set(CATEGORIES))

    def test_accuracy_on_labelled_examples(self):
        wrong = [(t, want, categorize(t)) for t, want in LABELLED if categorize(t) != want]
        accuracy = 1 - len(wrong) / len(LABELLED)
        if wrong:
            print(f"\ncategorize accuracy {accuracy:.1%} ({len(LABELLED) - len(wrong)}/{len(LABELLED)}); confusion:")
            for t, want, got in wrong:
                print(f"  want {want:18} got {got:18} | {t[:70]}")
        self.assertGreaterEqual(accuracy, 0.85)

    def test_short_greetings_are_chat(self):
        for t in ("hi", "Hello!", "hey there", "thanks", "gm", "ok"):
            self.assertEqual(categorize(t), "chat", t)

    def test_empty_and_odd_input_do_not_crash(self):
        self.assertEqual(categorize(""), "chat")
        self.assertEqual(categorize("   "), "chat")
        self.assertIn(categorize("x" * 50000), CATEGORIES)
        self.assertEqual(categorize(None), "chat")  # type: ignore[arg-type]

    def test_always_returns_a_known_category(self):
        for t, _ in LABELLED:
            self.assertIn(categorize(t), CATEGORIES)

    def test_is_fast(self):
        text = "write a regex to match indian phone numbers and explain it"
        categorize(text)
        t0 = time.perf_counter()
        for _ in range(500):
            categorize(text)
        per_call_ms = (time.perf_counter() - t0) * 1000 / 500
        self.assertLess(per_call_ms, 2.0)

    def test_long_prompt_is_still_fast(self):
        text = ("please summarise this " + "lorem ipsum dolor sit amet " * 400)
        t0 = time.perf_counter()
        categorize(text)
        self.assertLess((time.perf_counter() - t0) * 1000, 25.0 * CI_SLOW)


def make(tmp, config=None, clock=None):
    # Most tests here were written for free mode with the local model in the chain (the first
    # design); they keep testing that path. NewFreeOrderTests covers the current default.
    if config is None:
        config = {"learning": {"free_use_local": True}}
    elif "free_use_local" not in (config.get("learning") or {}):
        config = {**config, "learning": {**(config.get("learning") or {}), "free_use_local": True}}
    return Learning(path=Path(tmp) / "learning.db", clock=clock or Clock(), config=config)


class TempCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = self._td.name

    def mk(self, config=None, clock=None):
        return make(self.tmp, config, clock)

    def add_outcomes(self, lr, category, candidate, verdict, count, judge="claude", mode="free"):
        for _ in range(count):
            tid = lr.log_task("test", category, candidate, mode, "task text")
            lr.update_task(tid, routed_to=candidate)
            lr.record_outcome(tid, judge, verdict, candidate=candidate)


class PolicyTests(TempCase):
    def test_free_defaults(self):
        lr = self.mk()
        for cat in ("rewrite_edit", "summarise_extract", "translate", "chat", "brainstorm", "explain_concept"):
            self.assertEqual(lr.recommend(cat, "free")["target"], "local", cat)
        for cat in ("writing_long", "simple_code", "factual_qa", "research_current", "file_document"):
            self.assertEqual(lr.recommend(cat, "free")["target"], "cloud", cat)
        for cat in ("coding_agentic", "debugging", "analysis_reasoning", "finance_valuation", "legal_medical"):
            self.assertEqual(lr.recommend(cat, "free")["target"], "claude", cat)

    def test_every_category_has_defaults_in_every_mode(self):
        lr = self.mk()
        for cat in CATEGORIES:
            self.assertIn(lr.recommend(cat, "free")["target"], ("local", "cloud", "claude"))
            self.assertIn(lr.recommend(cat, "decider")["target"], ("haiku", "sonnet", "claude"))
            self.assertEqual(lr.recommend(cat, "claude")["target"], "claude")

    def test_decider_defaults(self):
        lr = self.mk()
        for cat in ("chat", "rewrite_edit", "summarise_extract", "translate", "factual_qa", "simple_code",
                    "writing_long"):
            self.assertEqual(lr.recommend(cat, "decider")["target"], "haiku", cat)
        # file_document and finance moved to Sonnet on his 255 labelled claude.ai chats (27 Nov)
        for cat in ("debugging", "coding_agentic", "analysis_reasoning", "research_current",
                    "planning_personal", "explain_concept", "deliverable", "file_document", "finance_valuation"):
            self.assertEqual(lr.recommend(cat, "decider")["target"], "sonnet", cat)
        for cat in ("legal_medical",):
            self.assertEqual(lr.recommend(cat, "decider")["target"], "claude", cat)

    def test_claude_mode_ignores_evidence(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 10)
        self.assertEqual(lr.recommend("rewrite_edit", "claude")["target"], "claude")

    def test_sensitive_free_never_cloud(self):
        lr = self.mk()
        for cat in CATEGORIES:
            self.assertIn(lr.recommend(cat, "free", sensitive=True)["target"], ("local", "claude"), cat)
        self.assertEqual(lr.recommend("writing_long", "free", sensitive=True)["target"], "local")
        self.assertEqual(lr.recommend("debugging", "free", sensitive=True)["target"], "claude")

    def test_sensitive_ignores_cloud_evidence(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "cloud", "same", 12)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "cloud")
        self.assertNotEqual(lr.recommend("writing_long", "free", sensitive=True)["target"], "cloud")

    def test_unknown_category_and_mode_are_safe(self):
        lr = self.mk()
        self.assertEqual(lr.recommend("nonsense", "free")["target"], "claude")
        self.assertEqual(lr.recommend("chat", "weird")["target"], "claude")

    def test_default_reason_is_plain_english(self):
        r = Learning(path=Path(self.tmp) / "x.db", clock=Clock()).recommend("rewrite_edit", "free")
        self.assertTrue(r["reason"].startswith("default"))
        self.assertIn("evidence", r)


class StoreTests(TempCase):
    def test_log_task_stores_excerpt_and_hash_only(self):
        lr = self.mk()
        prompt = "secret " * 200
        tid = lr.log_task("hook", "chat", "local", "free", prompt, session="s1", sensitive=True, shadow=True)
        self.assertIsInstance(tid, int)
        con = sqlite3.connect(Path(self.tmp) / "learning.db")
        row = con.execute("SELECT source, session, category, suggested, mode, sensitive, shadow, "
                          "prompt_excerpt, prompt_hash, ts FROM tasks WHERE id=?", (tid,)).fetchone()
        con.close()
        self.assertEqual(row[:7], ("hook", "s1", "chat", "local", "free", 1, 1))
        self.assertEqual(len(row[7]), 300)
        self.assertEqual(row[8], hashlib.sha256(prompt.encode("utf-8")).hexdigest())
        self.assertEqual(row[9], NOON)
        con = sqlite3.connect(Path(self.tmp) / "learning.db")
        cols = [r[1] for r in con.execute("PRAGMA table_info(tasks)")]
        con.close()
        self.assertEqual(cols, ["id", "ts", "source", "session", "category", "suggested", "routed_to", "model",
                                "mode", "sensitive", "shadow", "prompt_excerpt", "prompt_hash",
                                "effort", "words", "has_attachment"])

    def test_old_store_gets_the_optional_columns_and_keeps_its_rows(self):
        path = Path(self.tmp) / "old" / "learning.db"
        path.parent.mkdir()
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, session TEXT, "
                    "category TEXT, suggested TEXT, routed_to TEXT, model TEXT, mode TEXT, sensitive INTEGER, "
                    "shadow INTEGER, prompt_excerpt TEXT, prompt_hash TEXT)")
        con.execute("INSERT INTO tasks (source, category, prompt_excerpt) VALUES ('hook', 'chat', 'old row')")
        con.commit()
        con.close()
        lr = learning.Learning(path, clock=lambda: NOON)
        learning.Learning(path, clock=lambda: NOON)           # a second start must not fail on the existing columns
        plain = lr.log_task("hook", "chat", "local", "free", "plain")
        sized = lr.log_task("chat-web", "chat", "local", "ask", "", effort="high", words=12, has_attachment=True)
        rows = {r[0]: r[1:] for r in lr._exec("SELECT id, effort, words, has_attachment FROM tasks", fetch=True)}
        self.assertEqual(rows[1], (None, None, None))
        self.assertEqual(rows[plain], (None, 1, None))        # the size of the whole message; effort and attachment stay NULL
        self.assertEqual(rows[sized], ("high", 12, 1))

    def test_words_come_from_the_whole_prompt_and_a_lone_surrogate_does_not_raise(self):
        lr = self.mk()
        tid = lr.log_task("claude-code", "coding", "sonnet", "ask", "word " * 500)
        row = lr._exec("SELECT words, effort, has_attachment, length(prompt_excerpt) FROM tasks WHERE id=?", (tid,), fetch=True)[0]
        self.assertEqual(tuple(row), (500, None, None, 300))
        empty = lr.log_task("claude-code", "chat", "sonnet", "ask", "")
        self.assertIsNone(lr._exec("SELECT words FROM tasks WHERE id=?", (empty,), fetch=True)[0][0])
        bad = lr.log_task("claude-code", "chat", "sonnet", "ask", "a lone " + chr(0xD800) + " half")
        self.assertEqual(lr._exec("SELECT prompt_hash FROM tasks WHERE id=?", (bad,), fetch=True)[0][0],
                         hashlib.sha256("a lone ? half".encode("utf-8")).hexdigest())
        text = "caf" + chr(0xE9) + " ok"
        normal = lr.log_task("claude-code", "chat", "sonnet", "ask", text)
        self.assertEqual(lr._exec("SELECT prompt_hash FROM tasks WHERE id=?", (normal,), fetch=True)[0][0],
                         hashlib.sha256(text.encode("utf-8")).hexdigest())

    def test_outcomes_table_columns(self):
        self.mk()
        con = sqlite3.connect(Path(self.tmp) / "learning.db")
        cols = [r[1] for r in con.execute("PRAGMA table_info(outcomes)")]
        mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        con.close()
        self.assertEqual(cols, ["id", "task_id", "ts", "judge", "verdict", "candidate", "weight", "note"])
        self.assertEqual(mode.lower(), "wal")

    def test_update_task(self):
        lr = self.mk()
        tid = lr.log_task("hook", "chat", "local", "free", "hi")
        lr.update_task(tid, routed_to="cloud", model="groq/llama")
        row = [r for r in lr.export_rows() if r["id"] == tid][0]
        self.assertEqual((row["routed_to"], row["model"]), ("cloud", "groq/llama"))
        lr.update_task(tid, model="other")
        row = [r for r in lr.export_rows() if r["id"] == tid][0]
        self.assertEqual((row["routed_to"], row["model"]), ("cloud", "other"))

    def test_last_task_filters(self):
        lr = self.mk()
        self.assertIsNone(lr.last_task())
        a = lr.log_task("hook", "chat", "local", "free", "a", session="s1")
        b = lr.log_task("mcp", "chat", "local", "free", "b", session="s1")
        c = lr.log_task("hook", "chat", "local", "free", "c", session="s2")
        self.assertEqual(lr.last_task(), c)
        self.assertEqual(lr.last_task(session="s1"), b)
        self.assertEqual(lr.last_task(source="hook"), c)
        self.assertEqual(lr.last_task(session="s1", source="hook"), a)
        self.assertIsNone(lr.last_task(session="nope"))

    def test_record_outcome_weights_and_validation(self):
        lr = self.mk()
        tid = lr.log_task("hook", "chat", "local", "free", "a")
        lr.record_outcome(tid, "user", "same", candidate="local", note="fine")
        lr.record_outcome(tid, "claude", "same", candidate="local")
        lr.record_outcome(tid, "eval", "good", candidate="local")
        lr.record_outcome(tid, "openwebui", "bad", candidate="local")
        rows = lr.export_rows()[0]["outcomes"]
        self.assertEqual([o["weight"] for o in rows], [2, 1, 1, 1])
        self.assertEqual(rows[0]["note"], "fine")
        with self.assertRaises(ValueError):
            lr.record_outcome(tid, "user", "banana")
        with self.assertRaises(ValueError):
            lr.record_outcome(tid, "robot", "same")
        with self.assertRaises(ValueError):
            lr.record_outcome(99999, "user", "same")

    def test_export_rows_shape(self):
        lr = self.mk()
        tid = lr.log_task("hook", "translate", "local", "free", "translate hi", session="s")
        lr.record_outcome(tid, "user", "good", candidate="local")
        rows = lr.export_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["category"], "translate")
        self.assertEqual(rows[0]["outcomes"][0]["verdict"], "good")
        self.assertEqual(rows[0]["prompt_excerpt"], "translate hi")

    def test_two_instances_share_one_file(self):
        a, b = self.mk(), self.mk()
        tid = a.log_task("hook", "chat", "local", "free", "hi")
        self.assertEqual(b.last_task(), tid)

    def test_concurrent_writes_from_threads(self):
        import threading
        lr = self.mk()
        errors = []

        def work():
            try:
                one = self.mk()
                for _ in range(15):
                    t = one.log_task("hook", "chat", "local", "free", "hi")
                    one.record_outcome(t, "claude", "same", candidate="local")
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=work) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(lr.export_rows()), 90)


def _proc_worker(path, n):
    lr = Learning(path=Path(path), clock=time.time)
    for _ in range(n):
        t = lr.log_task("proc", "chat", "local", "free", "hi")
        lr.record_outcome(t, "claude", "same", candidate="local")


class MultiProcessTests(TempCase):
    def test_concurrent_writes_from_processes(self):
        path = Path(self.tmp) / "learning.db"
        Learning(path=path)
        procs = [multiprocessing.Process(target=_proc_worker, args=(str(path), 10)) for _ in range(3)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(60)
            self.assertEqual(p.exitcode, 0)
        self.assertEqual(len(Learning(path=path).export_rows()), 30)


class VerdictMathTests(TempCase):
    def ev(self, lr, cat="rewrite_edit", cand="local"):
        return lr.recommend(cat, "free")["evidence"].get(cand, {"n": 0, "pass": 0})

    def test_same_and_free_better_pass_claude_better_and_both_bad_fail(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 1)
        self.add_outcomes(lr, "rewrite_edit", "local", "free_better", 1)
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 1)
        self.add_outcomes(lr, "rewrite_edit", "local", "both_bad", 1)
        e = self.ev(lr)
        self.assertEqual((e["n"], e["pass"]), (4, 2))

    def test_ratings(self):
        lr = self.mk()
        for v in ("best", "good"):
            self.add_outcomes(lr, "rewrite_edit", "local", v, 1)
        self.add_outcomes(lr, "rewrite_edit", "local", "ok", 2)
        for v in ("bad", "worst"):
            self.add_outcomes(lr, "rewrite_edit", "local", v, 1)
        e = self.ev(lr)
        self.assertEqual((e["n"], e["pass"]), (6, 3))     # 2 + 2*0.5 + 0

    def test_user_weighs_double(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 1, judge="user")
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 1, judge="eval")
        e = self.ev(lr)
        self.assertEqual((e["n"], e["pass"]), (3, 2))

    def test_candidate_falls_back_to_routed_to(self):
        lr = self.mk()
        tid = lr.log_task("hook", "rewrite_edit", "local", "free", "x")
        lr.update_task(tid, routed_to="cloud")
        lr.record_outcome(tid, "claude", "same")
        self.assertEqual(self.ev(lr, cand="cloud")["n"], 1)
        self.assertEqual(self.ev(lr, cand="local")["n"], 0)

    def test_claude_answers_are_not_counted_as_free_evidence(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "claude", "good", 10)
        self.assertEqual(self.ev(lr)["n"], 0)

    def test_not_delegable_fails_every_free_candidate(self):
        lr = self.mk()
        tid = lr.log_task("hook", "rewrite_edit", "local", "free", "x")
        lr.record_outcome(tid, "claude", "not_delegable")
        for cand in ("local", "cloud"):
            e = self.ev(lr, cand=cand)
            self.assertEqual((e["n"], e["pass"]), (1, 0), cand)
        d = lr.recommend("rewrite_edit", "decider")["evidence"]
        self.assertEqual((d["haiku"]["n"], d["sonnet"]["n"]), (1, 1))

    def test_other_categories_are_separate(self):
        lr = self.mk()
        self.add_outcomes(lr, "translate", "local", "same", 10)
        self.assertEqual(self.ev(lr)["n"], 0)


class RecommendTests(TempCase):
    def test_promotes_cheapest_passing_candidate(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "local", "same", 9)
        self.add_outcomes(lr, "writing_long", "local", "claude_better", 1)
        r = lr.recommend("writing_long", "free")
        self.assertEqual(r["target"], "local")
        self.assertIn("learned", r["reason"])
        self.assertIn("local", r["reason"])
        self.assertIn("9 of 10", r["reason"])
        self.assertIn("writing long", r["reason"])

    def test_promotes_claude_default_when_cheaper_passes(self):
        lr = self.mk()
        self.add_outcomes(lr, "debugging", "cloud", "same", 5)
        self.assertEqual(lr.recommend("debugging", "free")["target"], "cloud")

    def test_needs_minimum_evidence(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "local", "same", 4)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "cloud")
        self.add_outcomes(lr, "writing_long", "local", "same", 1)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "local")

    def test_user_judgements_count_double_toward_minimum(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "local", "same", 3, judge="user")    # weight 6
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "local")

    def test_pass_rate_threshold_is_inclusive(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "local", "same", 8)
        self.add_outcomes(lr, "writing_long", "local", "claude_better", 2)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "local")        # 0.8
        self.add_outcomes(lr, "writing_long", "local", "claude_better", 1)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "cloud")        # 8/11

    def test_steps_up_when_default_fails(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 2)
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 4)
        r = lr.recommend("rewrite_edit", "free")
        self.assertEqual(r["target"], "cloud")
        self.assertIn("2 of 6", r["reason"])

    def test_step_up_from_cloud_goes_to_haiku(self):
        # Free mode falls back to the cheaper Claude models before the selected one.
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "cloud", "claude_better", 5)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "haiku")

    def test_default_between_fail_and_pass_rate_stays(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 3)
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 2)    # 0.6
        self.assertEqual(lr.recommend("rewrite_edit", "free")["target"], "local")

    def test_sensitive_step_up_skips_cloud(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 6)
        self.assertEqual(lr.recommend("rewrite_edit", "free", sensitive=True)["target"], "haiku")
        self.assertEqual(lr.recommend("rewrite_edit", "free")["target"], "cloud")

    def test_decider_order(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "haiku", "same", 6, mode="decider")
        self.assertEqual(lr.recommend("writing_long", "decider")["target"], "haiku")
        lr2 = make(Path(self.tmp) / "b")
        self.add_outcomes(lr2, "chat", "haiku", "claude_better", 5, mode="decider")
        self.assertEqual(lr2.recommend("chat", "decider")["target"], "sonnet")

    def test_free_evidence_does_not_leak_into_decider(self):
        lr = self.mk()
        self.add_outcomes(lr, "planning_personal", "local", "same", 10)
        self.assertEqual(lr.recommend("planning_personal", "decider")["target"], "sonnet")

    def test_thresholds_come_from_config(self):
        lr = self.mk(config={"learning": {"min_evidence": 2, "pass_rate": 0.5, "fail_rate": 0.3}})
        self.add_outcomes(lr, "writing_long", "local", "same", 1)
        self.add_outcomes(lr, "writing_long", "local", "claude_better", 1)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "local")

    def test_default_thresholds(self):
        lr = self.mk(config={})
        self.assertEqual((lr.min_evidence, lr.pass_rate, lr.fail_rate), (5, 0.8, 0.6))


class NeedsContextTests(unittest.TestCase):
    def test_followups_need_context(self):
        for t in ("done", "still not working", "yes do it", "check again", "ok now what", "that didn't work",
                  "Can you also make it so it works on my locked phone?"):
            self.assertTrue(learning.needs_context(t, False), t)

    def test_pc_actions_and_paths_need_context_even_first_in_session(self):
        for t in ("install Handy on my PC and set it up", r"open C:\path\to\notes.txt and move it to C:\path\to\x",
                  "fix my Jarvis app, it keeps crashing", "Traceback (most recent call last):\n  File x.py, line 3"):
            self.assertTrue(learning.needs_context(t, True), t)

    def test_self_contained_first_message_does_not(self):
        for t in ("explain what EBITDA is and why investors look at EV/EBITDA, simple words",
                  "translate to hindi: Thank you for your time today.",
                  "write a python function that returns the max profit from a list of stock prices",
                  "summarise in 4 bullets: The Reserve Bank kept the repo rate unchanged at 5.5% for the third meeting"):
            self.assertFalse(learning.needs_context(t, True), t)

    def test_empty_and_non_string(self):
        self.assertFalse(learning.needs_context("", True))
        self.assertFalse(learning.needs_context(None, False))

    def test_fast(self):
        t0 = time.perf_counter()
        for _ in range(200):
            learning.needs_context("Can you fix the notification delay? " * 20, False)
        self.assertLess((time.perf_counter() - t0) / 200, FAST_LIMIT_S)


class CategorizeRealStyleTests(unittest.TestCase):
    def test_app_building_with_stock_words_is_coding(self):
        self.assertEqual(categorize("build me a dashboard agent that tracks my stock portfolio and the latest news"),
                         "coding_agentic")

    def test_its_not_working_is_debugging(self):
        self.assertEqual(categorize("the scroll thing is not working again, it keeps missing scrolls"), "debugging")

    def test_install_setup_is_agentic(self):
        self.assertEqual(categorize("I downloaded Automate. Now install it and set up the hook on my PC"),
                         "coding_agentic")

    def test_google_research(self):
        self.assertEqual(categorize("can you google the cheapest lens and give me the link to buy"), "research_current")

    def test_fast(self):
        text = "Can you make sure the notification app is not working with my dashboard? " * 15
        best = float("inf")
        for _ in range(200):        # the best single call, so a busy machine does not count (a mean read 0.0027 s)
            t0 = time.perf_counter()
            categorize(text)
            best = min(best, time.perf_counter() - t0)
        self.assertLess(best, FAST_LIMIT_S)


class NeedsContextRecommendTests(TempCase):
    def test_old_signature_unchanged(self):
        self.assertEqual(self.mk().recommend("chat", "free")["target"], "local")

    def test_free_mode_needs_context_goes_to_claude(self):
        r = self.mk().recommend("chat", "free", needs_context=True)
        self.assertEqual(r["target"], "claude")
        self.assertEqual(r["reason"], "needs this chat's context or your PC")

    def test_decider_mode_ignores_needs_context(self):
        self.assertEqual(self.mk().recommend("chat", "decider", needs_context=True)["target"], "haiku")
        self.assertEqual(self.mk().recommend("debugging", "decider", needs_context=True)["target"], "sonnet")

    def test_learned_evidence_overrides(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "local", "same", 9)
        r = lr.recommend("writing_long", "free", needs_context=True)
        self.assertEqual(r["target"], "local")
        self.assertIn("learned", r["reason"])

    def test_claude_mode_still_claude(self):
        self.assertEqual(self.mk().recommend("chat", "claude", needs_context=True)["target"], "claude")


class ShadowTests(TempCase):
    def test_off_by_default(self):
        self.assertFalse(self.mk().shadow_active())
        self.assertFalse(self.mk(config={"learning": {}}).shadow_active())

    def test_until_date(self):
        clock = Clock()
        lr = self.mk(config={"learning": {"shadow_until": "2026-11-30"}}, clock=clock)
        self.assertTrue(lr.shadow_active())
        clock.t = _dt.datetime(2026, 11, 30, 23, 0).timestamp()
        self.assertTrue(lr.shadow_active())                         # today counts
        clock.t = _dt.datetime(2026, 12, 1, 0, 30).timestamp()
        self.assertFalse(lr.shadow_active())

    def test_explicit_flags(self):
        self.assertTrue(self.mk(config={"learning": {"shadow": True}}).shadow_active())
        # rule 236: learning is closed for everyone, so a fresh install's first week never pays for two answers
        self.assertFalse(self.mk(config={"learning": {"shadow_until": "2099-01-01", "closed": True}}).shadow_active())
        self.assertFalse(self.mk(config={"learning": {"shadow": False, "shadow_until": "2099-01-01"}}).shadow_active())

    def test_bad_date_is_off(self):
        self.assertFalse(self.mk(config={"learning": {"shadow_until": "soon"}}).shadow_active())


class ReportTests(TempCase):
    def test_empty_report(self):
        lr = self.mk()
        rep = lr.report()
        self.assertEqual(rep["totals"]["tasks"], 0)
        self.assertEqual(rep["by_judge"], {})
        self.assertIn("No tasks", lr.report_text())

    def test_report_numbers(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 9)
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 1, judge="user")
        lr.log_task("hook", "translate", "local", "free", "translate hi")
        rep = lr.report()
        self.assertEqual(rep["totals"]["tasks"], 11)
        self.assertEqual(rep["totals"]["outcomes"], 10)
        self.assertEqual(rep["by_judge"], {"claude": 9, "user": 1})
        cat = rep["categories"]["rewrite_edit"]
        self.assertEqual((cat["tasks"], cat["judged"]), (10, 10))
        self.assertAlmostEqual(cat["candidates"]["local"]["pass_rate"], 9 / 11, places=3)
        self.assertEqual(cat["recommendation"], "local")      # 9 of 11 weighted = 0.82, passes
        self.assertEqual(rep["categories"]["translate"]["tasks"], 1)
        self.assertEqual(rep["categories"]["translate"]["judged"], 0)

    def test_report_text(self):
        lr = self.mk()
        self.add_outcomes(lr, "rewrite_edit", "local", "same", 9)
        self.add_outcomes(lr, "rewrite_edit", "local", "claude_better", 1)
        text = lr.report_text()
        self.assertIn("rewrite", text)
        self.assertIn("local", text)
        self.assertNotIn(chr(0x2014), text)
        self.assertNotIn(chr(0x2013), text)


if __name__ == "__main__":
    unittest.main()


class NewFreeOrderTests(TempCase):
    """Design decision: free mode = free cloud, then Haiku, then Sonnet, then Claude."""

    def mk(self, config=None, clock=None):
        return Learning(path=Path(self.tmp) / "new.db", clock=clock or Clock(),
                        config=config or {"learning": {"free_use_local": False}})

    def test_defaults_never_local(self):
        lr = self.mk()
        for cat in CATEGORIES:
            self.assertIn(lr.recommend(cat, "free")["target"], ("cloud", "haiku", "sonnet", "claude"), cat)
            self.assertIn(lr.recommend(cat, "free", sensitive=True)["target"], ("haiku", "sonnet", "claude"), cat)

    def test_defaults_from_the_test(self):
        lr = self.mk()
        self.assertEqual(lr.recommend("simple_code", "free")["target"], "cloud")
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "haiku")
        self.assertEqual(lr.recommend("explain_concept", "free")["target"], "sonnet")
        self.assertEqual(lr.recommend("finance_valuation", "free")["target"], "claude")
        self.assertEqual(lr.recommend("simple_code", "free", sensitive=True)["target"], "haiku")

    def test_cloud_failing_steps_up_to_haiku(self):
        lr = self.mk()
        self.add_outcomes(lr, "simple_code", "cloud", "claude_better", 5)
        self.assertEqual(lr.recommend("simple_code", "free")["target"], "haiku")

    def test_cloud_proving_itself_takes_over(self):
        lr = self.mk()
        self.add_outcomes(lr, "writing_long", "cloud", "same", 6)
        self.assertEqual(lr.recommend("writing_long", "free")["target"], "cloud")

    def test_default_config_has_no_local(self):
        lr = Learning(path=Path(self.tmp) / "plain.db", clock=Clock(), config={})
        self.assertNotEqual(lr.recommend("chat", "free")["target"], "local")


class ConfidenceAndEffortTests(unittest.TestCase):
    """Rule 47: confidence per Claude model and the effort Relay picks."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="relay-conf-")
        self.lr = make(Path(self.tmp))

    def test_prior_follows_the_kind_of_task(self):
        quick = self.lr.confidence("factual_qa")
        hard = self.lr.confidence("legal_medical")
        self.assertGreaterEqual(quick["haiku"]["conf"], 0.85)
        self.assertLess(hard["haiku"]["conf"], 0.6)
        self.assertGreater(hard["opus"]["conf"], hard["sonnet"]["conf"])
        self.assertEqual(quick["opus"]["checks"], 0)

    def test_evidence_moves_confidence(self):
        for i in range(6):
            t = self.lr.log_task("claude-code", "explain_concept", "sonnet", "ask", f"explain thing {i}")
            self.lr.record_outcome(t, "eval", "same", candidate="haiku")
        c = self.lr.confidence("explain_concept")
        self.assertEqual(c["haiku"]["conf"], 0.75)          # from 0.65: (16 * 0.65 + 6) / 22
        self.assertEqual(c["haiku"]["checks"], 6.0)

    def test_declines_lower_confidence(self):
        for i in range(3):
            t = self.lr.log_task("claude-code", "translate", "haiku", "ask", f"translate {i}")
            self.lr.record_outcome(t, "user", "declined", candidate="haiku")
        self.assertEqual(self.lr.confidence("translate")["haiku"]["conf"], 0.65)     # from 0.90: 14.4 / 22

    def _fail(self, category, model, judge="auto", verdict="claude_better"):
        t = self.lr.log_task("claude-code", category, model, "ask", f"{category} {model}")
        self.lr.record_outcome(t, judge, verdict, candidate=model)

    def test_one_failed_check_never_flips_a_pick(self):
        """28 Nov: one failed check took Sonnet from 93% to 74% (83% for a half-weight review), under the 85% line."""
        from learning import CATEGORIES
        before = {c: self.lr.confidence(c) for c in CATEGORIES}
        tried = 0
        for model in ("haiku", "sonnet"):
            for cat in CATEGORIES:
                if before[cat][model]["conf"] < 0.85:
                    continue
                self._fail(cat, model)                      # one machine judge check, full weight
                self.assertGreaterEqual(self.lr.confidence(cat)[model]["conf"], 0.85, (cat, model))
                tried += 1
        self.assertGreater(tried, 20)

    def test_two_failed_checks_flip_a_pick(self):
        # Sonnet on a light kind starts at 96%, so there it takes three
        for cat, model, fails in (("debugging", "sonnet", 2), ("translate", "haiku", 2), ("translate", "sonnet", 3)):
            for _ in range(fails):
                self._fail(cat, model)
            self.assertLess(self.lr.confidence(cat)[model]["conf"], 0.85, (cat, model))

    def test_long_requests_are_harder_for_small_models(self):
        short = self.lr.confidence("writing_long", 50)["haiku"]["conf"]
        long_ = self.lr.confidence("writing_long", 400)["haiku"]["conf"]
        self.assertAlmostEqual(short - long_, 0.10, places=2)

    def test_effort_levels(self):
        from learning import effort_for
        self.assertEqual(effort_for("haiku", "translate", "hi"), "low")
        self.assertEqual(effort_for("sonnet", "explain_concept", "explain x"), "medium")
        self.assertEqual(effort_for("sonnet", "coding_agentic", "build an app"), "medium")    # short follow-up
        self.assertEqual(effort_for("sonnet", "coding_agentic", "build an app " * 25), "high")  # long request
        self.assertEqual(effort_for("sonnet", "debugging", "still not fixed, check again"), "high")  # stuck
        self.assertEqual(effort_for("opus", "finance_valuation", "value this company"), "high")
        self.assertEqual(effort_for("opus", "finance_valuation", "value this company " * 25), "xhigh")
        self.assertEqual(effort_for("opus", "finance_valuation", "think carefully: value this " * 30), "xhigh")  # capped
        self.assertEqual(effort_for("haiku", "debugging", "think carefully " * 200), "high")       # Haiku cap
        self.assertEqual(effort_for("opus", "factual_qa", "capital of France?"), "medium")


class HistoryPolicyTests(unittest.TestCase):
    """Rule 48: signals tuned on his 405 labelled history prompts."""

    def test_stuck_messages(self):
        from learning import looks_stuck
        for t in ("still not fixed", "Didn't fix it.", "It's bugged out. It's not working. Check.",
                  "you have again made it so that it only shows three", "this is so bad, what are you doing?",
                  "Find a better solution. I really don't like this method.", "still havent fixed spotify",
                  "It's getting several commands wrong."):
            self.assertTrue(looks_stuck(t), t)
        for t in ("Build the demo", "Yes, run them", "add a dark mode toggle", "how do I take a screenshot?",
                  "translate into hindi: good morning"):
            self.assertFalse(looks_stuck(t), t)

    def test_big_requests(self):
        from learning import looks_big
        self.assertTrue(looks_big("build " * 160, "coding_agentic"))
        self.assertFalse(looks_big("build " * 100, "coding_agentic"))
        self.assertFalse(looks_big("hello " * 200, "chat"))


class LeanEffortTests(unittest.TestCase):
    def test_lean_answers_think_first(self):
        from learning import effort_for
        self.assertEqual(effort_for("haiku", "translate", "hi", lean=True), "medium")
        self.assertEqual(effort_for("haiku", "simple_code", "regex for emails", lean=True), "high")
        self.assertEqual(effort_for("sonnet", "analysis_reasoning", "EV/EBITDA of", lean=True), "high")
        self.assertEqual(effort_for("haiku", "translate", "hi"), "low")   # full turns unchanged


class ChatHistoryRuleTests(unittest.TestCase):
    """Rules from his 255 labelled claude.ai chats (27 Nov)."""

    def test_skill_commands_are_full_work(self):
        from learning import categorize
        self.assertEqual(categorize('/street-read-fast @"ET Mumbai.pdf"'), "deliverable")
        self.assertEqual(categorize("/humanizer make this exactly as instructed"), "deliverable")
        self.assertNotEqual(categorize("the file is at C:/path/to/relay"), "deliverable")

    def test_interview_practice(self):
        from learning import categorize
        for t in ("take a technical interview", "lets do a technical interview /bullpen-mock-interview",
                  "run a resume based interview"):
            self.assertEqual(categorize(t), "explain_concept", t)

    def test_high_stakes(self):
        from learning import looks_high_stakes
        for t in ("write a cover letter for this job", "This is a case competition that I want to win",
                  "Write me an investment note on this Series A", "check my DCF for mistakes",
                  'compare @"a.pdf" @"b.xlsx" @"c.docx"'):
            self.assertTrue(looks_high_stakes(t), t)
        for t in ('answer these @"1.png" @"2.png" @"3.png"', "Valuing Dominion Company stock with multiples",
                  "translate into hindi: good morning"):
            self.assertFalse(looks_high_stakes(t), t)

    def test_stakes_lower_small_model_confidence(self):
        lr = make(Path(tempfile.mkdtemp(prefix="relay-stakes-")))
        calm = lr.confidence("writing_long")
        tense = lr.confidence("writing_long", stakes=True)
        self.assertAlmostEqual(calm["haiku"]["conf"] - tense["haiku"]["conf"], 0.30, places=2)
        self.assertAlmostEqual(calm["sonnet"]["conf"] - tense["sonnet"]["conf"], 0.15, places=2)
        self.assertEqual(calm["opus"]["conf"], tense["opus"]["conf"])
