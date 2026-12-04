#!/usr/bin/env python3
"""Cloud chat setup (SessionStart hook). Does nothing unless CLAUDE_CODE_REMOTE == "true".

Relay uses only the Python standard library, so there is nothing to install.
This only checks the python3 version and prints one line. The marker
~/.cache/cloud_setup/<repo>.sha keeps it quiet after the first run for the same version.
Always exits 0. Standard library only.
"""
import os
import sys

REPO = "relay"
MIN = (3, 12)  # what the cloud image offers; Relay is written on 3.14 with no 3.14-only syntax needed


def run_setup(env, home, version=None, out=print):
    if env.get("CLAUDE_CODE_REMOTE") != "true":
        return
    v = tuple((version or sys.version_info)[:3])
    want = "python-%d.%d.%d" % v
    marker = os.path.join(home, ".cache", "cloud_setup", REPO + ".sha")
    try:
        with open(marker, encoding="utf-8") as fh:
            if fh.read().strip() == want:
                out("Cloud setup: already done (%s)" % want)
                return
    except OSError:
        pass
    note = "ok" if v[:2] >= MIN else "older than %d.%d, some tests may fail" % MIN
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(want)
    except OSError:
        pass
    out("Cloud setup: %s, no packages needed (%s)" % (want, note))


def main(env=None, home=None, version=None, out=print):
    try:
        env = os.environ if env is None else env
        run_setup(env, home or os.path.expanduser("~"), version=version, out=out)
    except Exception as e:  # never fail the session
        out("Cloud setup skipped: %s" % type(e).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
