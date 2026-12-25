import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import agent_model_hook as h  # noqa: E402


def transcript(tmp, *records):
    p = Path(tmp) / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return str(p)


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def event(tp="", **ti):
    ti.setdefault("prompt", "do the thing")
    return {"tool_name": "Agent", "tool_input": ti, "transcript_path": tp, "session_id": "s"}


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = Path(self.tmp) / "home"
        (self.home / ".claude" / "agents").mkdir(parents=True)
        (self.home / ".claude" / "agents" / "builder.md").write_text("---\nname: builder\nmodel: sonnet\n---\nx", encoding="utf-8")
        (self.home / ".claude" / "agents" / "plain.md").write_text("---\nname: plain\n---\nx", encoding="utf-8")
        p = mock.patch("os.path.expanduser", lambda s: str(self.home) if s == "~" else s)
        p.start()
        self.addCleanup(p.stop)
        self.tp = transcript(self.tmp, user("please fix the bug"))

    def test_fork_and_pinned_left_alone(self):
        for t in ("fork", "builder", "Explore", "claude-code-guide"):
            self.assertEqual(h.decide(event(self.tp, subagent_type=t), {}), (None, None), t)

    def test_unpinned_type_is_not_pinned(self):
        out, rec = h.decide(event(self.tp, subagent_type="plain"), {})
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")

    def test_no_model_and_inherit_become_sonnet_keeping_fields(self):
        for m in (None, "inherit"):
            kw = {"subagent_type": "general-purpose", "description": "d", "prompt": "p"}
            if m:
                kw["model"] = m
            out, rec = h.decide(event(self.tp, **kw), {})
            o = out["hookSpecificOutput"]
            self.assertEqual(o["hookEventName"], "PreToolUse")
            self.assertNotIn("permissionDecision", o)
            self.assertEqual(o["updatedInput"], {**kw, "model": "sonnet"})
            self.assertEqual(rec["reason"], "no_model")

    def test_explicit_sonnet_haiku_untouched(self):
        for m in ("sonnet", "haiku"):
            self.assertEqual(h.decide(event(self.tp, model=m), {}), (None, None))

    def test_owner_naming_model_wins(self):
        tp = transcript(self.tmp, user("use opus for the helpers"))
        out, rec = h.decide(event(tp, model="opus"), {})
        self.assertIsNone(out)
        self.assertEqual(rec["reason"], "owner_named_model")
        tp = transcript(self.tmp, user("run it on haiku"))
        self.assertIsNone(h.decide(event(tp), {})[0])

    def test_a_message_with_the_apps_note_in_front_counts(self):
        with tempfile.TemporaryDirectory() as d:
            t = transcript(d, user("<system-reminder>note</system-reminder>\n\nuse opus for this"))
            self.assertTrue(h.owner_named_model(t))
            t = transcript(d, user("<system-reminder>opus note</system-reminder>"))
            self.assertFalse(h.owner_named_model(t))

    def test_injected_text_and_tool_results_do_not_count(self):
        tp = transcript(self.tmp, user("fix it"),
                        user("<system-reminder>use opus</system-reminder>"),
                        {"type": "user", "message": {"role": "user", "content": [
                            {"type": "tool_result", "content": "opus sonnet haiku"}]}},
                        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "haiku"}})
        out, _ = h.decide(event(tp), {})
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")

    def test_plugin_agents_and_an_older_choice_are_left_alone(self):
        self.assertEqual(h.decide(event(self.tp, subagent_type="some-plugin:agent"), {}), (None, None))
        tp = transcript(self.tmp, user("use opus for the helpers"), *[user("go on") for _ in range(6)])
        self.assertEqual(h.decide(event(tp), {})[1]["reason"], "owner_named_model")

    def test_opus_with_level_rules(self):
        fake = mock.Mock()
        cases = [({"level": 2, "specified": True, "big": False, "risky": False}, True),
                 ({"level": 3, "specified": True, "big": False, "risky": False}, False),
                 ({"level": 1, "specified": False, "big": False, "risky": False}, False),
                 ({"level": 1, "specified": True, "big": False, "risky": True}, False),
                 (None, False)]
        for lv, changed in cases:
            fake.read.return_value = lv
            with mock.patch.dict(sys.modules, {"level": fake}):
                out, rec = h.decide(event(self.tp, model="opus"), {})
            self.assertEqual(out is not None, changed, lv)
            if changed:
                self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")
                self.assertIn("OPUS NEEDED", out["hookSpecificOutput"]["additionalContext"])
                self.assertIn("OPUS NEEDED", out["systemMessage"])

    def test_opus_needed_prefix_and_level_error(self):
        fake = mock.Mock()
        fake.read.return_value = {"level": 1, "specified": True, "big": False, "risky": False}
        with mock.patch.dict(sys.modules, {"level": fake}):
            out, rec = h.decide(event(self.tp, model="opus", prompt="OPUS NEEDED: subtle bug\nrest"), {})
        self.assertIsNone(out)
        self.assertEqual(rec["reason"], "opus_needed")
        fake.read.side_effect = RuntimeError("boom")
        with mock.patch.dict(sys.modules, {"level": fake}):
            self.assertIsNone(h.decide(event(self.tp, model="opus"), {})[0])

    def test_judging_and_design_briefs_stay(self):
        fake = mock.Mock()
        fake.read.return_value = {"level": 1, "specified": True, "big": True, "risky": False}
        with mock.patch.dict(sys.modules, {"level": fake}):
            for p in ("Grade these memos against the list.", "Judge which is better.", "Security check of the server."):
                out, rec = h.decide(event(self.tp, model="opus", prompt=p), {})
                self.assertIsNone(out, p)
                self.assertEqual(rec["reason"], "kind_keeps_opus")

    def test_missing_level_module_leaves_opus(self):
        with mock.patch.dict(sys.modules, {"level": None}):
            self.assertIsNone(h.decide(event(self.tp, model="opus"), {})[0])

    def test_config_switch_and_main_log(self):
        self.assertTrue(h.enabled({}))
        self.assertFalse(h.enabled({"helpers": {"model_hook": False}}))
        data = Path(self.tmp) / "data"
        ev = json.dumps(event(self.tp, prompt="SECRET WORDS é"), ensure_ascii=False)
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(data)}), mock.patch.object(h, "_config", lambda: {}), \
                mock.patch("sys.stdin", mock.Mock(buffer=mock.Mock(read=lambda: ev.encode("utf-8")))), \
                mock.patch("builtins.print") as pr:
            h.main()
        out = json.loads(pr.call_args[0][0])
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")
        self.assertTrue(out["hookSpecificOutput"]["updatedInput"]["prompt"].startswith("SECRET WORDS é"))
        self.assertTrue(out["hookSpecificOutput"]["updatedInput"]["prompt"].endswith(h.LEAN_FOOTER))
        log = (data / "helper_model.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("SECRET", log)
        row = json.loads(log.splitlines()[0])
        self.assertEqual({"t", "type", "from", "to", "reason", "lean"}, set(row))
        self.assertEqual(row["lean"], "footer")
        with mock.patch.object(h, "_config", lambda: {"helpers": {"model_hook": False}}), \
                mock.patch("sys.stdin", mock.Mock(buffer=mock.Mock(read=lambda: ev.encode("utf-8")))), mock.patch("builtins.print") as pr:
            h.main()
        pr.assert_not_called()

    def test_garbage_input_fails_open(self):
        with mock.patch("sys.stdin", mock.Mock(read=lambda: "not json")), mock.patch("builtins.print") as pr:
            h.main()
        pr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
