"""Slim CLAUDE.md (13 Dec 2026, owner's message 258): an option the person runs, never automatic.

Claude Code sends CLAUDE.md with every call of every chat in a project, so a long CLAUDE.md is re-read thousands
of times. Many of its lines are notes about one module that only matter while that module is being worked on.
`relay slim` moves such notes, word for word, into `.claude/rules/slim/<name>.md` files with a `paths:` list; Claude
Code loads a rule file only when a file on its list is read or edited (and again after a compaction the same way).
A one-line index entry stays in CLAUDE.md where the note was, so nothing disappears from view.

    relay slim [FOLDER]            preview: what would move and how much smaller CLAUDE.md gets (changes nothing)
    relay slim [FOLDER] --apply    do it: backup first, then check that every original line still exists somewhere
    relay slim [FOLDER] --undo     put the backup back and remove the files it made

What moves: a bullet ("- " or "  - ") of at least MIN_CHARS characters that names at least one tracked file, outside
the sections that hold rules (KEEP_SECTIONS), and not a bullet with sub-bullets under it. Everything else stays.
Standard library only; no network; nothing is sent anywhere.
"""
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import time

OPTION_TEXT = (
    "Slim CLAUDE.md: moves long notes about single files out of CLAUDE.md into small files that Claude Code loads "
    "only when one of those files is opened.\n"
    "Pro: every message re-reads less, so chats cost less. Con: a moved note is unseen until its file is opened "
    "(a one-line pointer stays); undo any time with `relay slim --undo`.")
RULES_DIR = os.path.join(".claude", "rules", "slim")
MANIFEST = ".slim.json"
BACKUP = "CLAUDE.md.before-slim"
MIN_CHARS = 300                     # shorter notes save too little to be worth hiding
# Sections that hold rules or advice for any task (tests, setup, cloud chats) stay whole: those notes matter whatever
# file is open. Only module notes (sections such as "Layout" or "How the code works") move.
KEEP_SECTIONS = re.compile(r"read|rule|first|important|never|always|safety|privacy|secret|sync|must|don'?t|do not|"
                           r"test|technical|cloud|setup|install|general|start", re.I)
INTRO = ("Notes about single files are in `.claude/rules/slim/*.md` (made by `relay slim`). Each loads by itself when "
         "a file on its `paths:` list is read or edited. A line ending in `-> file` points to one; open it with Read "
         "when you need it sooner.")
INTRO_MARK = "made by `relay slim`"
PATH_RE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)+[\w.-]+\.\w+|[\w-]+\.(?:py|ps1|js|ts|tsx|mjs|json|toml|md|cmd|sh))")


def tracked(folder):
    """The project's files, as paths relative to the folder (git when it is a repo, else a walk)."""
    try:
        r = subprocess.run(["git", "-C", folder, "ls-files"], capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return [p for p in r.stdout.split("\n") if p]
    except (OSError, subprocess.SubprocessError):
        pass
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "venv")]
        for f in files:
            out.append(os.path.relpath(os.path.join(root, f), folder).replace(os.sep, "/"))
    return out


class Names:
    """Turns words in a note into tracked files: a full path, a unique base name, or `module.attr` of a unique .py."""

    def __init__(self, files):
        self.files = set(files)
        self.base = collections.defaultdict(list)
        self.mods = collections.defaultdict(list)
        for f in files:
            b = f.rsplit("/", 1)[-1]
            self.base[b].append(f)
            if b.endswith(".py"):
                self.mods[b[:-3]].append(f)

    def refs(self, text):
        found = set()
        for p in PATH_RE.findall(text):
            p = p.strip(".")
            if p in self.files:
                found.add(p)
            elif "/" not in p and len(self.base.get(p, ())) == 1:
                found.add(self.base[p][0])
            elif "/" in p:                               # "app/x.py" written from a parent folder's point of view
                hits = [f for f in self.files if f.endswith("/" + p)]
                if len(hits) == 1:
                    found.add(hits[0])
        for tok in re.findall(r"`([^`]+)`", text):
            m = re.match(r"([a-z_][a-z0-9_]*)\.[A-Za-z_]", tok)
            if m and len(self.mods.get(m.group(1), ())) == 1:
                found.add(self.mods[m.group(1)][0])
        return sorted(found)


def chunks(text):
    """Lines grouped: a bullet with its continuation lines, or a run of other lines. Each knows its section."""
    out, cur, section = [], None, ""
    for ln in text.split("\n"):
        if ln.startswith("#"):
            section = ln.lstrip("#").strip()
            cur = {"lines": [ln], "bullet": False, "section": section}
            out.append(cur)
            cur = None
            continue
        if ln.startswith("- ") or ln.startswith("  - "):
            cur = {"lines": [ln], "bullet": True, "sub": ln.startswith("  - "), "section": section}
            out.append(cur)
        elif cur is not None and cur["bullet"] and ln.strip() and ln.startswith("  "):
            cur["lines"].append(ln)
        else:
            if cur is None or cur["bullet"]:
                cur = {"lines": [], "bullet": False, "section": section}
                out.append(cur)
            cur["lines"].append(ln)
    return out


def plan(folder):
    """What a slim would do. Returns a dict; changes nothing."""
    path = os.path.join(folder, "CLAUDE.md")
    if not os.path.isfile(path):
        return {"error": "no CLAUDE.md in " + folder}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if INTRO_MARK in text:
        return {"error": "already slimmed (run `relay slim --undo` first to redo it)"}
    names = Names(tracked(folder))
    cs = chunks(text)
    moves, used = [], collections.Counter()
    for i, c in enumerate(cs):
        if not c["bullet"]:
            continue
        body = "\n".join(c["lines"])
        nxt = cs[i + 1] if i + 1 < len(cs) else None
        has_children = (not c["sub"]) and nxt is not None and nxt.get("bullet") and nxt.get("sub")
        if len(body) < MIN_CHARS or has_children or KEEP_SECTIONS.search(c["section"] or ""):
            continue
        refs = names.refs(body)
        if not refs:
            continue
        key = re.sub(r"[^\w-]+", "-", refs[0].rsplit("/", 1)[-1].rsplit(".", 1)[0]).strip("-").lower() or "note"
        used[key] += 1
        name = key + ".md" if used[key] == 1 else "%s-%d.md" % (key, used[key])
        moves.append({"i": i, "name": name, "paths": refs, "chars": len(body)})
    new_text = _rebuild(cs, moves)
    return {"folder": folder, "text": text, "new_text": new_text, "moves": moves, "chunks": cs,
            "before": len(text.encode("utf-8")), "after": len(new_text.encode("utf-8"))}


def _index_line(c, m):
    first = c["lines"][0].lstrip(" -").split("\n")[0]
    summ = re.split(r"(?<=[\w`)\]]): ", first, maxsplit=1)[0][:110]
    return ("  - " if c["sub"] else "- ") + summ + " -> `.claude/rules/slim/%s`" % m["name"]


def _rebuild(cs, moves):
    by_i = {m["i"]: m for m in moves}
    out, intro_done = [], not moves
    for i, c in enumerate(cs):
        if i in by_i:
            if not intro_done:                      # the pointer explanation goes just above the first index line
                out.append(INTRO)
                intro_done = True
            out.append(_index_line(c, by_i[i]))
        else:
            out.append("\n".join(c["lines"]))
    return "\n".join(out)


def _rule_text(c, m):
    lines = [ln[2:] if c["sub"] and ln.startswith("  ") else ln for ln in c["lines"]]
    return ("---\npaths:\n" + "".join('  - "%s"\n' % p for p in m["paths"]) + "---\n"
            "From CLAUDE.md, section \"%s\" (moved word for word by `relay slim`).\n\n" % c["section"]
            + "\n".join(lines) + "\n")


def lost_lines(old_text, new_text, rule_texts):
    """Every non-empty line of the old CLAUDE.md must still exist in the new one or a rule file (counted)."""
    want = collections.Counter(ln.strip() for ln in old_text.split("\n") if ln.strip())
    have = collections.Counter(ln.strip() for ln in new_text.split("\n") if ln.strip())
    for t in rule_texts:
        for ln in t.split("\n"):
            if ln.strip():
                have[ln.strip()] += 1
    return [ln for ln, n in want.items() if have[ln] < n]


def apply(folder):
    p = plan(folder)
    if "error" in p:
        return p
    if not p["moves"]:
        return dict(p, applied=False)
    rdir = os.path.join(folder, RULES_DIR)
    if os.path.exists(os.path.join(rdir, MANIFEST)):
        return {"error": "a slim is already recorded in " + rdir + " (run --undo first)"}
    rules = {m["name"]: _rule_text(p["chunks"][m["i"]], m) for m in p["moves"]}
    lost = lost_lines(p["text"], p["new_text"], rules.values())
    if lost:
        return {"error": "refused: %d line(s) would be lost, nothing changed" % len(lost), "lost": lost[:5]}
    os.makedirs(rdir, exist_ok=True)
    clash = [n for n in rules if os.path.exists(os.path.join(rdir, n))]
    if clash:
        return {"error": "refused: these files already exist: " + ", ".join(clash)}
    shutil.copy2(os.path.join(folder, "CLAUDE.md"), os.path.join(rdir, BACKUP))
    for n, t in rules.items():
        with open(os.path.join(rdir, n), "w", encoding="utf-8", newline="\n") as f:
            f.write(t)
    tmp = os.path.join(folder, "CLAUDE.md.slim-tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(p["new_text"])
    os.replace(tmp, os.path.join(folder, "CLAUDE.md"))
    with open(os.path.join(rdir, MANIFEST), "w", encoding="utf-8") as f:
        json.dump({"made": sorted(rules), "at": time.strftime("%Y-%m-%d %H:%M"), "before": p["before"],
                   "after": p["after"]}, f, indent=1)
    return dict(p, applied=True)


def undo(folder):
    rdir = os.path.join(folder, RULES_DIR)
    man, bak = os.path.join(rdir, MANIFEST), os.path.join(rdir, BACKUP)
    if not (os.path.isfile(man) and os.path.isfile(bak)):
        return {"error": "nothing to undo in " + folder}
    with open(man, encoding="utf-8") as f:
        made = json.load(f).get("made", [])
    os.replace(bak, os.path.join(folder, "CLAUDE.md"))
    for n in made:
        q = os.path.join(rdir, os.path.basename(n))
        if os.path.isfile(q):
            os.remove(q)
    os.remove(man)
    try:
        os.rmdir(rdir)
    except OSError:
        pass
    return {"undone": len(made)}


def report(p):
    if "error" in p:
        return "[slim] " + p["error"] + "".join("\n  lost: " + ln[:100] for ln in p.get("lost", []))
    if not p["moves"]:
        return "[slim] nothing to move: no long note in CLAUDE.md names a single file of this project."
    saved = p["before"] - p["after"]
    lines = [OPTION_TEXT, "",
             "CLAUDE.md: %s bytes -> %s bytes (%d%% smaller, about %s fewer tokens on every message; ~4 bytes a token)."
             % (format(p["before"], ","), format(p["after"], ","), round(100 * saved / max(p["before"], 1)),
                format(saved // 4, ",")),
             "%d notes would move:" % len(p["moves"])]
    for m in p["moves"][:12]:
        lines.append("  %-28s %5d chars, loads with %s%s" % (m["name"], m["chars"], m["paths"][0],
                                                             " +%d" % (len(m["paths"]) - 1) if len(m["paths"]) > 1 else ""))
    if len(p["moves"]) > 12:
        lines.append("  ... and %d more" % (len(p["moves"]) - 12))
    lines.append("Done: backup in .claude/rules/slim/%s; every line checked." % BACKUP if p.get("applied")
                 else "Nothing changed. Run `relay slim --apply` to do it.")
    return "\n".join(lines)


def cli(folder=None, do_apply=False, do_undo=False):
    folder = os.path.abspath(folder or os.getcwd())
    if do_undo:
        r = undo(folder)
        print("[slim] " + r["error"] if "error" in r else "[slim] CLAUDE.md restored; %d files removed." % r["undone"])
        return 1 if "error" in r else 0
    r = apply(folder) if do_apply else plan(folder)
    print(report(r))
    return 1 if "error" in r else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    sys.exit(cli(next((x for x in a if not x.startswith("--")), None), "--apply" in a, "--undo" in a))
