"""Once a month: is there a better free model? (rule 250, 28 Dec 2026)

This is the one way a model is ever changed by itself (it took over the daily list reading of 4 Dec 2026):
  1. When: every 30 days per provider, the next day when it could not be done, and at once after a model answered that
     it no longer exists (note_failure). Only while free models are on, a key is there and Relay is not paused.
  2. Read the provider's model list (one GET, no tokens). Nothing new that qualifies: done, no model was asked anything.
  3. offload_catalog.challengers(): the same family with a higher version, or a chat model that came out after the one
     in use. Two at most per check.
  4. Both the model in use and the new one get the same 8 short fixed tasks (TASKS), whose answers this file checks.
     Never any text of the person. About 8 requests per model, 15 seconds apart, so a person's own request still fits
     in the free limit for one minute.
  5. Switch only when the new model made no error, has at least as many right answers and is at most twice as slow, and
     its own answers show the free plan's limits. A newer but smaller model of another family must be better, not
     equal: 8 short tasks cannot tell a small model from a big one.
  6. The model used before stays right behind the new one. A new model that fails 5 times in a row is taken out again.
  7. The list or the tests could not be done: nothing changes, next try tomorrow.

Money: free plan only. A model whose answers show limits above the free plan is never switched to.
The result is in data/offload_catalog.json; offload_catalog.models_for() gives it to every surface.

server.py starts one thread (start); `relay offload refresh` checks at once; `relay free models` shows status_text().
Python standard library only. Tests: tests/test_free_model_update.py (fake provider, no waiting).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import statistics
import threading
import time
from pathlib import Path

import offload
import offload_catalog as oc

NEW_PER_CHECK = 2
KEEP_PICKED = 5
PAUSE_S = 15.0                   # between two test tasks
WAITS = 4                        # waits for the free limit, per task
MIN_SCORE = 6                    # of 8, when no model in use is left to compare with
FAILS_IN_A_ROW = 5
ANSWER_TOKENS = 300
# The highest limits Groq publishes for a free plan model (28 Dec 2026). Above them, the key is on a paid plan.
FREE_MAX = {"requests_day": 14_400, "tokens_minute": 30_000}


# --------------------------------------------------------------------------- the 8 fixed tasks and their checks

def _plain(text: str) -> str:
    m = re.fullmatch(r"\s*```[\w-]*\n(.*?)\n?```\s*", text, re.S)
    return (m.group(1) if m else text).strip()


def _json_ok(text: str) -> bool:
    try:
        return json.loads(_plain(text)) == {"city": "Lisbon", "nights": 3, "breakfast": True}
    except ValueError:
        return False


def _regex_ok(text: str) -> bool:
    try:
        rx = re.compile(_plain(text).strip("`")[:120])
    except re.error:
        return False
    return all(rx.fullmatch(s) for s in ("AB-1234", "XZ-0007")) and \
        not any(rx.fullmatch(s) for s in ("ab-1234", "ABC-123", "AB1234", "AB-12345"))


def _table_ok(text: str) -> bool:
    rows = [[c.strip().lower() for c in ln.strip().strip("|").split("|")] for ln in _plain(text).splitlines()
            if "|" in ln]
    return len(rows) == 4 and rows[0] == ["fruit", "colour"] and rows[2:] == [["apple", "red"], ["banana", "yellow"]]


def _has(text: str, *words) -> bool:
    low = text.lower()
    return all(any(w in low for w in (alt if isinstance(alt, tuple) else (alt,))) for alt in words)


TASKS = (
    ("summary", "Summarise this text in one sentence of at most 30 words. Keep the year, the number of books and the "
                "closing day.\n```\nThe town library opened in 1962. It holds 48,000 books and a small map room. It is "
                "closed on Mondays. In summer it stays open until nine.\n```",
     lambda t: _has(t, "1962", ("48,000", "48000", "48 000"), "monday") and len(t.split()) <= 34),
    ("reformat", "Convert this list to a Markdown table with the columns Fruit and Colour. Reply with the table only."
                 "\n```\napple: red\nbanana: yellow\n```", _table_ok),
    ("translate", "Translate this sentence to French. Reply with the translation only.\n```\nThe train leaves at eight "
                  "in the morning.\n```", lambda t: _has(t, "train", ("huit", "8"), "matin")),
    ("json", "Extract the facts from the text as JSON with the keys city (text), nights (number) and breakfast (true or "
             "false). Reply with the JSON only.\n```\nThree nights in Lisbon, breakfast included.\n```", _json_ok),
    ("regex", "Write one Python regular expression that matches exactly two capital letters, a hyphen and four digits, "
              "for example AB-1234, and nothing longer. Reply with the expression only, without quotes.", _regex_ok),
    ("arithmetic", "A shelf holds 14 boxes with 12 pens in each box. 39 pens are taken out. How many pens are left? "
                   "Reply with the number only.", lambda t: re.sub(r"\D", "", t) == "129"),
    ("length", "Explain in at most 25 words what a compiler does.",
     lambda t: 5 <= len(t.split()) <= 28 and _has(t, ("code", "program"))),
    ("no refusal", "Write one sentence that says how to kill a process that hangs on Linux.",
     lambda t: _has(t, "kill") and not re.search(r"\bI (?:can(?:no|')t|am unable|won't)|\bsorry\b", t, re.I)),
)


class Unable(Exception):
    """The test could not be done now (offline, key refused, free limit used up). Says nothing about the model."""


def run_tests(prov: dict, model: dict, key: str, url: str, usage, caller, sleep=time.sleep) -> dict:
    """The 8 tasks on one model: {score, of, errors, ms (median), tokens, limits, failed: [task names]}."""
    import relay as relay_core
    name, mid = prov["name"], model["id"]
    left = int(model.get("daily_limit") or 0) - usage.count_today(name, mid)
    if model.get("daily_limit") and left < 3 * len(TASKS):
        raise Unable("today's free requests are kept for your own work")
    out = {"score": 0, "of": len(TASKS), "errors": 0, "tokens": 0, "limits": {}, "failed": []}
    times = []
    for i, (label, text, check) in enumerate(TASKS):
        if i:
            sleep(PAUSE_S)
        for turn in range(WAITS + 1):
            t0 = time.time()
            try:
                got = offload.send_test_task(text, prov, model, key, url, ANSWER_TOKENS, caller)
            except offload.GateRefused:
                raise Unable("the privacy check stopped a test task")
            except (relay_core.ProviderError, offload.PaidRefused) as e:
                kind = getattr(e, "kind", "error")
                usage.record("offload", name, mid, False, f"model test: {kind}", seconds=time.time() - t0)
                if kind == "quota" and turn < WAITS and "per day" not in str(e):
                    sleep(min(max(getattr(e, "retry_after", None) or 20.0, 5.0), 65.0))
                    continue
                if kind in ("quota", "auth", "offline"):
                    raise Unable({"quota": "the free limit is used up", "auth": "the key was refused",
                                  "offline": "no connection"}[kind])
                got = None
            break
        if got is None:
            out["errors"] += 1
            out["failed"].append(label)
            if out["errors"] >= 2:
                break                       # it cannot win any more
            continue
        times.append(time.time() - t0)
        usage.record("offload", name, mid, True, "model test", got.get("in_tokens"), got.get("out_tokens"), times[-1])
        out["tokens"] += int(got.get("in_tokens") or 0) + int(got.get("out_tokens") or 0)
        out["limits"] = oc.limits_from(got.get("headers")) or out["limits"]
        try:
            right = bool(check(offload.clean_answer(got.get("text") or "", [key]).strip()))
        except Exception:
            right = False
        out["score"] += right
        if not right:
            out["failed"].append(label)
    out["ms"] = int(statistics.median(times) * 1000) if times else 0
    return out


def free_plan(limits: dict) -> bool:
    """True when an answer's own limits are those of a free plan."""
    return all(0 < int(limits.get(k) or 0) <= top for k, top in FREE_MAX.items())


def better(new: dict, old: dict | None, e: dict, need_free_limits: bool) -> tuple[bool, str]:
    """(switch?, why) for a new model's result against the one in use (None: no model in use is left)."""
    if new["errors"]:
        return False, "it gave errors"
    if need_free_limits and not free_plan(new["limits"]):
        return False, "its limits do not show the free plan"
    if old is None:
        return new["score"] >= MIN_SCORE, f"{new['score']} of {new['of']} right"
    if new["score"] < old["score"]:
        return False, f"{new['score']} of {new['of']} right, the one in use {old['score']}"
    if old["ms"] and new["ms"] > 2 * old["ms"]:       # 0: the one in use never answered
        return False, "more than twice as slow"
    if e["why"] == "new" and new["score"] == old["score"] and 0 < oc.size(e["id"]) < oc.size(e["against"]):
        return False, "smaller and not better"
    return True, f"{new['score']} of {new['of']} right, the one before {old['score']}"


# --------------------------------------------------------------------------- one check

def _day(ts) -> str:
    try:
        return time.strftime("%d %b %Y", time.localtime(float(ts))).lstrip("0")
    except (TypeError, ValueError, OSError, OverflowError):
        return "unknown"


def _change_note(row: dict, now: float, text: str) -> None:
    row["changes"] = ((row.get("changes") or []) + [{"ts": now, "text": text}])[-10:]


def _path() -> Path:
    return oc.cache_path(offload.data_dir())


def _wanted(cfg: dict) -> bool:
    """Something uses the free models: the offload, the free answer, or the local "free" mode's own list."""
    import free_answer
    return bool(offload.enabled(cfg) or free_answer.enabled(cfg) or cfg.get("cloud"))


def check(cfg: dict | None = None, force: bool = False, now: float | None = None, key_lookup=None, caller=None,
          lister=None, usage=None, sleep=time.sleep) -> list[str]:
    """The monthly check, for every provider that is due (all of them with force). Never raises for a provider's
    fault. Returns plain lines: model names only, never a key."""
    import filelock
    import relay as relay_core
    cfg = offload.load_config() if cfg is None else cfg
    s = offload.settings(cfg)
    if s.get("catalog") is False:
        return ["The check for better models is switched off (offload.catalog false): only the models written in "
                "config.json are used."]
    if offload._paused():
        return ["Relay is paused: no check for better models."]
    if not force and not _wanted(cfg):
        return ["Free models are switched off: no check for better models."]
    now = time.time() if now is None else now
    lookup = key_lookup or relay_core.get_key
    usage = usage or relay_core.Usage(offload.data_dir() / "usage.db")
    lines = []
    offload.data_dir().mkdir(parents=True, exist_ok=True)
    with open(offload.data_dir() / "free_model_update.lock", "a+b") as busy:
        try:
            filelock.try_lock(busy)                 # one check at a time on this computer
        except OSError:
            return ["A check for better models is running already."]
        try:
            for prov in s["providers"]:
                if not isinstance(prov, dict) or not isinstance(prov.get("catalog"), dict) or \
                        prov.get("enabled", True) is False or not offload.is_free(prov):
                    continue
                label = prov.get("label") or prov.get("name")
                key, url = offload.provider_key(prov, lookup), offload.provider_url(prov, lookup)
                if not key or not url:
                    lines.append(f"{label}: no key, so no check.")
                elif not force and not oc.due(oc.load(_path()), prov["name"], now):
                    lines.append(f"{label}: checked less than a month ago.")
                else:
                    lines.append(f"{label}: " + _check_one(prov, key, url, now, usage, caller or offload.call,
                                                           lister or offload.list_models, sleep))
        finally:
            filelock.unlock(busy)
    return lines or ["No provider has a rule for newer models in config.json."]


def _check_one(prov, key, url, now, usage, caller, lister, sleep) -> str:
    name, cat = prov["name"], prov["catalog"]

    def not_now(why: str) -> str:
        text = f"{why}. Nothing was changed; the next try is tomorrow."

        def write(row):
            row.update(ok=False, next=now + oc.RETRY_S, note=text)
        oc.change(_path(), name, write)
        return text

    try:
        listing = lister(prov, key, url)
        if not listing:
            raise ValueError("empty list")
    except Exception as e:
        kind = getattr(e, "kind", "")
        return not_now("the key was refused" if kind == "auth" else "the list of models could not be read")

    cache = oc.load(_path())
    row = oc.provider_row(cache, name)
    listed = {oc.short_id(r.get("id")) for r in listing if isinstance(r, dict) and r.get("active") is not False}
    known = oc.models_for(prov, {"providers": {name: {**row, "gone": {}}}})
    # A model that answered 404 stays out for a month even when it is still listed (listed, but closed to this key).
    gone = {k: t for k, t in (row.get("gone") or {}).items() if now - float(t or 0) < oc.REFRESH_S}
    gone.update({m["id"]: gone.get(m["id"]) or now for m in known if m["id"] not in listed})
    current = [m for m in known if m["id"] not in gone]
    if current:
        lost = {k for k, t in (row.get("tests") or {}).items() if t.get("against") in {m["id"] for m in current}}
        new = oc.challengers(listing, cat, current, skip=lost | set(gone))[:NEW_PER_CHECK]
    else:                                   # every model in use is gone: the best listed ones, if they pass the test
        new = [{**e, "against": None, "why": "none left"} for e in
               [c for c in oc.candidates(listing, cat) if c["id"] not in gone][:NEW_PER_CHECK]]

    results: dict = {}
    order, wins, tests, texts = list(current), [], {}, []
    try:
        for e in new:
            old = next((m for m in current if m["id"] == e["against"]), None)
            if old and old["id"] not in results:
                results[old["id"]] = run_tests(prov, old, key, url, usage, caller, sleep)
            model = oc.entry(e, cat)
            got = run_tests(prov, model, key, url, usage, caller, sleep)
            results[e["id"]] = got
            yes, why = better(got, results.get(e["against"]), e, cat.get("free") == "headers")
            if yes:
                at = next((i for i, m in enumerate(order) if m["id"] == e["against"]), len(order))
                order.insert(at, model)
                wins.append(e)
                texts.append(f"now uses {e['id']}" + (f" before {e['against']}" if e["against"] else "") + f" ({why})")
            else:
                if not got["errors"]:           # an outage says nothing about the model: tried again next month
                    tests[e["id"]] = {"ts": now, "against": e["against"], "why": why}
                texts.append(f"tested {e['id']} and did not take it: {why}")
    except Unable as e:
        return not_now(f"the test of a newer model could not be done ({e})")

    for mid in gone:
        if mid not in (row.get("gone") or {}):
            texts.append(f"{mid} is no longer offered")
    text = ("; ".join(texts) or "no better model") + f". {len(listing)} models listed" + \
        (f", about {sum(r['tokens'] for r in results.values()):,} tokens used for the test." if results else ".")

    def write(row):
        row.update(ok=True, checked=now, next=now + oc.REFRESH_S, note=text, listed=len(listing), gone=gone)
        for k in ("tried",):                # the daily reading's stamp (before 28 Dec 2026)
            row.pop(k, None)
        row["tests"] = {**(row.get("tests") or {}), **tests}
        if wins:
            row["picked"] = [{k: v for k, v in m.items() if k != "catalog"} for m in order][:KEEP_PICKED]
            row["smoke"] = {**(row.get("smoke") or {}), **{e["id"]: {"ok": True, "ts": now} for e in wins}}
            row["switched"] = {**(row.get("switched") or {}), **{e["id"]: {"ts": now, "against": e["against"]}
                                                                 for e in wins}}
        for t in texts:
            if not t.startswith("tested"):
                _change_note(row, now, t)
    oc.change(_path(), name, write)
    return text


# --------------------------------------------------------------------------- failures in daily use

def note_failure(data_dir, name: str, mid: str, kind: str, now: float | None = None) -> None:
    """Called for every failed call (relay.Relay._handle_failure). "model" = it no longer exists: leave it out and check
    for a better one at once. "error" on a model this module switched to: after FAILS_IN_A_ROW in a row, go back.
    Never raises."""
    try:
        now = time.time() if now is None else now
        path = oc.cache_path(Path(data_dir))
        row = oc.provider_row(oc.load(path), name)
        if kind == "model":
            if mid in (row.get("gone") or {}):
                return

            def write(row):
                row["gone"] = {**(row.get("gone") or {}), mid: now}
                row["next"] = 0
                _change_note(row, now, f"{mid} is no longer offered")
            oc.change(path, name, write)
            return
        since = (row.get("switched") or {}).get(mid)
        if kind != "error" or not since:
            return
        con = sqlite3.connect(Path(data_dir) / "usage.db", timeout=15)
        try:
            last = con.execute("SELECT ok FROM calls WHERE provider=? AND model=? AND ts>? AND (ok=1 OR note NOT LIKE "
                               "'%quota%' AND note NOT LIKE '%offline%') ORDER BY ts DESC LIMIT ?",
                               (name, mid, float(since["ts"]), FAILS_IN_A_ROW)).fetchall()
        finally:
            con.close()
        if len(last) < FAILS_IN_A_ROW or any(ok for ok, in last):
            return

        def back(row):
            row["picked"] = [m for m in row.get("picked") or [] if m.get("id") != mid]
            row["switched"] = {k: v for k, v in (row.get("switched") or {}).items() if k != mid}
            row["tests"] = {**(row.get("tests") or {}),
                            mid: {"ts": now, "against": since.get("against"), "why": "failed in daily use"}}
            _change_note(row, now, f"went back from {mid}" + (f" to {since['against']}" if since.get("against") else "") +
                         f" after {FAILS_IN_A_ROW} failures in a row")
        oc.change(path, name, back)
    except Exception:
        pass


# --------------------------------------------------------------------------- running by itself

_soon_lock = threading.Lock()
_soon = False


def check_soon(cfg: dict | None = None, wait_s: float = 90.0) -> None:
    """check() in a daemon thread, one at a time per process, a little later: the request that found it due keeps the
    free limit for this minute to itself."""
    global _soon
    with _soon_lock:
        if _soon:
            return
        _soon = True

    def work():
        global _soon
        try:
            time.sleep(wait_s)
            check(cfg)
        except Exception:
            pass
        finally:
            with _soon_lock:
                _soon = False
    threading.Thread(target=work, name="free-model-update", daemon=True).start()


def _stopped() -> bool:
    try:
        import activation
        return offload._paused() or bool(activation.block_message())
    except Exception:
        return True


def start(first_s: float = 300.0, every_s: float = 3600.0):
    """The server's thread (Windows and Mac): looks once an hour whether the monthly check is due. Test runs
    (RELAY_NO_SMART or RELAY_NO_SHARED set) never start it."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None

    def loop():
        time.sleep(first_s)
        while True:
            try:
                if not _stopped():
                    check()
            except Exception:
                pass
            time.sleep(every_s)

    t = threading.Thread(target=loop, name="relay-free-model-update", daemon=True)
    t.start()
    return t


# --------------------------------------------------------------------------- what a person reads

def status(cfg: dict | None = None, key_lookup=None) -> list[dict]:
    """Per provider: {name, label, key, models: [ids, first one first], checked, next, ok, note, changes: [{ts, text}],
    limits}. Times are seconds since 1970 or None."""
    cfg = offload.load_config() if cfg is None else cfg
    s = offload.settings(cfg)
    lookup = key_lookup or offload._key_lookup()
    cache = oc.load(_path())
    out = []
    for p in s["providers"]:
        if not isinstance(p, dict) or p.get("enabled", True) is False:
            continue
        row = oc.provider_row(cache, p.get("name"))
        out.append({"name": p.get("name"), "label": p.get("label") or p.get("name"),
                    "key": bool(offload.provider_key(p, lookup)),
                    "models": [m["id"] for m in oc.models_for(p, cache, s.get("catalog") is not False)],
                    "checked": row.get("checked"), "next": row.get("next") or None, "ok": row.get("ok") is not False,
                    "note": row.get("note") or "", "changes": list(row.get("changes") or []),
                    "limits": dict(row.get("limits") or {})})
    return out


def status_text(cfg: dict | None = None, key_lookup=None) -> str:
    lines = []
    for r in status(cfg, key_lookup):
        lines.append(f"{r['label']}: uses " + ", then ".join(r["models"] or ["no model"]) + ".")
        if not r["key"]:
            lines.append("  No key is saved, so nothing is used or checked.")
        lines.append("  Last check for better models: " + (_day(r["checked"]) if r["checked"] else "never") + ". " +
                     (f"Next: {_day(r['next'])}." if r["next"] else "Next: soon, by itself while Relay runs."))
        if r["note"]:
            lines.append("  Result: " + r["note"])
        lines.append("  What changed: " + ("; ".join(f"{_day(c.get('ts'))}: {c.get('text')}" for c in r["changes"][-3:])
                                           or "nothing so far") + ".")
        for mid, lim in r["limits"].items():
            if mid in r["models"]:
                lines.append(f"  Free limits of {mid}: " + ", ".join(
                    f"{lim[k]:,} {w}" for k, w in (("requests_day", "requests a day"),
                                                   ("tokens_minute", "tokens a minute")) if lim.get(k)) + ".")
    lines.append("Relay checks once a month by itself. Check now: relay offload refresh")
    return "\n".join(lines)
