"""The extension's own router (ext/engine.js) ignores the sentences "Add to my message" appends, like Python's does.

    python ext/test/test_engine_added.py -v

Needs node. Uses the committed ext/policy.json; no network, no model call, nothing written outside a temp folder.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RELAY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(RELAY / "eval"))

import orchestrate  # noqa: E402
import parity_dump  # noqa: E402

POLICY = RELAY / "ext" / "policy.json"
NODE = shutil.which("node")
FIRST, HOW = orchestrate.FIRST, orchestrate.HOW

MESSAGES = [
    "fix the typo in this sentence please",
    "translate this to french: good morning",
    "hi",
    "what is the capital of australia?",
    "rewrite this email so it sounds polite",
    "1. add a login page\n2. fix the crash on save\n3. write tests for the parser",
]


def added(msg: str) -> dict[str, str]:
    """The ways the appended sentences can look once they are in his message box."""
    return {
        "how": msg + "\n\n" + HOW,
        "first_how": msg + "\n\n" + FIRST + " " + HOW,
        "respaced": msg + " " + (FIRST + " " + HOW).replace(" ", " \n  ") + "  \n",
        "odd_spaces": msg + " " + HOW.replace(" ", " ") + "\u0085",
        "twice": msg + " " + HOW + " " + HOW,
        "middle": msg + " " + HOW + " Thanks a lot.",
    }


# Not the appended sentences: these stay in the message, in both routers.
KEPT = [
    "fix the typo " + FIRST,
    "please run multiple subagents to fix the crash in my app",
    "fix the typo " + HOW[:-20],
    "fix the typo " + HOW.replace("subagents", "sub agents"),
    "fix the typo " + HOW.replace(" ", "﻿"),      # a space to JavaScript, not to Python
]

JS = ("const {loadEngine}=await import(process.argv[1]);const e=loadEngine(process.argv[2]);let s='';"
      "for await(const d of process.stdin)s+=d;const ctx={first:true,current:'opus',chatTokens:0};"
      "console.log(JSON.stringify(JSON.parse(s).map(t=>{const p=e.plan(t,ctx);return {category:e.categorize(t),"
      "planCategory:p.category,effort:Object.fromEntries(Object.entries(p.options).map(([m,o])=>[m,o.lean?null:o.effort]))}})))")


@unittest.skipUnless(NODE, "node not installed")
class AddedSentencesTests(unittest.TestCase):
    def engine(self, texts):
        r = subprocess.run([NODE, "--input-type=module", "-e", JS, (RELAY / "tests" / "parity" / "run_parity.mjs").as_uri(),
                            str(POLICY)], input=json.dumps(texts), capture_output=True, text=True, timeout=60,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_policy_holds_the_two_sentences(self):
        p = json.loads(POLICY.read_text(encoding="utf-8"))
        self.assertEqual(p.get("added"), {"first": FIRST, "how": HOW}, "rerun export_policy.py")
        source = (RELAY / "ext" / "engine.js").read_text(encoding="utf-8")
        for sentence in (FIRST, HOW):
            self.assertNotIn(sentence[:30], source, "the engine takes the sentences from the policy, never a copy")

    def test_appended_sentences_change_neither_category_nor_effort(self):
        texts, names = [], []
        for msg in MESSAGES:
            for name, text in added(msg).items():
                if name == "middle":      # words after them stay, so it is not the same message: parity covers it
                    continue
                texts += [msg, text]
                names.append((msg, name))
        got = self.engine(texts)
        for i, (msg, name) in enumerate(names):
            plain, with_added = got[2 * i], got[2 * i + 1]
            with self.subTest(message=msg, shape=name):
                self.assertEqual(with_added["category"], plain["category"])
                self.assertEqual(with_added["planCategory"], plain["planCategory"])
                for m, effort in plain["effort"].items():
                    if effort and with_added["effort"][m]:      # a lean effort does not read the text
                        self.assertEqual(with_added["effort"][m], effort, m)

    def test_a_message_that_is_only_the_sentences_is_empty_to_the_categoriser(self):
        self.assertEqual([g["category"] for g in self.engine([HOW, FIRST + "  " + HOW])], ["chat", "chat"])

    def test_same_answers_as_python_on_every_shape(self):
        """The existing parity check (category, pick, effort and all other fields) on these texts."""
        items = [{"id": f"{i}-{name}", "text": text} for i, msg in enumerate(MESSAGES)
                 for name, text in added(msg).items()]
        items += [{"id": f"kept{i}", "text": t} for i, t in enumerate(KEPT)]
        items += [{"id": "only_how", "text": HOW}, {"id": "only_both", "text": FIRST + " " + HOW}]
        with tempfile.TemporaryDirectory(prefix="relay-added-") as tmp:
            expected = Path(tmp) / "expected.json"
            expected.write_text(json.dumps(parity_dump.dump(POLICY, {"added": items})), encoding="utf-8")
            r = subprocess.run([NODE, str(RELAY / "tests" / "parity" / "run_parity.mjs"), "--policy", str(POLICY),
                                "--expected", str(expected)], capture_output=True, text=True, timeout=120,
                               encoding="utf-8")
        total = [ln for ln in r.stdout.splitlines() if ln.startswith("TOTAL")]
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])
        self.assertIn("identical 100.00%  (all fields 100.00%)", total[0], r.stdout[-3000:])


if __name__ == "__main__":
    unittest.main()
