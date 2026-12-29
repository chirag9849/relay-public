"""Tests for tools/publish_public.py (shared tool v2). Throwaway temp repos; the public repo is a local bare repo;
gh is faked. No network. Every personal-looking value here is made up (SOMEUSER, SECRETPERSON, Zed Fakeperson)
and paths are built at run time, so this file passes the tool's own scans when it is published."""
import re
import base64
import gzip
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish_public as pp  # noqa: E402

# Built at run time so this file never holds a real-looking key, address or personal path itself.
FAKE_KEY = "gh" + "p_" + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bD1fH3jL5"
AT = "@"
BS = "\\"
DRIVE_C = "C" + ":"
DRIVE_E = "E" + ":"
PERSONAL = DRIVE_C + BS + "Users" + BS + "SOMEUSER" + BS + "thing"
PERSONAL_DOUBLED = PERSONAL.replace(BS, BS + BS)
PERSONAL_FWD = PERSONAL.replace(BS, "/")
MAC_HOME = "/" + "Users" + "/SOMEUSER/Documents"
LINUX_HOME = "/" + "home" + "/SOMEUSER/code"
DRIVE_FOLDER = DRIVE_E + BS + "Someplace" + BS + "Movies"


def _gitleaks_works():
    exe = getattr(pp, "find_gitleaks", lambda: shutil.which("gitleaks"))()
    if not exe:
        return False
    for args in (["dir", "--help"], ["detect", "--help"]):
        try:
            if subprocess.run([exe] + args, capture_output=True, timeout=60).returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            return False
    return False


# Without gitleaks the runner fakes a clean gitleaks run, and the tests that need a real secret scan are skipped,
# so they never pass for the wrong reason.
HAVE_GITLEAKS = _gitleaks_works()
needs_gitleaks = unittest.skipUnless(HAVE_GITLEAKS, "gitleaks is not installed")


def norm(data):
    return data.replace(b"\r\n", b"\n")


def sh(cwd, *cmd):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, env=pp.clean_env())
    if p.returncode:
        raise AssertionError("%s failed: %s" % (cmd, p.stderr.decode()))
    return p.stdout.decode("utf-8", "replace")


class FakeRunner:
    """Real git and gitleaks; fake gh (repo view / create, api releases, release create). Records gh calls and
    git pushes."""
    def __init__(self, existing=False, releases=None, leaks=None):
        self.existing = existing
        self.releases = releases or []
        self.calls = []
        self.snapshots = []
        self.leaks = leaks  # None: real gitleaks if installed, else a clean fake

    def __call__(self, cmd, cwd=None, timeout=300):
        if cmd[0] == "gh":
            self.calls.append(list(cmd))
            if cmd[1:3] == ["repo", "view"]:
                return (0, "ok") if self.existing else (1, "not found")
            if cmd[1:3] == ["repo", "create"]:
                n = sh(cwd, "git", "rev-list", "--count", "HEAD").strip()
                self.snapshots.append(int(n))
                return 0, ""
            if cmd[1] == "api" and "/releases?" in cmd[-1]:
                return 0, json.dumps(self.releases if cmd[-1].endswith("page=1") else [])
            return 0, ""
        if cmd[:2] == ["git", "push"]:
            self.calls.append(list(cmd))
        if cmd[0] == "gitleaks":
            if self.leaks is not None:
                return self.leaks
            if not HAVE_GITLEAKS:
                return 0, "gitleaks faked: not installed"
        return pp.default_run(cmd, cwd=cwd, timeout=timeout)


class CleanLeaks(FakeRunner):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.leaks = (0, "no leaks found")


class Base(unittest.TestCase):
    def setUp(self):
        # The tests may run inside a cloud chat; the guard has its own test (CloudTests).
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CODE_REMOTE", None)
        self.dir = tempfile.mkdtemp(prefix="pptest_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.assets = {}
        d = self.dir
        sh(d, "git", "init", "-q", "-b", "main")
        sh(d, "git", "remote", "add", "origin", "https://github.com/testowner/demo.git")
        self.write("README.md", "hello\n")
        self.write("app.py", "print('hi')\n")
        self.write("PROGRESS.md", "private notes\n")
        self.write(".publicignore", "PROGRESS.md\n.publiccheck\n.publicignore\n")
        self.write(".publiccheck", "# words\nSECRETPERSON\nre:Users[\\\\/]+SOMEUSER\n")
        self.commit()

    def write(self, name, text, root=None):
        p = os.path.join(root or self.dir, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "wb" if isinstance(text, bytes) else "w"
        with open(p, mode, **({} if mode == "wb" else {"encoding": "utf-8", "newline": ""})) as f:
            f.write(text)

    def commit(self, root=None, msg="x"):
        sh(root or self.dir, "git", "add", "-A")
        sh(root or self.dir, "git", "-c", "user.name=t", "-c", "user.email=t.example", "commit", "-q",
           "--allow-empty", "-m", msg)

    def fetch(self, cmd, path):
        aid = cmd[-1].rsplit("/", 1)[-1]
        with open(path, "wb") as f:
            f.write(self.assets[aid])
        return 0, ""

    def go(self, argv, runner=None, typed="demo"):
        out = []
        r = runner or FakeRunner()
        rc = pp.main(["--repo", self.dir] + argv, run=r, input_fn=lambda _p: typed, out=out.append,
                     fetch=self.fetch)
        return rc, "\n".join(out), r

    # A public repo as a local bare repo, built from a list of commits: [(files dict, message, (name, email))].
    def public_repo(self, commits, tags=()):
        bare = os.path.join(tempfile.mkdtemp(prefix="pppub_"), "demo-public.git")
        self.addCleanup(shutil.rmtree, os.path.dirname(bare), True)
        sh(None, "git", "init", "-q", "--bare", "-b", "main", bare)
        work = tempfile.mkdtemp(prefix="ppwork_")
        self.addCleanup(shutil.rmtree, work, True)
        sh(work, "git", "init", "-q", "-b", "main")
        shas = []
        for files, msg, who in commits:
            for name, text in files.items():
                if text is None:
                    os.remove(os.path.join(work, name))
                else:
                    self.write(name, text, root=work)
            sh(work, "git", "add", "-A")
            sh(work, "git", "-c", "user.name=%s" % who[0], "-c", "user.email=%s" % who[1], "commit", "-q",
               "--allow-empty", "-m", msg)
            shas.append(sh(work, "git", "rev-parse", "HEAD").strip())
        for name, idx, message in tags:
            if message:
                sh(work, "git", "-c", "user.name=%s" % BOTW[0], "-c", "user.email=%s" % BOTW[1],
                   "tag", "-a", name, shas[idx], "-m", message)
            else:
                sh(work, "git", "tag", name, shas[idx])
        sh(work, "git", "push", "-q", bare, "main", "--tags")
        return bare


BOTW = ("Public release", "noreply" + "@users.noreply.github.com")  # the release bot, asserted below


class Tests(Base):
    def test_dry_run_lists_files_and_leaves_out_ignored(self):
        rc, text, r = self.go([])
        self.assertEqual(rc, 0, text)
        public = text.split("Files left out")[0]
        self.assertIn("README.md", public)
        self.assertIn("app.py", public)
        self.assertNotIn("PROGRESS.md", public)
        left = text.split("Files left out")[1]
        self.assertIn("PROGRESS.md", left)
        self.assertIn(".publiccheck", left)
        self.assertEqual(r.calls, [])
        self.assertIn("Summary: none", text)

    @needs_gitleaks
    def test_fake_key_blocks(self):
        self.write("conf.py", 'token = "%s"\n' % FAKE_KEY)
        self.commit()
        rc, text, _ = self.go([])
        self.assertEqual(rc, 1)
        self.assertIn("gitleaks found secrets", text)

    def scripted_gitleaks(self, answers):
        base, seen, answers = FakeRunner(), [], list(answers)

        def run(cmd, cwd=None, timeout=300):
            if cmd[0] == "gitleaks":
                seen.append(list(cmd))
                return answers.pop(0)
            return base(cmd, cwd, timeout)
        return run, seen

    def test_gitleaks_error_is_not_called_a_finding(self):
        run, _ = self.scripted_gitleaks([(1, "Error: unable to read the config file")])
        rc, text, _ = self.go([], runner=run)
        self.assertEqual(rc, 1)
        self.assertIn("gitleaks could not run", text)
        self.assertNotIn("found secrets", text)

    def test_gitleaks_crash_reads_could_not_run(self):
        run, _ = self.scripted_gitleaks([(2, "panic: runtime error")])
        rc, text, _ = self.go([], runner=run)
        self.assertIn("gitleaks could not run (exit 2)", text)
        self.assertNotIn("found secrets", text)

    def test_only_the_leak_exit_code_is_a_finding(self):
        run, seen = self.scripted_gitleaks([(pp.LEAKS_FOUND, "leaks found: 1")])
        rc, text, _ = self.go([], runner=run)
        self.assertEqual(rc, 1)
        self.assertIn("gitleaks found secrets", text)
        self.assertEqual(seen[0][-2:], ["--exit-code", str(pp.LEAKS_FOUND)])

    def test_old_gitleaks_without_dir_falls_back_to_detect(self):
        old = (1, 'Error: unknown command "dir" for "gitleaks"')
        run, seen = self.scripted_gitleaks([old, (0, "no leaks found")])
        rc, text, _ = self.go([], runner=run)
        self.assertEqual(rc, 0, text)
        self.assertEqual(seen[1][:3], ["gitleaks", "detect", "--no-git"])
        self.assertIn("--exit-code", seen[1])
        run, _ = self.scripted_gitleaks([old, (pp.LEAKS_FOUND, "leaks found: 1")])
        rc, text, _ = self.go([], runner=run)
        self.assertEqual(rc, 1)
        self.assertIn("gitleaks found secrets", text)
        run, _ = self.scripted_gitleaks([old, (2, "Error: bad flag")])
        rc, text, _ = self.go([], runner=run)
        self.assertEqual(rc, 1)
        self.assertIn("gitleaks could not run", text)

    def test_old_gitleaks_gets_the_ignore_file_for_the_scan_only(self):
        self.write(".gitleaksignore", "conf.py:generic-api-key:1\n")
        self.write(".publicignore", "PROGRESS.md\n.publiccheck\n.publicignore\n.gitleaksignore\n")
        self.commit()
        present = []

        def run(cmd, cwd=None, timeout=300):
            if cmd[0] == "gitleaks":
                if cmd[1] == "dir":
                    return 1, 'Error: unknown command "dir" for "gitleaks"'
                present.append(os.path.isfile(os.path.join(cwd, ".gitleaksignore")))
                return 0, "no leaks"
            return FakeRunner()(cmd, cwd, timeout)
        out_dir = os.path.join(tempfile.mkdtemp(prefix="ppout_"), "copy")
        self.addCleanup(shutil.rmtree, os.path.dirname(out_dir), True)
        rc, text, _ = self.go(["--out", out_dir], runner=run)
        self.assertEqual(rc, 0, text)
        self.assertEqual(present, [True])
        self.assertFalse(os.path.exists(os.path.join(out_dir, ".gitleaksignore")))

    def test_missing_gitleaks_blocks(self):
        run, _ = self.scripted_gitleaks([(127, "not found")])
        rc, text, _ = self.go([], runner=run)
        self.assertEqual(rc, 1)
        self.assertIn("gitleaks could not run", text)

    def test_non_ascii_and_spaced_names_are_copied(self):
        self.write("docs/Caf\u00e9 notes.md", "public text\n")
        self.write("na\u00efve/SECRETPERSON.md", "SECRETPERSON\n")
        self.commit()
        rc, text, _ = self.go([], runner=CleanLeaks())
        self.assertEqual(rc, 1, text)
        self.assertIn("na\u00efve/SECRETPERSON.md:1 matches", text)
        self.assertIn("file name na\u00efve/SECRETPERSON.md", text)
        self.assertIn("docs/Caf\u00e9 notes.md", text.split("Files left out")[0])
        self.assertNotIn("\\303", text)

    def test_personal_path_blocks(self):
        self.write("notes.txt", "see %s\n" % PERSONAL)
        self.commit()
        rc, text, _ = self.go([], runner=CleanLeaks())
        self.assertEqual(rc, 1)
        self.assertIn("notes.txt:1", text)

    def test_wrong_confirmation_refuses(self):
        rc, text, r = self.go(["--publish"], typed="nope", runner=CleanLeaks())
        self.assertEqual(rc, 3)
        self.assertEqual(r.calls, [["gh", "repo", "view", "testowner/demo-public"]])

    def test_new_public_repo_is_single_commit_by_the_bot(self):
        rc, text, r = self.go(["--publish"], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        create = [c for c in r.calls if c[1:3] == ["repo", "create"]]
        self.assertEqual(len(create), 1)
        self.assertIn("testowner/demo-public", create[0])
        self.assertIn("--public", create[0])
        self.assertEqual(r.snapshots, [1])

    def test_dirty_tree_refuses(self):
        self.write("app.py", "changed\n")
        rc, text, r = self.go(["--publish"])
        self.assertEqual(rc, 2)
        self.assertIn("uncommitted", text)
        self.assertEqual(r.calls, [])

    def asset(self, data=None, name="a.zip"):
        if data is None:  # a real zip: a .zip that does not open is reported (3 Dec 2026)
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w") as zf:
                zf.writestr("readme.txt", "not personal\n")
            data = bio.getvalue()
        path = os.path.join(tempfile.mkdtemp(prefix="pprel_"), name)
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_release(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## v1.0.0 - 2026-01-01\n\n- First.\n")
        self.commit()
        asset = self.asset()
        rc, text, r = self.go(["--release", "v1.0.0", asset], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        rel = [c for c in r.calls if c[1:3] == ["release", "create"]]
        self.assertEqual(len(rel), 1)
        self.assertIn(asset, rel[0])
        self.assertIn("--notes-file", rel[0])
        self.assertNotIn("--generate-notes", rel[0])
        self.assertNotIn("--prerelease", rel[0])

    def test_a_test_release_is_never_latest(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## v1.0.0 - 2026-01-01\n\n- First.\n")
        self.commit()
        rc, text, r = self.go(["--release", "v1.0.0-mac.1", self.asset()], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        rel = [c for c in r.calls if c[1:3] == ["release", "create"]]
        self.assertIn("--prerelease", rel[0])

    def test_release_without_changelog_uses_github_notes(self):
        rc, text, r = self.go(["--release", "v1.0.0", self.asset()], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        rel = [c for c in r.calls if c[1:3] == ["release", "create"]]
        self.assertIn("--generate-notes", rel[0])
        self.assertIn("--notes-file", rel[0])

    def test_release_missing_from_changelog_stops(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## v0.9.0\n\n- Old.\n")
        self.commit()
        rc, text, r = self.go(["--release", "v1.0.0", self.asset()], runner=CleanLeaks())
        self.assertEqual(rc, 2)
        self.assertIn("no '## v1.0.0' section", text)
        self.assertEqual(r.calls, [])

    def test_personal_word_in_a_release_file_blocks(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## v1.0.0\n\n- First.\n")
        self.commit()
        asset = self.asset(b"MZ\0\0" + "Copyright SECRETPERSON".encode("utf-16-le"), name="a.exe")
        rc, text, r = self.go(["--release", "v1.0.0", asset], runner=CleanLeaks())
        self.assertEqual(rc, 1)
        self.assertIn("release file a.exe matches SECRETPERSON", text)
        self.assertEqual(r.calls, [])

    def test_personal_path_in_a_release_exe_blocks(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## v1.0.0\n\n- First.\n")
        self.commit()
        pdb = DRIVE_E + BS + "Someplace" + BS + "obj" + BS + "Release" + BS + "app.pdb"
        asset = self.asset(b"MZ\x90\0" + pdb.encode("utf-8") + b"\0\0", name="app.exe")
        rc, text, _ = self.go(["--release", "v1.0.0", asset], runner=CleanLeaks())
        self.assertEqual(rc, 1, text)
        self.assertIn("release file app.exe personal path", text)

    def test_release_files_without_release_stop(self):
        rc, text, _ = self.go([self.asset()], runner=CleanLeaks())
        self.assertEqual(rc, 2)
        self.assertIn("without --release", text)


class ReplaceTests(Base):
    """Copy-only cleaning with .publicreplace and allow: lines. Fakes only."""
    def setUp(self):
        super().setUp()
        self.write("LICENSE", "Copyright Zed Fakeperson\n")
        self.write("app.py", "print('hi')  # Zed Fakeperson\n")
        self.write("docs/a.md", "phone 98765 43210\nZed Fakeperson\n")
        self.write("bin.dat", b"plain bytes\0\1\2")
        self.write(".publiccheck", "# words\nZed Fakeperson\nre:(?<![\\d])98765 43210\n"
                   "re:[\\w.+-]+" + AT + "[\\w-]+(\\.[\\w-]+)+\nallow:someone" + AT + "example.com\n")
        self.commit()

    def go(self, argv, runner=None, typed="demo"):
        return super().go(argv, runner=runner or CleanLeaks(), typed=typed)

    def copy_of(self, argv=()):
        out_dir = os.path.join(tempfile.mkdtemp(prefix="ppout_"), "copy")
        self.addCleanup(shutil.rmtree, os.path.dirname(out_dir), True)
        rc, text, _ = self.go(list(argv) + ["--out", out_dir])
        seen = {}
        for full, rel in pp.walk_files(out_dir):
            with open(full, "rb") as f:
                seen[rel] = f.read()
        return rc, text, seen

    def private(self, name):
        with open(os.path.join(self.dir, name), "rb") as f:
            return f.read()

    def rules(self, text):
        self.write(".publicreplace", text)
        self.commit()

    def test_without_rules_the_name_blocks(self):
        rc, text, _ = self.go([])
        self.assertEqual(rc, 1)
        self.assertIn("LICENSE:1", text)

    def test_replace_changes_copy_never_source(self):
        self.rules("# rules\nZed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        before = {n: self.private(n) for n in ("LICENSE", "app.py", "docs/a.md", "bin.dat")}
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertEqual(norm(seen["LICENSE"]), b"Copyright Project contributors\n")
        self.assertIn(b"Project contributors", seen["app.py"])
        self.assertEqual(seen["bin.dat"], before["bin.dat"])
        for n, data in before.items():
            self.assertEqual(self.private(n), data)
        self.assertIn("Replacements in the public copy only (4)", text)
        self.assertIn("LICENSE: 1 x", text)
        self.assertIn("3 x Zed Fakeperson => Project contributors  (3 file(s))", text)
        self.assertEqual(sh(self.dir, "git", "status", "--porcelain"), "")

    def test_binary_file_is_scanned_for_words(self):
        self.write("bin.dat", b"Zed Fakeperson\0\1\2")
        self.rules("[LICENSE] Zed Fakeperson => Project contributors\n?Zed Fakeperson => Project contributors\n"
                   "98765 43210 => 00000 00000\n")
        rc, text, _ = self.go([])
        self.assertEqual(rc, 1)
        self.assertIn("bin.dat (binary) matches Zed Fakeperson", text)

    def test_path_limited_rule(self):
        self.rules("[LICENSE] Zed Fakeperson => Project contributors\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 1)
        self.assertEqual(norm(seen["LICENSE"]), b"Copyright Project contributors\n")
        self.assertIn(b"Zed Fakeperson", seen["app.py"])
        self.assertIn("app.py:1", text)
        self.assertNotIn("LICENSE:1", text)

    def test_path_glob_with_folder(self):
        self.rules("[docs/*.md] re:\\d{5} \\d{5} => 00000 00000\nZed Fakeperson => Project contributors\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertIn(b"00000 00000", seen["docs/a.md"])

    def test_regex_rule(self):
        self.rules("re:Zed\\s+Fake\\w+ => Project contributors\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(norm(seen["LICENSE"]), b"Copyright Project contributors\n")
        self.assertEqual(rc, 1)
        self.assertIn("docs/a.md:1 matches", text)

    def test_empty_replacement_drops_the_line(self):
        self.rules("[docs/a.md] re:(?m)^Zed Fakeperson\\n =>\n"
                   "Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertEqual(norm(seen["docs/a.md"]), b"phone 00000 00000\n")
        self.assertEqual(norm(self.private("docs/a.md")), b"phone 98765 43210\nZed Fakeperson\n")

    def test_crlf_file_matches_a_newline_rule_and_keeps_crlf(self):
        # Gap d: a rule written with \n did nothing on a Windows (CRLF) file before.
        self.write("docs/a.md", "phone 98765 43210\r\nZed Fakeperson\r\nend\r\n")
        self.rules("[docs/a.md] re:(?m)^Zed Fakeperson\\n =>\n"
                   "Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertEqual(seen["docs/a.md"], b"phone 00000 00000\r\nend\r\n")

    def test_crlf_rule_with_dollar_sign(self):
        self.write("docs/a.md", "phone 98765 43210\r\nname: Zed Fakeperson\r\n")
        self.rules("[docs/a.md] re:(?m)^name: .*$ => name: someone\n"
                   "Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertEqual(seen["docs/a.md"], b"phone 00000 00000\r\nname: someone\r\n")

    def test_rule_that_matches_nothing_fails(self):
        self.rules("Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n"
                   "Nobody Atall => x\n[nowhere/*.md] Zed => y\n")
        rc, text, _ = self.go([])
        self.assertEqual(rc, 1)
        self.assertIn(".publicreplace line 3 matched nothing: Nobody Atall => x", text)
        self.assertIn(".publicreplace line 4 matched nothing", text)
        self.assertIn("0 x Nobody Atall => x  (0 file(s))", text)

    def test_optional_rule_may_match_nothing(self):
        self.rules("Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n"
                   "?Nobody Atall => x\n[nowhere/*.md] ?Zed => y\n? re:Gone\\d+ => z\n")
        rc, text, _ = self.go([])
        self.assertEqual(rc, 0, text)
        self.assertIn("0 x ?Nobody Atall => x", text)

    def test_utf16_and_cp1252_text_files_are_replaced_and_kept(self):
        self.write("win.ps1", b"\xff\xfe" + "# by Zed Fakeperson\r\n".encode("utf-16-le"))
        self.write("old.bat", "rem caf\u00e9 by Zed Fakeperson\r\n".encode("cp1252"))
        self.rules("Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertEqual(seen["win.ps1"], b"\xff\xfe" + "# by Project contributors\r\n".encode("utf-16-le"))
        self.assertEqual(seen["old.bat"], "rem caf\u00e9 by Project contributors\r\n".encode("cp1252"))

    def test_word_in_a_utf16_text_file_blocks(self):
        self.write("win.ps1", b"\xff\xfe" + "# by SECRETPERSON\r\n".encode("utf-16-le"))
        self.write(".publiccheck", "SECRETPERSON\n")
        self.commit()
        rc, text, _ = self.go([])
        self.assertIn("win.ps1:1 matches SECRETPERSON", text)

    def test_allow_suppresses_only_exact_string(self):
        self.rules("Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        self.write("ok.txt", "mail someone" + AT + "example.com\n")
        self.commit()
        rc, text, _ = self.go([])
        self.assertEqual(rc, 0, text)
        self.write("ok.txt", "mail someone" + AT + "example.com and other" + AT + "example.com\n")
        self.commit()
        rc, text, _ = self.go([])
        self.assertEqual(rc, 1)
        self.assertIn("ok.txt:1", text)

    def test_publicreplace_never_reaches_copy(self):
        self.rules("Zed Fakeperson => Project contributors\n98765 43210 => 00000 00000\n")
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertNotIn(".publicreplace", seen)
        self.assertIn(".publicreplace", text.split("Files left out")[1])
        self.assertNotIn(".publicreplace", text.split("Files left out")[0])

    def test_publicreplace_left_out_even_if_not_in_publicignore(self):
        self.write(".publicignore", "PROGRESS.md\n")
        self.rules("Zed Fakeperson => Project contributors\n")
        files, left = pp.plan(pp.default_run, self.dir)
        self.assertIn(".publicreplace", left)
        self.assertNotIn(".publicreplace", files)

    def test_remaining_finding_still_blocks(self):
        self.write(".publicreplace", "Zed Fakeperson => Project contributors\n")
        self.write("extra.txt", "token = %s\n" % FAKE_KEY)
        self.commit()
        rc, text, _ = super().go([])
        self.assertEqual(rc, 1)
        if HAVE_GITLEAKS:
            self.assertIn("gitleaks found secrets", text)
        self.assertIn("docs/a.md:1", text)

    def test_bad_rule_line_stops(self):
        self.rules("no arrow here\n")
        rc, text, _ = self.go([])
        self.assertEqual(rc, 2)
        self.assertIn("publicreplace", text)

    def test_crlf_control_files_are_read(self):
        self.write(".publiccheck", "Zed Fakeperson\r\nre:(?<![\\d])98765 43210\r\n")
        self.write(".publicreplace", "Zed Fakeperson => Project contributors\r\n98765 43210 => 00000 00000\r\n")
        self.commit()
        rc, text, seen = self.copy_of()
        self.assertEqual(rc, 0, text)
        self.assertEqual(norm(seen["LICENSE"]), b"Copyright Project contributors\n")


class OverlayNameOut(Base):
    def saved(self, argv=(), runner=None):
        out_dir = os.path.join(tempfile.mkdtemp(prefix="ppout_"), "copy")
        self.addCleanup(shutil.rmtree, os.path.dirname(out_dir), True)
        rc, text, r = self.go(list(argv) + ["--out", out_dir], runner=runner or CleanLeaks())
        return rc, text, r, out_dir

    def test_overlay_replaces_and_adds_in_the_copy_only(self):
        self.write(".publicoverlay/README.md", "public readme\n")
        self.write(".publicoverlay/docs/extra.md", "added\n")
        self.commit()
        rc, text, _, out_dir = self.saved()
        self.assertEqual(rc, 0, text)
        with open(os.path.join(out_dir, "README.md"), "rb") as f:
            self.assertEqual(norm(f.read()), b"public readme\n")
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "docs", "extra.md")))
        self.assertFalse(os.path.exists(os.path.join(out_dir, ".publicoverlay")))
        self.assertIn("README.md (replaced)", text)
        self.assertIn("docs/extra.md (added)", text)
        with open(os.path.join(self.dir, "README.md"), "rb") as f:
            self.assertEqual(norm(f.read()), b"hello\n")
        self.assertIn(".publicoverlay/README.md", text.split("Files left out")[1])

    def test_overlay_files_are_scanned_and_replaced(self):
        self.write(".publicoverlay/README.md", "by SECRETPERSON\n")
        self.commit()
        rc, text, _, _ = self.saved()
        self.assertEqual(rc, 1)
        self.assertIn("README.md:1 matches SECRETPERSON", text)
        self.write(".publicreplace", "SECRETPERSON => someone\n")
        self.commit()
        rc, text, _, _ = self.saved()
        self.assertEqual(rc, 0, text)

    def test_overlay_may_not_publish_control_files(self):
        self.write(".publicoverlay/.publiccheck", "x\n")
        self.commit()
        rc, text, _, _ = self.saved()
        self.assertEqual(rc, 2)
        self.assertIn("may not be published", text)

    def test_publicname_sets_the_public_repo(self):
        self.write(".publicname", "# public name\nshiny-demo\n")
        self.commit()
        rc, text, r = self.go(["--publish"], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        create = [c for c in r.calls if c[1:3] == ["repo", "create"]]
        self.assertIn("testowner/shiny-demo", create[0])
        self.assertIn(".publicname", text.split("Files left out")[1])
        rc, text, r = self.go(["--public-name", "other"], runner=CleanLeaks())
        self.assertIn("testowner/other", text)

    def test_bad_publicname_stops(self):
        self.write(".publicname", "two words\n")
        self.commit()
        rc, text, _ = self.go([], runner=CleanLeaks())
        self.assertEqual(rc, 2)
        self.assertIn(".publicname", text)

    def test_out_saves_the_clean_copy_even_when_blocked(self):
        self.write("notes.txt", "see %s\n" % PERSONAL)
        self.commit()
        rc, text, r, out_dir = self.saved()
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "app.py")))
        self.assertFalse(os.path.exists(os.path.join(out_dir, "PROGRESS.md")))
        self.assertEqual(r.calls, [])

    def test_out_refuses_a_full_folder(self):
        full = tempfile.mkdtemp(prefix="ppfull_")
        self.addCleanup(shutil.rmtree, full, True)
        open(os.path.join(full, "x"), "w").close()
        rc, text, _ = self.go(["--out", full], runner=CleanLeaks())
        self.assertEqual(rc, 2)
        self.assertIn("not empty", text)

    def test_out_never_publishes_in_any_mode(self):
        for mode in (["--publish"], ["--fresh-history"], ["--release", "v1.0.0"]):
            rc, text, r, out_dir = self.saved(mode)
            self.assertEqual(rc, 0, text)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "README.md")))
            self.assertFalse(os.path.exists(os.path.join(out_dir, ".publiccheck")))
            self.assertEqual(r.calls, [])
            self.assertIn("never publishes", text)


class WordTests(unittest.TestCase):
    """Gap c: word edges, file names, split, reversed and base64 forms. Made-up words only."""
    def hits(self, words, text, **kw):
        c = pp.Checks.of(words=words, **kw)
        return [m for _k, m in pp.scan_text("f", text, c)]

    def test_short_word_edges(self):
        w = ["QXZ"]
        self.assertTrue(self.hits(w, "course QXZ_T8 starts"))   # \b missed this: "_" is a word character
        self.assertTrue(self.hits(w, "QXZ2 and QXZ-1"))
        self.assertTrue(self.hits(w, "path/qxz/file"))
        self.assertTrue(self.hits(w, "myQxzPath"))              # camelCase hump
        self.assertTrue(self.hits(w, "the QXZs"))               # plural
        self.assertFalse(self.hits(w, "aqxzb"))                  # inside a longer word: not this word
        self.assertFalse(self.hits(w, "QXZY"))

    def test_long_word_matches_anywhere(self):
        self.assertTrue(self.hits(["Zedfake"], "zedfakeperson"))
        self.assertTrue(self.hits(["Zedfake"], "xZEDFAKEx"))

    def test_sub_and_edge_prefixes(self):
        path = os.path.join(tempfile.mkdtemp(prefix="ppchk_"), ".publiccheck")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, "w") as f:
            f.write("sub:QXZ\nedge:Zedfake\n")
        c = pp.Checks(path)
        self.assertTrue(pp.scan_text("f", "aqxzb", c))
        self.assertFalse(pp.scan_text("f", "zedfakeperson", c))
        self.assertTrue(pp.scan_text("f", "zedfake_person", c))

    def test_split_word_in_source_is_found(self):
        for src in ['x = "ZEDFA" + "KE"', "x = 'ZED' + 'FAKE'", 'x = "Z" "EDFAKE"', 'x = ["ZEDF", "AKE"]',
                    "$x = 'ZE' . 'DFAKE';", 'p = "C:\\\\" + "ZEDFAK" + "E"', 'x = f"ZEDFA" + f"KE"',
                    'x = "ZE" + "DF" + "AKE"', "x = `ZEDF` + `AKE`"]:
            found = self.hits(["Zedfake"], src)
            self.assertTrue(found, src)
            self.assertIn("(split)", found[0], src)

    def test_split_short_word_keeps_edges(self):
        self.assertTrue(self.hits(["QXZ"], 'a = "QX" + "Z"'))
        self.assertFalse(self.hits(["QXZ"], 'a = "AQX" + "Z"'))

    def test_reversed_and_base64(self):
        self.assertIn("(reversed)", self.hits(["Zedfake"], "x = 'ekafdez'")[0])
        for k in range(3):
            enc = base64.b64encode(b"ab"[:k] + b"Zedfake" + b"!").decode()
            self.assertTrue(any("(base64)" in h for h in self.hits(["Zedfake"], "v = '%s'" % enc)), (k, enc))
        enc = base64.b64encode(b"zedfake").decode()
        self.assertTrue(self.hits(["Zedfake"], enc))

    def test_regex_rules_run_as_written(self):
        self.assertTrue(self.hits([], "ab12", regexes=[r"\bab\d+"]))
        self.assertFalse(self.hits([], "xab12", regexes=[r"\bab\d+"]))

    def test_slash_only_rule_is_a_lint_finding(self):
        path = os.path.join(tempfile.mkdtemp(prefix="ppchk_"), ".publiccheck")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, "w") as f:
            f.write("re:Users[\\/]+SOMEUSER\nre:E:[/]+Some Folder\nre:Users[\\\\/]+SOMEONE\n")
        c = pp.Checks(path)
        self.assertEqual(len(c.lint), 2)
        self.assertIn("re:Users[\\\\/]+SOMEUSER", c.lint[0])
        self.assertIn("re:E:[\\\\/]+Some Folder", c.lint[1])


class PathTests(unittest.TestCase):
    """Gap b: personal folders, whatever the separator, in text, file names and binaries."""
    def paths(self, text, allowpaths=()):
        c = pp.Checks.of(allowpaths=allowpaths)
        return [m for k, m in pp.scan_text("f", text, c) if k == "path"]

    def test_personal_forms_are_found(self):
        for p in (PERSONAL, PERSONAL_DOUBLED, PERSONAL_FWD, MAC_HOME, LINUX_HOME, DRIVE_FOLDER,
                  DRIVE_FOLDER.replace(BS, BS + BS), DRIVE_FOLDER.replace(BS, "/"),
                  "%HOMEDRIVE%" + BS + "Users" + BS + "SOMEUSER" + BS + "x",
                  "file:///" + PERSONAL_FWD, "c" + ":" + BS + "users" + BS + "someuser"):
            self.assertTrue(self.paths('x = "%s"' % p), p)

    def test_generic_forms_pass(self):
        for p in (DRIVE_C + BS + "Users" + BS + "you" + BS + "x", DRIVE_C + BS + "Users" + BS + "YourName" + BS + "x",
                  DRIVE_C + BS + "Users" + BS + "First Last" + BS + "x",
                  DRIVE_C + BS + "Program Files" + BS + "App" + BS + "a.exe",
                  DRIVE_C + BS + "Program Files (x86)" + BS + "App", DRIVE_C + BS + "Windows" + BS + "System32",
                  DRIVE_C + BS + "path" + BS + "to" + BS + "relay", "D:" + BS + "Steam" + BS + "x",
                  "/" + "home" + "/user/x", "/" + "home" + "/runner/work", "/" + "Users" + "/runner/x",
                  "%USERPROFILE%" + BS + "x", "$env:USERPROFILE" + BS + "x",
                  DRIVE_C + BS + "Users" + BS + "%USERNAME%" + BS + "x", "/" + "usr/local/bin", "/" + "opt/x",
                  "https://example.com/home/page", "https://api.example.com/Users/someone", "10:30 a:b"):
            self.assertEqual(self.paths('x = "%s"' % p), [], p)

    def test_allowpath_prefix_and_regex(self):
        self.assertEqual(self.paths(DRIVE_FOLDER, allowpaths=[DRIVE_E + BS + "Someplace"]), [])
        self.assertEqual(self.paths(DRIVE_FOLDER.replace(BS, BS + BS), allowpaths=[DRIVE_E + "/Someplace"]), [])
        self.assertTrue(self.paths(DRIVE_FOLDER, allowpaths=[DRIVE_E + BS + "Some"]))  # whole parts only
        self.assertEqual(self.paths(DRIVE_FOLDER, allowpaths=["re:^" + DRIVE_E + r"\\Some"]), [])

    def test_allowpath_lines_in_publiccheck(self):
        path = os.path.join(tempfile.mkdtemp(prefix="ppchk_"), ".publiccheck")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, "w") as f:
            f.write("allowpath:" + DRIVE_E + BS + "Someplace\nallowpath:re:SOMEUSER" + BS + BS + "thing$\n")
        c = pp.Checks(path)
        self.assertEqual([m for k, m in pp.scan_text("f", DRIVE_FOLDER + " " + PERSONAL, c) if k == "path"], [])

    def test_utf16_inside_a_binary(self):
        data = b"\0\1\2MZ" + ("x" + PERSONAL).encode("utf-16-le") + b"\0\0"
        found = pp.scan_blob("app.exe", data, pp.Checks.of())
        self.assertTrue([m for k, m in found if k == "path"], found)
        data = b"\0\1\2M" + PERSONAL_DOUBLED.encode("utf-16-le")
        self.assertTrue(pp.scan_blob("app.exe", data, pp.Checks.of()))

    def test_random_binary_is_quiet(self):
        import random
        rnd = random.Random(7)
        data = bytes(rnd.randrange(256) for _ in range(200000))
        self.assertEqual([m for k, m in pp.scan_blob("r.bin", data, pp.Checks.of()) if k == "path"], [])

    def test_file_name_is_scanned(self):
        found = pp.scan_name("docs/SECRETPERSON-notes.md", pp.Checks.of(words=["SECRETPERSON"]))
        self.assertTrue(found)

    def test_tool_and_tests_pass_their_own_scan(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for name in ("publish_public.py", "test_publish_public.py", "test_release_assets.py"):
            p = os.path.join(here, name)
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    self.assertEqual(pp.scan_blob(name, f.read(), pp.Checks.of()), [], name)


class HistoryTests(Base):
    """Gap a: the public repo's history, tags and releases; --check-public, --publish refusal, --fresh-history."""
    def setUp(self):
        super().setUp()
        self.write("CHANGELOG.md", "# Changelog\n\n## v2.0.0\n\n- New.\n")
        self.commit()

    def check(self, bare, runner=None):
        return self.go(["--check-public", "--public-url", bare], runner=runner or CleanLeaks())

    def test_clean_public_repo_passes(self):
        bare = self.public_repo([({"README.md": "hi\n"}, "Public release from abc", BOTW)])
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 0, text)
        self.assertIn("0 finding(s)", text)

    def test_word_removed_by_a_later_commit_is_still_found(self):
        bare = self.public_repo([({"a.md": "by SECRETPERSON\n"}, "Public release from abc", BOTW),
                                 ({"a.md": "by someone\n"}, "Update from def", BOTW)])
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 1, text)
        self.assertIn("a.md (blob", text)
        self.assertIn("matches SECRETPERSON", text)
        self.assertIn("--fresh-history", text)

    def test_old_tag_keeps_a_leak_reachable(self):
        bare = self.public_repo([({"a.md": "see " + PERSONAL + "\n"}, "Public release from abc", BOTW),
                                 ({"a.md": "clean\n"}, "Update from def", BOTW)], tags=[("v0.1.0", 0, None)])
        # Rewrite main to only the clean commit, as a careless fix would; the tag still holds the leak.
        work = tempfile.mkdtemp(prefix="ppw_")
        self.addCleanup(shutil.rmtree, work, True)
        sh(work, "git", "init", "-q", "-b", "main")
        self.write("a.md", "clean\n", root=work)
        sh(work, "git", "add", "-A")
        sh(work, "git", "-c", "user.name=" + BOTW[0], "-c", "user.email=" + BOTW[1], "commit", "-q", "-m", "Public release from fff")
        sh(work, "git", "push", "-q", "--force", bare, "main")
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 1, text)
        self.assertIn("personal path", text)

    def test_tag_message_commit_message_and_author_are_scanned(self):
        bare = self.public_repo([({"a.md": "x\n"}, "fix for SECRETPERSON", ("SOMEUSER", "someuser" + AT + "mail.test"))],
                                tags=[("v0.1.0", 0, "notes by SECRETPERSON")])
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 1, text)
        self.assertIn("not the release bot", text)
        self.assertIn("commit", text)
        self.assertIn("tag object refs/tags/v0.1.0", text)

    def test_file_name_in_history_is_scanned(self):
        bare = self.public_repo([({"SECRETPERSON.md": "x\n"}, "Public release", BOTW),
                                 ({"SECRETPERSON.md": None, "b.md": "y\n"}, "Update", BOTW)])
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 1, text)
        self.assertIn("file name SECRETPERSON.md", text)

    def test_the_same_bytes_again_are_reported_again_only_when_they_hit(self):
        bare = self.public_repo([({"a.md": "x\n"}, "Public release", BOTW)])
        self.assets = {"1": b"fine\n", "2": b"by SECRETPERSON\n", "3": b"fine\n", "4": b"by SECRETPERSON\n"}
        rel = [{"tag_name": "v1", "assets": [{"id": 1, "name": "a.txt"}, {"id": 2, "name": "b.txt"}]},
               {"tag_name": "v2", "assets": [{"id": 3, "name": "c.txt"}, {"id": 4, "name": "d.txt"}]}]
        rc, text, _ = self.check(bare, CleanLeaks(releases=rel))
        self.assertEqual(rc, 1, text)
        self.assertIn("2 finding(s)", text)
        self.assertIn("v1/b.txt", text)
        self.assertIn("v2/d.txt", text)

    def test_publish_and_release_in_one_run_scan_the_public_repo_once(self):
        bare = self.public_repo([({"README.md": "old\n"}, "Public release", BOTW)])
        rc, text, r = self.go(["--publish", "--release", "v2.0.0", "--public-url", bare], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        calls = [" ".join(c[:3]) for c in r.calls]
        self.assertEqual([c for c in calls if c.startswith("git push") or c == "gh release create"],
                         ["git push origin", "gh release create"])   # the tag lands on the new commit
        self.assertEqual(sum(c.startswith("gh api") for c in calls), 1)

    def test_release_notes_and_assets_are_scanned(self):
        bare = self.public_repo([({"a.md": "x\n"}, "Public release", BOTW)], tags=[("v0.1.0", 0, None)])
        self.assets["77"] = b"MZ\0\0" + ("x" + PERSONAL).encode("utf-16-le")
        rel = [{"id": 5, "tag_name": "v0.1.0", "name": "v0.1.0", "body": "thanks SECRETPERSON",
                "assets": [{"id": 77, "name": "app.exe"}]}]
        rc, text, _ = self.check(bare, runner=CleanLeaks(releases=rel))
        self.assertEqual(rc, 1, text)
        self.assertIn("release v0.1.0 (title / notes)", text)
        self.assertIn("release file v0.1.0/app.exe personal path", text)

    def test_unreadable_releases_are_reported_not_passed(self):
        bare = self.public_repo([({"a.md": "x\n"}, "Public release", BOTW)])
        r = CleanLeaks()
        base = r.__call__

        def run(cmd, cwd=None, timeout=300):
            if cmd[0] == "gh" and cmd[1] == "api":
                return 1, "HTTP 401"
            return base(cmd, cwd, timeout)
        rc, text, _ = self.check(bare, runner=run)
        self.assertEqual(rc, 4, text)
        self.assertIn("NOT CHECKED: releases", text)

    @needs_gitleaks
    def test_secret_in_old_commit_is_found_by_gitleaks(self):
        bare = self.public_repo([({"conf.py": 'token = "%s"\n' % FAKE_KEY}, "Public release", BOTW),
                                 ({"conf.py": "token = None\n"}, "Update", BOTW)])
        rc, text, _ = self.check(bare, runner=FakeRunner())
        self.assertEqual(rc, 1, text)
        self.assertIn("gitleaks (public history) found secrets", text)

    def test_old_gitleaks_history_fallback(self):
        bare = self.public_repo([({"a.md": "x\n"}, "Public release", BOTW)])
        seen = []
        base = CleanLeaks()

        def run(cmd, cwd=None, timeout=300):
            if cmd[0] == "gitleaks":
                seen.append(cmd)
                if cmd[1] == "git":
                    return 1, 'Error: unknown command "git" for "gitleaks"'
                return 0, "no leaks"
            return base(cmd, cwd, timeout)
        rc, text, _ = self.check(bare, runner=run)
        self.assertEqual(rc, 0, text)
        self.assertEqual(seen[1][:3], ["gitleaks", "detect", "--source"])
        self.assertIn("--log-opts=--all", seen[1])

    def test_publish_refuses_when_history_is_dirty(self):
        bare = self.public_repo([({"a.md": "by SECRETPERSON\n"}, "Public release", BOTW),
                                 ({"a.md": "clean\n"}, "Update", BOTW)])
        before = sh(bare, "git", "rev-parse", "main")
        rc, text, r = self.go(["--publish", "--public-url", bare], runner=CleanLeaks())
        self.assertEqual(rc, 2, text)
        self.assertIn("--fresh-history", text)
        self.assertEqual(sh(bare, "git", "rev-parse", "main"), before)
        self.assertFalse([c for c in r.calls if c[:2] == ["git", "push"]])
        rc, text, r = self.go(["--release", "v2.0.0", "--public-url", bare], runner=CleanLeaks())
        self.assertEqual(rc, 2, text)
        self.assertFalse([c for c in r.calls if c[1:3] == ["release", "create"]])

    def test_publish_on_a_clean_public_repo_adds_one_bot_commit(self):
        bare = self.public_repo([({"old.txt": "old\n"}, "Public release from abc", BOTW)])
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_NAME": "SOMEUSER", "GIT_AUTHOR_EMAIL": "x" + AT + "y.test",
                                          "GIT_COMMITTER_NAME": "SOMEUSER"}):
            rc, text, r = self.go(["--publish", "--public-url", bare], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        self.assertEqual(sh(bare, "git", "rev-list", "--count", "main").strip(), "2")
        who = sh(bare, "git", "log", "-1", "--format=%an|%ae|%cn|%ce", "main").strip()
        self.assertEqual(who, "%s|%s|%s|%s" % (BOTW + BOTW))
        files = sh(bare, "git", "ls-tree", "-r", "--name-only", "main").split()
        self.assertIn("app.py", files)
        self.assertNotIn("old.txt", files)
        self.assertNotIn("--force", sum(r.calls, []))

    def test_fresh_history_replaces_main_with_one_root_commit(self):
        bare = self.public_repo([({"a.md": "by SECRETPERSON\n"}, "Public release", BOTW),
                                 ({"a.md": "clean\n"}, "Update", BOTW)], tags=[("v0.1.0", 0, None)])
        rel = [{"id": 5, "tag_name": "v0.1.0", "name": "v0.1.0", "body": "", "assets": [{"id": 1, "name": "a"}]}]
        rc, text, r = self.go(["--fresh-history", "--public-url", bare], runner=CleanLeaks(releases=rel))
        self.assertEqual(rc, 0, text)
        self.assertEqual(sh(bare, "git", "rev-list", "--count", "main").strip(), "1")
        self.assertEqual(sh(bare, "git", "log", "--format=%P", "main").strip(), "")  # a root commit
        who = sh(bare, "git", "log", "-1", "--format=%an|%ae|%cn|%ce", "main").strip()
        self.assertEqual(who, "%s|%s|%s|%s" % (BOTW + BOTW))
        push = [c for c in r.calls if c[:2] == ["git", "push"]]
        self.assertEqual(len(push), 1)
        self.assertIn("--force", push[0])
        self.assertIn("delete refs/tags/v0.1.0", text)
        self.assertIn("delete release v0.1.0 (id 5, 1 asset(s))", text)
        self.assertIn("--release v0.1.0", text)
        # The tag is still there until the publisher deletes it, so --check-public still fails.
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 1, text)
        sh(bare, "git", "tag", "-d", "v0.1.0")
        sh(bare, "git", "gc", "-q", "--prune=now")
        rc, text, _ = self.check(bare)
        self.assertEqual(rc, 0, text)

    def test_fresh_history_on_a_missing_repo_creates_it(self):
        rc, text, r = self.go(["--fresh-history"], runner=CleanLeaks())
        self.assertEqual(rc, 0, text)
        self.assertTrue([c for c in r.calls if c[1:3] == ["repo", "create"]])

    def test_check_author_refuses_a_personal_identity(self):
        with self.assertRaises(pp.Fail):
            pp.check_author(pp.default_run, self.dir)  # this repo's commits are by "t"

    def test_bot_identity_is_exactly_the_release_bot(self):
        self.assertEqual(pp.BOT, ["-c", "user.name=Public release", "-c",
                                  "user.email=noreply@users.noreply.github.com"])
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_NAME": "SOMEUSER", "EMAIL": "x"}):
            env = pp.clean_env()
        self.assertNotIn("GIT_AUTHOR_NAME", env)
        self.assertNotIn("EMAIL", env)


class CloudTests(Base):
    def test_cloud_chat_may_only_dry_run(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            for mode in (["--publish"], ["--fresh-history"], ["--release", "v1.0.0"]):
                rc, text, r = self.go(mode, runner=CleanLeaks())
                self.assertEqual(rc, 2, mode)
                self.assertIn("cloud chat", text)
                self.assertEqual(r.calls, [])
            rc, text, _ = self.go([], runner=CleanLeaks())
            self.assertEqual(rc, 0, text)
            out_dir = os.path.join(tempfile.mkdtemp(prefix="ppout_"), "c")
            self.addCleanup(shutil.rmtree, os.path.dirname(out_dir), True)
            rc, text, _ = self.go(["--out", out_dir], runner=CleanLeaks())
            self.assertEqual(rc, 0, text)
            bare = self.public_repo([({"a.md": "x\n"}, "Public release", BOTW)])
            rc, text, _ = self.go(["--check-public", "--public-url", bare], runner=CleanLeaks())
            self.assertEqual(rc, 0, text)


class RepoLookupTests(Base):
    """A lookup that fails without a clean "not found" (gh refused, no login, no network) must never pass as
    "the public repo does not exist": --check-public exits 4, publishing stops."""
    REFUSED = (1, "HTTP 403: GitHub GraphQL is not available from this session (https://api.github.com/graphql)")

    API_REFUSED = (1, "gh: GitHub access to this repository is not enabled for this session. (HTTP 403)")
    ANON_REFUSED = (128, "fatal: could not read Username for 'https://github.com': terminal prompts disabled")

    class Refused(CleanLeaks):
        """Every lookup refused: gh repo view (GraphQL), gh api repos/... (REST) and the anonymous ls-remote."""
        def __call__(self, cmd, cwd=None, timeout=300):
            if cmd[0] == "gh" and cmd[1:3] == ["repo", "view"]:
                self.calls.append(list(cmd))
                return RepoLookupTests.REFUSED
            if cmd[0] == "gh" and cmd[1] == "api" and "/releases" not in cmd[-1]:
                self.calls.append(list(cmd))
                return RepoLookupTests.API_REFUSED
            if cmd[0] == "git" and "ls-remote" in cmd and "github.com" in cmd[-1]:
                self.calls.append(list(cmd))
                return RepoLookupTests.ANON_REFUSED
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    def test_check_public_refused_lookup_exits_4(self):
        rc, text, _ = self.go(["--check-public"], runner=self.Refused())
        self.assertEqual(rc, 4, text)
        self.assertEqual(rc, pp.LOOKUP_FAILED)
        self.assertIn("could not tell whether the public repo testowner/demo-public exists", text)
        self.assertIn("HTTP 403", text)
        self.assertIn("--public-url", text)
        self.assertNotIn("does not exist. Nothing to check", text)

    def test_check_public_clean_not_found_still_exits_0(self):
        rc, text, _ = self.go(["--check-public"], runner=CleanLeaks(existing=False))
        self.assertEqual(rc, 0, text)
        self.assertIn("does not exist. Nothing to check", text)
        real = (1, "GraphQL: Could not resolve to a Repository with the name 'testowner/demo-public'. (repository)")
        runner = self.Refused()
        with mock.patch.object(RepoLookupTests, "REFUSED", real):
            rc, text, _ = self.go(["--check-public"], runner=runner)
        self.assertEqual(rc, 0, text)

    def test_check_public_missing_url_is_not_clean(self):
        # A1: a --public-url that reads as missing (a typo, a repo made private) exits 4, never 0.
        missing = os.path.join(self.dir, "no-such-public.git")
        rc, text, _ = self.go(["--check-public", "--public-url", missing], runner=CleanLeaks())
        self.assertEqual(rc, 4, text)
        self.assertEqual(rc, pp.LOOKUP_FAILED)
        self.assertIn("nothing was found at the public URL %s, so nothing was checked" % missing, text)
        self.assertNotIn("Nothing to check", text)

    def test_check_public_with_a_local_url_needs_no_github_origin(self):
        sh(self.dir, "git", "remote", "set-url", "origin", "/somewhere/local/mirror.git")
        missing = os.path.join(self.dir, "no-such-public.git")
        rc, text, _ = self.go(["--check-public", "--public-url", missing], runner=CleanLeaks())
        self.assertEqual(rc, 4, text)  # read without an owner; missing at a given URL is not clean (A1)
        self.assertIn("nothing was found at the public URL", text)
        self.assertNotIn("cannot read the GitHub owner", text)
        rc, text, _ = self.go(["--check-public"], runner=CleanLeaks())   # without --public-url the owner is needed
        self.assertEqual(rc, 2, text)
        self.assertIn("cannot read the GitHub owner", text)

    def test_check_public_url_lookup_error_exits_4(self):
        class Broken(CleanLeaks):
            def __call__(self, cmd, cwd=None, timeout=300):
                if cmd[:2] == ["git", "ls-remote"]:
                    return 128, "fatal: unable to access 'https://example.invalid/x.git/': Could not resolve host"
                return super().__call__(cmd, cwd=cwd, timeout=timeout)
        rc, text, _ = self.go(["--check-public", "--public-url", "https://example.invalid/x.git"], runner=Broken())
        self.assertEqual(rc, 4, text)
        self.assertIn("Could not resolve host", text)

    def test_gh_not_installed_is_not_a_not_found(self):
        class NoGh(CleanLeaks):
            def __call__(self, cmd, cwd=None, timeout=300):
                if cmd[0] == "gh":
                    return 127, "[Errno 2] No such file or directory: 'gh'"
                if cmd[0] == "git" and "ls-remote" in cmd and "github.com" in cmd[-1]:
                    return 128, "fatal: unable to access 'https://github.com/x.git/': Could not resolve host"
                return super().__call__(cmd, cwd=cwd, timeout=timeout)
        rc, text, _ = self.go(["--check-public"], runner=NoGh())
        self.assertEqual(rc, 4, text)

    def test_publish_stops_on_a_refused_lookup(self):
        runner = self.Refused()
        rc, text, r = self.go(["--publish"], runner=runner)
        self.assertEqual(rc, 2, text)
        self.assertIn("--public-url", text)
        self.assertEqual([c for c in r.calls if c[1:3] == ["repo", "create"] or c[:2] == ["git", "push"]], [])


class LookupFallbackTests(Base):
    """gh repo view is refused in cloud chats. The lookup then tries gh api repos/<owner>/<name> and an anonymous
    git ls-remote before it gives up with exit 4."""
    def pub(self, answers):
        calls = []

        def run(cmd, cwd=None, timeout=300):
            calls.append(list(cmd))
            for match, answer in answers:
                if match(cmd):
                    return answer
            raise AssertionError("unexpected command %r" % (cmd,))
        return pp.Public(run, "testowner", "demo-public"), calls

    VIEW = staticmethod(lambda c: c[:3] == ["gh", "repo", "view"])
    API = staticmethod(lambda c: c[:2] == ["gh", "api"])
    ANON = staticmethod(lambda c: c[0] == "git" and "ls-remote" in c)

    def test_view_works_no_other_lookup(self):
        p, calls = self.pub([(self.VIEW, (0, "ok"))])
        self.assertTrue(p.exists())
        self.assertEqual(len(calls), 1)

    def test_refused_view_falls_back_to_rest(self):
        p, calls = self.pub([(self.VIEW, RepoLookupTests.REFUSED), (self.API, (0, '{"full_name": "x"}'))])
        self.assertTrue(p.exists())
        self.assertEqual(calls[1], ["gh", "api", "repos/testowner/demo-public"])

    def test_rest_404_is_a_clean_not_found(self):
        p, calls = self.pub([(self.VIEW, RepoLookupTests.REFUSED),
                             (self.API, (1, '{"message":"Not Found","status":"404"}gh: Not Found (HTTP 404)'))])
        self.assertFalse(p.exists())
        self.assertEqual(len(calls), 2)

    def test_rest_refused_falls_back_to_anonymous_ls_remote(self):
        p, calls = self.pub([(self.VIEW, RepoLookupTests.REFUSED), (self.API, RepoLookupTests.API_REFUSED),
                             (self.ANON, (0, "abc\tHEAD\n"))])
        self.assertTrue(p.exists())
        self.assertEqual(calls[2], ["git", "-c", "credential.helper=", "ls-remote",
                                    "https://github.com/testowner/demo-public.git"])

    def test_a_403_is_never_read_as_not_found(self):
        # "not found" words inside a refusal must not count: only gh's REST 404 form does.
        p, _ = self.pub([(self.VIEW, RepoLookupTests.REFUSED),
                         (self.API, (1, "gh: Resource not accessible by integration (HTTP 403)")),
                         (self.ANON, RepoLookupTests.ANON_REFUSED)])
        with self.assertRaises(pp.LookupFailed) as e:
            p.exists()
        text = str(e.exception)
        for label in ("gh repo view", "gh api", "git ls-remote"):
            self.assertIn(label, text)
        self.assertIn("--public-url", text)

    def test_check_public_all_refused_one_plain_sentence(self):
        rc, text, r = self.go(["--check-public"], runner=RepoLookupTests.Refused())
        self.assertEqual(rc, 4, text)
        self.assertIn("because every lookup failed", text)
        self.assertEqual(sum(1 for c in r.calls if c[0] == "gh"), 2)

    def test_check_public_rest_404_says_missing(self):
        class Rest404(RepoLookupTests.Refused):
            def __call__(self, cmd, cwd=None, timeout=300):
                if cmd[:2] == ["gh", "api"] and "/releases" not in cmd[-1]:
                    return 1, "gh: Not Found (HTTP 404)"
                return super().__call__(cmd, cwd=cwd, timeout=timeout)
        rc, text, _ = self.go(["--check-public"], runner=Rest404())
        self.assertEqual(rc, 0, text)
        self.assertIn("does not exist. Nothing to check", text)


@unittest.skipUnless(hasattr(os, "symlink"), "no symlinks here")
class LinkTests(unittest.TestCase):
    """A tracked link must never put what it points to (even outside the repo) into the copy."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.repo = os.path.join(self.d, "repo")
        os.makedirs(self.repo)
        with open(os.path.join(self.d, "outside.txt"), "w") as f:
            f.write("OUTSIDE TEXT")
        self.dest = os.path.join(self.d, "copy")
        os.makedirs(self.dest)

    def _link(self, rel):
        path = os.path.join(self.repo, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.symlink(os.path.join(self.d, "outside.txt"), path)
        except OSError:
            self.skipTest("cannot make a symlink here")

    def test_build_copy_refuses_a_link(self):
        self._link("link.txt")
        with self.assertRaises(pp.Fail):
            pp.build_copy(self.repo, ["link.txt"], self.dest)
        self.assertFalse(os.path.exists(os.path.join(self.dest, "link.txt")))

    def test_overlay_refuses_a_link(self):
        self._link(".publicoverlay/link.txt")
        with self.assertRaises(pp.Fail):
            pp.apply_overlay(self.repo, self.dest)
        self.assertFalse(os.path.exists(os.path.join(self.dest, "link.txt")))


class SetupExeTests(unittest.TestCase):
    """Relay-Setup.exe as a release file: a Windows program, the pack zip and the 48-byte RELAYPK1 trailer."""
    CHECKS = pp.Checks.of(words=["SECRETPERSON"])

    @staticmethod
    def program(text=b""):
        """The smallest bytes read as a Windows program: headers and one section holding `text`."""
        body = text.ljust(0x200, b"\0")
        head = bytearray(0x200)
        head[:2], head[0x40:0x44] = b"MZ", b"PE\0\0"
        struct.pack_into("<I", head, 0x3C, 0x40)
        struct.pack_into("<H", head, 0x46, 1)                              # one section, no optional header
        struct.pack_into("<II", head, 0x58 + 16, len(body), len(head))     # its size and place in the file
        return bytes(head) + body

    @staticmethod
    def pack(text="hello\n" * 50):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("RelayPack/README.txt", text)
        return bio.getvalue()

    @staticmethod
    def trailer(packed, size=None):
        return (len(packed) if size is None else size).to_bytes(8, "little") + hashlib.sha256(packed).digest() + b"RELAYPK1"

    def scan(self, data):
        return pp.release_blob_findings("Relay-Setup.exe", data, self.CHECKS)

    def refused(self, data, words):
        found = self.scan(data)
        self.assertTrue(any(words in f for f in found), (words, found))

    def test_a_good_file_passes(self):
        z = self.pack()
        self.assertEqual(self.scan(self.program(b"Set up Relay") + z + self.trailer(z)), [])

    def test_a_word_in_the_program_part(self):
        z = self.pack()
        for text in (b"by SECRETPERSON", "by SECRETPERSON".encode("utf-16-le"), b"x" + "SECRETPERSON".encode("utf-16-le")):
            self.refused(self.program(text) + z + self.trailer(z), "(program and trailer)")

    def test_the_length_in_front_of_a_stored_text_does_not_hide_it(self):
        phone = "98" + "11122233"
        for lead in (b"", b"x"):
            views = pp.blob_texts(b"MZ" + lead + b"\0\x4f" + phone.encode("utf-16-le") + b"\0\0")
            self.assertTrue(any(re.search(r"(?<!\w)" + phone + r"(?!\w)", v) for v in views), lead)

    def test_a_word_in_a_file_inside_the_zip(self):
        z = self.pack("by SECRETPERSON\n")
        self.refused(self.program() + z + self.trailer(z), "pack.zip/RelayPack/README.txt")

    def test_extra_bytes_between_the_parts(self):
        z, exe = self.pack(), self.program()
        self.refused(exe + b"extra" + z + self.trailer(z), "does not end where the zip starts")
        self.refused(exe + z + b"extra" + self.trailer(z), "SHA-256")
        self.refused(exe + z + b"extra" + self.trailer(z + b"extra"), "does not fill the space")
        self.refused(exe + b"extra" + z + self.trailer(b"extra" + z), "does not fill the space")

    def test_wrong_hash_and_wrong_length(self):
        z, exe = self.pack(), self.program()
        good = self.trailer(z)
        self.refused(exe + z + good[:8] + bytes(32) + good[40:], "SHA-256")
        for size in (len(z) - 1, len(z) + 1):
            self.refused(exe + z + self.trailer(z, size), "SHA-256")
        for size in (0, len(exe) + len(z) + 1, 1 << 60):
            self.refused(exe + z + self.trailer(z, size), "length in its trailer")

    def test_a_second_hidden_archive(self):
        z = self.pack()
        hidden = self.pack("by nobody\n")
        self.refused(self.program(hidden) + z + self.trailer(z), "hidden in its program part")
        self.refused(self.program(gzip.compress(b"by nobody")) + z + self.trailer(z), "hidden in its program part")
        both = hidden + z                                               # a zip in front of the pack's zip
        self.refused(self.program() + both + self.trailer(both), "release file")

    def test_a_cut_or_unreadable_zip_part(self):
        z, exe = self.pack(), self.program()
        broken = z[:4] + bytes(len(z) - 26) + z[-22:]
        self.assertTrue(self.scan(exe + broken + self.trailer(broken)))


if __name__ == "__main__":
    unittest.main()
