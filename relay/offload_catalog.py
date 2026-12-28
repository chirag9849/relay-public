"""The newest free models for the offload, found without an app update (4 Dec 2026: free models only,
always their latest versions, with no app update needed to get the latest models as
soon as they come out).

Pure functions and one small cache; no network here. Since 28 Dec 2026 (rule 250) there is one free provider (Groq) and
a check once a month whether there is a better model. free_model_update.py does that check; this module ranks the
listed models for it, keeps the cache, and gives every surface (offload, free answer, the local "free" mode) the same
list: models_for().

The rule, per provider ("catalog" in its config.json entry):
  1. A listed model is a candidate only if its id matches one of `allow` and none of `deny` (regular expressions,
     case ignored), has at least `min_context` tokens when the list says, and can be free:
       free "headers": any model may be tried, but it counts as free only when its own answer shows the free plan's
       limits (free_model_update.free_plan; Groq);
       free "price_zero": the list's pricing says 0 for prompt and completion AND the id ends in ":free";
       free "listed": the allow patterns are the free rule.
  2. Rank: the earlier `allow` pattern first, then the higher version number (3.8 over 3.5), then the bigger size
     ("120b" over "20b"; "a55b" active sizes ignored), then the newer `created` date.
  3. challengers(): the same family with a higher version than a model in use, or a model that came out after the one
     in use. Only those are tested, and only a model that passed its test is used.
  4. The pinned models (the provider's "models" in config.json) always follow, so the chain falls through to them when
     a new model disappears, errors or is rate-limited.

Cache: data/offload_catalog.json {"providers": {name: {checked, ok, next, listed, picked: [...], smoke: {id: {ok, ts}},
gone: {id: ts}, tests: {id: {...}}, changes: [{ts, text}], limits: {id: {requests_day, tokens_minute}}}}}.
Python standard library only.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

CACHE_NAME = "offload_catalog.json"
REFRESH_S = 30 * 86_400.0       # the check for better models: once a month
RETRY_S = 86_400.0              # and again the next day when it could not be done
LIST_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_MIN_CONTEXT = 16_000

_VERSION = re.compile(r"(?<![\d.])(\d+(?:\.\d+)*)(?![\d.]*[bBkKmM]\b)(?![\d.])")
_SIZE = re.compile(r"(?<![a-zA-Z\d.])(\d+(?:\.\d+)?)[bB](?![a-zA-Z])")


def _patterns(values) -> list[re.Pattern]:
    out = []
    for v in values or []:
        try:
            out.append(re.compile(str(v), re.I))
        except re.error:
            continue                       # a broken pattern names nothing
    return out


def short_id(raw) -> str:
    """The id a chat call takes: some lists write "models/<id>"."""
    s = str(raw or "").strip()
    return s[len("models/"):] if s.startswith("models/") else s


def _free(entry: dict, rule: str) -> bool:
    if rule == "price_zero":
        pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else None
        if not pricing:
            return False
        for k in ("prompt", "completion"):
            try:
                if float(pricing.get(k)) != 0:
                    return False
            except (TypeError, ValueError):
                return False
        for k in ("request", "image", "web_search", "internal_reasoning"):
            try:
                if pricing.get(k) not in (None, "") and float(pricing.get(k)) != 0:
                    return False
            except (TypeError, ValueError):
                return False
        return short_id(entry.get("id")).endswith(":free")
    return rule in ("listed", "headers")


def _context(entry: dict) -> int | None:
    for k in ("context_length", "context_window", "max_context_length", "inputTokenLimit"):
        v = entry.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return int(v)
    top = entry.get("top_provider")
    if isinstance(top, dict) and isinstance(top.get("context_length"), (int, float)):
        return int(top["context_length"])
    return None


def version(mid: str) -> tuple:
    name = mid.split("/")[-1]
    m = _VERSION.search(name)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def size(mid: str) -> float:
    sizes = [float(x) for x in _SIZE.findall(mid.split("/")[-1])]
    return max(sizes) if sizes else 0.0


def candidates(listing, cat: dict) -> list[dict]:
    """The listed models that pass the rule, ranked best first: [{id, context, created, fast, rank}]."""
    allow, deny, fast = _patterns(cat.get("allow")), _patterns(cat.get("deny")), _patterns(cat.get("fast"))
    rule = str(cat.get("free") or "listed")
    min_ctx = int(cat.get("min_context") or DEFAULT_MIN_CONTEXT)
    if not allow:
        return []                          # no allow list: nothing is picked, the pinned models stay
    out, seen = [], set()
    for entry in listing or []:
        if not isinstance(entry, dict):
            continue
        mid = short_id(entry.get("id"))
        if not mid or mid in seen or len(mid) > 200 or not re.fullmatch(r"[\w.:/@\-]+", mid):
            continue
        if entry.get("active") is False or entry.get("expiration_date"):
            continue                       # going away soon: not worth a smoke call
        place = next((i for i, rx in enumerate(allow) if rx.search(mid)), None)
        if place is None or any(rx.search(mid) for rx in deny) or not _free(entry, rule):
            continue
        ctx = _context(entry)
        if ctx is not None and ctx < min_ctx:
            continue
        seen.add(mid)
        created = entry.get("created")
        out.append({"id": mid, "context": ctx, "fast": any(rx.search(mid) for rx in fast), "allow": place,
                    "created": created if isinstance(created, (int, float)) and not isinstance(created, bool) else 0})
    out.sort(key=lambda e: (e["allow"], tuple(-x for x in version(e["id"])) + (0,) * (6 - len(version(e["id"]))),
                            -size(e["id"]), -e["created"], e["id"]))
    return out


_WORDS = re.compile(r"\b(?:instruct|versatile|instant|chat|latest|it)\b")


def family(mid: str) -> str:
    """The id without its version, size and general words: "qwen/qwen3.8-27b" and "qwen/qwen4-32b" are one family."""
    name = _WORDS.sub("", _VERSION.sub("", _SIZE.sub("", mid.lower())))
    return re.sub(r"[^a-z/]+", " ", name).strip()


def challengers(listing, cat: dict, current: list[dict], skip=()) -> list[dict]:
    """The listed models worth a test, best reason first: candidates() entries plus "against" (the id of the model in
    use they are compared with) and "why" ("family": the same family with a higher version; "new": it came out after
    the model in use). skip: ids that already lost a test."""
    born = {}
    for r in listing or []:
        if isinstance(r, dict) and isinstance(r.get("created"), (int, float)):
            born[short_id(r.get("id"))] = r["created"]
    used = {m["id"] for m in current}
    out = []
    for e in candidates(listing, cat):
        if e["id"] in used or e["id"] in skip:
            continue
        slot = [m for m in current if (m.get("speed") == "fast") == e["fast"]]
        if not slot:
            continue
        old = next((m for m in slot if family(m["id"]) == family(e["id"]) and version(e["id"]) > version(m["id"])), None)
        if old:
            out.append({**e, "against": old["id"], "why": "family"})
        elif 0 < born.get(slot[0]["id"], 0) < e["created"]:
            out.append({**e, "against": slot[0]["id"], "why": "new"})
    return sorted(out, key=lambda e: e["why"] != "family")


def entry(e: dict, cat: dict) -> dict:
    """The model entry (the shape config.json uses) for one candidate."""
    m = {"id": e["id"], "context_tokens": int(e["context"] or cat.get("context_tokens") or 32_000)}
    m.update({"speed": "fast"} if e["fast"] else {"strength": "strong"})
    for k in ("reasoning_tokens", "daily_limit", "tokens_per_minute"):
        if cat.get(k):
            m[k] = int(cat[k])
    return m


# --------------------------------------------------------------------------- the real limits, from the answers

def limits_from(headers) -> dict:
    """{requests_day, tokens_minute} from an answer's headers (Groq: x-ratelimit-limit-requests is for a day,
    x-ratelimit-limit-tokens for a minute). Missing or odd values are left out."""
    out = {}
    for key, name in (("requests_day", "x-ratelimit-limit-requests"), ("tokens_minute", "x-ratelimit-limit-tokens")):
        try:
            v = int(float(str((headers or {}).get(name)).strip()))
        except (TypeError, ValueError, OverflowError):
            continue
        if 0 < v < 10 ** 9:
            out[key] = v
    return out


def note_limits(path: Path, prov: dict, mid: str, headers) -> None:
    """Remember a model's real limits (written only when they changed). Never raises."""
    try:
        if (prov.get("catalog") or {}).get("free") != "headers":
            return
        new, name = limits_from(headers), prov["name"]
        if not new or (provider_row(load(path), name).get("limits") or {}).get(mid) == new:
            return
        change(path, name, lambda row: row.setdefault("limits", {}).update({mid: new}))
    except Exception:
        pass


# --------------------------------------------------------------------------- the cache

def cache_path(data_dir: Path) -> Path:
    return Path(data_dir) / CACHE_NAME


def load(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"providers": {}}
    if not isinstance(data, dict) or not isinstance(data.get("providers"), dict):
        return {"providers": {}}
    return data


def save(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


_change_lock = threading.Lock()


def provider_row(cache: dict | None, name: str) -> dict:
    row = ((cache or {}).get("providers") or {}).get(name)
    return row if isinstance(row, dict) else {}


def change(path: Path, name: str, fn, wait_s: float = 5.0) -> dict:
    """The one way to write the cache: read it, let fn change the provider's row, save it, while no other thread or
    process does the same. Raises OSError when the file cannot be locked or written. Returns the row."""
    import filelock
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _change_lock, open(path.with_name(path.name + ".lock"), "a+b") as handle:
        end = time.monotonic() + wait_s
        while True:
            try:
                filelock.try_lock(handle)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise
                time.sleep(0.05)
        try:
            cache = load(path)
            row = dict(provider_row(cache, name))
            fn(row)
            cache["providers"][name] = row
            save(path, cache)
            return row
        finally:
            filelock.unlock(handle)


def due(cache: dict, name: str, now: float | None = None) -> bool:
    """True when the monthly check should run: never done, its time has come, or the clock was turned back."""
    now = time.time() if now is None else now
    try:
        left = float(provider_row(cache, name)["next"]) - now
    except (KeyError, TypeError, ValueError):
        return True
    return left <= 0 or left > 2 * REFRESH_S


def any_due(cache: dict, names, now: float | None = None) -> bool:
    return any(due(cache, n, now) for n in names)


def smoke_ok(cache: dict, name: str, mid: str) -> bool:
    s = (provider_row(cache, name).get("smoke") or {}).get(mid)
    return isinstance(s, dict) and s.get("ok") is True


def models_for(prov: dict, cache: dict | None, use_catalog: bool = True) -> list[dict]:
    """The models the chain tries for one provider: the chosen ones first, then the pinned ones (no repeats), without
    those the provider no longer offers, each with its real limits when they are known."""
    pinned = [m for m in prov.get("models") or [] if isinstance(m, dict) and m.get("id")]
    if not use_catalog or not isinstance(prov.get("catalog"), dict) or not cache:
        return pinned
    row = provider_row(cache, prov.get("name"))
    picked = row.get("picked")
    pins = {m["id"]: m for m in pinned}
    out, ids = [], set()
    for m in picked if isinstance(picked, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or m["id"] in ids:
            continue
        if m["id"] in pins:
            out.append(pins[m["id"]])
        elif smoke_ok(cache, prov.get("name"), m["id"]) and not m.get("price_in") and not m.get("price_out"):
            out.append({**m, "catalog": True})
        else:
            continue
        ids.add(m["id"])
    out += [m for m in pinned if m["id"] not in ids]
    gone = row.get("gone") or {}
    out = [m for m in out if m["id"] not in gone] or out      # everything gone: better to try than to have nothing
    limits = row.get("limits") or {}
    return [_with_limits(m, limits.get(m["id"])) for m in out]


def _with_limits(m: dict, real) -> dict:
    if not isinstance(real, dict):
        return m
    return {**m, **{k: real[r] for k, r in (("daily_limit", "requests_day"), ("tokens_per_minute", "tokens_minute"))
                    if real.get(r)}}
