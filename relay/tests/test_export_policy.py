"""Tests for export_policy.py (routing pack for the JavaScript engine).

    python -m unittest tests.test_export_policy -v

Deterministic: the clock is fixed, nothing touches relay/data or the network. The node-based checks are skipped when node is not installed.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RELAY = HERE.parent
sys.path.insert(0, str(RELAY))

import export_policy as ep  # noqa: E402
import learning  # noqa: E402

NOW = _dt.datetime(2026, 11, 27, 12, 0, 0, tzinfo=_dt.timezone.utc)
NODE = shutil.which("node")


class ConvertRegexTests(unittest.TestCase):
    def conv(self, pattern, flags=0):
        return ep.convert_regex(pattern, flags, "test")

    def test_flags_become_iu_or_u(self):
        self.assertEqual(self.conv("a", re.I)[1], "iu")
        self.assertEqual(self.conv("a", 0)[1], "u")
        self.assertEqual(self.conv("a", re.I | re.M | re.S)[1], "iu")

    def test_dot_and_anchors_never_rely_on_js_flags(self):
        self.assertEqual(self.conv("a.b")[0], r"a[^\n]b")
        self.assertEqual(self.conv("a.b", re.S)[0], r"a[\s\S]b")
        self.assertIn(r"(?<![^\n])", self.conv("^a", re.M)[0])
        self.assertTrue(self.conv("^a")[0].startswith("^"))
        self.assertIn(r"(?![\s\S])", self.conv("a$")[0])

    def test_literal_braces_and_odd_escapes_are_made_valid(self):
        self.assertEqual(self.conv(r"a{2,3}")[0], "a{2,3}")
        self.assertEqual(self.conv(r"a{,3}")[0], "a{0,3}")
        self.assertEqual(self.conv("a{x}")[0], r"a\{x\}")
        self.assertEqual(self.conv(r"\"")[0], r"\x22")
        self.assertEqual(self.conv(r"[\"/-]")[0], r"[\x22\/-]")
        self.assertEqual(self.conv(r"[a\-z]")[0], r"[a\-z]")
        self.assertEqual(self.conv("[]a]")[0], r"[\]a]")

    def test_unicode_classes(self):
        src, _ = self.conv(r"\w+\d\s")
        self.assertIn(r"\p{L}\p{N}_", src)
        self.assertIn(r"\p{Nd}", src)
        self.assertIn(r"\u00a0", src)            # Python's \s includes NBSP; the set is spelled out
        self.assertIn(r"\u001c", src)            # and FS/GS/RS/US, which JavaScript's \s lacks

    def test_unsupported_syntax_fails_loudly(self):
        for bad, flags in [(r"(?P<n>a)", 0), (r"(a)\1", 0), (r"a++", 0), (r"\Aa", 0), (r"(?i)a", 0),
                           (r"[\W]", 0), (r"a", re.X), (r"a", re.A), (r"(?#c)a", 0), ("[a", 0), ("a\\", 0),
                           (r"\N{DIGIT ONE}", 0), (r"(?>a)", 0)]:
            with self.subTest(pattern=bad, flags=flags):
                with self.assertRaises(ep.ExportError):
                    self.conv(bad, flags)

    @unittest.skipUnless(NODE, "node not installed")
    def test_converted_patterns_match_like_python(self):
        """Every pattern in the real policy, on tricky strings: same matches in Python and in node."""
        policy, names = ep.build_policy({}, NOW)
        compiled = {}
        for cat, rs in learning._RULES.items():
            for i, (p, w) in enumerate(rs):
                compiled[f"rule {cat}[{i}]"] = re.compile(p, re.I)
        for n in ("_SKILL_CMD_RE", "_CALC_RE", "_DEV_RE", "_FALLBACK_PC", "_WORD_RE", "_PATH_RE", "_ERR_RE",
                  "_START_FOLLOW_RE", "_REF_RE", "_PC_RE", "_ACT_RE", "_ACT_PERSONAL_RE", "_INLINE_CONTENT_RE",
                  "_THINK_RE", "_STUCK_RE", "_STAKES_RE", "_ATTACH_RE"):
            compiled[n] = getattr(learning, n)
        strings = [
            "", "hello", "Rewrite this email", "caf\u00e9error and \u00e9app", "line one\nerror: it broke\r\nfix it",
            "fix this\r\nTraceback (most recent call last):\r\n  File x", "no\u00a0break\u00a0space app", "tab\tapp\tfix",
            "\u0939\u093f\u0928\u094d\u0926\u0940 \u092e\u0947\u0902 app", "emoji \U0001f600 error \U0001f680 app", "a\u2028b app\u2029c",
            "/street-read-fast /jd-role-decoder /home/user/x.py C:\\Users\\you\\b.txt @\"a.pdf\" @b.xlsx",
            "THINK HARD and step by step; still not working; it's not working", "x" * 400, "a.b a?b a{2} \u201cq\u201d",
            "what is 12,000.50 and 3 4 5", "\x1cfix\x1dthe app\x85now", "K\u212a Kelvin sign and \u017f long s: error",
        ]
        payload = [{"name": n, "src": next(s for nm, s, f in names if nm == n),
                    "flags": next(f for nm, s, f in names if nm == n)}
                   for n in compiled if any(nm == n for nm, _, _ in names)]
        self.assertGreater(len(payload), 80)
        expected = {p["name"]: [[m.group(0) for m in compiled[p["name"]].finditer(s)] for s in strings] for p in payload}
        js = ("let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const {items,strings}=JSON.parse(s);const out={};"
              "for(const it of items){const re=new RegExp(it.src,it.flags+'g');out[it.name]=strings.map(t=>{"
              "re.lastIndex=0;const r=[];let m;while((m=re.exec(t))!==null){if(m[0]==='')re.lastIndex++;r.push(m[0]);}"
              "return r;});}console.log(JSON.stringify(out));});")
        r = subprocess.run([NODE, "-e", js], input=json.dumps({"items": payload, "strings": strings}),
                           capture_output=True, text=True, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        for p in payload:
            self.assertEqual(got[p["name"]], expected[p["name"]], p["name"])


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="relay-ep-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "ext" / "policy.json"

    def export(self, **kw):
        return ep.export(self.out, self.tmp / "no-config.json", check_node=kw.pop("check_node", False),
                         now=NOW, **kw)

    def test_round_trip(self):
        self.export()
        p = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(p["version"], ep.POLICY_VERSION)
        self.assertEqual(p["exported_at"], "2026-11-27T12:00:00Z")
        cz = p["categorize"]
        self.assertEqual(cz["categories"], learning.CATEGORIES)
        self.assertEqual(cz["priority"], learning._PRIORITY)
        self.assertEqual(list(cz["rules"]), list(learning._RULES))      # category order is the scoring order
        for cat, rs in learning._RULES.items():
            self.assertEqual([r["w"] for r in cz["rules"][cat]], [w for _, w in rs])
        self.assertEqual(p["confidence"]["prior"], learning.CONF_PRIOR)
        self.assertEqual(p["confidence"]["decider_defaults"], learning.DEFAULT_DECIDER)
        self.assertEqual(p["route"]["conf_ok"], 0.85)
        self.assertIn("coding_agentic", p["route"]["why"])
        self.assertEqual(p["effort"]["levels"], list(learning.EFFORT_LEVELS))
        self.assertEqual(p["stakes"]["big_categories"], ["coding_agentic", "planning_personal", "analysis_reasoning",
                                                          "deliverable"])
        self.assertEqual(p["prices"]["table"]["opus"], {"in": 4.0, "out": 20.0, "read": 0.2, "write": 8.0})
        self.assertEqual(p["prices"]["overrides"], {})
        self.assertIn(0xa0, p["space"])
        self.assertIn(0x1c, p["space"])
        for k in ("src", "flags"):
            self.assertIn(k, p["effort"]["stuck_re"])

    def test_deterministic(self):
        self.export()
        first = self.out.read_bytes()
        self.export()
        self.assertEqual(self.out.read_bytes(), first)

    def test_price_overrides_come_from_config(self):
        cfg = self.tmp / "config.json"
        cfg.write_text(json.dumps({"prices": {"haiku": {"in": 0.2}}}), encoding="utf-8")
        ep.export(self.out, cfg, check_node=False, now=NOW)
        p = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(p["prices"]["overrides"], {"haiku": {"in": 0.2}})

    def test_an_unconvertible_rule_fails_loudly_and_writes_nothing(self):
        rules = {k: list(v) for k, v in learning._RULES.items()}
        rules["debugging"].append((r"(?P<x>bug)\1", 3))
        with mock.patch.object(learning, "_RULES", rules):
            with self.assertRaises(ep.ExportError) as cm:
                self.export()
        self.assertIn("debugging", str(cm.exception))
        self.assertFalse(self.out.exists())

    def test_a_changed_function_body_is_noticed(self):
        with mock.patch.object(ep, "_NUMBER_RE", r"\d+"):
            with self.assertRaises(ep.ExportError):
                self.export()
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(NODE, "node not installed")
    def test_node_compiles_every_pattern(self):
        p = self.export(check_node=True)
        self.assertTrue(p["_node_checked"])
        with self.assertRaises(ep.ExportError):
            ep.node_check([("bad", "(unclosed", "u")])

    @unittest.skipUnless(NODE, "node not installed")
    @unittest.skipUnless((RELAY / "eval" / "parity_dump.py").exists(), "needs relay/eval (owner's data, not in the repo)")
    def test_fresh_export_gives_identical_routing_in_node(self):
        """Export from the current Python source, then run every labelled prompt through engine.js and Python."""
        self.export(check_node=True)
        r = subprocess.run([NODE, str(HERE / "parity" / "run_parity.mjs"), "--policy", str(self.out)],
                           capture_output=True, text=True, timeout=240, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])
        self.assertIn("TOTAL", r.stdout)
        total = [ln for ln in r.stdout.splitlines() if ln.startswith("TOTAL")][0]
        self.assertIn("identical 100.00%", total)

    def test_cli(self):
        script = RELAY / "export_policy.py"
        r = subprocess.run([sys.executable, str(script), "--out", str(self.out), "--config",
                            str(self.tmp / "c.json"), "--no-node-check"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.out.is_file())
        self.assertIn("patterns", r.stdout)
        broken = self.tmp / "broken.json"
        broken.write_text("{", encoding="utf-8")
        bad = subprocess.run([sys.executable, str(script), "--out", str(self.tmp / "other.json"), "--config",
                              str(broken), "--no-node-check"], capture_output=True, text=True, timeout=60)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("FAILED", bad.stderr)
        self.assertFalse((self.tmp / "other.json").exists())

    def test_python_sources_are_not_modified_by_the_export(self):
        files = [RELAY / "learning.py", RELAY / "hooks" / "route_hook.py", RELAY / "turn_cost.py"]
        before = [f.read_bytes() for f in files]
        self.export()
        self.assertEqual([f.read_bytes() for f in files], before)


class CommittedPolicyTests(unittest.TestCase):
    def test_the_committed_pack_is_a_current_version(self):
        path = RELAY / "ext" / "policy.json"
        if not path.is_file():
            self.skipTest("ext/policy.json not exported yet")
        p = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(p["version"], ep.POLICY_VERSION)
        for key in ("exported_at", "categorize", "needs_context", "effort", "stakes", "confidence", "route",
                    "prices", "space"):
            self.assertIn(key, p)
        self.assertNotIn("evidence", p)                 # his ratings are in no copy (6.6)


if __name__ == "__main__":
    unittest.main()
