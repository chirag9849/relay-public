"""Free chat (owner's options 1, 2, 3 and 5, 14 Dec 2026): follow-ups in the Free answer panel, Continue in Claude, each
follow-up judged again, and the Relay Free Chat side panel page.

- The pure logic in ext/logic.js (thread limits, the Continue in Claude text, the stored threads), run with node.
- The server side with fake providers: a follow-up carries its thread, a follow-up the brain keeps for Claude and a
  private earlier turn never reach a provider.
- The side panel page (ext/freechat.html) in Chromium with a fake chrome API, when node has Playwright.
Made-up text only; no network, no real keys (tests/__init__.py removes every *_API_KEY).
Run from relay/:  python -m unittest tests.test_free_chat -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_answer  # noqa: E402
import relay as relay_core  # noqa: E402
from tests.test_free_brain import NOW, brain_cfg  # noqa: E402

EXT = ROOT / "ext"
NODE = shutil.which("node")
NODE_PATH = os.environ.get("NODE_PATH") or "/opt/node-tools/node_modules"
DAY_MS = 86_400_000


def turn(role, text, **kw):
    return {"role": role, "text": text, **kw}


@unittest.skipUnless(NODE, "node is not installed")
class ThreadLogicTest(unittest.TestCase):
    def node(self, expr):
        js = f"const L=require({json.dumps(str(EXT / 'logic.js'))});console.log(JSON.stringify({expr}))"
        # the script goes on stdin, not the command line: Windows refuses a command line over 32,767 characters
        out = subprocess.run([NODE, "-"], input=js, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def call(self, fn, *args):
        return self.node(f"L.{fn}(" + ",".join(json.dumps(a) for a in args) + ")")

    def test_prior_turns_are_the_newest_six_within_16000_chars(self):
        turns = [turn("user" if i % 2 == 0 else "assistant", f"turn {i}") for i in range(10)]
        p = self.call("threadPrior", turns)
        self.assertEqual([t["text"] for t in p["turns"]], [f"turn {i}" for i in range(4, 10)])
        self.assertEqual(p["dropped"], 4)
        self.assertIn("only the last 6 messages", self.call("priorNote", p))
        short = self.call("threadPrior", turns[:3])
        self.assertEqual((len(short["turns"]), short["dropped"]), (3, 0))
        self.assertEqual(self.call("priorNote", short), "")
        big = [turn("user", "a" * 9000), turn("assistant", "b" * 9000)]
        p = self.call("threadPrior", big)
        self.assertEqual([t["text"][0] for t in p["turns"]], ["b"])     # with the "role: " prefix 16,000 is passed
        self.assertEqual(self.call("threadPrior", [turn("user", "c" * 17000)])["turns"], [])
        self.assertIn("too long", self.call("priorNote", self.call("threadPrior", [turn("user", "c" * 17000)])))

    def test_refused_questions_and_junk_never_go_as_earlier_turns(self):
        turns = [turn("user", "first"), turn("assistant", "answer"), turn("user", "secret one", refused="Private."),
                 {"role": "system", "text": "x"}, "junk", turn("user", "   ")]
        p = self.call("threadPrior", turns)
        self.assertEqual([t["text"] for t in p["turns"]], ["first", "answer"])
        self.assertEqual(set(p["turns"][0]), {"role", "text"})

    def test_continue_text_one_answer(self):
        got = self.call("continueText", [turn("user", "Rewrite this: send the report"),
                                         turn("assistant", "Please send the report.", by="Groq")])
        self.assertEqual(got, "Rewrite this: send the report\n\nHere is a draft I already have (from a free model):\n"
                              "Please send the report.\n\n")

    def test_continue_text_thread_and_a_follow_up_left_for_claude(self):
        turns = [turn("user", "Rewrite this: send the report"), turn("assistant", "Please send the\nreport."),
                 turn("user", "make it shorter"), turn("assistant", "Send the report, please."),
                 turn("user", "should I fire this vendor", refused="It asks for a judgement.")]
        got = self.call("continueText", turns)
        self.assertEqual(got, "Rewrite this: send the report\n\nHere is a draft I already have (from a free model), "
                              "with my follow-ups:\nFree model: Please send the report.\nMe: make it shorter\n"
                              "Free model (latest):\nSend the report, please.\n\nshould I fire this vendor")
        self.assertNotIn("\r", got)

    def test_continue_text_with_no_answer_and_the_cap(self):
        self.assertEqual(self.call("continueText", [turn("user", "my question", refused="Private.")]), "my question\n\n")
        self.assertEqual(self.call("continueText", []), "")
        self.assertEqual(self.call("continueText", [turn("assistant", "orphan")]), "")
        long = [turn("user", "q" * 20000), turn("assistant", "a" * 20000), turn("user", "f" * 20000),
                turn("assistant", "z" * 20000)]
        got = self.call("continueText", long)
        self.assertLessEqual(len(got), self.node("L.CONTINUE_MAX"))
        self.assertTrue(got.startswith("q" * 15997 + "...\n\n"))   # his question is cut at 16,000
        self.assertIn("Me: " + "f" * 497 + "...\n", got)    # earlier turns are cut short; the latest stays whole

    def test_stored_threads_newest_twenty_for_thirty_days(self):
        now = 1_900_000_000_000
        threads = [{"id": f"t{i:05d}", "created": now - i * 3_600_000, "updated": now - i * 3_600_000,
                    "turns": [turn("user", f"question {i}")]} for i in range(25)]
        threads.append({"id": "old000", "updated": now - 31 * DAY_MS, "turns": [turn("user", "old")]})
        threads.append({"id": "BAD ID", "updated": now, "turns": [turn("user", "bad")]})
        threads.append({"id": "empty0", "updated": now, "turns": []})
        got = self.call("chatClean", {"threads": threads, "current": "t00003"}, now)
        self.assertEqual(len(got["threads"]), 20)
        self.assertEqual(got["threads"][0]["id"], "t00000")
        self.assertNotIn("old000", [t["id"] for t in got["threads"]])
        self.assertEqual(got["current"], "t00003")
        self.assertEqual(got["threads"][0]["title"], "question 0")
        gone = self.call("chatClean", {"threads": threads, "current": "t00024"}, now)
        self.assertIsNone(gone["current"])
        self.assertEqual(self.call("chatClean", "junk", now), {"threads": [], "current": None})

    def test_put_keeps_one_copy_newest_first_and_never_a_temporary_chat(self):
        now = 1_900_000_000_000
        s = self.call("chatPut", None, {"id": "aaaaaa", "turns": [turn("user", "one")]}, now)
        s = self.call("chatPut", s, {"id": "bbbbbb", "turns": [turn("user", "two")]}, now + 1)
        s = self.call("chatPut", s, {"id": "aaaaaa", "turns": [turn("user", "one"), turn("assistant", "1")]}, now + 2)
        self.assertEqual([t["id"] for t in s["threads"]], ["aaaaaa", "bbbbbb"])
        self.assertEqual((s["current"], len(s["threads"][0]["turns"])), ("aaaaaa", 2))
        same = self.call("chatPut", s, {"id": "cccccc", "temp": True, "turns": [turn("user", "temporary chat")]}, now + 3)
        self.assertEqual(same, s)
        self.assertNotIn("temporary chat", json.dumps(same))
        many = None
        for i in range(25):
            many = self.call("chatPut", many, {"id": f"n{i:05d}", "turns": [turn("user", str(i))]}, now + i)
        self.assertEqual(len(many["threads"]), 20)
        self.assertEqual(many["threads"][0]["id"], "n00024")

    def test_reply_names_the_model(self):
        ok = self.node("L.freeReply({ok:true,data:{ok:true,answer:'Done.',provider:'Groq',model:'llama-3.3-70b',id:3}})")
        self.assertEqual((ok["by"], ok["model"]), ("Groq", "llama-3.3-70b"))
        no = self.node("L.freeReply({ok:true,data:{ok:false,code:'judgement',reason:'Claude should answer it.'}})")
        self.assertEqual((no["ok"], no["text"]), (False, "Claude should answer it."))


class RecordingCaller:
    """A fake provider that keeps every message it was given; never touches the network."""

    def __init__(self):
        self.calls = []

    def __call__(self, prov, model, key, messages, max_tokens, timeout, url=None):
        self.calls.append([dict(m) for m in messages])
        return {"text": "Send the report, please.", "finish": "stop", "in_tokens": 40, "out_tokens": 12}


class FollowUpServerTest(unittest.TestCase):
    """His copy with the brain on: every follow-up from the panel or the side panel is judged again with its thread."""

    def setUp(self):
        p = mock.patch("offload_plan.owners_copy", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(free_answer, "_allowed", lambda config_on: config_on)
        p.start()
        self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.cfg = brain_cfg()
        self.caller = RecordingCaller()
        self.fa = free_answer.Answerer(lambda: self.cfg, self.dir, key_lookup=lambda env: "k-" + env,
                                       usage=relay_core.Usage(self.dir / "usage.db"), caller=self.caller,
                                       clock=lambda: NOW, owners_privacy="loose")

    def ask(self, text, prior):
        return self.fa.answer({"op": "answer", "text": text, "pasted": "", "first": False, "chat_tokens": 0,
                               "attachments": 0, "surface": "extension", "thread": True, "prior_turns": prior})

    def thread(self, n):
        out = []
        for i in range(n):
            out.append(turn("user", f"Rewrite note {i}: please send the report by tomorrow")
                       if i % 2 == 0 else turn("assistant", f"Draft {i}: could you send the report by tomorrow?"))
        return out

    def test_a_follow_up_carries_its_thread_to_the_free_model(self):
        got = self.ask("make it shorter", self.thread(2))
        self.assertTrue(got["ok"], got)
        sent = json.dumps(self.caller.calls[0])
        self.assertIn("Rewrite note 0", sent)
        self.assertIn("Draft 1", sent)
        self.assertIn("make it shorter", sent)

    def test_only_the_newest_six_turns_reach_the_free_model(self):
        got = self.ask("make it shorter", self.thread(10))
        self.assertTrue(got["ok"], got)
        sent = json.dumps(self.caller.calls[0])
        for i in range(4, 10):
            self.assertIn(f" {i}: ", sent)
        for i in range(4):
            self.assertNotIn(f" {i}: ", sent)

    def test_a_follow_up_judged_for_claude_never_asks_a_free_model(self):
        got = self.ask("should I fire this vendor", self.thread(2))
        self.assertFalse(got["ok"], got)
        self.assertTrue(got.get("reason"))
        self.assertNotIn(chr(0x2014), got["reason"])   # no long dashes in what he reads
        self.assertEqual(self.caller.calls, [])

    def test_a_private_earlier_turn_is_refused_before_any_call(self):
        prior = [turn("user", "Rewrite this: my password is hunter22abc and the pin is 4821"),
                 turn("assistant", "Here it is, tidied.")]
        got = self.ask("make it shorter", prior)
        self.assertFalse(got["ok"], got)
        self.assertTrue(got.get("reason"))
        self.assertEqual(self.caller.calls, [])

    def test_a_private_follow_up_is_refused_with_its_reason(self):
        got = self.ask("add my card number 4111 1111 1111 1111 to it", self.thread(2))
        self.assertFalse(got["ok"], got)
        self.assertTrue(got.get("reason"))
        self.assertEqual(self.caller.calls, [])

    def test_brain_off_refuses_follow_ups_with_a_reason(self):
        self.cfg["free_brain"]["enabled"] = False
        got = self.ask("make it shorter", self.thread(2))
        self.assertFalse(got["ok"], got)
        self.assertTrue(got.get("reason"))
        self.assertEqual(self.caller.calls, [])


class WorkerAndStaticTest(unittest.TestCase):
    def test_worker_limits_the_thread_and_opens_the_side_panel_on_his_click(self):
        bg = (EXT / "background.js").read_text(encoding="utf-8")
        self.assertIn("THREAD_TURNS_MAX = 6", bg)
        self.assertIn("THREAD_CHARS_MAX = 16000", bg)
        self.assertIn("b.thread === true ? cleanThread(", bg)
        start = bg.index("function handle(")
        head = bg[start:start + 600]
        self.assertIn("free_chat_open", head)            # first, so the click's user gesture is still there
        self.assertIn("chrome.sidePanel.open", bg)
        self.assertIn("chrome.windows.create", bg)       # where the browser has no side panel
        self.assertIn("relay_continue", bg)

    def test_nothing_presses_enter_or_sends(self):
        content = (EXT / "content.js").read_text(encoding="utf-8")
        part = content[content.index("function openFree("):content.index("- Humanize (rule 247)")]   # Humanize presses Send itself, on his click (rule 297)
        for bad in ("innerHTML", "keydown", "dispatchEvent", ".submit(", "click()", "requestSubmit"):
            self.assertNotIn(bad, part)
        page = (EXT / "freechat.js").read_text(encoding="utf-8")
        for bad in ("innerHTML", "insertAdjacentHTML", "dispatchEvent", "fetch(", "XMLHttpRequest", "127.0.0.1"):
            self.assertNotIn(bad, page)
        self.assertNotIn("innerHTML", (EXT / "freechat.html").read_text(encoding="utf-8"))
        # The worker message is taken only from this extension's own worker (no tab sender).
        self.assertIn("sender.id === chrome.runtime.id && !sender.tab", content)

    def test_manifest_and_zip_carry_the_page(self):
        man = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("sidePanel", man["permissions"])
        self.assertEqual(man["side_panel"]["default_path"], "freechat.html")
        was, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # never an ext/__pycache__ (Chromium refuses it)
        sys.path.insert(0, str(EXT))
        try:
            import build_zip  # noqa: PLC0415
        finally:
            sys.path.remove(str(EXT))
            sys.dont_write_bytecode = was
        for name in ("freechat.html", "freechat.js", "freechat.css"):
            self.assertIn(name, build_zip.FILES)
        self.assertFalse((EXT / "__pycache__").exists())


def _playwright_skip() -> str:
    if not NODE:
        return "node is not installed"
    env = dict(os.environ, NODE_PATH=NODE_PATH)
    if subprocess.run([NODE, "-e", "require('playwright')"], env=env, capture_output=True).returncode:
        return "no Playwright for node"
    return ""


@unittest.skipIf(_playwright_skip(), _playwright_skip() or "ok")
class SidePanelPageTest(unittest.TestCase):
    """ext/test/freechat_page.js: the page with stored threads, a follow-up, a follow-up judged for Claude, Send to
    Claude with and without a claude.ai tab, Not good, Copy, New chat, Clear all, and both widths (1920 and 390 px)."""

    def test_page(self):
        env = dict(os.environ, NODE_PATH=NODE_PATH)
        shots = os.environ.get("RELAY_FREECHAT_SHOTS", "")
        out = subprocess.run([NODE, str(EXT / "test" / "freechat_page.js"), str(EXT)] + ([shots] if shots else []),
                             capture_output=True, text=True, timeout=180, env=env)
        lines = [ln for ln in out.stdout.splitlines() if ln.startswith("[")]
        self.assertTrue(lines, out.stdout + out.stderr)
        results = json.loads(lines[-1])
        failed = [f"{r['label']}: {r['detail']}" for r in results if not r["ok"]]
        self.assertEqual(failed, [])
        self.assertGreaterEqual(len(results), 20)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
