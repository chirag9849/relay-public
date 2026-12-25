"""Step 7 of agent_model_hook (13 Dec 2026): the lean footer and the Explore switch for read-only search briefs."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import agent_model_hook as h  # noqa: E402


def event(**ti):
    ti.setdefault("prompt", "do the thing")
    return {"tool_name": "Agent", "tool_input": ti, "transcript_path": "", "session_id": "s"}


def run(ev, cfg=None):
    cfg = {} if cfg is None else cfg
    out, rec = h.decide(ev, cfg)
    return h.lean(ev, cfg, out, rec)


SEARCH = "Find where the wake check timeout is set in voice/listener.py and list the lines. Do not edit anything."


class LeanTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        p = mock.patch("os.path.expanduser", lambda s: self.home if s == "~" else s)
        p.start()
        self.addCleanup(p.stop)

    def test_read_only_search_goes_to_explore_on_the_decided_model(self):
        out, rec = run(event(subagent_type="general-purpose", description="Locate timeout", prompt=SEARCH))
        ui = out["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(ui["subagent_type"], "Explore")
        self.assertEqual(ui["model"], "sonnet")              # decide() gave Sonnet; Explore keeps it
        self.assertTrue(ui["prompt"].startswith(SEARCH) and ui["prompt"].endswith(h.LEAN_FOOTER))
        self.assertEqual((rec["reason"], rec["lean"]), ("no_model", "explore"))
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    def test_no_type_also_switches_and_an_explicit_model_is_kept(self):
        for m in ("haiku", "sonnet"):
            out, rec = run(event(model=m, prompt=SEARCH))
            ui = out["hookSpecificOutput"]["updatedInput"]
            self.assertEqual((ui["subagent_type"], ui["model"]), ("Explore", m))
            self.assertEqual((rec["reason"], rec["lean"]), ("lean", "explore"))

    def test_work_briefs_keep_their_type_and_get_the_footer(self):
        for p in ("Find the bug in listener.py and fix it.",
                  "Read config.py and run the tests.",
                  "Find where the timeout is set and explain why it fails.",
                  "Search the repo for the old name and rename it.",
                  "Read these two files and compare their designs.",
                  "Review the diff and list the faults.",
                  "Find the price on https://example.com/pricing."):
            out, rec = run(event(subagent_type="general-purpose", prompt=p))
            ui = out["hookSpecificOutput"]["updatedInput"]
            self.assertEqual(ui["subagent_type"], "general-purpose", p)
            self.assertTrue(ui["prompt"].endswith(h.LEAN_FOOTER), p)
            self.assertEqual(rec["lean"], "footer", p)

    def test_negated_work_words_do_not_count(self):
        self.assertTrue(h.read_only_search("List the files that import spend.py. Don't change, run or delete anything."))
        self.assertFalse(h.read_only_search("List the files that import spend.py, then delete the unused ones."))
        self.assertFalse(h.read_only_search("Tell me a story about files."))   # no search word

    def test_other_types_are_never_switched(self):
        (Path(self.home) / ".claude" / "agents").mkdir(parents=True)
        (Path(self.home) / ".claude" / "agents" / "plain.md").write_text("---\nname: plain\n---\nx", encoding="utf-8")
        out, _ = run(event(subagent_type="plain", prompt=SEARCH))
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["subagent_type"], "plain")

    def test_full_helper_escape_and_no_double_footer(self):
        p = "FULL HELPER: needs the project notes\n" + SEARCH
        out, rec = run(event(subagent_type="general-purpose", prompt=p))
        ui = out["hookSpecificOutput"]["updatedInput"]
        self.assertEqual((ui["subagent_type"], ui["prompt"]), ("general-purpose", p))
        self.assertNotIn("lean", rec)
        once = SEARCH + h.LEAN_FOOTER
        out, rec = run(event(model="sonnet", prompt=once))
        self.assertIsNone(out)

    def test_pinned_web_and_plugin_types_left_alone(self):
        for t in ("web-fetch", "claude-code-guide", "statusline-setup", "some-plugin:agent"):
            self.assertEqual(run(event(subagent_type=t, prompt=SEARCH)), (None, None), t)
        out, rec = run(event(subagent_type="Explore", prompt=SEARCH))   # already lean: footer only
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["subagent_type"], "Explore")
        self.assertEqual(rec["lean"], "footer")

    def test_owner_named_model_without_a_model_is_not_switched(self):
        with mock.patch.object(h, "owner_named_model", lambda tp: True):
            out, rec = run(event(subagent_type="general-purpose", prompt=SEARCH))
        ui = out["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(ui["subagent_type"], "general-purpose")
        self.assertNotIn("model", ui)
        self.assertEqual((rec["reason"], rec["lean"]), ("owner_named_model", "footer"))

    def test_offload_deny_is_untouched(self):
        deny = ({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                        "permissionDecisionReason": "x"}}, {"reason": "offload_push"})
        self.assertEqual(h.lean(event(prompt=SEARCH), {}, *deny), deny)

    def test_switches(self):
        ev = event(subagent_type="general-purpose", prompt=SEARCH)
        self.assertEqual(h.lean_settings({}), (True, True))
        out, rec = run(ev, {"helpers": {"lean_explore": False}})
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["subagent_type"], "general-purpose")
        self.assertEqual(rec["lean"], "footer")
        out, rec = run(ev, {"helpers": {"lean": False}})
        self.assertNotIn("lean", rec)
        self.assertFalse(out["hookSpecificOutput"]["updatedInput"]["prompt"].endswith(h.LEAN_FOOTER))

    def test_errors_fail_open(self):
        out = ({"hookSpecificOutput": {"updatedInput": "not a dict"}}, None)
        self.assertEqual(h.lean(event(), {}, *out)[0]["hookSpecificOutput"]["updatedInput"]["prompt"],
                         "do the thing" + h.LEAN_FOOTER)
        self.assertEqual(h.lean({"tool_name": "Bash"}, {}, None, None), (None, None))
        with mock.patch.object(h, "lean_settings", side_effect=RuntimeError("boom")):
            self.assertEqual(h.lean(event(), {}, None, None), (None, None))

    def test_rewrite_off_never_changes_a_call_but_still_redirects(self):
        cfg = {"helpers": {"rewrite": False}}
        deny = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}
        for ti, redirect in (({"prompt": SEARCH}, None), ({"prompt": "Rename x in a.py.", "model": "opus"}, None),
                             ({"prompt": "Summarise this."}, (deny, {"reason": "offload_push"}))):
            with mock.patch.object(h, "_config", lambda: cfg), mock.patch.object(h, "log"), \
                    mock.patch.object(h, "offload_redirect", lambda *a, r=redirect: r), \
                    mock.patch("sys.stdin", mock.Mock(buffer=mock.Mock(read=lambda: json.dumps(event(**ti)).encode()))), \
                    mock.patch("builtins.print") as pr:
                h.main()
            if redirect:
                self.assertEqual(json.loads(pr.call_args[0][0]), deny)
            else:
                pr.assert_not_called()

    def test_main_logs_counts_only(self):
        data = Path(self.home) / "data"
        ev = json.dumps(event(subagent_type="general-purpose", prompt=SEARCH + " SECRET"))
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(data)}), mock.patch.object(h, "_config", lambda: {}), \
                mock.patch("sys.stdin", mock.Mock(buffer=mock.Mock(read=lambda: ev.encode("utf-8")))), \
                mock.patch("builtins.print") as pr:
            h.main()
        self.assertEqual(json.loads(pr.call_args[0][0])["hookSpecificOutput"]["updatedInput"]["subagent_type"], "Explore")
        log = (data / "helper_model.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("SECRET", log)
        self.assertEqual(json.loads(log)["lean"], "explore")


if __name__ == "__main__":
    unittest.main()
