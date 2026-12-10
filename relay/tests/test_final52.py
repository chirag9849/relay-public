"""Relay 5.2, the fixes made after the independent check of the join (4 Dec 2026).

  m2. A Fable suggestion on the chip is written to the shown log, so the sent message finds its shown row and the
      pick record says "on the chip", not "computed, never seen". The row keeps the router's own Opus pick: Fable is
      named only in a field of its own and in the record's reason. Only with router_v5.fable_pick true.
  m4. A dislike pressed after a draft was routed: the next /route for the same draft shows Fable, although the
      router's plan for that draft is served from the 5-minute cache (the Fable step is worked out after the cache).

No network, no key: the router is a function given to the test server.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import chat_capture  # noqa: E402
import fable_pick  # noqa: E402
import judge  # noqa: E402
import learning  # noqa: E402
import msg_stats  # noqa: E402
import pick_record  # noqa: E402
import route_hook  # noqa: E402
from tests.test_fable_pick import OFF, ON, OPUS_HIGH, TEXT, picked  # noqa: E402
from tests.test_server_v4 import T0, V4Case  # noqa: E402

HASH = "ab" * 32
JUDGE = {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}
CODE = {"text": TEXT, "current": "opus", "surface": "code", "session": "s1", "first": False, "chat_tokens": 30_000,
        "effort": "high", "attachments": 0}
WEB = {"text": TEXT, "current": "opus", "surface": "extension", "first": False, "chat_tokens": 30_000,
       "effort": "high", "attachments": 0, "chat": HASH}


class Case(V4Case):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.httpd.plan_fn = self.plan
        self.dir = self.httpd.data_dir
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: self.now[0])

    def plan(self, req):
        self.calls.append(dict(req))
        return {"rec": "opus", "options": json.loads(json.dumps(OPUS_HIGH)), "category": "coding_agentic",
                "ask": True, "router": "v5"}

    def set_cfg(self, cfg):
        p = mock.patch.object(self.httpd, "_v3_config", lambda: cfg)
        p.start()
        self.addCleanup(p.stop)
        return cfg

    def code_turn(self):
        """An Opus reply at high in Code chat s1, known to the server as that chat's last turn."""
        t = self.learn.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s1")
        self.post_json("/turn_done", {"session": "s1", "model": "claude-opus-5-5", "effort": "high", "task": t})
        return t

    def dislike(self, task):
        self.post_json("/event", {"event": "dislike", "value": "bad", "model": "opus", "effort": "high",
                                  "surface": "code", "task": task})

    def web_turn(self, bad=True):
        """An Opus reply at high in the web chat HASH, with his own bad mark on it."""
        key = fable_pick._chat_key(dict(WEB), self.dir)
        t = self.learn.log_task("chat-web", "coding_agentic", "opus", "ask", "", session="chat:x")
        fable_pick.note_turn(self.dir, key, "opus", "high", t, surface="web", category="coding_agentic",
                             now=self.now[0] - 60)
        if bad:
            self.assertTrue(fable_pick.note_bad(self.dir, chat=key, now=self.now[0] - 30))
        return t, key

    def route(self, body):
        status, _, plan = self.post_json("/route", body)
        self.assertEqual(status, 200)
        return plan

    def rows(self):
        return judge._shown_rows(self.dir)

    def sent(self, cfg, shown="none", model="fable", prompt=TEXT):
        b = {"surface": "web", "chat": HASH, "turn": "cd" * 32, "prompt": prompt, "reply": "Done, here it is.",
             "context": "User: earlier\n\nClaude: ok", "model": model, "effort": "high", "attachments": [],
             "unread_attachments": False}
        if shown is not None:
            b["shown"] = shown
        got = chat_capture.handle(b, self.dir, cfg, now=self.now[0] + 5, learn=self.learn,
                                  pick_fn=lambda r, c, t: "opus")
        task = self.learn._exec("SELECT max(id) FROM tasks WHERE source='chat-web' AND session LIKE 'chat:%' "
                                "AND session != 'chat:x'", fetch=True)[0][0]
        return got, task


class FableOnTheChipIsShown(Case):
    """m2."""

    def test_a_code_fable_suggestion_writes_a_shown_row_that_keeps_the_opus_pick(self):
        self.set_cfg({**ON, "code_tab": {"chip": True}})
        self.dislike(self.code_turn())
        plan = self.route(CODE)
        self.assertEqual(picked(plan), [("fable", "high")])
        self.assertEqual(plan["rec"], "opus")
        self.assertEqual(plan["fable"]["opus_effort"], "high")
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["pick"], r["effort"], r["fable"], r["surface"]), ("opus", "high", "high", "code"))
        # every reader of the log sees one of the three models, never "fable"
        self.assertEqual(judge.shown_pick(self.dir, TEXT, ("code",), self.now[0]), "opus")
        self.assertEqual(judge.code_pick(self.dir, None, TEXT, self.now[0]), ("opus", "chip"))
        row, how = pick_record.chip_answer(self.dir, TEXT, self.now[0])
        self.assertEqual((row["pick"], how), ("opus", "chip"))
        self.assertIn("Fable (high)", pick_record.fable_why(row))

    def test_the_code_hook_records_it_as_shown_on_the_chip_and_names_fable(self):
        cfg = self.set_cfg({**ON, "code_tab": {"chip": True}})
        self.dislike(self.code_turn())
        self.route(CODE)
        t = self.learn.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s1")
        with mock.patch.object(route_hook, "DATA_DIR", self.dir), \
                mock.patch.object(route_hook, "code_chip_active", lambda c: True):
            route_hook.record_pick(self.learn, t, TEXT, self.now[0] + 2, None, "opus", True, "opus", OPUS_HIGH, cfg)
        rec = pick_record.get(self.learn, t)
        self.assertEqual((rec["pick"], rec["effort"], bool(rec["shown"]), rec["source"]),
                         ("opus", "high", True, "chip"))
        self.assertIn("Fable", rec["why"])
        self.assertEqual(judge.code_pick(self.dir, None, TEXT, self.now[0] + 2, task=t, learn=self.learn),
                         ("opus", "record"))

    def test_a_web_fable_suggestion_is_not_recorded_as_computed(self):
        cfg = self.set_cfg({**ON, **JUDGE})
        self.web_turn()
        plan = self.route(WEB)
        self.assertEqual(picked(plan), [("fable", "high")])
        self.assertEqual([(r["pick"], r.get("fable"), r["surface"]) for r in self.rows()],
                         [("opus", "high", "extension")])
        # both senders say "none" for a pick that is not one of the three models (content.js, DeskHelper.ps1)
        got, task = self.sent(cfg, shown="none")
        self.assertTrue(got.get("ok"), got)            # a Fable reply is counted, never stored for the judge
        rec = pick_record.get(self.learn, task)
        self.assertEqual((rec["pick"], rec["effort"], bool(rec["shown"]), rec["source"]),
                         ("opus", "high", True, "chip"))
        self.assertIn("Fable (high)", rec["why"])
        self.assertNotIn("no pick was shown", rec["why"])
        # the learning row keeps the router's own three-model pick (rule 221)
        routed, model = self.learn._exec("SELECT routed_to, model FROM tasks WHERE id=?", (task,), fetch=True)[0]
        self.assertEqual(routed, "opus")
        self.assertNotIn("fable", (routed, rec["pick"]))
        chat_rows, _ = msg_stats._chat_rows(self.dir, self.learn, 0.0, {})
        mine = [r for r in chat_rows if r["task"] == task]
        self.assertEqual([(r["pick"], r["used"]) for r in mine], [("opus", None)])     # Fable is no fourth model there
        self.assertNotIn("seen", mine[0])

    def test_a_sender_that_leaves_shown_out_finds_the_row_too(self):
        cfg = self.set_cfg({**ON, **JUDGE})
        self.web_turn()
        self.route(WEB)
        _, task = self.sent(cfg, shown=None)
        rec = pick_record.get(self.learn, task)
        self.assertEqual((rec["pick"], bool(rec["shown"]), rec["source"]), ("opus", True, "chip"))
        self.assertIn("Fable", rec["why"])

    def test_none_from_the_sender_still_means_none_without_a_fable_row(self):
        cfg = self.set_cfg({**ON, **JUDGE})
        self.web_turn(bad=False)                      # no bad mark: the chip showed plain Opus
        plan = self.route(WEB)
        self.assertEqual(picked(plan), [("opus", "high")])
        self.assertNotIn("fable", self.rows()[0])
        _, task = self.sent(cfg, shown="none", model="opus")
        rec = pick_record.get(self.learn, task)
        self.assertEqual((bool(rec["shown"]), rec["source"], rec["why"]),
                         (False, "computed", "the sender said no pick was shown"))

    def test_switch_off_no_fable_field_and_the_same_row_otherwise(self):
        self.set_cfg({**ON, "code_tab": {"chip": True}})
        self.dislike(self.code_turn())
        self.route(CODE)
        on = dict(self.rows()[-1])
        self.httpd.route_cache.clear()
        self.set_cfg({**OFF, "code_tab": {"chip": True}})
        plan = self.route(CODE)
        self.assertEqual(picked(plan), [("opus", "high")])
        off = dict(self.rows()[-1])
        self.assertNotIn("fable", off)
        self.assertEqual({k: v for k, v in on.items() if k != "fable"}, off)

    def test_a_fable_row_left_in_the_log_is_not_used_once_the_switch_is_off(self):
        self.set_cfg({**ON, **JUDGE})
        self.web_turn()
        self.route(WEB)
        _, task = self.sent({**OFF, **JUDGE}, shown="none", model="opus")
        rec = pick_record.get(self.learn, task)
        self.assertEqual((bool(rec["shown"]), rec["source"]), (False, "computed"))

    def test_the_log_itself_never_takes_fable_as_a_pick(self):
        judge.note_shown(self.dir, TEXT, "fable", "code", self.now[0], effort="high", fable="high")
        self.assertEqual(self.rows(), [])
        self.assertEqual(judge.FAMILIES, ("haiku", "sonnet", "opus"))
        self.assertEqual(pick_record.fable_why({"pick": "opus"}), "")
        self.assertEqual(pick_record.fable_why(None), "")


class DislikeAfterTheDraftWasRouted(Case):
    """m4."""

    def test_code_the_next_route_shows_fable_from_the_cached_plan(self):
        self.set_cfg({**ON, "code_tab": {"chip": True}})
        t = self.code_turn()
        first = self.route(CODE)
        self.assertEqual(picked(first), [("opus", "high")])
        self.assertNotIn("fable", first)
        self.assertEqual(len(self.calls), 1)
        self.dislike(t)                                 # pressed while the draft is still in the box
        self.now[0] += 20
        again = self.route(CODE)
        self.assertEqual(picked(again), [("fable", "high")])
        self.assertIn("marked it bad", again["fable"]["why"])
        self.assertEqual(len(self.calls), 1)            # the router was not asked (or paid) a second time
        self.assertEqual([r.get("fable") for r in self.rows()], [None, "high"])

    def test_web_the_same_with_the_chat_named(self):
        self.set_cfg({**ON, **JUDGE})
        t, key = self.web_turn(bad=False)
        self.assertEqual(picked(self.route(WEB)), [("opus", "high")])
        self.learn.record_outcome(t, "user", "bad", candidate="opus")      # his own mark, after the draft was routed
        self.now[0] += 20
        again = self.route(WEB)
        self.assertEqual(picked(again), [("fable", "high")])
        self.assertEqual(len(self.calls), 1)

    def test_the_cached_plan_is_not_changed_by_the_fable_step(self):
        self.set_cfg({**ON, "code_tab": {"chip": True}})
        t = self.code_turn()
        self.dislike(t)
        self.assertEqual(picked(self.route(CODE)), [("fable", "high")])
        self.set_cfg({**OFF, "code_tab": {"chip": True}})                  # the same cache entry, the switch now off
        plain = self.route(CODE)
        self.assertEqual(picked(plain), [("opus", "high")])
        self.assertNotIn("fable", plain)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
