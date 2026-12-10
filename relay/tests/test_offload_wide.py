"""offload.reach "wide" (4 Dec 2026) and privacy "open": narrow changes nothing; wide gives the note for most
messages, takes `files`, raises the limits; "open" lets plain money and family wording go. Fake HTTP server only, no
network, no real key, a temp data folder per test (the Base of test_offload.py)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
from tests.test_offload import Base, completion, make_cfg, no_sensitive  # noqa: E402

PLAIN = "Why does the server crash when I click the Pause button twice in a row?"   # no offload word in it
MSG = "Please convert the attached list of 40 cities into a JSON array and write a regex for the postcodes."


class WideBase(Base):
    def setUp(self):
        super().setUp()
        self.root = self.dir / "root"
        self.outside = self.dir / "outside"
        self.root.mkdir()
        self.outside.mkdir()

    def wide_cfg(self, **over):
        over.setdefault("reach", "wide")
        over.setdefault("privacy", "loose")
        over.setdefault("file_roots", [str(self.root)])
        return make_cfg(self.srv.base, **over)

    def write(self, name, text, folder=None):
        path = (folder or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path


# --------------------------------------------------------------------------- narrow = today

class TestNarrowUnchanged(WideBase):
    def test_settings_and_limits(self):
        s = offload.settings(self.cfg)
        self.assertEqual(s["reach"], "narrow")
        for k in offload.WIDE_LIMITS:
            self.assertEqual(s[k], offload.DEFAULTS[k])
        s = offload.settings(make_cfg(self.srv.base, reach="Wide", privacy="open"))
        self.assertEqual((s["reach"], s["privacy"]), ("narrow", "strict"))   # only exactly "wide"; open needs wide

    def test_hint_unchanged(self):
        self.assertEqual(offload.hint(MSG, self.cfg, self.lookup, no_sensitive), offload.NOTE)
        self.assertIsNone(offload.hint(PLAIN, self.cfg, self.lookup, no_sensitive))
        loose = make_cfg(self.srv.base, privacy="loose", reach="narrow")
        self.assertEqual(offload.hint(MSG, loose, self.lookup, no_sensitive), offload.NOTE_LOOSE)

    def test_tool_schema_unchanged(self):
        self.assertIs(offload.tool_spec(self.cfg), offload.TOOL)
        loose = offload.tool_spec(make_cfg(self.srv.base, privacy="loose"))
        self.assertNotIn("files", loose["inputSchema"]["properties"])
        self.assertEqual(loose["description"], offload.TOOL_LOOSE_DESCRIPTION)
        self.assertEqual(offload.mcp_instructions(self.cfg), offload.MCP_INSTRUCTIONS)

    def test_files_refused_with_one_line(self):
        path = self.write("notes.txt", "Apples are red. Pears are green.")
        res = self.off().run({"task": "Summarise the text below in one line:", "files": [str(path)]})
        self.assertFalse(res["offloaded"])
        self.assertIn('offload.reach "wide"', res["reason"])
        self.assertNotIn("\n", res["reason"])
        self.assertEqual(self.chat_reqs(), [])


# --------------------------------------------------------------------------- wide: limits, schema, note

class TestWide(WideBase):
    def test_limits(self):
        s = offload.settings(self.wide_cfg())
        self.assertEqual((s["max_task_chars"], s["batch_max"], s["max_tokens_cap"]), (200_000, 16, 16_000))
        s = offload.settings(self.wide_cfg(max_task_chars=90_000))      # an explicit other value wins
        self.assertEqual(s["max_task_chars"], 90_000)

    def test_tool_schema_has_files(self):
        spec = offload.tool_spec(self.wide_cfg())
        self.assertIn("files", spec["inputSchema"]["properties"])
        self.assertEqual(spec["inputSchema"]["properties"]["files"]["maxItems"], 8)
        self.assertTrue(spec["description"].endswith(offload.FILES_DESCRIPTION))

    def test_note_words(self):
        self.assertLessEqual(len(offload.NOTE_WIDE.split()), 70)

    def test_note_for_ordinary_message_only(self):
        cfg = self.wide_cfg()
        self.assertEqual(offload.hint(PLAIN, cfg, self.lookup, no_sensitive), offload.NOTE_WIDE)
        self.assertEqual(offload.hint(MSG, cfg, self.lookup, no_sensitive), offload.NOTE_WIDE)
        self.assertIsNone(offload.hint("/compact and then summarise everything we did today please", cfg,
                                       self.lookup, no_sensitive))
        self.assertIsNone(offload.hint("ok thanks", cfg, self.lookup, no_sensitive))
        self.assertIsNone(offload.hint(PLAIN, cfg, self.lookup, lambda t: ["password"]))
        self.assertIsNone(offload.hint("Reformat this for me please: card 4111 1111 1111 1111 expires 09/29",
                                       cfg, self.lookup))                          # the real loose check
        self.assertIsNone(offload.hint(PLAIN, cfg, lambda n: None, no_sensitive))  # no key: nothing
        self.assertIsNone(offload.hint(PLAIN, self.wide_cfg(enabled=False), self.lookup, no_sensitive))

    def test_plan_note_not_added(self):
        cfg = self.wide_cfg(plan="pro")
        self.assertEqual(offload.hint(PLAIN, cfg, self.lookup, no_sensitive,
                                      reading={"level": 1, "risky": False}), offload.NOTE_WIDE)


# --------------------------------------------------------------------------- wide: files

class TestFiles(WideBase):
    def s(self, **over):
        return offload.settings(self.wide_cfg(**over))

    def test_good_file_attached_by_name(self):
        self.clock.t = time.time()
        text = "Apples are red. Pears are green."
        path = self.write("notes.txt", text)
        for route in ("pa", "pb", "pc"):
            self.srv.default(route, "chat", completion("apples are red and pears are green"))
        res = self.off(self.wide_cfg()).run({"task": "Summarise the text below in one line:", "files": [str(path)]})
        self.assertTrue(res["offloaded"], res)
        user = self.chat_reqs()[0]["body"]["messages"][-1]["content"]
        self.assertIn("notes.txt:\n```\n" + text + "\n```", user)
        self.assertNotIn(str(self.root), user)                    # the name only, never the full path
        with closing(sqlite3.connect(self.dir / "offload.db")) as con:     # closed, so Windows can delete the folder
            rows = con.execute("SELECT file_chars FROM offload WHERE status='done'").fetchall()
        self.assertEqual(rows, [(len(text),)])
        line = offload.status_line(self.wide_cfg(), self.lookup)
        self.assertIn("tokens kept off Claude (estimate", line)
        self.assertIn("file text Claude did not read", line)

    def test_read_rules(self):
        s = self.s()
        name, text = offload.read_task_file(str(self.write("ok.md", "# Title\nbody")), s)
        # write_text writes CRLF on Windows and read_task_file keeps the file's own line endings
        self.assertEqual((name, text.replace("\r\n", "\n")), ("ok.md", "# Title\nbody"))
        refused = {
            "outside": str(self.write("x.txt", "plain words", self.outside)),
            "env": str(self.write(".env", "A=1")),
            "git": str(self.write(".git/config", "[core]")),
            "pem": str(self.write("server.pem", "x")),
            "nul": str(self.write("bin.txt", b"abc\x00def")),
        }
        for why, path in refused.items():
            with self.assertRaises(offload.FileRefused, msg=why):
                offload.read_task_file(path, s)
        big = self.write("big.txt", "a" * 101)
        with self.assertRaises(offload.FileRefused) as e:
            offload.read_task_file(str(big), self.s(max_file_chars=100))
        self.assertIn("big.txt", str(e.exception))
        with self.assertRaises(offload.FileRefused):
            offload.attach_files("Summarise the text below:", [str(big)] * 9, s)      # at most 8

    def test_symlink_out_refused(self):
        target = self.write("x.txt", "plain words", self.outside)
        link = self.root / "link.txt"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not allowed here")
        with self.assertRaises(offload.FileRefused) as e:
            offload.read_task_file(str(link), self.s())
        self.assertIn("outside", str(e.exception))

    def assert_name_refused(self, name):
        path = self.write(name, "plain words about apples")      # harmless text: only the name refuses it
        with self.assertRaises(offload.FileRefused, msg=name) as e:
            offload.read_task_file(str(path), self.s())
        self.assertIn("secret material", str(e.exception), name)

    def test_secret_name_classes(self):
        classes = {
            "token": ["token.json", "tokens.json", "my-Token.txt", "authToken.json", "IDToken.json"],
            "auth": ["auth.json", "Auth_backup.yaml"],
            "secret": ["app_secret.json", "SECRETS.md"],
            "api key": ["api_keys.txt", "API-Key.md", "apiKey.json", "openai_apikey.txt", "key-api.txt"],
            "cred": ["oauth_creds.json", "cred.txt", "my_credentials.yaml"],
            "oauth": ["oauth.json", "google-OAuth-client.json"],
            "private": ["private_terms.txt", "notes.private.md"],
            "password": ["password.txt", "wifi_passwords.csv"],
            "config files": [".claude.json", "settings.local.json", "local.properties", "google-services.json",
                             ".env", ".env.local", ".envrc", ".netrc", ".npmrc", ".pypirc", "id_rsa", "id_rsa.pub",
                             "server.pem", "tls.key", "cert.p12", "cert.pfx"],
        }
        for why, names in classes.items():
            for name in names:
                with self.subTest(why, name=name):
                    self.assert_name_refused(name)

    def test_ordinary_names_pass(self):
        for name in ("notes.txt", "report.json", "keyboard.md", "author.txt", "monkey_api.md", "privacy.md",
                     "tokenizer.py", "keys_of_the_piano.txt"):
            with self.subTest(name):
                path = self.write(name, "plain words about apples")
                self.assertEqual(offload.read_task_file(str(path), self.s())[0], name)

    def fake_links(self, links):
        """Fake symlinks / junctions by name: no real link is made. Every Path.resolve call is recorded."""
        real_target, real_resolve, resolved = offload._link_target, Path.resolve, []

        def target(p):
            return links[p.name] if p.name in links else real_target(p)

        def resolve(p, *a, **k):
            resolved.append(str(p))
            return real_resolve(p, *a, **k)
        for patch in (mock.patch.object(offload, "_link_target", target), mock.patch.object(Path, "resolve", resolve)):
            patch.start()
            self.addCleanup(patch.stop)
        return resolved

    def test_link_to_unc_refused_before_resolving(self):
        resolved = self.fake_links({"far.txt": r"\\farhost\share\notes.txt",
                                    "farext.txt": "\\\\?\\UNC\\farhost\\share\\notes.txt",
                                    "farfwd.txt": "//farhost/share/notes.txt",
                                    "fardev.txt": "\\\\.\\pipe\\farhost",
                                    "farjn": r"\\farhost\share"})
        for given in (self.root / "far.txt", self.root / "farext.txt", self.root / "farfwd.txt",
                      self.root / "fardev.txt", self.root / "farjn" / "notes.txt"):
            with self.subTest(str(given)):
                with self.assertRaises(offload.FileRefused) as e:
                    offload.read_task_file(str(given), self.s())
                self.assertIn("network (UNC)", str(e.exception))
        # neither a faked link nor its UNC target was ever handed to Path.resolve
        links = {"far.txt", "farext.txt", "farfwd.txt", "fardev.txt", "farjn"}
        self.assertFalse([p for p in resolved if "farhost" in p or links & set(Path(p).parts)], resolved)

    def test_root_linked_to_unc_left_out(self):
        resolved = self.fake_links({"netroot": r"\\farhost\share"})
        roots = offload.file_roots({"file_roots": [str(self.dir / "netroot"), str(self.root)]})
        self.assertIn(self.root.resolve(), roots)
        self.assertEqual(len(roots), 2)                              # the working folder and self.root only
        self.assertFalse([p for p in resolved if "farhost" in p or "netroot" in Path(p).parts], resolved)

    def test_faked_local_link_followed(self):
        real = self.write("real.txt", "plain words")
        self.fake_links({"near.txt": "\\\\?\\" + str(real) if os.name == "nt" else str(real),
                         "rel.txt": "real.txt"})
        for given in ("near.txt", "rel.txt"):
            with self.subTest(given):
                name, text = offload.read_task_file(str(self.root / given), self.s())
                self.assertEqual((name, text), (given, "plain words"))

    def test_refused_file_in_run(self):
        path = self.write(".env", "TOKEN=abc")
        res = self.off(self.wide_cfg()).run({"task": "Summarise the text below:", "files": [str(path)]})
        self.assertFalse(res["offloaded"])
        self.assertIn(".env", res["reason"])
        self.assertNotIn("TOKEN", res["reason"])
        self.assertEqual(self.chat_reqs(), [])

    def test_password_in_file_refused_by_gate(self):
        path = self.write("settings.txt", "db_user = app\npassword = hunter2Secret!\n")
        res = self.off(self.wide_cfg(), sensitive=None).run(
            {"task": "Summarise the text below:", "files": [str(path)]})
        self.assertFalse(res["offloaded"])
        self.assertTrue(res["reason"].startswith("file settings.txt:"), res["reason"])
        self.assertNotIn("hunter2", res["reason"])
        self.assertEqual(self.chat_reqs(), [])

    def test_too_large(self):
        path = self.write("long.txt", "word " * 300)
        res = self.off(self.wide_cfg(max_task_chars=500)).run(
            {"task": "Summarise the text below:", "files": [str(path)]})
        self.assertFalse(res["offloaded"])
        self.assertTrue(res["reason"].startswith("too large"), res["reason"])
        self.assertEqual(self.chat_reqs(), [])


# --------------------------------------------------------------------------- privacy "open"

BARE_AMOUNT = "Format these figures as a markdown table: budget 45,000 for hardware, 12,500 for travel, total 57,500."
BROTHER = "Reword this note so it sounds polite: my brother will collect the three boxes from the front desk at noon."
BROTHER_PAID = "Reword this politely: my brother paid 2,400 for the tickets."
ALWAYS_REFUSED = [
    "Format this as JSON: name Asha, card 4111 1111 1111 1111",
    "Reword this message: your OTP is 482913, please do not share it.",
    "Summarise this note: Ravi was diagnosed with diabetes last year.",
    "Should I use Postgres or SQLite here? Compare them in a short table.",
]


class TestOpen(WideBase):
    def gate(self, text, level):
        return offload.gate(text, "", None, privacy=level)

    def test_open_lets_money_and_family_go(self):
        for text in (BARE_AMOUNT, BROTHER, BROTHER_PAID):
            ok, why = self.gate(text, "open")
            self.assertTrue(ok, (text, why))

    def test_open_still_refuses(self):
        for text in ALWAYS_REFUSED:
            for level in ("open", "loose", "strict"):
                self.assertFalse(self.gate(text, level)[0], (level, text))

    def test_loose_and_strict_unchanged(self):
        self.assertFalse(self.gate(BARE_AMOUNT, "loose")[0])
        self.assertFalse(self.gate(BROTHER_PAID, "loose")[0])
        self.assertTrue(self.gate(BROTHER, "loose")[0])
        self.assertFalse(self.gate(BROTHER, "strict")[0])
        self.assertFalse(self.gate(BROTHER_PAID, "strict")[0])

    def test_open_only_with_wide(self):
        self.assertEqual(offload.settings(self.wide_cfg(privacy="open"))["privacy"], "open")
        self.assertEqual(offload.settings(make_cfg(self.srv.base, privacy="open"))["privacy"], "strict")

    def test_hint_uses_open_check(self):
        msg = "Make a table of these: budget 45,000 for hardware and 12,500 for travel, total 57,500 overall"
        self.assertEqual(offload.hint(msg, self.wide_cfg(privacy="open"), self.lookup), offload.NOTE_WIDE)
        self.assertIsNone(offload.hint(msg, self.wide_cfg(privacy="loose"), self.lookup))


# --------------------------------------------------------------------------- savings and providers

class TestStoreAndProviders(WideBase):
    def test_migration_keeps_old_rows(self):
        path = self.dir / "old.db"
        con = sqlite3.connect(path)
        con.execute("""CREATE TABLE offload (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, day TEXT, status TEXT, kind TEXT, quality TEXT,
            provider TEXT, model TEXT, in_tokens INTEGER, out_tokens INTEGER, task_tokens INTEGER,
            answer_tokens INTEGER, ms INTEGER, checks TEXT, claude_model TEXT, saved_usd REAL,
            verdict TEXT, verdict_ts REAL, reason TEXT, spent_usd REAL, cap_tokens INTEGER)""")
        con.execute("INSERT INTO offload (ts, day, status, answer_tokens) VALUES (1.0, '2026-12-01', 'done', 10)")
        con.commit()
        con.close()
        st = offload.Store(path, clock=self.clock)
        t = st.summary()
        self.assertEqual((t["done"], t["answer_tokens"], t["file_chars"]), (1, 10, 0))
        st.add(status="done", answer_tokens=5, file_chars=400)
        t = st.summary()
        self.assertEqual((t["done"], t["answer_tokens"], t["file_chars"]), (2, 15, 400))
        self.assertIn("about 115 tokens kept off Claude", offload._kept_words(t))

    def test_shipped_providers(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        off = cfg["offload"]
        self.assertEqual((off["reach"], off["file_roots"], off["max_file_chars"]), ("narrow", [], 150000))
        names = [p["name"] for p in off["providers"]]
        self.assertEqual(names.index("cerebras"), names.index("groq") + 1)
        cb = off["providers"][names.index("cerebras")]
        self.assertEqual((cb["base_url"], cb["key_env"], cb["models"]),
                         ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", []))
        self.assertIn("api.cerebras.ai", offload.ALLOWED_HOSTS)
        orr = next(p for p in off["providers"] if p["name"] == "openrouter")
        self.assertEqual(orr["catalog"]["free"], "price_zero")
        for pat in ("^moonshotai/kimi", "^z-ai/glm", "^mistralai/"):
            self.assertIn(pat, orr["catalog"]["allow"])

    def test_cerebras_skipped_without_key(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        cfg["offload"]["enabled"] = True
        keys = {"GROQ_API_KEY": "gsk-fake"}
        names = [p["name"] for p in offload.providers_with_key(cfg, keys.get)]
        self.assertIn("groq", names)
        self.assertNotIn("cerebras", names)
        keys["CEREBRAS_API_KEY"] = "csk-fake"
        names = [p["name"] for p in offload.providers_with_key(cfg, keys.get)]
        self.assertIn("cerebras", names)
