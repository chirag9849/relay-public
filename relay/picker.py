"""Which reader picks the model for the first message of a chat: 7p, 10p or 17p (30 Nov 2026, rule 194).

  7p   Relay 4.14 exactly: Haiku on the long prompt, a think-first Haiku answer beside it. The default.
  10p  Haiku on a short prompt rates the chance of a redo for each model; Opus rates it too when Haiku is unsure.
  17p  the same, but Opus rates every message Haiku does not find easy enough for Haiku.

The choice is data/picker.json, so an update keeps it. The final version (rule 236, 13 Dec 2026): config.json
"picker": {"default": kind, "fixed": true} makes `default` the one picker; the file and the chips' buttons then count
for nothing (eval/picker_final.py --apply writes it). Without the section, or with "fixed": false, nothing changes. The model is the cheapest whose redo chance is at most LIMIT.
Opus late, refused or over the budget: Haiku's own rating stands. Haiku failing: the rules stand, as with 7p.
Only the model differs between the three: the effort, the short-opener cap, a named model, risk and light stay the same.
A draft's answer is kept 15 minutes, so sending it does not pay again. Message text is never stored (a hash only).
In the server an Opus answer that comes too late for the chip is still kept for the next ask (LATE_S).
The names are the cost the pickers had in the 30 Nov tests, in paise; what a pick really costs is in v5_routes.jsonl.
"""
from __future__ import annotations

import contextvars
import copy
import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import budget

ROOT = Path(__file__).resolve().parent
KINDS = ("7p", "10p", "17p")
DEFAULT = "7p"
FILE_NAME, KEPT, KEEP_S = "picker.json", "picker_kept.json", 900.0
MODELS = ("haiku", "sonnet", "opus")
# fitted on the 72 test messages to the same Rs 3.25 a message, redos counted (eval/picker_test_1130); the prompts were
# improved after that, so check them on live rows
LIMIT = {"10p": 20, "17p": 25}
NEAR = 5                # 10p: Opus reads it when Haiku's haiku or sonnet number is this close to LIMIT (30 Nov, was the pick's own number >= 18)
TOTAL_S = 3.8           # the hook has 5 s for everything; server.py raises it for the chips
HAIKU_S, LEAST_S = 2.5, 1.2
LATE_S = 0.0            # the server lets an Opus call run this long in all; a hook's process ends, so there 0
METHOD = 2              # in every answer as "m": 2 is the 4.20 rule for asking Opus on 10p
OPUS = {"model": "claude-opus-5-6",
        "price_per_mtok": {"input": 4.0, "output": 20.0, "cache_write_x": 1.25, "cache_read_x": 0.05}}
ROLE = {
    ("haiku", "10p"): "When your haiku or your sonnet number is from 15 to 25, a stronger reader checks the message. "
                      "So do not round a doubtful message down, and do not push a clear one up.",
    ("haiku", "17p"): "Your one job is to find the messages haiku can plainly handle. Only those skip the stronger reader, which "
                      "rates everything else. A haiku number of 25 or less means you would hand it to haiku with nobody checking.",
    ("opus", "10p"): "A quicker reader was unsure about this one, so it is a borderline case: the question is usually whether the "
                     "cheaper model is safe.",
    ("opus", "17p"): "A quicker reader already settled the plainly easy messages, so what reaches you is mixed or hard.",
}
_N = {"type": "integer"}


def _schema(*words) -> dict:
    keys = [*words, *MODELS]
    return {"type": "object", "additionalProperties": False, "required": keys,
            "properties": {k: {"type": "string"} if k in words else _N for k in keys}}


S_HAIKU, S_OPUS = _schema("task", "hardest"), _schema("hardest")
_lock = threading.Lock()
_forced = contextvars.ContextVar("picker_forced", default=None)
_pinned = contextvars.ContextVar("picker_pinned", default=None)
_limits = contextvars.ContextVar("picker_limits", default=None)
_unseen = contextvars.ContextVar("picker_unseen", default=None)
_running: dict = {}     # key -> an Opus call that was too late for its chip and is still running


# --------------------------------------------------------------------------- the choice

def _file(name: str, data_dir=None) -> Path:
    return (Path(data_dir) if data_dir is not None else budget.data_dir()) / name


@contextmanager
def forced(kind: str):
    """Inside it current() is `kind`, for this thread only: picker_shadow.py asks what another picker would say."""
    token = _forced.set(kind)
    try:
        yield
    finally:
        _forced.reset(token)


@contextmanager
def pinned(kind: str, unseen: int | None = None):
    """Inside it current() is `kind` (one /route request reads the choice once). Not a shadow call: shadowing() stays False.
    unseen: how many files the readers cannot see, when that is not the number attached (a pasted block is in the text)."""
    token, files = _pinned.set(kind), _unseen.set(unseen)
    try:
        yield
    finally:
        _pinned.reset(token)
        _unseen.reset(files)


@contextmanager
def limits(total: float, haiku: float):
    """Inside it the readers have these seconds and nothing runs on afterwards: picker_shadow.py asks what the hook would get."""
    token = _limits.set((total, haiku, 0.0))
    try:
        yield
    finally:
        _limits.reset(token)


def shadowing() -> bool:
    return _forced.get() is not None


SETTING_ENV = "RELAY_PICKER_CONFIG"     # a folder to read config.json from in its place, or "off" (tests/__init__.py)
_setting_cache: dict = {}


def setting() -> dict:
    """config.json's "picker" section (config.local.json laid over it): {"default": kind, "fixed": bool}. A missing or
    wrong section gives {"default": DEFAULT, "fixed": False}, so nothing changes. Read again only when a file changed."""
    out = {"default": DEFAULT, "fixed": False}
    where = os.environ.get(SETTING_ENV) or str(ROOT)
    if where == "off":
        return out
    folder = Path(where)
    try:
        stamp = tuple(f.stat().st_mtime_ns if f.is_file() else 0 for f in (folder / "config.json", folder / "config.local.json"))
    except OSError:
        return out
    hit = _setting_cache.get(str(folder))
    if hit and hit[0] == stamp:
        return dict(hit[1])
    try:
        import config_file
        sec = config_file.load(folder, strict=False).get("picker")
    except (OSError, ValueError):
        sec = None
    if isinstance(sec, dict):
        if sec.get("default") in KINDS:
            out["default"] = sec["default"]
        out["fixed"] = sec.get("fixed") is True and sec.get("default") in KINDS
    _setting_cache[str(folder)] = (stamp, dict(out))
    return out


def fixed() -> bool:
    """True when config.json fixes one picker (rule 236): no choice is offered or saved."""
    return setting()["fixed"]


def current(data_dir=None) -> str:
    if _forced.get():
        return _forced.get()
    if _pinned.get():
        return _pinned.get()
    s = setting()
    if s["fixed"]:
        return s["default"]
    try:
        kind = json.loads(_file(FILE_NAME, data_dir).read_text(encoding="utf-8-sig")).get("picker")
        return kind if kind in KINDS else s["default"]
    except (OSError, ValueError, AttributeError):
        return s["default"]


def _write(p: Path, value) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(tmp, p)


def choose(kind, data_dir=None, now: float | None = None) -> str:
    """Save the choice. ValueError for anything but 7p, 10p or 17p, and for another picker than the fixed one."""
    if kind not in KINDS:
        raise ValueError("picker must be 7p, 10p or 17p")
    s = setting()
    if s["fixed"] and kind != s["default"]:
        raise ValueError(f"the picker is fixed to {s['default']}")
    _write(_file(FILE_NAME, data_dir), {"picker": kind, "since": time.time() if now is None else now})
    return kind


# --------------------------------------------------------------------------- the readers

def prompt(reader: str, kind: str) -> str:
    text = (ROOT / "context" / f"picker_{reader}.md").read_text(encoding="utf-8").strip()
    return text.replace("{role}", ROLE[reader, kind])


def _whole(v) -> int:
    if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
        raise ValueError(v)         # true, 12.5, NaN, Infinity: not a whole number of percent
    return int(v)


def chances(reply) -> dict | None:
    """The redo chances in percent, never lower for a weaker model, and why; None when the reply is unusable."""
    try:
        got = json.loads(reply)
        c = {m: _whole(got[m]) for m in MODELS}
    except (ValueError, KeyError, TypeError, OverflowError):
        return None
    if not all(0 <= v <= 100 for v in c.values()):
        return None
    c["sonnet"] = max(c["sonnet"], c["opus"])
    c["haiku"] = max(c["haiku"], c["sonnet"])
    return {**c, "why": " ".join(str(got.get("hardest") or "").split())[:120]}


def cheapest(c: dict, kind: str) -> str:
    return next((m for m in MODELS if c[m] <= LIMIT[kind]), "opus")


def asks(c: dict, kind: str) -> bool:
    """Does Opus read the message too, after these numbers from Haiku?"""
    if kind == "17p":
        return cheapest(c, kind) != "haiku"
    return any(abs(c[m] - LIMIT[kind]) <= NEAR for m in ("haiku", "sonnet"))


def _key(text: str, kind: str, files: int = 0) -> str:
    return hashlib.sha256(f"{kind}\0{files}\0{' '.join(text.split())}".encode("utf-8", "replace")).hexdigest()


def _kept(now: float) -> dict:
    try:
        rows = json.loads(_file(KEPT).read_text(encoding="utf-8"))
        return {k: v for k, v in rows.items() if 0 <= now - v[0] < KEEP_S}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
        return {}


def pick(text: str, kind: str, config: dict, opener=None, files: int = 0) -> tuple:
    """(answer or None, reason). The answer is smart_route's, plus picker, asked, opus, chances, haiku_chances and the seconds
    each reader took (haiku_s, opus_s). files: how many files are attached, which the readers cannot see."""
    import smart_route as sr
    started, now = time.monotonic(), time.time()
    files = files if _unseen.get() is None else _unseen.get()
    total_s, haiku_s, late_s = _limits.get() or (TOTAL_S, HAIKU_S, LATE_S)
    key = _key(text, kind, files)
    with _lock:
        old, run = _kept(now).get(key), _running.get(key)
    if run and not old:      # asked again while Opus is still reading this very message: wait for it, pay nothing
        run["thread"].join(total_s)
        with _lock:
            old = _kept(time.time()).get(key)
        if not old and run["thread"].is_alive():
            return {**copy.deepcopy(run["answer"]), "usd": 0.0}, None
    if old:
        return {**old[1], "usd": 0.0, "seconds": 0.0, "kept": True}, None
    o = {**sr._opts(config), "pause_seconds": 0}     # one slow answer must not leave the next minute's messages to the rules
    user = f"<message>\n{sr.fence(sr._clip(text))}\n</message>" + (f"\n({files} file(s) attached, not shown)" if files > 0 else "")

    def ask(reader, schema, opts, seconds, label) -> tuple:
        last, t0 = {}, time.monotonic()
        extra = {"output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}}}
        if reader == "haiku":      # thinking off is what makes it fast; Opus refuses "disabled"
            extra = {"thinking": {"type": "disabled"}, **extra}
        c = chances(sr._request(opts, config, [{"type": "text", "text": prompt(reader, kind)}], user, 1000, seconds, opener, label, False,
                                extra, last=last, pending=True))
        return c, last.get("reason") or (None if c else "bad_answer"), last.get("usd") or 0.0, round(time.monotonic() - t0, 2)

    h, reason, usd, h_s = ask("haiku", S_HAIKU, o, haiku_s, "classify-" + kind)
    if not h:
        return None, reason
    want = asks(h, kind)

    def answer(got, opus, cost, opus_s) -> dict:
        """The pick from what the two readers said; kept unless Opus failed (then it is tried again on the send)."""
        final, opus = (got, "ok") if got else (h, opus)
        model = cheapest(final, kind)
        a = {"model": model, "effort": sr.DEFAULT_EFFORT[model], "confidence": round(1 - final[model] / 100, 3), "category": "other",
             "why": final["why"], "usd": usd + cost, "seconds": round(time.monotonic() - started, 3), "picker": kind, "m": METHOD,
             "asked": want, "opus": opus, "haiku_s": h_s, "opus_s": opus_s, "chances": {m: final[m] for m in MODELS},
             "haiku_chances": {m: h[m] for m in MODELS}}
        if opus in (None, "ok"):
            with _lock:
                try:
                    _write(_file(KEPT), {**_kept(now), key: [now, {**a, "why": ""}]})
                except OSError:
                    pass
        return a

    if not want:
        return answer(None, None, 0.0, None), None
    left = total_s - (time.monotonic() - started)
    if left < LEAST_S:
        return answer(None, "no_time", 0.0, None), None
    out: dict = {}

    def opus_reads():
        try:
            got, why, cost, secs = ask("opus", S_OPUS, {**o, **OPUS, "no_pause": True}, max(left, late_s), "classify-opus-" + kind)
            out["answer"] = answer(got, why, cost, secs)
        except Exception:
            out["answer"] = answer(None, "internal_error", 0.0, None)
        finally:
            with _lock:
                _running.pop(key, None)

    late = answer(None, "late", 0.0, None)
    t = threading.Thread(target=contextvars.copy_context().run, args=(opus_reads,), name="picker_opus", daemon=True)
    with _lock:
        _running[key] = {"thread": t, "answer": late}
    t.start()
    # a chip waits its seconds and asks again; without late_s the call itself stops at `left`; tracking waits for the answer
    t.join(left if late_s and not shadowing() else max(left, late_s) + 1)
    return out.get("answer") or late, None
