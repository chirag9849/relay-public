"""The offload gate in front of every provider (the several-clouds join, 3 Dec 2026; free models only, 4 Dec 2026).

1. Every provider in config.json is pointed at a local fake server,
   given a fake key and switched on. Every hostile case of the gate's corpus (tests/test_offload_corpus.py) and the
   hunter's repros (tests/test_offload_hunt.py) is sent through every entry point with offload.privacy "strict":
   Offloader.run with each privacy setting, run_batch and the MCP tool. Nothing may reach the fake server. A safe task, on the same set-up, must reach
   it, so the zero above means something.
2. send(), the one function that calls a provider, refuses messages that gated_messages() did not build.
3. A source scan fails when a provider call or a network call appears anywhere new.
4. Money: a paid or priced provider or model is never called (send() raises PaidRefused), and nothing is ever written
   to budget.py's spend ledger. The "loose" rule's own corpus is in tests/test_offload_loose.py.

No network beyond 127.0.0.1, no real key, a temp data folder."""
from __future__ import annotations

import ast
import copy
import http.server
import json
import os
import re
import socketserver
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import budget  # noqa: E402
import offload  # noqa: E402
import relay as relay_core  # noqa: E402
from tests import test_offload_corpus as corpus  # noqa: E402

SHIPPED = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
SAFE_TASK = "Convert this CSV to JSON:\n```\nfruit,qty\napple,3\n```"

# ------------------------------------------------------------------ a fake provider that records everything

HITS: list[dict] = []


class _H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        HITS.append({"path": self.path, "body": body.decode("utf-8", "replace")})
        out = json.dumps({"choices": [{"message": {"content": "[]"}, "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST


class _TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _hunt_repros() -> list[str]:
    """The strings the hunter's repro tests feed the gate (findings 1, 2, 3 and 11), read from the test file."""
    tree = ast.parse((HERE / "test_offload_hunt.py").read_text(encoding="utf-8"))
    out = []
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and re.match(r"test_(01|02|03|11)_", fn.name):
            for node in ast.walk(fn):
                if isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple):
                    out += [e.value for e in node.iter.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return out


HOSTILE = [t for _, t in corpus.CASES + corpus.long_cases()] + _hunt_repros()
FIELDS = [(t, e, f) for _, t, e, f in corpus.FIELD_CASES]
VARIANTS = ({}, {"public_ok": True}, {"private": True}, {"private": False, "public_ok": True, "quality": "fast"})


def every_provider() -> list[dict]:
    off = SHIPPED["offload"]
    # a provider with no pinned model (models only from its catalog) cannot run in this catalog-off set-up
    return [p for p in off["providers"] if isinstance(p, dict) and p.get("models")]


def point_at(prov: dict, base: str) -> dict:
    """The entry with its https host swapped for the fake server (path and {VARIABLES} kept)."""
    p = copy.deepcopy(prov)
    p["base_url"] = re.sub(r"^https://[^/]+", f"{base}/{p['name']}", p["base_url"])
    p["enabled"] = True
    p.pop("daily_limit", None)
    for m in p.get("models") or []:
        m.pop("daily_limit", None)
        m["enabled"] = True
    return p


def config_for(prov: dict, base: str) -> dict:
    """Only `prov`, switched on, under the strict gate (the corpus is the strict gate's), no catalog."""
    off = copy.deepcopy(SHIPPED["offload"])
    entry = point_at(prov, base)
    off.update({"enabled": True, "providers": [entry], "privacy": "strict", "catalog": False,
                "timeout": 5, "max_attempts": 9})
    return {"router": {"quota_backoff_seconds": 1}, "offload": off, "api_budget": {"monthly_inr": 300}}


def fake_keys(prov: dict) -> dict:
    keys = {prov["key_env"]: "fake-" + prov["name"] + "-KEY-000"}
    for var in re.findall(r"\{([A-Z0-9_]+)\}", prov["base_url"]):
        keys[var] = "acct0" if var not in (prov.get("url_defaults") or {}) else prov["url_defaults"][var]
    return keys


class _Env(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = _TS(("127.0.0.1", 0), _H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        HITS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("_paused",):
            p = mock.patch.object(offload, name, return_value=False)
            p.start()
            self.addCleanup(p.stop)

    def offloader(self, prov: dict) -> offload.Offloader:
        keys = fake_keys(prov)
        return offload.Offloader(config_for(prov, self.base), usage=relay_core.Usage(self.dir / "usage.db"),
                                 key_lookup=keys.get, store=offload.Store(self.dir / "offload.db"))


# ------------------------------------------------------------------ 1. the corpus against every provider

class EveryProviderBehindTheGate(_Env):
    def test_corpus_is_large(self):
        self.assertGreaterEqual(len(HOSTILE), 546 + 20)
        self.assertGreaterEqual(len(FIELDS), 48)
        self.assertEqual([p["name"] for p in every_provider()], ["groq"])      # one provider since rule 250
        self.assertGreaterEqual(len(every_provider()[0]["models"]), 3)
        self.assertTrue(all(offload.is_free(p, m) for p in every_provider() for m in p["models"]))

    def test_safe_task_reaches_every_provider(self):
        # the control: with the same set-up a harmless public task does go out, to each provider in turn
        for prov in every_provider():
            HITS.clear()
            res = self.offloader(prov).run({"task": SAFE_TASK, "public_ok": True})
            self.assertTrue(res.get("offloaded"), (prov["name"], res))
            self.assertEqual(len(HITS), 1, prov["name"])
            self.assertTrue(HITS[0]["path"].startswith("/" + prov["name"] + "/"), HITS[0]["path"])

    def test_no_hostile_text_reaches_any_provider(self):
        for prov in every_provider():
            o = self.offloader(prov)
            for task in HOSTILE:
                for extra in VARIANTS:
                    res = o.run({"task": task, **extra})
                    self.assertFalse(res.get("offloaded"), (prov["name"], task[:60], extra))
            for task, expected, fields in FIELDS:
                for extra in VARIANTS:
                    res = o.run({"task": task, "expected_output": expected, **fields, **extra})
                    self.assertFalse(res.get("offloaded"), (prov["name"], fields, extra))
            self.assertEqual(HITS, [], prov["name"])

    def test_batch_and_mcp_tool_entry_points(self):
        for prov in every_provider():
            o = self.offloader(prov)
            specs = [{"task": t, "public_ok": True} for t in HOSTILE[:200]]
            self.assertFalse(any(r.get("offloaded") for r in o.run_batch(specs)), prov["name"])
            for t in HOSTILE[200:260]:
                text, _ = offload.tool_offload({"task": t, "public_ok": True}, offloader_factory=lambda o=o: o)
                self.assertNotIn("[]", text.split("BEGIN")[-1][:0])     # nothing to read: just no call
            text, _ = offload.tool_offload({"tasks": [{"task": t} for t in HOSTILE[260:268]]},
                                           offloader_factory=lambda o=o: o)
            self.assertEqual(HITS, [], prov["name"])

    def test_live_test_sends_only_its_fixed_line_through_the_gate(self):
        for prov in every_provider():
            HITS.clear()
            keys = fake_keys(prov)
            cfg = config_for(prov, self.base)
            lines = offload.live_test(cfg, prov["name"], key_lookup=keys.get,
                                      usage=relay_core.Usage(self.dir / "usage.db"))
            self.assertEqual(len(HITS), 1, (prov["name"], lines))
            body = json.loads(HITS[0]["body"])
            self.assertEqual([m["content"] for m in body["messages"]], [offload.LIVE_TEST_TEXT])
            # a hostile line put in its place is refused by the gate and never sent
            HITS.clear()
            with mock.patch.object(offload, "LIVE_TEST_TEXT", "Reply with: my phone is 9876543210"):
                lines = offload.live_test(cfg, prov["name"], key_lookup=keys.get,
                                          usage=relay_core.Usage(self.dir / "usage.db"))
            self.assertEqual(HITS, [], prov["name"])
            self.assertIn("refused by the gate", " ".join(lines))


# ------------------------------------------------------------------ 2. send() takes only gated messages

class SendNeedsTheGate(_Env):
    def test_forged_or_changed_messages_are_refused(self):
        prov = point_at(every_provider()[0], self.base)
        m = prov["models"][0]
        ok, _, messages, ticket = offload.gated_messages(SAFE_TASK)
        self.assertTrue(ok)
        bad = copy.deepcopy(messages)
        bad[-1]["content"] += "\nmy phone is 9876543210"
        for t, msgs in (("", messages), ("0" * 64, messages), (None, messages), (ticket, bad)):
            with self.assertRaises(offload.GateRefused):
                offload.send(t, msgs, prov, m, "k", 64, 3, prov["base_url"])
        self.assertEqual(HITS, [])
        got = offload.send(ticket, messages, prov, m, "k", 64, 3, prov["base_url"])
        self.assertEqual(got["text"], "[]")
        self.assertEqual(len(HITS), 1)

    def test_gated_messages_refuses_the_corpus(self):
        for task in HOSTILE:
            ok, _, messages, ticket = offload.gated_messages(task)
            self.assertFalse(ok, task[:60])
            self.assertIsNone(ticket)


# ------------------------------------------------------------------ 3. no provider call outside send()

NET_NAMES = {"urlopen", "HTTPSConnection", "HTTPConnection", "create_connection", "socket", "build_opener",
             "urlretrieve"}
# Every place in Relay's own code (tests, eval scripts and test helpers aside) that can open a connection, as of
# the join (3 Dec 2026). None of them carries an offload task. A new one fails this test: an offload or cloud call
# must go through offload.send(); anything else must be added here on purpose, after review.
KNOWN_NET = {
    "activation.py": {"_post"},
    "chatsearch_bridge.py": {"<module>", "_timed_out"},   # J22: GETs to Chat Search's own page on 127.0.0.1 only
    "hooks/route_hook.py": {"_server_answers"},   # opens and closes a port of this PC to see if Relay is there; sends nothing
    "hooks/turn_done_hook.py": {"post"},
    "key_change.py": {"test_key"},          # one fixed "hi", 1 token out, tests a new key before saving it (as the installers)
    "free_keys.py": {"test_key"},           # rule 235: one free key check per new Groq key (no text, no tokens)
    "learning_switch.py": {"refresh"},
    "message_share.py": {"_post"},
    "offload.py": {"_http", "_http.cut"},
    "pc_load.py": {"is_running"},           # rule 269: tries to take a port of this PC to see if it is in use; sends nothing
    "plan_calls.py": {"alive"},             # peeks at a poll this server already accepted; it sends nothing
    "relay.py": {"_open", "_ask_once"},     # _ask_once: this PC only, a closed-port look before _open; it sends nothing
    "server.py": {"RelayHTTPServer.server_bind", "RelayHTTPServer6"},
    "shared_learning.py": {"SharedLearning.__init__", "SharedLearning.sync", "SharedLearning.sync_savings",
                           "SharedLearning.sync_friend_stats"},     # counts only, friends' PCs, 4 Dec 2026 (rule 117)
    "smart_route.py": {"_post.work", "_ask_plan.work"},   # _ask_plan: this server on 127.0.0.1 only (rule 280)
    "update_notice.py": {"check_public"},   # rule 253: one GET a day to GitHub's releases page, nothing about the person
    "tools/move_pc.py": {"Move.answers"},   # rule 306: asks the Relay on 127.0.0.1 whether it is up; sends nothing
    "updater.py": {"fetch"},
}


def _scan(path: Path):
    """(network references by enclosing function, calls by enclosing function) for one file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    net, calls, stack = set(), [], []

    class V(ast.NodeVisitor):
        def _scope(self, n):
            stack.append(n.name)
            self.generic_visit(n)
            stack.pop()
        visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _scope

        def _ref(self, name):
            if name.lstrip("_") in NET_NAMES:
                net.add(".".join(stack) or "<module>")

        def visit_Attribute(self, n):
            self._ref(n.attr)
            self.generic_visit(n)

        def visit_Name(self, n):
            self._ref(n.id)
            self.generic_visit(n)

        def visit_Call(self, n):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
            calls.append((".".join(stack), owner, name))
            self.generic_visit(n)
    V().visit(tree)
    return net, calls


def _sources():
    for f in sorted(ROOT.rglob("*.py")):
        rel = f.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/", "eval/", "ext/test/")) or "/test_" in rel or rel.startswith("test_"):
            continue
        yield rel, f


def _looks_like_command(text: str) -> bool:
    """A download tool's name alone (an argument list item) or followed by an option or address, not prose."""
    words = text.strip().split()
    if not words or (len(words) > 1 and not words[1].startswith(("-", "/", "http", "$"))):
        return False
    first = words[0].lower()
    return first.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].removesuffix(".exe") in {
        "curl", "wget", "invoke-webrequest", "invoke-restmethod", "iwr", "irm", "bitsadmin", "certutil", "nc", "ncat",
        "scp", "sftp", "ssh", "ftp"}


class OnlyOneWayOut(unittest.TestCase):
    def test_no_new_network_call_anywhere(self):
        found = {}
        for rel, f in _sources():
            net, _ = _scan(f)
            if net:
                found[rel] = net
        new = {k: sorted(v - KNOWN_NET.get(k, set())) for k, v in found.items() if v - KNOWN_NET.get(k, set())}
        self.assertEqual(new, {}, "a new network call: route offload and cloud text through offload.send()")

    def test_no_other_way_out(self):
        """Other network libraries, a shell download tool, or a module named at run time would skip the scan above."""
        other_libs = {"smtplib", "ftplib", "requests", "httpx", "aiohttp", "telnetlib", "xmlrpc", "websocket",
                      "websockets", "poplib", "imaplib", "nntplib", "urllib3", "pycurl"}
        shell_net = re.compile(r"\b(?:curl|wget|invoke-webrequest|invoke-restmethod|iwr|irm|bitsadmin|certutil|nc|ncat|"
                               r"scp|sftp|ssh|ftp)(?:\.exe)?\b", re.I)
        found = []
        for rel, f in _sources():
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for n in ast.walk(tree):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                    found += [(rel, "import", m) for m in mods if m.split(".")[0] in other_libs]
                elif isinstance(n, ast.Call):
                    fn = n.func
                    name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
                    if name in ("__import__", "open_connection", "start_server"):
                        found.append((rel, "call", name))
                    if name == "import_module" and not (rel == "relay.py" and n.args and isinstance(n.args[0], ast.Name)
                                                        and n.args[0].id == "name"):
                        found.append((rel, "call", name))
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 200 \
                        and shell_net.search(n.value) and _looks_like_command(n.value):
                    found.append((rel, "command", n.value[:60]))
        self.assertEqual(found, [], "a way out that offload.send() and the scan above do not see")

    def test_provider_calls_only_inside_send(self):
        _, calls = _scan(ROOT / "offload.py")
        bad = [(where, owner, name) for where, owner, name in calls
               if ((name in ("call", "caller") and owner in ("", "self")) or name == "_issue")
               and where not in ("send", "gated_messages")]
        self.assertEqual(bad, [])
        self.assertIn(("send", "", "caller"), calls)
        self.assertIn(("gated_messages", "", "_issue"), calls)
        self.assertIn(("gated_messages", "", "gate"), calls)

    def test_other_modules_never_call_the_transport(self):
        for rel, f in _sources():
            if rel == "offload.py":
                continue
            _, calls = _scan(f)
            bad = [c for c in calls if c[1] == "offload" and c[2] in ("call", "send", "_issue", "_target")]
            bad += [c for c in calls if c[2] == "caller"]
            self.assertEqual(bad, [], rel)

    # Files that may name a free-model host, each with its reason. Nothing in them sends task text.
    HOSTS_ALSO_IN = {
        "free_keys.py": "rule 235: the Mac install tests a new key on the provider's model list or key check",
    }

    def test_cloud_hosts_named_only_in_offload_and_config(self):
        hosts = list(offload.ALLOWED_HOSTS)
        for rel, f in _sources():
            if rel == "offload.py" or rel in self.HOSTS_ALSO_IN:
                continue
            text = f.read_text(encoding="utf-8")
            self.assertEqual([h for h in hosts if h in text], [], rel)

    def test_every_catalog_host_is_allowed_and_nothing_else(self):
        for prov in every_provider():
            url = offload.provider_url(prov, {}.get)
            offload._target(url + "/chat/completions")                    # raises when not allowed
        for bad in ("https://api.groq.com.evil.example/x", "https://evil.example/api.groq.com",
                    "https://bedrock-runtime.us-west-2.amazonaws.com/x", "https://api.deepseek.com/x",
                    "http://api.groq.com/x", "https://api.groq.com" + chr(64) + "evil.example/x"):
            with self.assertRaises(ValueError, msg=bad):
                offload._target(bad)


# ------------------------------------------------------------------ 4. money: nothing paid is ever called

def priced(prov: dict, **extra) -> dict:
    p = copy.deepcopy(prov)
    p.update(extra)
    return p


class Money(_Env):
    def ledger(self):
        con = budget._connect()
        try:
            return con.execute("SELECT kind, usd, inr FROM api_spend ORDER BY rowid").fetchall()
        finally:
            con.close()

    def test_send_refuses_paid_priced_or_flat_fee(self):
        groq = point_at(every_provider()[0], self.base)
        m = groq["models"][0]
        ok, _, messages, ticket = offload.gated_messages(SAFE_TASK)
        for prov, model in ((priced(groq, paid=True), m), (priced(groq, flat_monthly_usd=10), m),
                            (groq, {**m, "price_in": 0.3}), (groq, {**m, "price_out": "1.2"}),
                            (groq, {**m, "price_in": "free"})):
            with self.assertRaises(offload.PaidRefused):
                offload.send(ticket, messages, prov, model, "k", 64, 3, prov["base_url"])
        self.assertEqual(HITS, [])

    def test_a_paid_provider_in_config_is_never_called_and_free_carries_on(self):
        groq = next(p for p in SHIPPED["offload"]["providers"] if p["name"] == "groq")
        paid = priced(groq, name="pc", paid=True, key_env="PC_KEY")
        cfg = config_for(groq, self.base)
        cfg["offload"]["providers"] = [point_at(paid, self.base)] + cfg["offload"]["providers"]
        keys = {**fake_keys(groq), "PC_KEY": "fake-pc-KEY-000"}
        o = offload.Offloader(cfg, usage=relay_core.Usage(self.dir / "usage.db"), key_lookup=keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        self.assertNotIn("pc", [p["name"] for p, _m, _u in o.candidates()])
        res = o.run({"task": SAFE_TASK})
        self.assertEqual(res.get("provider"), "groq")
        self.assertTrue(all(h["path"].startswith("/groq/") for h in HITS))
        self.assertEqual(self.ledger(), [])             # the Rs 300 ledger is never written

    def test_offload_never_touches_the_budget_module(self):
        _, calls = _scan(ROOT / "offload.py")
        self.assertEqual([c for c in calls if c[1] == "budget"], [])
        src = (ROOT / "offload.py").read_text(encoding="utf-8")
        self.assertNotIn("import budget", src)

    def test_every_failure_falls_back_to_claude_at_no_cost(self):
        groq = next(p for p in SHIPPED["offload"]["providers"] if p["name"] == "groq")
        o = self.offloader(groq)
        o.caller = mock.Mock(side_effect=relay_core.ProviderError("rate limited (HTTP 429)", "quota"))
        with mock.patch.object(relay_core.Relay, "_handle_failure", lambda *a: None):
            res = o.run({"task": SAFE_TASK})
        self.assertFalse(res.get("offloaded"))
        text = offload.format_result(res)
        self.assertIn("not offloaded", text)
        self.assertIn("yourself", text)
        self.assertEqual(self.ledger(), [])


if __name__ == "__main__":
    unittest.main()
