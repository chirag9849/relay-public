"""Copies Relay's runtime files for the Mac installer (Python standard library only).

    python copy_relay.py SOURCE TARGET

Leaves out tests, data, eval, caches, the Windows-only files (*.ps1, *.vbs, *.bat, *.cmd, deskhelper, startup-backup)
and any config.local.json. An existing config.json at TARGET is kept (the caller upgrades it); data/ is never touched.
Each file is written under a temporary name and moved into place, so a copy cut off half way leaves no half file.
Prints "copied N, kept K".
"""
import os
import shutil
import sys

SKIP_DIRS_TOP = {"tests", "data", "eval", "deskhelper", "startup-backup"}
SKIP_DIRS_ANY = {"__pycache__", ".git", "node_modules"}
SKIP_EXT = (".ps1", ".vbs", ".bat", ".cmd", ".pyc")
SKIP_NAMES = {"config.local.json", ".DS_Store"}
KEEP_IF_PRESENT = {"config.json"}


def wanted(rel_parts):
    if rel_parts[0] in SKIP_DIRS_TOP and len(rel_parts) > 1:
        return False
    if any(p in SKIP_DIRS_ANY for p in rel_parts[:-1]):
        return False
    name = rel_parts[-1]
    return name not in SKIP_NAMES and not name.lower().endswith(SKIP_EXT)


def copy_tree(source, target):
    copied = kept = 0
    for root, dirs, files in os.walk(source):
        rel_root = os.path.relpath(root, source)
        top = [] if rel_root == "." else rel_root.split(os.sep)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS_ANY and not (not top and d in SKIP_DIRS_TOP)]
        for name in files:
            parts = top + [name]
            if not wanted(parts):
                continue
            rel = os.path.join(*parts)
            dest = os.path.join(target, rel)
            if rel in KEEP_IF_PRESENT and os.path.exists(dest):
                kept += 1
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".relay-tmp"
            shutil.copyfile(os.path.join(root, name), tmp)
            shutil.copymode(os.path.join(root, name), tmp)
            os.replace(tmp, dest)
            copied += 1
    return copied, kept


def main(argv):
    if len(argv) != 3:
        print("usage: copy_relay.py SOURCE TARGET", file=sys.stderr)
        return 2
    source, target = argv[1], argv[2]
    if not os.path.isfile(os.path.join(source, "relay.py")):
        print(f"{source} does not hold relay.py", file=sys.stderr)
        return 2
    os.makedirs(target, exist_ok=True)
    copied, kept = copy_tree(source, target)
    print(f"copied {copied}, kept {kept}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
