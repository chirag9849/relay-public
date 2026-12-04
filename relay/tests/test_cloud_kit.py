"""Tests for relay/cloud_kit (the scripts copied into repos for cloud chats). Temp folders only.
    python -m unittest tests.test_cloud_kit -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "cloud_kit"


def run(script: str, event: dict, remote: bool, env_extra=None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_REMOTE" and not k.endswith("API_KEY")}
    if remote:
        env["CLAUDE_CODE_REMOTE"] = "true"
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, str(KIT / script)], input=json.dumps(event).encode(), capture_output=True,
                       env=env, timeout=20)
    assert r.returncode == 0, r.stderr
    return r.stdout.decode()


class T(unittest.TestCase):
    def test_gate_no_output_when_not_remote(self):
        self.assertEqual(run("route.py", {"prompt": "fix the bug in my python script please " * 3}, False), "")
        self.assertEqual(run("handoff.py", {"prompt": "x " * 100}, False), "")
        ev = {"tool_name": "Agent", "tool_input": {"prompt": "do it", "subagent_type": "builder"}}
        self.assertEqual(run("agent_model.py", ev, False), "")

    def test_route_output_format(self):
        out = json.loads(run("route.py", {"prompt": "fix the bug in my python script, the test fails"}, True))
        h = out["hookSpecificOutput"]
        self.assertEqual(h["hookEventName"], "UserPromptSubmit")
        self.assertTrue(h["additionalContext"].startswith("[Relay router] task #cloud | type: coding | Relay's pick: Sonnet"))
        self.assertIn("Relay's pick: Haiku", run("route.py", {"prompt": "thanks"}, True))
        self.assertEqual(run("route.py", {"prompt": "<task-notification>x"}, True), "")

    def test_route_bad_input_fails_open(self):
        env = dict(os.environ, CLAUDE_CODE_REMOTE="true")
        r = subprocess.run([sys.executable, str(KIT / "route.py")], input=b"not json", capture_output=True, env=env)
        self.assertEqual((r.returncode, r.stdout), (0, b""))

    def test_agent_model_rewrite(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".claude" / "agents").mkdir(parents=True)
            (Path(d) / ".claude" / "agents" / "pinned.md").write_text("---\nname: pinned\nmodel: opus\n---\nx")
            base = {"tool_name": "Agent", "cwd": d, "transcript_path": str(Path(d) / "none.jsonl")}
            out = json.loads(run("agent_model.py", {**base, "tool_input": {"prompt": "p", "model": "inherit"}}, True))
            self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")
            self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["prompt"], "p")
            self.assertNotIn("permissionDecision", out["hookSpecificOutput"])
            for ti in ({"prompt": "p", "subagent_type": "pinned"}, {"prompt": "p", "model": "haiku"},
                       {"prompt": "p", "model": "opus"}, {"prompt": "p", "subagent_type": "Explore"}):
                self.assertEqual(run("agent_model.py", {**base, "tool_input": ti}, True), "", ti)


if __name__ == "__main__":
    unittest.main()
