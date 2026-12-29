#!/usr/bin/env python3
"""Publish a clean public copy of this private repo (shared tool, v2, 2026-12-02).

Usage (run from anywhere inside the private repo):
  python tools/publish_public.py                      dry run: show what would go public
  python tools/publish_public.py --out DIR            save the clean copy in DIR (new or empty); never publishes
  python tools/publish_public.py --check-public       read-only: scan the LIVE public repo's whole history,
                                                      tags and releases; exit 1 on any hit, exit 4 when
                                                      something could not be checked (also when the repo
                                                      lookup fails: then pass --public-url)
  python tools/publish_public.py --publish            publish one new commit (you must type the repo name)
  python tools/publish_public.py --fresh-history      publish the copy as ONE new root commit and force-push it
                                                      over the public main; prints the old tags / releases to redo
  python tools/publish_public.py --release v1.0.0 [files...]   make a release on the public repo
  python tools/publish_public.py --public-name NAME   public repo name (else .publicname, else <repo>-public)
  python tools/publish_public.py --public-url URL     public repo git URL (default https://github.com/<owner>/<name>.git)

What it does:
  1. Refuses to run if the working tree has uncommitted changes.
  2. Takes `git ls-files -z`, removes everything matched by .publicignore (and the control files).
  3. Copies .publicoverlay/ over the copy (copy-only files), then applies the .publicreplace rules to the COPY
     only. Text is read with CRLF turned into LF, and written back with the line endings the file had.
     A rule that matches nothing stops the run, unless the line starts with `?` (optional rule).
  4. Scans the clean copy (contents AND file names) with gitleaks and with .publiccheck: plain words (letter-edge
     rule, also split across string literals, reversed and base64 for 4+ letters), `re:` rules, and the personal
     path scan (drive paths, Users / home folders) against the built-in and `allowpath:` allow lists.
  5. Any finding blocks publishing. With --release, the release files (inside zips, apks, tar files, UTF-16 strings in
     exe files) are scanned too; the notes are the CHANGELOG.md section plus SHA-256 sums.
  6. --publish and --release first scan the existing public repo's WHOLE history (every commit, author, message,
     blob, tag) and its releases; any hit refuses and points to --fresh-history.
  7. Commits are always authored and committed by "Public release" <noreply@users.noreply.github.com>.
  8. In a cloud chat (CLAUDE_CODE_REMOTE=true) only dry runs, --out and --check-public are allowed.
It never changes, renames or pushes the private repo.
Full reference: TOOL.md (shipped next to this file in the shared tool folder).
"""
import argparse
import base64
import bisect
import bz2
import fnmatch
import hashlib
import io
import json
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor

TOOL_VERSION = "2.0"
GITLEAKS_FALLBACK = os.path.join(
    os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
    "Gitleaks.Gitleaks_Microsoft.Winget.Source_8wekyb3d8bbwe", "gitleaks.exe")
# Private control files: never public, whatever .publicignore says.
ALWAYS_OUT = {".publiccheck", ".publicignore", ".publicreplace", ".publicname"}
OVERLAY = ".publicoverlay"
BOT_NAME = "Public release"
BOT_EMAIL = "noreply@users.noreply.github.com"
BOT = ["-c", "user.name=" + BOT_NAME, "-c", "user.email=" + BOT_EMAIL]
# Environment variables that would override the bot identity in a commit.
IDENTITY_ENV = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE",
                "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE", "EMAIL")
# gitleaks exits 1 on its own errors too, so "secrets found" gets its own exit code.
LEAKS_FOUND = 9
MAX_NEST = 4  # how deep release archives inside archives are opened


# --------------------------------------------------------------------------- running commands

def clean_env():
    env = dict(os.environ)
    for k in IDENTITY_ENV:
        env.pop(k, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def find_gitleaks():
    exe = shutil.which("gitleaks")
    if exe:
        return exe
    return GITLEAKS_FALLBACK if os.path.isfile(GITLEAKS_FALLBACK) else None


def default_run(cmd, cwd=None, timeout=600):
    """Run a command. Returns (returncode, combined output). Never uses a personal git identity."""
    if cmd and cmd[0] == "gitleaks":
        exe = find_gitleaks()
        if not exe:
            return 127, "gitleaks is not installed (https://github.com/gitleaks/gitleaks); put it on PATH."
        cmd = [exe] + list(cmd[1:])
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=clean_env(),
                           encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def git_bytes(repo, *args):
    """Local git read that returns bytes (blobs). Only used on the tool's own temp clones."""
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, env=clean_env())
    if p.returncode != 0:
        raise Fail("git %s failed: %s" % (" ".join(args[:2]), p.stderr.decode("utf-8", "replace")[:300]))
    return p.stdout


def default_fetch(cmd, path, timeout=600):
    """Run a command and write its stdout (bytes) to path. Returns (rc, error text)."""
    try:
        with open(path, "wb") as f:
            p = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, env=clean_env(), timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return p.returncode, p.stderr.decode("utf-8", "replace")


class Fail(Exception):
    pass


class LookupFailed(Fail):
    """The public repo lookup failed without a clean "not found" (exit LOOKUP_FAILED with --check-public)."""


LOOKUP_FAILED = 4
# A clean "this repo does not exist" from gh repo view or git ls-remote. Anything else is an unknown answer.
NOT_FOUND = re.compile(r"could not resolve to a repository|repository not found|repository '[^']*' not found"
                       r"|does not appear to be a git repository|^\s*not found\s*$", re.I | re.M)
# The REST answer for a repo that does not exist: gh prints "gh: Not Found (HTTP 404)" and the JSON message.
API_NOT_FOUND = re.compile(r"not found \(http 404\)|\"message\"\s*:\s*\"not found\"", re.I)


def git(run, repo, *args):
    rc, out = run(["git", *args], cwd=repo)
    if rc != 0:
        raise Fail("git %s failed: %s" % (" ".join(args[:2]), out.strip()[:300]))
    return out


# --------------------------------------------------------------------------- reading text

def decode(data):
    """Bytes -> (text with LF line ends, info) for text, or (None, None) for binary.

    info = (codec, bom, eol) so write_back() can restore the file as it was."""
    bom = b""
    if data.startswith(b"\xef\xbb\xbf"):
        codec, bom = "utf-8", data[:3]
    elif data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        codec, bom = ("utf-16-le" if data[:2] == b"\xff\xfe" else "utf-16-be"), data[:2]
    elif b"\0" in data[:8000]:
        return None, None
    else:
        codec = "utf-8"
    body = data[len(bom):]
    try:
        text = body.decode(codec)
    except UnicodeDecodeError:
        if bom:
            return None, None
        try:
            codec, text = "cp1252", body.decode("cp1252")
        except UnicodeDecodeError:
            return None, None
    crlf = text.count("\r\n")
    lf_only = text.count("\n") - crlf
    eol = "\r\n" if crlf and crlf >= lf_only else "\n"
    return text.replace("\r\n", "\n"), (codec, bom, eol)


def encode_back(text, info):
    codec, bom, eol = info
    if eol == "\r\n":
        text = text.replace("\n", "\r\n")
    try:
        return bom + text.encode(codec)
    except UnicodeEncodeError as e:
        raise Fail("a replacement cannot be written in %s: %s" % (codec, e))


def blob_texts(data):
    """Readable text in a binary: UTF-8, and UTF-16 at both byte offsets (Windows / .NET strings; the second
    offset also reads UTF-16 big-endian). Both UTF-16 readings come a second time with everything but plain ASCII as
    line breaks: a .NET string has its length in front, which reads as a letter glued to the first one and hides it."""
    pad = b"\0" if len(data) % 2 else b""   # odd lengths: the last character must not be cut (big-endian too)
    wide = [(data + pad).decode("utf-16-le", "replace"), (data[1:] + (b"" if pad else b"\0")).decode("utf-16-le", "replace")]
    return [data.decode("utf-8", "replace"), *wide, *(re.sub(r"[^\t\n\x20-\x7e]+", "\n", t) for t in wide)]


def read_lines_file(path):
    if not os.path.isfile(path):
        return []
    with open(path, "rb") as f:
        text, _ = decode(f.read())
    return (text or "").split("\n")


# --------------------------------------------------------------------------- .publiccheck

def _is_letter(c):
    return ("a" <= c <= "z") or ("A" <= c <= "Z")


def edge_ok(text, start, end):
    """The letter-edge rule for plain words (see TOOL.md).

    A plain word matches only when it is not glued to other ASCII letters, with three exceptions that still
    count as a match: a camelCase hump (lower before an upper first letter, or an upper after a lower last
    letter) and a plural / possessive "s". Digits, "_", "-", "\\", "/", "." and any non-ASCII-letter are edges."""
    m = text[start:end]
    if start > 0:
        c = text[start - 1]
        if _is_letter(c) and not (c.islower() and m[:1].isupper()):
            return False
    if end < len(text):
        d = text[end]
        if _is_letter(d):
            camel = d.isupper() and m[-1:].islower()
            plural = d in "sS" and (end + 1 >= len(text) or not _is_letter(text[end + 1]))
            if not (camel or plural):
                return False
    return True


# Between two letters of a blocked word: the end of a string literal, an optional join operator and the start of
# the next literal ("SOME" + "USER", 'SOME' 'USER', "SO" . "MEUSER", "S" & "OMEUSER", ["SOME", "USER"], f"SOME" f"USER").
SEP = r"""(?:["'`]\s*(?:\+|\.\.?|&|,)?\s*(?:[rRbBuUfF]{1,2})?["'`])?"""


def b64_fragments(word):
    """Base64 text that is always present when `word` is base64 encoded, at each of the 3 byte offsets."""
    frags = set()
    for variant in {word, word.lower(), word.upper(), word[:1].upper() + word[1:].lower()}:
        raw = variant.encode("utf-8")
        for k in range(3):
            enc = base64.b64encode(b"\0" * k + raw + b"\0\0\0").decode("ascii")
            lo = -(-8 * k // 6)
            hi = (8 * (k + len(raw))) // 6
            frag = enc[lo:hi]
            if len(frag) >= 4:
                frags.add(frag)
    return sorted(frags)


class Word:
    """A plain blocked word. Mode (see TOOL.md): words of 5+ letters match anywhere (as substrings, case-insensitive,
    as the tool always did); words of up to 4 letters use the letter-edge rule (edge_ok), so a short code like
    "ABC" does not fire inside "fabric" but does in "ABC_T8" or "ABC2". `sub:` forces substring, `edge:` forces
    the edge rule."""
    def __init__(self, word, substring=None, prefix=""):
        self.word = word
        letters = sum(1 for c in word if c.isalpha())
        if substring is None:
            substring = letters >= 5
        self.label = prefix + word
        self.substring = substring
        self.rx = re.compile("(?=(%s))" % SEP.join(re.escape(c) for c in word), re.I)
        self.rev = None
        self.b64 = None
        if letters >= 4 and word[::-1].lower() != word.lower():
            self.rev = re.compile("(?=(%s))" % re.escape(word[::-1]), re.I)
            self.b64 = re.compile("|".join(re.escape(f) for f in b64_fragments(word)))

    def find(self, text):
        """Yield (offset, kind) for each hit in text."""
        for m in self.rx.finditer(text):
            s, e = m.start(1), m.end(1)
            if e == s:
                continue
            if self.substring or edge_ok(text, s, e):
                hit = m.group(1)
                yield s, ("split" if len(hit) != len(self.word) else "word")
        if self.rev:
            for m in self.rev.finditer(text):
                if self.substring or edge_ok(text, m.start(1), m.end(1)):
                    yield m.start(1), "reversed"
        if self.b64:
            for m in self.b64.finditer(text):
                s, e = m.span()
                if len(m.group(0)) < 6:
                    a, b = s, e
                    while a > 0 and (text[a - 1].isalnum() or text[a - 1] in "+/=_-"):
                        a -= 1
                    while b < len(text) and (text[b].isalnum() or text[b] in "+/=_-"):
                        b += 1
                    if b - a > 200:
                        continue  # a short fragment inside a big blob (an image) is chance
                yield s, "base64"


SLASH_LINT = re.compile(r"\[\\?/\]")


def lint_rule(source, n, pattern):
    """A rule written `[\\/]` or `[/]` in Python means a forward slash only: Windows paths slip past."""
    if SLASH_LINT.search(pattern):
        fixed = SLASH_LINT.sub(lambda _m: r"[\\/]", pattern)
        return ("%s line %d: `%s` matches only \"/\", so backslash paths pass. Write it as `%s`"
                % (source, n, pattern, fixed))
    return None


class Checks:
    """Everything .publiccheck says. Lines: `# comment`, `word`, `sub:word`, `edge:word`, `re:regex`,
    `allow:exact text`,
    `allowpath:prefix`, `allowpath:re:regex`."""
    def __init__(self, path=None):
        self.words, self.regexes, self.allow, self.allowpaths, self.lint = [], [], [], [], []
        self.clean = set()   # texts these rules found nothing in (scan_text): release files repeat most of their bytes
        for n, raw in enumerate(read_lines_file(path) if path else [], 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("allowpath:"):
                v = line[10:].strip()
                if v.startswith("re:"):
                    try:
                        self.allowpaths.append(("re", re.compile(v[3:], re.I)))
                    except re.error as e:
                        raise Fail(".publiccheck line %d bad regex: %s" % (n, e))
                elif v:
                    self.allowpaths.append(("prefix", norm_path(v).lower()))
            elif line.startswith("allow:"):
                if raw.rstrip("\r\n")[6:].strip():
                    self.allow.append(raw.rstrip("\r\n")[6:].strip())
            elif line.startswith("re:"):
                try:
                    self.regexes.append((line, re.compile(line[3:])))
                except re.error as e:
                    raise Fail(".publiccheck line %d bad regex: %s" % (n, e))
                bad = lint_rule(".publiccheck", n, line)
                if bad:
                    self.lint.append(bad)
            elif line.startswith("sub:"):
                if line[4:].strip():
                    self.words.append(Word(line[4:].strip(), substring=True, prefix="sub:"))
            elif line.startswith("edge:"):
                if line[5:].strip():
                    self.words.append(Word(line[5:].strip(), substring=False, prefix="edge:"))
            else:
                self.words.append(Word(line))

    @classmethod
    def of(cls, words=(), regexes=(), allow=(), allowpaths=()):
        """For tests and callers: build checks without a file."""
        c = cls()
        c.words = [Word(w) for w in words]
        c.regexes = [("re:" + r, re.compile(r)) for r in regexes]
        c.allow = list(allow)
        c.allowpaths = [("re", re.compile(p[3:], re.I)) if p.startswith("re:") else ("prefix", norm_path(p).lower())
                        for p in allowpaths]
        return c


def mask_allowed(text, allow):
    """Blank out allowed exact strings (same length, so offsets and line numbers hold)."""
    for a in allow:
        if a in text:
            text = text.replace(a, " " * len(a))
    return text


# --------------------------------------------------------------------------- personal paths

def norm_path(p):
    """Windows-style path text -> one backslash between parts ("C:/x", "C:\\\\x" -> "C:\\x")."""
    if re.match(r"^[A-Za-z]:", p) or "\\" in p:
        return re.sub(r"[\\/]+", lambda _m: "\\", p)
    return re.sub(r"/+", "/", p)


# Built-in allow list: generic forms anyone may publish. Each entry is a path prefix compared part by part
# (between backslashes), case-insensitively, after norm_path(); a part may use * and ? as in file globs, so
# "?:" is any drive. A prefix matches whole parts only: "?:\\tools" allows "C:\\Tools\\x" but not a longer name.
DRIVE_ALLOW = [
    "?:\\program files", "?:\\program files (x86)", "?:\\programdata", "?:\\windows", "?:\\tools",
    "?:\\path\\to", "?:\\path", "?:\\steam", "?:\\steamlibrary", "?:\\xboxgames", "?:\\temp", "?:\\tmp",
    "?:\\msys64", "?:\\cygwin64", "?:\\example*", "?:\\foo", "?:\\bar", "?:\\some\\path", "?:\\your*",
    "?:\\python*", "?:\\$recycle.bin", "?:\\system volume information", "?:\\...", "?:\\\u2026",
    "?:\\nowhere", "?:\\never", "?:\\nosuch*", "?:\\does*not*exist*", "?:\\nonexist*", "?:\\missing",
    "?:\\fake", "?:\\dummy", "?:\\test", "?:\\tests",
]
USER_PLACEHOLDERS = {
    "you", "me", "name", "user", "username", "user name", "example", "yourname", "your name", "your-name",
    "your_name", "yourusername", "your-username", "first last", "firstlast", "someone", "somebody", "public",
    "default", "default user", "all users", "runner", "runneradmin", "ubuntu", "linuxbrew", "vscode",
    "codespace", "shared", "<user>", "<username>", "<name>", "<you>", "...", "\u2026", "*", "x",
}
# A drive path: a drive letter alone (not glued to a word or a backslash), ":", one or more separators (also the
# doubled "\\\\" of source code and JSON), then a printable name character.
DRIVE_RX = re.compile(r"(?<![A-Za-z0-9_\\])([A-Za-z]):(?:\\\\|\\|/)+(?=[A-Za-z0-9_$%.~&#@!(+=\u00c0-\uffff-])")
USERS_RX = re.compile(r"(?:(?<=[\\/])|(?<=^)|(?<=[\s\"'`=(:]))(?:(?i:users)|home)(?:\\\\|\\|/)+"
                      r"([^\\/\s\"'<>`|*?:;,)\]}\x00-\x1f]+(?: [A-Z][a-z]+)?)")
PATH_END = re.compile(r"[\s\"'<>|*?`,;)\]}\x00-\x1f\ufffd]")


def _path_at(text, start):
    """The path text from start to the first space / quote / bracket (at most 160 chars)."""
    m = PATH_END.search(text, start, start + 160)
    return text[start:m.start() if m else min(len(text), start + 160)]


def _long_slice(text, start):
    """Up to the end of the line or a quote: for allow prefixes that contain spaces ("Program Files")."""
    end = len(text)
    for ch in "\n\"'`<>|\x00\ufffd":
        i = text.find(ch, start, start + 200)
        if i != -1:
            end = min(end, i)
    return text[start:min(end, start + 200)]


def _parts(p):
    return [x for x in re.split(r"[\\/]", p.lower())]


def _prefix_hit(path, prefix):
    """True when `prefix` (glob parts) covers the start of `path` part by part."""
    pp_, ap = _parts(path), _parts(prefix)
    if ap and ap[-1] == "":
        ap = ap[:-1]
    if len(pp_) < len(ap):
        return False
    for i, pat in enumerate(ap):
        seg = pp_[i]
        if fnmatch.fnmatchcase(seg, pat):
            continue
        if i == len(ap) - 1 and fnmatch.fnmatchcase(seg, pat + "[ .,;:)]*"):
            continue  # the last part followed by text ("C:\\Tools are fine")
        return False
    return True


def path_allowed(path, allowpaths):
    n = norm_path(path)
    for kind, v in allowpaths:
        if kind == "prefix" and _prefix_hit(n, v):
            return True
        if kind == "re" and (v.search(n) or v.search(path)):
            return True
    return False


def _in_url(text, start):
    """True when this place sits inside an http(s) URL: a web address path is not a folder."""
    a = start
    while a > 0 and not text[a - 1].isspace() and text[a - 1] not in "\"'`<>(":
        a -= 1
    token = text[a:start]
    return "://" in token and not token.lower().startswith("file:")


def find_paths(text, allowpaths):
    """Yield (offset, path text) for each personal-looking path in text."""
    seen = set()
    for m in USERS_RX.finditer(text):
        name = m.group(1).strip().rstrip(".")
        if _in_url(text, m.start()):
            continue
        start = m.start()
        dm = re.search(r"[A-Za-z]:(?:\\\\|\\|/)+$", text[max(0, start - 8):start])
        if dm:
            start = start - (len(text[max(0, start - 8):start]) - dm.start())
        low = name.lower()
        generic = (low in USER_PLACEHOLDERS or name[:1] in "%$<{[" or low.startswith("your")
                   or re.fullmatch(r"\$\{?\w+\}?|%\w+%|\{\w+\}|<[^>]+>", name) is not None)
        full = _path_at(text, start)
        if generic or path_allowed(_long_slice(text, start), allowpaths) or path_allowed(full, allowpaths):
            seen.add(start)
            continue
        seen.add(start)
        if _printable(full):
            yield start, full
    for m in DRIVE_RX.finditer(text):
        start = m.start()
        if start in seen:
            continue
        sl = _long_slice(text, start)
        n = norm_path(sl)
        if re.match(r"^[A-Za-z]:\\(?i:users)\\", n):
            continue  # handled by the Users check above
        if any(_prefix_hit(n, p) for p in DRIVE_ALLOW) or path_allowed(sl, allowpaths):
            continue
        full = _path_at(text, start)
        if _printable(full):
            yield start, full


def _printable(p):
    """A real path reads as text: its first part after the drive or folder has 2+ plain name characters."""
    m = re.search(r"[\\/]+([^\\/]*)", p)
    first = m.group(1) if m else p
    return len(re.findall(r"[A-Za-z0-9_ .$%~-]", first[:4])) >= 2 and all(c.isprintable() for c in p)


# --------------------------------------------------------------------------- scanning

def line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def scan_text(where, text, checks, per_line=True):
    """Findings for one text: (kind, message). `where` names the file."""
    key = (per_line, hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest())
    if key in checks.clean:
        return []
    found = []
    text = mask_allowed(text, checks.allow)
    for w in checks.words:
        lines = set()
        for off, kind in w.find(text):
            ln = line_of(text, off)
            if (ln, kind) in lines:
                continue
            lines.add((ln, kind))
            suffix = "" if kind == "word" else " (%s)" % kind
            found.append(("word" if kind == "word" else "word-" + kind,
                          "%s:%d matches %s%s" % (where, ln, w.label, suffix)))
    if per_line:
        for n, line in enumerate(text.split("\n"), 1):
            for label, rx in checks.regexes:
                if rx.search(line):
                    found.append(("regex", "%s:%d matches %s" % (where, n, label)))
    else:
        for label, rx in checks.regexes:
            if rx.search(text):
                found.append(("regex", "%s matches %s" % (where, label)))
    for off, p in find_paths(text, checks.allowpaths):
        found.append(("path", "%s:%d personal path %s" % (where, line_of(text, off), p[:80])))
    if not found:
        checks.clean.add(key)
    return found


def scan_blob(where, data, checks):
    """Findings for one file's bytes: text files line by line, binaries as UTF-8 and UTF-16 strings."""
    text, _ = decode(data)
    if text is not None:
        return scan_text(where, text, checks)
    found, seen = [], set()
    for t in blob_texts(data):
        for kind, msg in scan_text(where + " (binary)", t, checks, per_line=False):
            key = re.sub(r":\d+ ", " ", msg)
            if key not in seen:
                seen.add(key)
                found.append((kind, re.sub(r"\(binary\):\d+ ", "(binary) ", msg)))
    return found


def scan_name(rel, checks):
    return [("filename", "file name %s: %s" % (rel, msg.split(" ", 1)[1]))
            for _k, msg in scan_text("name", rel, checks)]


def walk_files(root):
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            full = os.path.join(dirpath, name)
            yield full, os.path.relpath(full, root).replace(os.sep, "/")


def scan_tree(root, checks):
    found = []
    for full, rel in walk_files(root):
        if os.path.islink(full):
            continue
        with open(full, "rb") as f:
            data = f.read()
        found += scan_name(rel, checks)
        found += scan_blob(rel, data, checks)
    return found


def scan_secrets(run, target, ignore_file=None, history=False):
    """gitleaks on a folder (history=False) or on every commit of a git repo (history=True).

    Returns (kind, text) for a finding or for "could not run", or None when clean."""
    if history:
        args = ["gitleaks", "git", ".", "--log-opts=--all"]
        old = ["gitleaks", "detect", "--source", ".", "--log-opts=--all"]
    else:
        args = ["gitleaks", "dir", "."]
        old = ["gitleaks", "detect", "--no-git", "--source", "."]
    tail = ["--redact", "--no-banner", "--exit-code", str(LEAKS_FOUND)]
    first = args + tail + (["--gitleaks-ignore-path", ignore_file] if ignore_file else [])
    rc, out = run(first, cwd=target)
    if rc not in (0, LEAKS_FOUND) and re.search(r'unknown command "(dir|git)"', out):
        # gitleaks before 8.19 has no "dir" / "git" command; "detect" scans the same. Old versions reject
        # --gitleaks-ignore-path but read .gitleaksignore in the scanned folder, so the file is put there for
        # the scan only and removed right after (it never reaches the copy that is published).
        placed = None
        if ignore_file and not os.path.exists(os.path.join(target, ".gitleaksignore")):
            placed = os.path.join(target, ".gitleaksignore")
            shutil.copy2(ignore_file, placed)
        try:
            rc, out = run(old + tail, cwd=target)
        finally:
            if placed and os.path.exists(placed):
                os.remove(placed)
    if rc == LEAKS_FOUND:
        return ("gitleaks", "gitleaks found secrets:\n" + out.strip()[-1500:])
    if rc != 0:
        return ("gitleaks-error", "gitleaks could not run (exit %s): %s" % (rc, out.strip()[:200]))
    return None


# --------------------------------------------------------------------------- release files

ARCHIVE_ENDS = (".zip", ".apk", ".aab", ".jar", ".tar", ".tgz", ".gz", ".bz2", ".xz")
# Release-file limits (round 3, 2026-12-03). Real Relay packs are a few MB; these leave wide room and stop a bomb.
RELEASE_MAX_FILE = 128 << 20     # one release file (or a release asset fetched from GitHub)
RELEASE_MAX_MEMBER = 64 << 20    # one file inside an archive, unpacked
RELEASE_MAX_TOTAL = 256 << 20    # everything unpacked from one release file, all levels together
RELEASE_MAX_RATIO = 200          # unpacked / packed for one file, checked once it is over RATIO_FLOOR
RATIO_FLOOR = 1 << 20
_CHUNK = 1 << 20
# Archive kinds the tool cannot open, by their magic bytes (offset, magic, name).
_UNREADABLE = ((0, b"7z\xbc\xaf\x27\x1c", "7z"), (0, b"Rar!\x1a\x07", "rar"), (0, b"MSCF", "cab"),
               (0, b"\xd0\xcf\x11\xe0", "msi / OLE"), (0, b"\x28\xb5\x2f\xfd", "zstd"),
               (0x8001, b"CD001", "iso"))
_STREAMS = {"gz": b"\x1f\x8b", "bz2": b"BZh", "xz": b"\xfd7zXZ\x00"}
_BZ2_BLOCKS = (b"\x31\x41\x59\x26\x53\x59", b"\x17\x72\x45\x38\x50\x90")   # first block, or the end of an empty stream


def _stream_at(data, pos, kind):
    """Does a gz / bz2 / xz stream start at pos? Only bytes every decoder insists on count (round 4): gzip's method byte
    (8, deflate), bzip2's level digit and block (or end) magic. Text that merely starts with 1f 8b or "BZh" is not one."""
    if kind == "gz":
        return data[pos:pos + 3] == b"\x1f\x8b\x08"
    if kind == "bz2":
        return (data[pos:pos + 3] == b"BZh" and data[pos + 3:pos + 4] in (b"1", b"2", b"3", b"4", b"5", b"6", b"7",
                b"8", b"9") and data[pos + 4:pos + 10] in _BZ2_BLOCKS)
    return data[pos:pos + 6] == _STREAMS["xz"]


class _TooBig(Exception):
    pass


def _gzip_header(data):
    """The gzip header (it may hold the original file name and a comment)."""
    flags, end = data[3], 10
    if flags & 4:
        end += 2 + int.from_bytes(data[10:12], "little")
    for bit in (8, 16):
        if flags & bit:
            end = data.index(b"\0", end) + 1
    return data[:end]


def _archive_kind(data):
    """'zip', 'gz', 'bz2', 'xz', 'tar', the name of a kind the tool cannot open, or None for a plain file."""
    if zipfile.is_zipfile(io.BytesIO(data)):
        return "zip"
    for kind in _STREAMS:
        if _stream_at(data, 0, kind):
            return kind
    for off, magic, kind in _UNREADABLE:
        if data[off:off + len(magic)] == magic:
            return kind
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:"):
            return "tar"
    except (tarfile.TarError, OSError, EOFError, ValueError):
        return None


def _take(budget, n, what):
    """Count n unpacked bytes against the per-file and per-release-file limits."""
    if n > RELEASE_MAX_MEMBER:
        raise _TooBig("%s unpacks to more than %d MB, the limit for one file, so it was not checked"
                      % (what, RELEASE_MAX_MEMBER >> 20))
    if n > budget[0]:
        raise _TooBig("%s takes the unpacked total over %d MB, the limit for one release file, so the rest was not "
                      "checked" % (what, RELEASE_MAX_TOTAL >> 20))


def _ratio(n, packed, what):
    if n > RATIO_FLOOR and n > RELEASE_MAX_RATIO * max(packed, 1):
        raise _TooBig("%s unpacks more than %d times its packed size, so it was not checked"
                      % (what, RELEASE_MAX_RATIO))


def _read_bounded(f, budget, what):
    out = bytearray()
    while True:
        chunk = f.read(_CHUNK)
        if not chunk:
            break
        out += chunk
        _take(budget, len(out), what)
    budget[0] -= len(out)
    return bytes(out)


def _inflate(d, data, budget, what):
    """Decompress one stream with a decompressor object, in bounded steps. Returns (output, unused bytes)."""
    is_zlib = not hasattr(d, "needs_input")
    out = bytearray()
    chunk = d.decompress(data, _CHUNK)
    while True:
        out += chunk
        _take(budget, len(out), what)
        if d.eof:
            break
        if is_zlib:
            if not d.unconsumed_tail:
                break
            chunk = d.decompress(d.unconsumed_tail, _CHUNK)
        else:
            if d.needs_input:
                break
            chunk = d.decompress(b"", _CHUNK)
    if not d.eof:
        raise EOFError("the compressed data ends too early")
    budget[0] -= len(out)
    return bytes(out), d.unused_data


def _without(data, spans):
    """data with the given (start, end) spans cut out (each cut leaves a line break)."""
    out, pos = bytearray(), 0
    for s, e in sorted(spans):
        out += data[pos:s] + b"\n"
        pos = e
    return bytes(out + data[pos:])


def _zip_spans(data, z):
    """(start, end, info) of each entry's compressed data, from its local header cross-checked with the central
    directory. Any disagreement, a span out of range or two spans that overlap raise BadZipFile."""
    spans = []
    for i in z.infolist():
        h = i.header_offset
        if h < 0 or h + 30 > len(data) or data[h:h + 4] != b"PK\x03\x04":
            raise zipfile.BadZipFile("no entry header where the directory puts %s" % i.filename)
        flags, method = struct.unpack("<HH", data[h + 6:h + 10])
        csize = struct.unpack("<I", data[h + 18:h + 22])[0]
        n, e = struct.unpack("<HH", data[h + 26:h + 30])
        start = h + 30 + n + e
        end = start + i.compress_size
        if method != i.compress_type or (not flags & 8 and csize not in (i.compress_size, 0xFFFFFFFF)):
            raise zipfile.BadZipFile("the entry header and the directory disagree about %s" % i.filename)
        if end > z.start_dir or end > len(data):
            raise zipfile.BadZipFile("the data of %s runs past where it may" % i.filename)
        spans.append((start, end, i))
    spans.sort(key=lambda s: (s[0], s[1]))
    for a, b in zip(spans, spans[1:]):
        if b[0] < a[1]:
            raise zipfile.BadZipFile("the data of %s and %s overlap" % (a[2].filename, b[2].filename))
    return spans


def _member_data(span, i, budget, what):
    """Unpack one zip entry from its own data span. Returns (data, tail): tail is whatever of the span the
    decoder did not use (round 4: such bytes are never scanned as part of the entry, so the caller scans them raw
    and blocks). Encrypted entries, other methods, a wrong size or CRC raise."""
    if i.flag_bits & 1:
        raise RuntimeError("%s is encrypted" % i.filename)
    m = i.compress_type
    if m == zipfile.ZIP_STORED:
        if len(span) < i.file_size:
            raise zipfile.BadZipFile("the stored data of %s is shorter than its size" % i.filename)
        out, tail = span[:i.file_size], span[i.file_size:]
        _take(budget, len(out), what)
        budget[0] -= len(out)
    elif m == zipfile.ZIP_DEFLATED:
        out, tail = _inflate(zlib.decompressobj(-15), span, budget, what)
    elif m == zipfile.ZIP_BZIP2:
        out, tail = _inflate(bz2.BZ2Decompressor(), span, budget, what)
    elif m == zipfile.ZIP_LZMA:
        if len(span) < 4:
            raise zipfile.BadZipFile("the lzma header of %s is cut off" % i.filename)
        psize = struct.unpack("<H", span[2:4])[0]
        props = span[4:4 + psize]
        d = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[lzma._decode_filter_properties(lzma.FILTER_LZMA1, props)])
        out, tail = _inflate(d, span[4 + psize:], budget, what)   # no end marker: never at eof, so it blocks
    else:
        raise NotImplementedError("%s uses compression method %d" % (i.filename, m))
    if len(out) != i.file_size or zlib.crc32(out) != i.CRC:
        raise zipfile.BadZipFile("%s does not unpack to its listed size and CRC" % i.filename)
    return out, tail


# Where a zip or stream starts (round 4). Outside a zip's own records, any of these means a second archive is there.
_ZIP_SIGS = (b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06", b"PK\x06\x06", b"PK\x06\x07", b"PK\x07\x08")
_HIDDEN_RE = re.compile(b"|".join(re.escape(m) for m in _ZIP_SIGS + (b"\x1f\x8b\x08", b"BZh", _STREAMS["xz"]) +
                                  tuple(magic for _o, magic, _k in _UNREADABLE)))


def _hidden_archive(data, z, spans):
    """(byte offset, signature) of the first archive signature outside this zip's own records and entry data, or None.
    Its own records: each entry header, a data descriptor right after the data of an entry that has one, each
    directory entry, the end record zipfile used and, for a zip64 file, its zip64 end record and locator.
    A self-extracting stub in front is allowed as long as it holds no such signature."""
    own = {i.header_offset for _s, _e, i in spans}
    own |= {e for _s, e, i in spans if i.flag_bits & 8}
    pos = z.start_dir
    for _ in z.infolist():
        own.add(pos)
        n, m, k = struct.unpack("<HHH", data[pos + 28:pos + 34])
        pos += 46 + n + m + k
    end = zipfile._EndRecData(io.BytesIO(data))[zipfile._ECD_LOCATION]
    own.add(end)
    if data[end:end + 4] == b"PK\x06\x06":          # zipfile points at the zip64 end record: its locator, then the end record
        rec_end = end + 12 + struct.unpack("<Q", data[end + 4:end + 12])[0]
        own |= {rec_end, rec_end + 20}
    starts = [s for s, _e, _i in spans]
    ends = [e for _s, e, _i in spans]
    for mt in _HIDDEN_RE.finditer(data):
        at, sig = mt.start(), mt.group()
        k = bisect.bisect_right(starts, at) - 1
        if k >= 0 and at < ends[k]:
            continue                                   # inside an entry's data: unpacked and checked as the entry
        if sig == b"BZh" and not _stream_at(data, at, "bz2"):
            continue
        if at in own and sig[:2] == b"PK":
            continue
        return at, sig
    return None


def _zip_parts(name, data, depth, budget, parts):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        spans = _zip_spans(data, z)
        parts.append(("%s (file names)" % name, "\n".join(z.namelist()).encode("utf-8")))
        # everything but the compressed data: headers, extra fields, comments, directory, end records, stub, trailer
        parts.append(("%s (outside the compressed data)" % name, _without(data, [(s, e) for s, e, _ in spans])))
        hidden = _hidden_archive(data, z, spans)
        if hidden:
            parts.append(("%s: a second archive is hidden in it (%r at byte %d, outside its own records); it was not "
                          "opened, check it by hand" % (name, hidden[1], hidden[0]), None))
        for s, e, i in spans:
            if i.is_dir() and s == e:
                continue
            what = "%s/%s" % (name, i.filename)
            _take(budget, i.file_size, what)
            _ratio(i.file_size, i.compress_size, what)
            blob, tail = _member_data(data[s:e], i, budget, what)
            _ratio(len(blob), i.compress_size, what)
            if tail:
                parts.append(("%s (bytes in its packed data after the end of it)" % what, tail))
                parts.append(("%s has %d bytes in its packed data after the end of it (they were scanned raw); "
                              "check it by hand" % (what, len(tail)), None))
            parts += _archive_parts(what, blob, depth + 1, budget)


def _stream_parts(name, data, kind, depth, budget, parts):
    """gz / bz2 / xz: every stream in the file (they may be joined), its header and trailer bytes and anything
    after the last stream scanned raw; only the compressed data itself is not."""
    spans, pos, n = [], 0, 0
    while pos < len(data) and _stream_at(data, pos, kind):
        n += 1
        if kind == "gz":
            head = len(_gzip_header(data[pos:]))
            start = pos + head
            d = zlib.decompressobj(-15)
        else:
            start = pos
            d = bz2.BZ2Decompressor() if kind == "bz2" else lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
        what = "%s (stream %d)" % (name, n)
        inner, rest = _inflate(d, data[start:], budget, what)
        end = len(data) - len(rest)
        _ratio(len(inner), end - start, what)
        spans.append((start, end))
        pos = end
        if kind == "gz":
            if len(rest) < 8:
                raise EOFError("the gzip trailer is missing")
            if struct.unpack("<II", rest[:8]) != (zlib.crc32(inner), len(inner) & 0xFFFFFFFF):
                raise ValueError("the gzip trailer does not match its data")
            pos += 8
        label = {"gz": "gunzipped", "bz2": "bunzipped", "xz": "unxz"}[kind]
        parts += _archive_parts("%s (%s%s)" % (name, label, "" if n == 1 else " %d" % n), inner, depth + 1, budget)
    parts.append(("%s (outside the compressed data)" % name, _without(data, spans)))
    if data[pos:].strip(b"\0"):
        parts.append(("%s has %d bytes after its compressed data that are not part of it (they were scanned raw); "
                      "check it by hand" % (name, len(data) - pos), None))


def _tar_parts(name, data, depth, budget, parts):
    parts.append((name, data))          # a tar is not compressed: its own bytes are scanned whole
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as t:
        members = t.getmembers()
        parts.append(("%s (file names)" % name,
                      "\n".join(m.name + ("\n" + m.linkname if m.linkname else "") for m in members).encode("utf-8")))
        for m in members:
            if m.isfile():
                what = "%s/%s" % (name, m.name)
                _take(budget, m.size, what)
                parts += _archive_parts(what, _read_bounded(t.extractfile(m), budget, what), depth + 1, budget)


# Relay-Setup.exe (25 Dec 2026): a Windows program, then the pack zip, then a 48-byte trailer (the zip's length as 8 bytes
# little-endian, its SHA-256, and these 8 bytes).
_SETUP_MAGIC = b"RELAYPK1"


def _program_size(exe):
    """How long a Windows program is by its own section table, or None when its headers cannot be read."""
    try:
        pe = struct.unpack_from("<I", exe, 0x3C)[0]
        if exe[pe:pe + 4] != b"PE\0\0":
            return None
        count = struct.unpack_from("<H", exe, pe + 6)[0]
        table = pe + 24 + struct.unpack_from("<H", exe, pe + 20)[0]
        return max((sum(struct.unpack_from("<II", exe, table + 40 * n + 16)) for n in range(count)), default=None)
    except struct.error:
        return None


def _setup_parts(name, data, depth, budget):
    """The parts of a Relay-Setup.exe: the program scanned raw (an archive signature in it blocks), the zip opened like
    any zip. The trailer must describe exactly what lies between the program and itself; anything else blocks."""
    size = int.from_bytes(data[-48:-40], "little")
    end = len(data) - 48
    wrong = exe = packed = None
    if not 22 <= size <= end:
        wrong = "the length in its trailer is wrong"
    else:
        exe, packed = data[:end - size], data[end - size:end]
        if hashlib.sha256(packed).digest() != data[-40:-8]:
            wrong = "the SHA-256 in its trailer does not match the zip"
        elif _program_size(exe) != len(exe):
            wrong = "the program does not end where the zip starts"
        # the zip has nothing before its first entry or after its end record (no comment): offset + directory + 22
        elif not (packed[:4] == b"PK\x03\x04" and packed[-22:-18] == b"PK\x05\x06" and packed[-2:] == b"\0\0"
                  and sum(struct.unpack("<II", packed[-10:-2])) == len(packed) - 22):
            wrong = "the zip does not fill the space between the program and the trailer"
    if wrong:
        return [(name, data), ("%s ends like Relay-Setup.exe but is not one (%s); its raw bytes were scanned, check it "
                               "by hand" % (name, wrong), None)]
    parts = [("%s (program and trailer)" % name, exe + b"\n" + data[-48:])]
    for m in _HIDDEN_RE.finditer(exe):
        if m.group() != b"BZh" or _stream_at(exe, m.start(), "bz2"):
            parts.append(("%s: a second archive is hidden in its program part (%r at byte %d); it was not opened, check "
                          "it by hand" % (name, m.group(), m.start()), None))
            break
    return parts + _archive_parts("%s/pack.zip" % name, packed, depth + 1, budget)


def _archive_parts(name, data, depth=0, budget=None):
    """(name, bytes) to scan for a release file and, for zip / apk / jar, tar, gz, bz2 and xz files, for
    everything inside; (text, None) parts are problems that release_blob_findings reports (they block).

    By construction, the only bytes not scanned raw are each zip entry's compressed data and each gz / bz2 / xz
    stream's compressed data (deflate output gave 3 chance "personal path" hits on every Relay pack, 3 Dec 2026);
    those are unpacked and scanned instead. An archive that cannot be opened, a file in it that cannot be read, a
    kind the tool cannot open (7z, rar, cab, msi, zstd, iso), nesting deeper than MAX_NEST or a size limit keeps
    the raw scan and adds a problem part."""
    budget = [RELEASE_MAX_TOTAL] if budget is None else budget
    if data[:2] == b"MZ" and data[-8:] == _SETUP_MAGIC and depth < MAX_NEST:
        return _setup_parts(name, data, depth, budget)
    kind = _archive_kind(data)
    if kind is None:
        if name.lower().endswith(ARCHIVE_ENDS):
            return [(name, data), ("%s could not be opened as an archive; its raw bytes were scanned, check it by "
                                   "hand" % name, None)]
        return [(name, data)]
    if depth >= MAX_NEST:
        return [(name, data), ("%s: an archive nested deeper than %d levels was not opened; its raw bytes were "
                               "scanned, check it by hand" % (name, MAX_NEST), None)]
    if kind not in ("zip", "tar") and kind not in _STREAMS:
        return [(name, data), ("%s: this kind of archive (%s) cannot be read, so it was not checked; its raw bytes "
                               "were scanned" % (name, kind), None)]
    parts = []
    try:
        if kind == "zip":
            _zip_parts(name, data, depth, budget, parts)
        elif kind == "tar":
            _tar_parts(name, data, depth, budget, parts)
        else:
            _stream_parts(name, data, kind, depth, budget, parts)
        return parts
    except _TooBig as e:
        return [(name, data)] + parts + [(str(e), None)]
    except (zipfile.BadZipFile, tarfile.TarError, OSError, RuntimeError, NotImplementedError, ValueError,
            EOFError, IndexError, zlib.error, lzma.LZMAError, struct.error) as e:
        how = {"zip": "read as a zip", "tar": "read as a tar", "gz": "gunzipped", "bz2": "bunzipped",
               "xz": "unpacked as xz"}[kind]
        return [(name, data)] + parts + [("%s could not be %s (%s); its raw bytes were scanned, check it by hand"
                                          % (name, how, e), None)]


def scan_release_files(paths, checks, allow=()):
    """Scan release files, and every file inside archives, for .publiccheck words, rules and personal paths.

    Release files are built on the PC from the private tree, not from the clean copy, so .publicreplace never
    touched them. This is the last check before they go public. Returns finding texts."""
    if not isinstance(checks, Checks):
        c = Checks()
        c.regexes = list(checks)
        c.allow = list(allow)
        checks = c
    findings = []
    for path in paths:
        if not os.path.isfile(path):
            raise Fail("release file not found: %s" % path)
        if os.path.getsize(path) > RELEASE_MAX_FILE:
            findings.append("release file %s is larger than %d MB, so it was not checked"
                            % (os.path.basename(path), RELEASE_MAX_FILE >> 20))
            continue
        with open(path, "rb") as f:
            data = f.read()
        findings += release_blob_findings(os.path.basename(path), data, checks)
    return findings


def release_blob_findings(name, data, checks):
    if len(data) > RELEASE_MAX_FILE:
        return ["release file %s is larger than %d MB, so it was not checked" % (name, RELEASE_MAX_FILE >> 20)]
    out = []
    for part, blob in _archive_parts(name, data):
        if blob is None:
            out.append("release file %s" % part)
            continue
        if part.endswith("(file names)"):
            hits = scan_text(part, blob.decode("utf-8", "replace"), checks)
        else:
            hits = scan_text(part, "\n".join(blob_texts(blob)), checks, per_line=False) \
                if decode(blob)[0] is None else scan_text(part, decode(blob)[0], checks)
        labels = sorted({re.sub(r"^.*?(matches |personal path )", r"\1", m) for _k, m in hits})
        out += ["release file %s %s" % (part, lab) for lab in labels]
    return out


def build_lines(paths):
    """The line Relay's update check reads in the notes, from the first release zip that holds
    */Relay/pack_version.json: ["Relay X.Y, build YYYYMMDD.HHMMSS", ""], or [] when none does."""
    for path in paths:
        if not path.lower().endswith(".zip") or not zipfile.is_zipfile(path):
            continue
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if fnmatch.fnmatchcase(name, "*/Relay/pack_version.json"):
                    got = json.loads(z.read(name).decode("utf-8-sig"))
                    label = str(got.get("label") or "").split("-")[0]      # a public build stamps "5.3-public"
                    if label and got.get("version"):
                        return ["Relay %s, build %s" % (label, got["version"]), ""]
    return []


def release_notes(copy_dir, version, paths):
    """Release notes: the CHANGELOG.md section for this version (from the clean copy) plus SHA-256 sums.

    Returns (notes, generate). With no CHANGELOG.md at all, generate is True and GitHub's own notes follow the
    sums. A CHANGELOG.md without a section for this version stops the release."""
    sums = []
    if paths:
        sums = ["SHA-256 of the files:", ""]
        for path in paths:
            with open(path, "rb") as f:
                sums.append("    %s  %s" % (hashlib.sha256(f.read()).hexdigest(), os.path.basename(path)))
    cl = os.path.join(copy_dir, "CHANGELOG.md")
    if not os.path.isfile(cl):
        return "\n".join(sums) + "\n", True
    with open(cl, encoding="utf-8-sig") as f:
        text = f.read().replace("\r\n", "\n")
    version = version.split("-")[0]   # a test release (v0.4.16-mac.1) shows the notes of its version
    m = re.search(r"^## %s(?![\w.])[^\n]*\n(.*?)(?=^## |\Z)" % re.escape(version), text, re.M | re.S)
    if not m or not m.group(1).strip():
        raise Fail("CHANGELOG.md has no '## %s' section with notes; add one first" % version)
    return "\n".join([m.group(1).strip(), ""] + build_lines(paths) + sums) + "\n", False


# --------------------------------------------------------------------------- .publicreplace

class Rule:
    def __init__(self, n, glob, old, new, optional):
        self.n, self.glob, self.old, self.new, self.optional = n, glob, old, new, optional
        if old.startswith("re:"):
            try:
                self.rx = re.compile(old[3:])
            except re.error as e:
                raise Fail(".publicreplace line %d bad regex: %s" % (n, e))
        else:
            self.rx = re.compile(re.escape(old))
        self.label = "%s%s%s => %s" % ("?" if optional else "", "[%s] " % glob if glob else "", old, new)
        self.count = 0
        self.files = 0

    def applies(self, rel):
        if not self.glob:
            return True
        name = rel.rsplit("/", 1)[-1]
        return fnmatch.fnmatchcase(rel, self.glob) or ("/" not in self.glob and fnmatch.fnmatchcase(name, self.glob))


def load_rules(path):
    """Read .publicreplace. Line: [?][[path/glob]] [?]old => new. `old =>` alone deletes the match."""
    rules, lint = [], []
    for n, raw in enumerate(read_lines_file(path), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        optional = False
        if line.startswith("?"):
            optional, line = True, line[1:].lstrip()
        glob = None
        m = re.match(r"\[([^\]]+)\]\s*(.*)$", line)
        if m:
            glob, line = m.group(1).strip(), m.group(2)
        if line.startswith("?"):
            optional, line = True, line[1:].lstrip()
        if line.endswith(" =>"):
            line += " "  # empty replacement: drop the match
        if " => " not in line:
            raise Fail(".publicreplace line %d has no ' => ': %s" % (n, line[:60]))
        old, new = line.split(" => ", 1)
        old, new = old.strip(), new.strip()
        if not old.removeprefix("re:"):
            raise Fail(".publicreplace line %d has an empty pattern" % n)
        if old.startswith("re:"):
            bad = lint_rule(".publicreplace", n, old)
            if bad:
                lint.append(bad)
        rules.append(Rule(n, glob, old, new, optional))
    load_rules.lint = lint
    return rules


load_rules.lint = []


def apply_rules(root, rules):
    """Apply rules to text files under root (the copy). Returns [(label, rel, count)].

    Text is read with CRLF -> LF (so a rule written with \\n matches a Windows file) and written back with the
    file's own line endings and encoding. Binary files are never changed. Rule.count / .files are set."""
    stats = []
    if not rules:
        return stats
    for full, rel in sorted(walk_files(root), key=lambda x: x[1]):
        if os.path.islink(full):
            continue
        wanted = [r for r in rules if r.applies(rel)]
        if not wanted:
            continue
        with open(full, "rb") as f:
            data = f.read()
        text, info = decode(data)
        if text is None:
            continue
        changed = False
        for r in wanted:
            text, n = r.rx.subn(lambda _m, new=r.new: new, text)
            if n:
                r.count += n
                r.files += 1
                stats.append((r.label, rel, n))
                changed = True
        if changed:
            with open(full, "wb") as f:
                f.write(encode_back(text, info))
    return stats


# --------------------------------------------------------------------------- building the copy

def plan(run, repo):
    """Return (public_files, left_out) as sorted lists of repo-relative paths."""
    # -z gives names as they are; without it git quotes non-ASCII names and the copy would skip them.
    allf = [p for p in git(run, repo, "ls-files", "-z").split("\0") if p]
    ign = os.path.join(repo, ".publicignore")
    out = set()
    if os.path.isfile(ign):
        rc, txt = run(["git", "ls-files", "-z", "-ci", "--exclude-from=.publicignore"], cwd=repo)
        if rc != 0:
            raise Fail("git could not read .publicignore: " + txt.strip()[:200])
        out = {p for p in txt.split("\0") if p}
    out |= {p for p in allf if p in ALWAYS_OUT or p.startswith(OVERLAY + "/")}
    return sorted(p for p in allf if p not in out), sorted(out)


def build_copy(repo, files, dest):
    for rel in files:
        src = os.path.join(repo, rel)
        if os.path.islink(src):
            raise Fail("a symbolic link is listed for the public copy: %s. The copy takes no links (it would copy "
                       "what the link points to, even from outside the repo). Replace it with a real file or "
                       "add it to .publicignore." % rel)
        if not os.path.isfile(src):
            if not os.path.islink(src) and not os.path.isdir(src):
                raise Fail("listed for the public copy but not on disk: " + rel)
            continue
        dst = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


def apply_overlay(repo, dest):
    """Copy the files under .publicoverlay/ over the public copy. Returns the paths written, sorted."""
    root = os.path.join(repo, OVERLAY)
    done = []
    if not os.path.isdir(root):
        return done
    for src, rel in walk_files(root):
        if rel in ALWAYS_OUT or rel.startswith(OVERLAY + "/") or rel.split("/")[0] == ".git":
            raise Fail("%s/%s may not be published" % (OVERLAY, rel))
        if os.path.islink(src):
            raise Fail("%s/%s is a symbolic link; the overlay takes real files only" % (OVERLAY, rel))
        dst = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        done.append(rel)
    return sorted(done)


def public_name(repo, name, given=None):
    """--public-name, else the first non-comment line of .publicname, else <repo>-public."""
    if given:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", given):
            raise Fail("--public-name is not a repo name: %s" % given[:60])
        return given
    for line in read_lines_file(os.path.join(repo, ".publicname")):
        line = line.strip()
        if line and not line.startswith("#"):
            if not re.fullmatch(r"[A-Za-z0-9._-]+", line):
                raise Fail(".publicname is not a repo name: %s" % line[:60])
            return line
    return name + "-public"


def owner_of(run, repo):
    rc, url = run(["git", "remote", "get-url", "origin"], cwd=repo)
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?\s*$", url or "")
    if not m:
        raise Fail("cannot read the GitHub owner from the origin remote")
    return m.group(1), m.group(2)


def clear_dir(path):
    for name in os.listdir(path):
        if name == ".git":
            continue
        full = os.path.join(path, name)
        if os.path.isdir(full) and not os.path.islink(full):
            shutil.rmtree(full, onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
        else:
            os.remove(full)


# --------------------------------------------------------------------------- the public repo

class Public:
    """Where the public repo lives. url is a git URL (a local bare repo in tests)."""
    def __init__(self, run, owner, name, url=None, fetch=default_fetch):
        self.run, self.owner, self.name, self.fetch = run, owner, name, fetch
        self.full = "%s/%s" % (owner, name)
        self.given_url = url
        self.url = url or "https://github.com/%s.git" % self.full

    def exists(self):
        """True or False. Raises LookupFailed when no lookup gave a clear answer (no gh login, GraphQL refused,
        no network): an unknown answer must never be read as "does not exist".

        With --public-url only git ls-remote is used. Otherwise three lookups are tried in order, and the first
        clear answer wins: gh repo view (GraphQL, refused in cloud chats), gh api repos/<owner>/<name> (REST)
        and an anonymous git ls-remote of the github.com URL (no credential helper, no prompt)."""
        if self.given_url:
            lookups = [("git ls-remote", ["git", "ls-remote", self.url], NOT_FOUND)]
        else:
            lookups = [
                ("gh repo view", ["gh", "repo", "view", self.full], NOT_FOUND),
                ("gh api", ["gh", "api", "repos/%s" % self.full], API_NOT_FOUND),
                ("git ls-remote", ["git", "-c", "credential.helper=", "ls-remote", self.url], NOT_FOUND),
            ]
        errors = []
        for label, cmd, not_found in lookups:
            rc, text = self.run(cmd)
            if rc == 0:
                return True
            if not_found.search(text or ""):
                return False
            first = (text or "").strip().splitlines()
            errors.append("%s: %s" % (label, first[0][:120] if first else "no output (exit %s)" % rc))
        raise LookupFailed(
            "could not tell whether the public repo %s exists, because every lookup failed (%s).\n"
            "  Pass its git URL with --public-url URL (for example --public-url https://github.com/%s.git) "
            "so the tool reads it with git instead."
            % (self.url if self.given_url else self.full, "; ".join(errors), self.full))

    def releases(self):
        """List of release dicts via the GitHub REST API, or None when that cannot be read."""
        rels, page = [], 1
        while True:
            rc, out = self.run(["gh", "api", "repos/%s/releases?per_page=100&page=%d" % (self.full, page)])
            if rc != 0:
                return None
            try:
                got = json.loads(out)
            except ValueError:
                return None
            if not isinstance(got, list):
                return None
            rels += got
            if len(got) < 100:
                return rels
            page += 1


def check_author(run, repo, rev="HEAD"):
    """Assert that a commit the tool made carries only the bot identity."""
    got = git(run, repo, "log", "-1", "--format=%an%n%ae%n%cn%n%ce", rev).strip().split("\n")
    want = [BOT_NAME, BOT_EMAIL, BOT_NAME, BOT_EMAIL]
    if got != want:
        raise Fail("the new commit is not authored by %r <%s> (got %r): nothing was pushed"
                   % (BOT_NAME, BOT_EMAIL, got))


def scan_history(run, pub, checks, tmp, ignore_file=None):
    """Read-only scan of the existing public repo: every commit (author, committer, message), every blob ever
    in it and its path, every tag object, gitleaks over all commits, and every release (notes and assets).

    Returns (findings, notes): findings as (kind, text); notes are things that could not be checked."""
    found, notes = [], []
    mirror = os.path.join(tmp, "public.git")
    rc, out = run(["git", "clone", "--mirror", "--quiet", pub.url, mirror])
    if rc != 0:
        raise Fail("could not clone the public repo %s: %s" % (pub.url, out.strip()[:300]))
    refs = git(run, mirror, "for-each-ref", "--format=%(refname)%09%(objecttype)%09%(objectname)").split("\n")
    refs = [r.split("\t") for r in refs if r.strip()]
    if not refs:
        return found, notes
    meta = git_bytes(mirror, "log", "--all", "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e")
    for rec in meta.decode("utf-8", "replace").split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, an, ae, cn, ce, msg = (rec.split("\x1f") + [""] * 6)[:6]
        short = sha[:10]
        if (an, ae, cn, ce) != (BOT_NAME, BOT_EMAIL, BOT_NAME, BOT_EMAIL):
            found.append(("author", "commit %s is by %s <%s> / %s <%s>, not the release bot"
                          % (short, an, ae, cn, ce)))
        for kind, m in scan_text("commit %s (author / message)" % short,
                                 "\n".join([an, ae, cn, ce, msg]), checks):
            found.append(("history-" + kind, m))
    for ref, typ, obj in refs:
        if typ == "tag":
            body = git_bytes(mirror, "cat-file", "-p", obj).decode("utf-8", "replace")
            for kind, m in scan_text("tag object %s" % ref, body, checks):
                found.append(("history-" + kind, m))
        for kind, m in scan_text("ref", ref, checks):
            found.append(("history-filename", m.replace("ref:1 ", "ref name %s: " % ref)))
    objs = git_bytes(mirror, "rev-list", "--objects", "--all").decode("utf-8", "replace").split("\n")
    blobs = {}
    paths = set()
    for line in objs:
        if " " in line:
            sha, path = line.split(" ", 1)
            blobs.setdefault(sha, path)
            paths.add(path)
    for path in sorted(paths):
        for kind, m in scan_name(path, checks):
            found.append(("history-" + kind, m))
    if blobs:
        p = subprocess.run(["git", "cat-file", "--batch"], cwd=mirror, env=clean_env(),
                           input=("\n".join(blobs) + "\n").encode(), capture_output=True)
        data, i = p.stdout, 0
        seen_msgs = set()
        while i < len(data):
            nl = data.index(b"\n", i)
            head = data[i:nl].decode("ascii", "replace").split()
            if len(head) < 3:
                i = nl + 1
                continue
            sha, typ, size = head[0], head[1], int(head[2])
            body = data[nl + 1:nl + 1 + size]
            i = nl + 1 + size + 1
            if typ != "blob":
                continue
            for kind, m in scan_blob("%s (blob %s)" % (blobs[sha], sha[:10]), body, checks):
                if m not in seen_msgs:
                    seen_msgs.add(m)
                    found.append(("history-" + kind, m))
    leak = scan_secrets(run, mirror, ignore_file, history=True)
    if leak:
        found.append(("history-" + leak[0], leak[1].replace("gitleaks", "gitleaks (public history)", 1)))
    rels = pub.releases()
    if rels is None:
        notes.append("releases NOT checked: the GitHub API could not be read (gh api)")
    else:
        def download(a):
            dest = os.path.join(tmp, "asset_%s" % a.get("id"))
            return dest, *pub.fetch(["gh", "api", "-H", "Accept: application/octet-stream",
                                     "repos/%s/releases/assets/%s" % (pub.full, a.get("id"))], dest)
        with ThreadPoolExecutor(8) as pool:
            got = pool.map(download, [a for r in rels for a in r.get("assets") or []])
        for r in rels:
            tag = r.get("tag_name", "?")
            for kind, m in scan_text("release %s (title / notes)" % tag,
                                     "%s\n%s\n%s" % (tag, r.get("name") or "", r.get("body") or ""), checks):
                found.append(("release-" + kind, m))
            for a in r.get("assets") or []:
                dest, rc, err = next(got)
                if rc != 0:
                    notes.append("release %s asset %s NOT checked: %s" % (tag, a.get("name"), err.strip()[:120]))
                    continue
                with open(dest, "rb") as f:
                    blob = f.read()
                for m in release_blob_findings("%s/%s" % (tag, a.get("name")), blob, checks):
                    found.append(("release-asset", m))
    return found, notes


def leftovers(run, pub, tmp):
    """What a fresh history leaves behind: refs other than main, and releases. Returns printable lines."""
    lines = []
    rc, out = run(["git", "ls-remote", pub.url])
    refs = [l.split("\t")[1] for l in out.split("\n") if "\t" in l] if rc == 0 else []
    for ref in refs:
        if ref in ("HEAD", "refs/heads/main") or ref.endswith("^{}") or ref.startswith("refs/pull/"):
            continue
        lines.append("  delete %s:   git push %s --delete %s" % (ref, pub.url, ref))
    rels = pub.releases()
    if rels is None:
        lines.append("  releases could not be listed: check https://github.com/%s/releases by hand" % pub.full)
    for r in rels or []:
        lines.append("  delete release %s (id %s, %d asset(s)):   gh api -X DELETE repos/%s/releases/%s"
                     % (r.get("tag_name"), r.get("id"), len(r.get("assets") or []), pub.full, r.get("id")))
        lines.append("    then re-create it from the new main: python tools/publish_public.py --release %s <files>"
                     % r.get("tag_name"))
    return lines


def publish(run, copy_dir, pub, sha, tmp, fresh=False, can_create=True):
    full = pub.full
    if not pub.exists():
        if pub.given_url or not can_create:
            raise Fail("the public repo %s does not exist" % pub.url)
        git(run, copy_dir, "init", "-b", "main")
        git(run, copy_dir, "add", "-A")
        git(run, copy_dir, *BOT, "commit", "-m", "Public release from %s" % sha)
        check_author(run, copy_dir)
        rc, out = run(["gh", "repo", "create", full, "--public", "--source", ".",
                       "--remote", "origin", "--push"], cwd=copy_dir)
        if rc != 0:
            raise Fail("gh repo create failed: " + out.strip()[:300])
        return "created %s with one commit" % full
    if fresh:
        git(run, copy_dir, "init", "-b", "main")
        git(run, copy_dir, "add", "-A")
        git(run, copy_dir, *BOT, "commit", "-m", "Public release from %s" % sha)
        check_author(run, copy_dir)
        if git(run, copy_dir, "rev-list", "--count", "HEAD").strip() != "1":
            raise Fail("the fresh history is not a single commit: nothing was pushed")
        rc, out = run(["git", "push", "--force", pub.url, "HEAD:refs/heads/main"], cwd=copy_dir)
        if rc != 0:
            raise Fail("force push failed: " + out.strip()[:300])
        return "replaced the history of %s with one new root commit" % full
    clone = os.path.join(tmp, "clone")
    rc, out = run(["git", "clone", "--quiet", pub.url, clone])
    if rc != 0:
        raise Fail("clone of the public repo failed: " + out.strip()[:300])
    clear_dir(clone)
    for name in os.listdir(copy_dir):
        if name == ".git":
            continue
        s, d = os.path.join(copy_dir, name), os.path.join(clone, name)
        shutil.copytree(s, d, symlinks=True) if os.path.isdir(s) else shutil.copy2(s, d)
    git(run, clone, "add", "-A")
    if not git(run, clone, "status", "--porcelain").strip():
        return "%s already matches, nothing to push" % full
    git(run, clone, *BOT, "commit", "-m", "Update from %s" % sha)
    check_author(run, clone)
    rc, out = run(["git", "push", "origin", "HEAD"], cwd=clone)
    if rc != 0:
        raise Fail("push failed: " + out.strip()[:300])
    return "updated %s with one new commit" % full


# --------------------------------------------------------------------------- main

def main(argv=None, run=default_run, input_fn=input, out=print, fetch=default_fetch):
    ap = argparse.ArgumentParser(description="Clean public publish tool v%s (see TOOL.md)" % TOOL_VERSION)
    ap.add_argument("--publish", action="store_true", help="publish one new commit on the public main")
    ap.add_argument("--fresh-history", action="store_true",
                    help="publish as ONE new root commit and force-push it over the public main")
    ap.add_argument("--check-public", action="store_true",
                    help="read-only scan of the live public repo's history, tags and releases")
    ap.add_argument("--public-name")
    ap.add_argument("--public-url", help="git URL of the public repo (default: its github.com https URL)")
    ap.add_argument("--release", metavar="vX.Y.Z")
    ap.add_argument("--repo", default=".", help="path inside the private repo")
    ap.add_argument("--out", metavar="DIR", help="save the clean copy in DIR (new or empty); never publishes")
    ap.add_argument("files", nargs="*", help="release files (with --release)")
    a = ap.parse_args(argv)
    try:
        return _main(a, run, input_fn, out, fetch)
    except Fail as e:
        out("STOP: %s" % e)
        return 2


def summary(findings):
    kinds = {}
    for k, _m in findings:
        kinds[k] = kinds.get(k, 0) + 1
    return ", ".join("%s %d" % (k, n) for k, n in sorted(kinds.items())) or "none"


def _main(a, run, input_fn, out, fetch):
    pushes = a.publish or a.release or a.fresh_history
    if pushes and os.environ.get("CLAUDE_CODE_REMOTE", "").lower() == "true":
        raise Fail("this is a cloud chat (CLAUDE_CODE_REMOTE=true): --publish, --release and --fresh-history run "
                   "on the PC only. Here use a dry run, --out DIR or --check-public.")
    if a.files and not a.release:
        raise Fail("release files were given without --release")
    repo = git(run, os.path.abspath(a.repo), "rev-parse", "--show-toplevel").strip()
    try:
        owner, name = owner_of(run, repo)
    except Fail:
        if not (a.check_public and a.public_url):
            raise
        # --check-public reads the URL it was given, so a clone with no GitHub origin can still be checked
        m = re.search(r"github\.com[:/]([^/]+)/", a.public_url)
        owner, name = (m.group(1) if m else "local"), os.path.basename(repo)
    public = public_name(repo, name, a.public_name)
    pc = os.path.join(repo, ".publiccheck")
    checks = Checks(pc)
    gi = os.path.join(repo, ".gitleaksignore")
    gi = gi if os.path.isfile(gi) else None
    pub = Public(run, owner, public, a.public_url, fetch)

    if a.check_public:
        if pushes or a.out:
            raise Fail("--check-public is read-only; run it on its own")
        if checks.lint:
            for l in checks.lint:
                out("  lint: " + l)
            raise Fail("fix the .publiccheck rules above first")
        try:
            there = pub.exists()
        except LookupFailed as e:
            out("STOP: %s" % e)
            return LOOKUP_FAILED
        if not there:
            if a.public_url:
                # A URL given by hand that reads as missing is a typo or a repo made private as often as a
                # repo never made, so it must not pass as clean.
                out("STOP: nothing was found at the public URL %s, so nothing was checked; check the URL, or "
                    "leave out --public-url if the public repo was never made." % a.public_url)
                return LOOKUP_FAILED
            out("Public repo %s does not exist. Nothing to check." % pub.url)
            return 0
        tmp = tempfile.mkdtemp(prefix="publish_public_")
        try:
            found, notes = scan_history(run, pub, checks, tmp, gi)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        out("Public repo: %s (%s)" % (pub.full, pub.url))
        out("History, tags and releases: %d finding(s)" % len(found))
        for _k, m in found:
            out("  " + m)
        for n in notes:
            out("  NOT CHECKED: " + n)
        out("Summary: " + summary(found))
        if found:
            out("\nThe public repo still holds these. A new commit cannot remove them: run --fresh-history "
                "on the PC, then delete the old tags and releases it lists.")
            return 1
        return 4 if notes else 0

    if git(run, repo, "status", "--porcelain").strip():
        raise Fail("uncommitted changes in the private repo. Commit or stash first.")
    if a.out and os.path.exists(a.out) and os.listdir(a.out):
        raise Fail("--out folder is not empty: %s" % os.path.abspath(a.out))
    sha = git(run, repo, "rev-parse", "--short", "HEAD").strip()
    files, left = plan(run, repo)
    tmp = tempfile.mkdtemp(prefix="publish_public_")
    try:
        copy_dir = os.path.join(tmp, "copy")
        os.makedirs(copy_dir)
        build_copy(repo, files, copy_dir)
        overlaid = apply_overlay(repo, copy_dir)
        rules = load_rules(os.path.join(repo, ".publicreplace"))
        stats = apply_rules(copy_dir, rules)
        findings = []
        for l in checks.lint + load_rules.lint:
            findings.append(("lint", "rule lint: " + l))
        for r in rules:
            if r.count == 0 and not r.optional:
                findings.append(("replace-unused", ".publicreplace line %d matched nothing: %s (fix it, or mark "
                                 "it optional with a leading ?)" % (r.n, r.label)))
        found = scan_secrets(run, copy_dir, gi)
        if found:
            findings.append(found)
        findings += scan_tree(copy_dir, checks)
        notes = generate = None
        if a.release:
            findings += [("release-asset", m) for m in scan_release_files(a.files, checks)]
            notes, generate = release_notes(copy_dir, a.release, a.files)

        out("publish_public.py v%s" % TOOL_VERSION)
        out("Private repo: %s/%s at %s" % (owner, name, sha))
        out("Public repo would be: %s/%s" % (owner, public))
        out("\nFiles going public (%d):" % len(files))
        for f in files:
            out("  " + f)
        out("\nFiles left out (%d):" % len(left))
        for f in left:
            out("  " + f)
        if overlaid:
            out("\nFrom %s/ (public copy only) (%d):" % (OVERLAY, len(overlaid)))
        for f in overlaid:
            out("  %s (%s)" % (f, "replaced" if f in files else "added"))
        out("\nReplacements in the public copy only (%d):" % sum(c for _, _, c in stats))
        for r in rules:
            out("  %d x %s  (%d file(s))" % (r.count, r.label, r.files))
        for label, rel, c in stats:
            out("    %s: %d x %s" % (rel, c, label))
        out("\nFindings (%d):" % len(findings))
        for _k, f in findings:
            out("  " + f)
        out("\nSummary: %s" % summary(findings))
        if a.out:
            dest = os.path.abspath(a.out)
            shutil.copytree(copy_dir, dest, dirs_exist_ok=True, symlinks=True)
            out("\nClean copy written to %s (nothing published)." % dest)
            if pushes:
                out("--out never publishes; run again without --out to publish.")
            return 1 if findings else 0
        if findings:
            out("\nBLOCKED: fix the findings first.")
            return 1
        if not pushes:
            out("\nDry run only. Nothing was published.")
            return 0

        if not a.fresh_history and pub.exists():
            hist, hnotes = scan_history(run, pub, checks, os.path.join(tmp, "hist"), gi)
            if hist or hnotes:
                out("\nThe existing public repo %s is not clean:" % pub.full)
                for _k, m in hist:
                    out("  " + m)
                for n in hnotes:
                    out("  NOT CHECKED: " + n)
                out("Summary: " + summary(hist))
                if hist:
                    raise Fail("the public history holds blocked words, paths or secrets. A new commit on top "
                               "would leave them public. Run with --fresh-history instead.")
                raise Fail("the public releases could not be checked; fix that (gh auth) and run again.")

        if a.fresh_history:
            out("\n--fresh-history: the public main will be REPLACED by one new commit (force push).")
        typed = input_fn("\nType the private repo name (%s) to confirm: " % name).strip()
        if typed != name:
            out("Confirmation did not match. Nothing was published.")
            return 3
        if a.publish or a.fresh_history:
            out(publish(run, copy_dir, pub, sha, tmp, fresh=a.fresh_history))
        if a.fresh_history:
            left_lines = leftovers(run, pub, tmp)
            out("\nOld history is still reachable through these. Delete them now, then re-create each release:")
            for l in left_lines or ["  (none: no other branches, tags or releases)"]:
                out(l)
            out("GitHub may keep the old commits viewable by their id until its cache is cleared; for a leak, "
                "also ask GitHub Support to purge cached views, or delete and re-create the repo.\n"
                "Then run --check-public: it must report 0 findings.")
        if a.release:
            notes_path = os.path.join(tmp, "release_notes.md")
            with open(notes_path, "w", encoding="utf-8") as f:
                f.write(notes)
            cmd = ["gh", "release", "create", a.release, *a.files, "--repo", pub.full,
                   "--title", a.release, "--notes-file", notes_path]
            if generate:
                cmd.append("--generate-notes")
            if "-" in a.release:   # a test release: never "Latest", so no copy updates to it
                cmd.append("--prerelease")
            rc, o = run(cmd)
            if rc != 0:
                raise Fail("gh release failed: " + o.strip()[:300])
            out("release %s created on %s" % (a.release, pub.full))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
