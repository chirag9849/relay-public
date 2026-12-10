"""The join of the wide-reach and opt-in offload branches (4 Dec 2026): secret file names, network and device paths,
what the gate reads in a file, the Today line the Relay window reads, `files` next to `tasks`, and strict. Fake HTTP
server only, no network, no real key, a temp data folder per test."""
from __future__ import annotations

import io
import os
import pathlib
import re
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
from tests.test_offload import KEYS, completion, make_cfg  # noqa: E402
from tests.test_offload_wide import WideBase  # noqa: E402

SECRET_NAMES = [".credentials.json", ".git-credentials", ".netrc", ".npmrc", ".pypirc", "id_ed25519", "id_ed25519.pub",
                "id_rsa", "id_ecdsa", "id_dsa", "server.pem", "tls.key", ".env", ".env.local", ".env.production",
                "prod.env", ".pgpass", ".htpasswd", "terraform.tfvars", "kubeconfig", "wallet.dat", "keys.pfx",
                "vault.kdbx", "aws_credentials.txt", "secrets.yml", "Credentials.JSON", ".NPMRC", "id_rsa."]
SECRET_FOLDERS = [".aws/credentials", ".aws/config", ".ssh/known_hosts", ".ssh/anything.txt", ".gnupg/pubring.txt",
                  ".kube/config", ".docker/config.json", "proj/.ssh/notes.txt", ".git/config"]
NETWORK_PATHS = [r"\\server\share\notes.txt", "//server/share/notes.txt", r"\\?\C:\notes.txt", r"\\.\pipe\x",
                 "//?/C:/temp/notes.txt", "//./pipe/x", r"\\192.168.1.5\c$\notes.txt", r"\notes.txt", "  \\\\server\\s\\a.txt"]


class TestSecretNames(WideBase):
    def s(self):
        return offload.settings(self.wide_cfg())

    def test_every_secret_name_is_refused_by_name_before_the_disk_is_touched(self):
        for rel in SECRET_NAMES + SECRET_FOLDERS:
            with self.subTest(rel=rel):
                given = str(self.root / rel)          # the file does not exist: a name refusal says "secret", not "not found"
                with self.assertRaises(offload.FileRefused) as e:
                    offload.read_task_file(given, self.s())
                self.assertIn("secret", str(e.exception))
                self.assertNotIn("not found", str(e.exception))

    def test_the_same_names_are_refused_when_the_file_exists(self):
        for rel in SECRET_NAMES + SECRET_FOLDERS:
            if rel.endswith("."):
                continue
            path = self.write(rel, "plain words only")
            with self.subTest(rel=rel), self.assertRaises(offload.FileRefused):
                offload.read_task_file(str(path), self.s())

    def test_ordinary_text_files_are_still_read(self):
        for rel in ("notes.txt", "README.md", "main.py", "tokenizer.py", "data.csv", "environment.md", "keys.md",
                    "src/app.config.json"):
            path = self.write(rel, "some ordinary words")
            with self.subTest(rel=rel):
                self.assertEqual(offload.read_task_file(str(path), self.s())[1], "some ordinary words")

    def test_a_secret_file_in_a_run_never_reaches_a_provider(self):
        path = self.write(".netrc", "machine example.org login me")
        res = self.off(self.wide_cfg()).run({"task": "Summarise the text below:", "files": [str(path)]})
        self.assertFalse(res["offloaded"])
        self.assertIn("secret", res["reason"])
        self.assertEqual(self.chat_reqs(), [])


class TestNetworkPaths(WideBase):
    def test_unc_and_device_paths_are_refused_by_their_text_alone(self):
        s = offload.settings(self.wide_cfg(file_roots=[]))
        boom = AssertionError("the disk was touched for a network or device path")
        with mock.patch.object(pathlib.Path, "resolve", side_effect=boom), \
                mock.patch.object(pathlib.Path, "stat", side_effect=boom), \
                mock.patch.object(pathlib.Path, "exists", side_effect=boom), \
                mock.patch.object(pathlib.Path, "is_file", side_effect=boom), \
                mock.patch("builtins.open", side_effect=boom), mock.patch("os.stat", side_effect=boom):
            for given in NETWORK_PATHS:
                with self.subTest(given=given), self.assertRaises(offload.FileRefused) as e:
                    offload.read_task_file(given, s)
                self.assertIn("network", str(e.exception))

    def test_a_unc_file_root_in_the_config_is_ignored(self):
        s = offload.settings(self.wide_cfg(file_roots=[r"\\server\share", "//server/share"]))
        seen = []
        real = pathlib.Path.resolve

        def spy(self, *a, **k):
            seen.append(str(self))
            return real(self, *a, **k)

        with mock.patch.object(pathlib.Path, "resolve", spy):
            roots = offload.file_roots(s)
        self.assertFalse([x for x in seen if "server" in x], seen)
        self.assertNotIn("server", " ".join(str(r) for r in roots))

    def test_a_unc_path_in_a_run_is_refused_and_nothing_is_sent(self):
        res = self.off(self.wide_cfg()).run({"task": "Summarise the text below:", "files": [r"\\server\share\a.txt"]})
        self.assertFalse(res["offloaded"])
        self.assertIn("network", res["reason"])
        self.assertEqual(self.chat_reqs(), [])


class TestGateReadsFilesSensibly(WideBase):
    def gate(self, task, files, level="loose"):
        return offload.gate(task, "", None, privacy=level, files=files)

    def test_ordinary_words_inside_a_file_do_not_refuse_it(self):
        text = ("# Meeting notes\nIn this chat we agreed my project needs a run of the tests.\nOpen the browser and "
                "search the web for the answer; you should decide which design is better.\n")
        ok, why = self.gate("Summarise the text below in one line:", [("notes.md", text)])
        self.assertTrue(ok, why)
        # the same words typed in the task are still refused
        self.assertFalse(self.gate("Summarise this chat and my project:", [("a.txt", "plain words")])[0])
        self.assertFalse(self.gate("Search the web and open the browser, then summarise the text below:",
                                   [("a.txt", "plain words")])[0])

    def test_secrets_inside_a_file_are_still_refused(self):
        for text in ("db_user = app\npassword = hunter2Secret!\n", "api_key = sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWx\n",
                     "my card is 4111 1111 1111 1111", "Ravi was diagnosed with diabetes last year.",
                     "Your OTP is 482913."):
            with self.subTest(text=text):
                self.assertFalse(self.gate("Summarise the text below in one line:", [("a.txt", text)])[0])

    def test_a_label_in_the_task_and_a_value_in_the_file_are_read_together(self):
        ok, why = self.gate("Reformat the text below. The password is in the file:", [("a.txt", "Xk9#mQ2$vL7p")])
        self.assertFalse(ok, why)

    def test_the_whole_joined_text_counts_for_the_size_limit(self):
        ok, why = offload.gate("Summarise the text below:", "", None, max_chars=100, privacy="loose",
                               files=[("a.txt", "word " * 50)])
        self.assertFalse(ok)
        self.assertIn("too long", why)

    def test_strict_never_takes_files(self):
        ok, why = self.gate("Summarise the text below in one line:", [("a.txt", "plain words")], level="strict")
        self.assertFalse(ok)
        self.assertIn("loose or open", why)

    def test_the_run_sends_a_file_with_ordinary_words(self):
        self.clock.t = time.time()
        path = self.write("notes.md", "In this chat we agreed my project needs a run of the tests.")
        for route in ("pa", "pb", "pc"):
            self.srv.default(route, "chat", completion("they agreed the project needs a test run"))
        res = self.off(self.wide_cfg()).run({"task": "Summarise the text below in one line:", "files": [str(path)]})
        self.assertTrue(res["offloaded"], res)

    def test_strict_with_wide_reach_refuses_files_and_does_not_offer_them(self):
        path = self.write("notes.txt", "plain words")
        cfg = self.wide_cfg(privacy="strict")
        res = self.off(cfg).run({"task": "Summarise the text below in one line:", "files": [str(path)]})
        self.assertFalse(res["offloaded"])
        self.assertIn("strict never sends local files", res["reason"])
        self.assertEqual(self.chat_reqs(), [])
        spec = offload.tool_spec(cfg)
        self.assertNotIn("files", spec["inputSchema"]["properties"])
        self.assertIn("local files", spec["description"])                       # the strict text is true to this
        self.assertIn("files", offload.tool_spec(self.wide_cfg())["inputSchema"]["properties"])
        note = offload.hint("Why does the server crash when I click Pause twice in a row?", cfg, self.lookup, lambda t: [])
        self.assertEqual(note, offload.NOTE_WIDE_STRICT)
        self.assertNotIn("files", note)


class TestTodayLine(WideBase):
    """The Relay window's Free models card reads `Today N tasks, M tokens kept off Claude` from `relay offload status`."""
    CARD_RX = re.compile(r"(?i)Today (\d+) tasks?, ([\d,]+) tokens kept off Claude")

    def run_status(self, cfg):
        buf = io.StringIO()
        with mock.patch.object(offload, "load_config", return_value=cfg), mock.patch.dict(os.environ, KEYS), \
                redirect_stdout(buf):
            self.assertEqual(offload.cli("status"), 0)
        return buf.getvalue()

    def test_the_real_status_command_prints_the_line_the_card_reads(self):
        self.clock.t = time.time()
        self.store.add(status="done", answer_tokens=1200, file_chars=4000)
        self.store.add(status="done", answer_tokens=300)
        self.store.add(status="refused")
        out = self.run_status(self.wide_cfg())
        m = self.CARD_RX.search(out)
        self.assertIsNotNone(m, out)
        self.assertEqual((m.group(1), m.group(2)), ("2", "2,500"))              # 1,500 answer + 1,000 file tokens
        self.assertRegex(out, r"(?im)^\s*Free offload:\s*(ON|off)\b")

    def test_the_line_is_there_with_zero_tasks_when_a_key_is_set(self):
        m = self.CARD_RX.search(self.run_status(self.wide_cfg()))
        self.assertEqual((m.group(1), m.group(2)), ("0", "0"))

    def test_no_line_while_off_or_without_a_key(self):
        self.assertIsNone(self.CARD_RX.search(self.run_status(self.wide_cfg(enabled=False))))
        buf = io.StringIO()
        with mock.patch.object(offload, "load_config", return_value=self.wide_cfg()), \
                mock.patch("relay.get_key", return_value=None), redirect_stdout(buf):
            offload.cli("status")
        self.assertIsNone(self.CARD_RX.search(buf.getvalue()))


class TestFilesNextToTasks(WideBase):
    def test_a_top_level_files_list_with_tasks_and_no_task_goes_to_each_task(self):
        seen = []

        class Fake:
            def run_batch(self, specs):
                seen.extend(specs)
                return [{"offloaded": False, "reason": "x"} for _ in specs]

        text, is_err = offload.tool_offload(
            {"files": ["a.txt"], "tasks": [{"task": "One"}, {"task": "Two", "files": ["b.txt"]}]}, lambda: Fake())
        self.assertFalse(is_err, text)
        self.assertEqual([s["files"] for s in seen], [["a.txt"], ["b.txt"]])

    def test_a_top_level_task_keeps_the_top_level_files_for_itself(self):
        seen = []

        class Fake:
            def run_batch(self, specs):
                seen.extend(specs)
                return [{"offloaded": False, "reason": "x"} for _ in specs]

        offload.tool_offload({"task": "Top", "files": ["a.txt"], "tasks": [{"task": "One"}]}, lambda: Fake())
        self.assertEqual([(s["task"], s.get("files")) for s in seen], [("Top", ["a.txt"]), ("One", None)])

    def test_files_with_a_bad_tasks_value_is_refused_with_a_message(self):
        text, is_err = offload.tool_offload({"files": ["a.txt"], "tasks": "no"}, lambda: None)
        self.assertTrue(is_err)
        self.assertIn("files", text)

    def test_end_to_end_one_file_for_two_tasks(self):
        self.clock.t = time.time()
        path = self.write("a.txt", "Apples are red.")
        for route in ("pa", "pb", "pc"):
            self.srv.default(route, "chat", completion("apples are red"))
        text, is_err = offload.tool_offload(
            {"files": [str(path)], "tasks": [{"task": "Summarise the text below in one line:"},
                                             {"task": "Reword the text below in one line:"}]},
            lambda: self.off(self.wide_cfg()))
        self.assertFalse(is_err, text)
        sent = [r["body"]["messages"][-1]["content"] for r in self.chat_reqs()]
        self.assertEqual(len(sent), 2)
        self.assertTrue(all("a.txt:\n```\nApples are red.\n```" in s for s in sent), sent)
