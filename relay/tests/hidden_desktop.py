"""Starts a test's window on a Windows desktop that is never shown, at below normal priority, so it cannot take his
keyboard focus or typing (28 Dec 2026: the setup window tests took the cursor out of his text box). The desk helper's
run_hidden.py does the work. There is no switch to turn this off.

Use hidden_desktop.run(args, env=..., timeout=...) wherever a test would use subprocess.run to open a window."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_spec = importlib.util.spec_from_file_location("_run_hidden_for_window_tests",
                                               Path(__file__).resolve().parents[1] / "deskhelper" / "run_hidden.py")
run_hidden = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_hidden)
run_hidden.NAME = "RelayWindowTests"        # its own desktop: a desk helper run may be using the other one


def run(args, env=None, timeout: int = 120) -> subprocess.CompletedProcess:
    """Like subprocess.run(args, capture_output=True, text=True, env=env, timeout=timeout), on the hidden desktop."""
    with tempfile.TemporaryDirectory() as d:
        job, done, log = Path(d) / "job.json", Path(d) / "done.json", Path(d) / "log.txt"
        env = os.environ if env is None else env
        names = {k.upper() for k in env}
        # the child inherits this process's environment, so only what the test changes is written down (made-up values)
        job.write_text(json.dumps({"args": [str(a) for a in args], "cwd": os.getcwd(), "timeout": timeout, "done": str(done),
                                   "set": {k: v for k, v in env.items() if os.environ.get(k) != v},
                                   "unset": [k for k in os.environ if k.upper() not in names]}), encoding="utf-8")
        run_hidden.run([sys.executable, str(Path(__file__).resolve()), str(job)], log, cwd=Path(d), limit_s=timeout + 30,
                       out=io.StringIO())
        if not done.is_file():
            said = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
            if "TimeoutExpired" in said or not said:
                raise subprocess.TimeoutExpired(args, timeout, output=said)
            raise RuntimeError("nothing came back from the hidden desktop:\n" + said)
        r = json.loads(done.read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(args, r["code"], r["out"], r["err"])


def _child(job_file: str) -> None:
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    for k in job["unset"]:
        os.environ.pop(k, None)
    os.environ.update(job["set"])
    p = subprocess.run(job["args"], cwd=job["cwd"], timeout=job["timeout"], capture_output=True, text=True, errors="replace",
                       creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    Path(job["done"]).write_text(json.dumps({"code": p.returncode, "out": p.stdout, "err": p.stderr}), encoding="utf-8")


if __name__ == "__main__":
    _child(sys.argv[1])
