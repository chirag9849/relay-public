"""One-week live test: helpers with a clear brief that carries its own check start on Haiku (owner, 4 Dec 2026).

The aim: test the cheapest model first for helpers, then after 1 week of testing
check the results and build on them. A stand-in rerun on 4 Dec (30 made-up briefs, Haiku did each, Sonnet checked each)
had 30 of 30 right by the mechanical keys, no missed failure and no false alarm.

How it runs (hooks/agent_model_hook.py calls this, PreToolUse on the Agent tool; nothing here calls any API)
  * Only a helper the hook would otherwise give Sonnet (no model, "inherit", or an Opus brief the hook already moves).
    Pinned agent types, "OPUS NEEDED:", his own named model and the judging / review / design kinds stay as before.
  * The brief must be clear and carry its own check (has_check()): a "CHECK:" / "Verify:" / "Done when:" line, tests
    that must pass, or an exact expected output. Risky words, "think carefully" words and very long briefs keep Sonnet.
  * The helper gets model "haiku" and an id (h + 8 digits). The note to the main chat says: before using the result,
    start a helper with model "sonnet" whose brief begins "RELAY CHECK <id>:" (PASS or FAIL); on FAIL, run the brief
    again with model "sonnet", starting "SONNET REDO <id>:". Rule 137: Haiku never decides what is good or bad,
    so a "RELAY CHECK" or "SONNET REDO" helper always runs on Sonnet, whatever model was asked.
  * It starts with the first Haiku helper and ends by itself after `days` (7). It stops early when at least 10 checked
    Haiku helpers had 30% or more redone (`stop_share`).

Records (no brief text): data/haiku_helpers.jsonl, rows {"t", "id", "event": haiku|check|redo, "type", "from",
"chars"}; data/haiku_helpers.json holds the start, the end and an early stop. A check with no redo counts as PASS.

Setting: config "haiku_helpers": {"enabled": true, "days": 7}. Off when missing (friends' packs carry no such section;
the public copy ships it false). Report: python eval/haiku_helpers_report.py (or python -m haiku_helpers from relay/).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import time
from pathlib import Path

IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30), "IST")
ROOT = Path(__file__).resolve().parent
STATE_FILE = "haiku_helpers.json"
ROWS_FILE = "haiku_helpers.jsonl"
DEFAULTS = {"enabled": False, "days": 7, "stop_share": 0.3, "stop_min": 10, "max_chars": 6000}

CHECK_LINE = re.compile(r"^\s*(?:[-*]\s*)?(?:check|verify|verification|done when|success(?: criteria)?|acceptance)\s*:",
                        re.I | re.M)
CHECK_WORDS = re.compile(
    r"\b(?:(?:re-?)?run (?:the |all )?(?:unit )?tests?\b[^.\n]{0,60}\bpass|tests? (?:must|should) (?:all )?pass|"
    r"python3? -m (?:unittest|pytest)|pytest\b|must (?:print|output|return|equal|match)|"
    r"expected (?:output|result|count|value|answer)\s*(?:is|:|=)|the answer (?:is|must be) (?:a )?(?:single )?number)", re.I)
TAG = re.compile(r"\A\s*(RELAY CHECK|SONNET REDO)\s+(h\d{8})\s*:", re.I)


def settings(config: dict | None) -> dict:
    s = (config or {}).get("haiku_helpers")
    out = dict(DEFAULTS)
    if isinstance(s, dict):
        out.update({k: s[k] for k in DEFAULTS if k in s})
    return out


def _dir(data_dir) -> Path:
    return Path(data_dir or os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))


def ist_day(now: float) -> _dt.date:
    return _dt.datetime.fromtimestamp(now, IST).date()


def load_state(data_dir) -> dict:
    try:
        d = json.loads((_dir(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(data_dir, state: dict) -> None:
    d = _dir(data_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / (STATE_FILE + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, d / STATE_FILE)
    except OSError:
        pass


def _append(data_dir, row: dict) -> None:
    d = _dir(data_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        with open(d / ROWS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + chr(10))
    except OSError:
        pass


def read_rows(data_dir) -> list:
    rows = []
    try:
        with open(_dir(data_dir) / ROWS_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    rows.append(r)
    except OSError:
        pass
    return rows


# --------------------------------------------------------------------------- which helpers

def has_check(prompt: str) -> bool:
    return bool(CHECK_LINE.search(prompt or "") or CHECK_WORDS.search(prompt or ""))


def clear_with_check(prompt: str, description: str = "", max_chars: int = DEFAULTS["max_chars"]) -> tuple[bool, str]:
    """(True, "") when the brief is clear, carries its own check and is low risk; else (False, why). Words only."""
    from effort_test import CAREFUL_RE, RISKY_RE
    p = str(prompt or "")
    if not p.strip():
        return False, "empty"
    if len(p) > int(max_chars):
        return False, "long"
    if not has_check(p):
        return False, "no_check"
    if RISKY_RE.search(p) or RISKY_RE.search(str(description or "")):
        return False, "risky"
    if CAREFUL_RE.search(p):
        return False, "asks_care"
    return True, ""


def tag_of(prompt: str) -> tuple[str, str] | None:
    """("check" | "redo", id) for a RELAY CHECK / SONNET REDO brief, else None."""
    m = TAG.match(str(prompt or ""))
    if not m:
        return None
    return ("check" if m.group(1).upper().startswith("RELAY") else "redo"), m.group(2)


def note(hid: str) -> str:
    return (f"Relay one-week test: this helper runs on Haiku (id {hid}); its result is not checked yet. Before you use "
            f"it, start one helper with model \"sonnet\" whose brief begins \"RELAY CHECK {hid}:\" and gives the original "
            "brief, its check and the helper's result; it answers PASS or FAIL with one line why. On FAIL, or if the Haiku "
            f"helper did not finish, run the original brief again with model \"sonnet\", starting it \"SONNET REDO {hid}:\", "
            "and use that result instead. Haiku's own words never count as the check.")


def active(config: dict | None, now: float, data_dir=None) -> tuple[bool, dict]:
    """Is the week running (or not started yet)? Marks the end once, and an early stop."""
    s = settings(config)
    if not s.get("enabled"):
        return False, {}
    state = load_state(data_dir)
    if state.get("stopped") or state.get("ended"):
        return False, state
    start = state.get("start")
    if start and (ist_day(now) - _dt.date.fromisoformat(str(start))).days >= int(s.get("days") or 7):
        state["ended"] = ist_day(now).isoformat()
        save_state(data_dir, state)
        return False, state
    return True, state


def start_haiku(ti: dict, label: str, model_from: str, config: dict | None, now: float | None = None,
                data_dir=None) -> tuple[dict, str] | None:
    """(new tool input on Haiku, note) when this helper joins the test, else None. Never raises."""
    try:
        now = time.time() if now is None else now
        ok, state = active(config, now, data_dir)
        if not ok:
            return None
        prompt = str(ti.get("prompt") or "")
        if tag_of(prompt):
            return None
        clear, _why = clear_with_check(prompt, str(ti.get("description") or ""), settings(config)["max_chars"])
        if not clear:
            return None
        if not state.get("start"):
            state["start"] = ist_day(now).isoformat()
            save_state(data_dir, state)
        hid = "h%08d" % (int(now * 1000) % 100_000_000)
        _append(data_dir, {"t": round(now, 1), "id": hid, "event": "haiku", "type": label[:40], "from": model_from[:20],
                           "chars": len(prompt)})
        new = dict(ti)
        new["model"] = "haiku"
        return new, note(hid)
    except Exception:
        return None


def force_sonnet(ti: dict, label: str, now: float | None = None, data_dir=None) -> dict | None:
    """A RELAY CHECK or SONNET REDO helper always runs on Sonnet (rule 137). Returns the new input when the model had
    to change, the same input when it was already Sonnet, None when the brief has no tag. Records the event."""
    t = tag_of(str(ti.get("prompt") or ""))
    if not t:
        return None
    now = time.time() if now is None else now
    _append(data_dir, {"t": round(now, 1), "id": t[1], "event": t[0], "type": label[:40],
                       "from": str(ti.get("model") or "inherit")[:20], "chars": len(str(ti.get("prompt") or ""))})
    new = dict(ti)
    new["model"] = "sonnet"
    return new


# --------------------------------------------------------------------------- results

def summary(data_dir) -> dict:
    rows = read_rows(data_dir)
    runs = {r.get("id") for r in rows if r.get("event") == "haiku"}
    checked = {r.get("id") for r in rows if r.get("event") == "check"} & runs
    redone = {r.get("id") for r in rows if r.get("event") == "redo"} & runs
    unchecked = runs - checked
    out = {"haiku": len(runs), "checked": len(checked), "passed": len(checked - redone), "redone": len(redone),
           "redone_unchecked": len(redone - checked), "unchecked": len(unchecked - redone),
           "check_moved_to_sonnet": sum(1 for r in rows if r.get("event") in ("check", "redo")
                                        and str(r.get("from") or "").lower() not in ("sonnet",)),
           "days": len({_dt.datetime.fromtimestamp(float(r.get("t") or 0), IST).date().isoformat()
                        for r in rows if r.get("event") == "haiku"})}
    out["pass_share"] = round(out["passed"] / out["checked"], 3) if out["checked"] else None
    out["redo_share"] = round(len(redone) / len(runs), 3) if runs else None
    return out


def maybe_stop(config: dict | None, now: float | None = None, data_dir=None) -> bool:
    """Stops the test when enough checked helpers were redone. Call after a redo is recorded."""
    try:
        s = settings(config)
        m = summary(data_dir)
        if m["checked"] >= int(s["stop_min"]) and m["redone"] / max(1, m["haiku"]) >= float(s["stop_share"]):
            state = load_state(data_dir)
            if not state.get("stopped"):
                now = time.time() if now is None else now
                state["stopped"] = ist_day(now).isoformat()
                state["stop_why"] = f"{m['redone']} of {m['haiku']} Haiku helpers redone on Sonnet"
                save_state(data_dir, state)
            return True
    except Exception:
        pass
    return False


def report(data_dir=None, config: dict | None = None, now: float | None = None) -> str:
    now = time.time() if now is None else now
    s = settings(config)
    state = load_state(data_dir)
    m = summary(data_dir)
    start = state.get("start")
    lines = ["Haiku-first helpers: one-week test", f"setting enabled: {bool(s.get('enabled'))}",
             f"start: {start or 'not started'}"]
    if start and not state.get("ended"):
        day = (ist_day(now) - _dt.date.fromisoformat(str(start))).days
        lines.append(f"today is day {day + 1} of {int(s.get('days') or 7)}" if day < int(s.get("days") or 7)
                     else "the week is over")
    if state.get("ended"):
        lines.append(f"ended: {state['ended']}")
    if state.get("stopped"):
        lines.append(f"stopped early on {state['stopped']}: {state.get('stop_why')}")
    pct = (lambda v: "-" if v is None else f"{100 * v:.1f}%")
    lines += [f"Haiku helpers started: {m['haiku']} (on {m['days']} days)",
              f"checked by Sonnet: {m['checked']}; passed: {m['passed']} ({pct(m['pass_share'])} of checked)",
              f"redone on Sonnet: {m['redone']} ({pct(m['redo_share'])} of started; {m['redone_unchecked']} without a "
              "recorded check)",
              f"never checked (the main chat skipped the check): {m['unchecked']}",
              f"check or redo helpers asked on a model other than Sonnet and moved: {m['check_moved_to_sonnet']}",
              "Go rule: keep Haiku-first only if nothing was used unchecked and the redo share stays under "
              f"{100 * float(s['stop_share']):.0f}%. Token use is not recorded here: compare the week's usage by hand."]
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        import config_file
        cfg = config_file.load(ROOT, strict=False)
    except Exception:
        cfg = {}
    print(report(None, cfg))
