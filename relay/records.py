"""Write a turn's end-of-turn records in one call: records.py <file.json> [--root <folder>].

Keys (all optional): log, edits [{file, old, new}], append [{file, text}], before [{file, marker, text}].
It writes exactly the text it is given. All or nothing: any failure writes nothing, exit 1.
"""
import json
import os
import re
import sys
import time
from pathlib import Path


class Fail(Exception):
    pass


def _short(s):
    return repr(s[:60])


def run(spec, root, now=None):
    root = Path(root)
    now = now or time.localtime()
    state = {}  # path -> [text with \n, newline, bom, original text]

    def load(name):
        p = Path(name)
        p = p if p.is_absolute() else root / p
        if p not in state:
            if not p.is_file():
                raise Fail(f"file not found: {p}")
            b = p.read_bytes()
            bom = b.startswith(b"\xef\xbb\xbf")
            raw = b[3:] if bom else b
            t = raw.decode("utf-8")
            state[p] = [t.replace("\r\n", "\n"), "\r\n" if "\r\n" in t else "\n", bom, b]
        return state[p]

    def once(text, needle, what, name):
        n = text.count(needle)
        if n != 1:
            raise Fail(f"{what} found {n} times in {name}: {_short(needle)}")

    changed = False
    if spec.get("log"):
        changed = True
        e = load("LOG.md")
        entry = f"- {time.strftime('%Y-%m-%d %H:%M', now)} {spec['log']}\n"
        t = e[0]
        i = t.find("\n## Prompt log")
        j = t.find("\n## ", i + 1) if i >= 0 else -1
        e[0] = t.rstrip("\n") + "\n" + entry if j < 0 else t[:j].rstrip("\n") + "\n" + entry + t[j:]
    for op in spec.get("edits", []):
        changed = True
        e = load(op["file"])
        once(e[0], op["old"], "old text", op["file"])
        e[0] = e[0].replace(op["old"], op["new"], 1)
    for op in spec.get("before", []):
        changed = True
        e = load(op["file"])
        once(e[0], op["marker"], "marker", op["file"])
        e[0] = e[0].replace(op["marker"], op["text"] + op["marker"], 1)
    for op in spec.get("append", []):
        changed = True
        e = load(op["file"])
        e[0] = e[0].rstrip("\n") + "\n\n" + op["text"].rstrip("\n") + "\n"
    if changed and (root / "PROGRESS.md").is_file():
        e = load("PROGRESS.md")
        e[0] = re.sub(r"(Last updated: )\d{4}-\d\d-\d\d \d\d:\d\d",
                      lambda m: m.group(1) + time.strftime("%Y-%m-%d %H:%M", now), e[0], count=1)

    out = []
    for p, (t, nl, bom, orig) in state.items():
        data = (b"\xef\xbb\xbf" if bom else b"") + t.replace("\n", nl).encode("utf-8")
        if data == orig:
            continue
        tmp = p.with_name(p.name + ".records.tmp")
        out.append((p, tmp, data))
    for p, tmp, data in out:  # all validated: now write
        tmp.write_bytes(data)
        os.replace(tmp, p)
    return [str(p) for p, _, _ in out]


def main(argv):
    args = argv[1:]
    root = "."
    if "--root" in args:
        i = args.index("--root")
        root = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print("usage: records.py <file.json> [--root <folder>]")
        return 1
    try:
        spec = json.loads(Path(args[0]).read_text(encoding="utf-8-sig"))
        for p in run(spec, root):
            print(f"changed {p}")
    except (Fail, OSError, ValueError, KeyError, TypeError) as ex:
        print(f"records.py: nothing written. {ex}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
