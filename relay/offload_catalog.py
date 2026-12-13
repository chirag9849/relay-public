"""The newest free models for the offload, found without an app update (4 Dec 2026: free models only,
always their latest versions, with no app update needed to get the latest models as
soon as they come out).

Pure functions: offload.py fetches each provider's model list (GET <base_url>/models, at most once a day) and makes the
one tiny smoke call; this module decides which listed models count as free, ranks them, and keeps the cache.

The rule, per provider ("catalog" in its config.json entry):
  1. A listed model is a candidate only if its id matches one of `allow` and none of `deny` (regular expressions,
     case ignored), has at least `min_context` tokens when the list says, and is free:
       free "price_zero": the list's pricing says 0 for prompt and completion AND the id ends in ":free" (OpenRouter);
       free "listed": the allow patterns are the free rule (Groq's free plan, Gemini's free tier). A model the
       patterns do not name is never used, so a paid model with a new name cannot slip in.
  2. Rank: the earlier `allow` pattern first (the owner's family order), then the higher version number
     (gemini-3.8 over gemini-3.5), then the bigger size ("120b" over "20b"; "a55b" active sizes ignored), then the
     newer `created` date.
  3. Pick: the best model that is not "fast" (matches a `fast` pattern) as the strong one, the best fast one, then the
     next best up to `max_models`.
  4. A newly picked model is used only after one tiny free smoke call answered (offload.refresh_catalog).
  5. The pinned models (the provider's "models" in config.json) always follow the picks, so the chain falls through
     to them when a new model disappears, errors or is rate-limited.

Cache: data/offload_catalog.json {"providers": {name: {tried, ok, picked: [...], smoke: {id: {ok, ts}}}}}.
Python standard library only. No network here.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

CACHE_NAME = "offload_catalog.json"
REFRESH_S = 86_400.0            # each provider's list is read at most once a day, even after a failure
LIST_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_MODELS = 2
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
    """The id a chat call takes: Gemini lists "models/gemini-..."; other providers list the id itself."""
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
    return rule == "listed"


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


SMOKE_EXTRA = 3     # a listed model that fails its smoke call (Google lists models a new key may not use: HTTP 404 "no
                    # longer available to new users") is skipped and the next ranked one is tried, this many times over


def max_models(cat: dict) -> int:
    try:
        return max(0, int(cat.get("max_models") or DEFAULT_MAX_MODELS))
    except (TypeError, ValueError):
        return DEFAULT_MAX_MODELS


def pick(listing, cat: dict, limit: int | None = None) -> list[dict]:
    """Model entries (the shape config.json uses) for the best strong model, the best fast one, then the next best,
    up to limit (default max_models). offload.refresh_catalog asks for more than max_models and keeps the first
    max_models that pass their smoke call."""
    ranked = candidates(listing, cat)
    if limit is None:
        limit = max_models(cat)
    strong = [e for e in ranked if not e["fast"]]
    fast = [e for e in ranked if e["fast"]]
    order = strong[:1] + fast[:1] + strong[1:] + fast[1:]
    out = []
    for e in order[:limit]:
        m = {"id": e["id"], "context_tokens": int(e["context"] or cat.get("context_tokens") or 32_000)}
        if e["fast"]:
            m["speed"] = "fast"
        else:
            m["strength"] = "strong"
        if cat.get("reasoning_tokens"):
            m["reasoning_tokens"] = int(cat["reasoning_tokens"])
        if cat.get("daily_limit"):
            m["daily_limit"] = int(cat["daily_limit"])
        out.append(m)
    return out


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


def due(cache: dict, name: str, now: float | None = None) -> bool:
    row = (cache.get("providers") or {}).get(name)
    if not isinstance(row, dict):
        return True
    try:
        return (time.time() if now is None else now) - float(row.get("tried") or 0) >= REFRESH_S
    except (TypeError, ValueError):
        return True


def any_due(cache: dict, names, now: float | None = None) -> bool:
    return any(due(cache, n, now) for n in names)


def smoke_ok(cache: dict, name: str, mid: str) -> bool:
    row = (cache.get("providers") or {}).get(name) or {}
    s = (row.get("smoke") or {}).get(mid) if isinstance(row, dict) else None
    return isinstance(s, dict) and s.get("ok") is True


def needs_smoke(cache: dict, name: str, mid: str, now: float | None = None) -> bool:
    """True for a picked model with no smoke result yet, or a failed one older than a day."""
    row = (cache.get("providers") or {}).get(name) or {}
    s = (row.get("smoke") or {}).get(mid) if isinstance(row, dict) else None
    if not isinstance(s, dict):
        return True
    if s.get("ok") is True:
        return False
    try:
        return (time.time() if now is None else now) - float(s.get("ts") or 0) >= REFRESH_S
    except (TypeError, ValueError):
        return True


def models_for(prov: dict, cache: dict | None, use_catalog: bool = True) -> list[dict]:
    """The models the chain tries for one provider: smoke-tested picks first, then the pinned ones (no repeats)."""
    pinned = [m for m in prov.get("models") or [] if isinstance(m, dict) and m.get("id")]
    if not use_catalog or not isinstance(prov.get("catalog"), dict) or not cache:
        return pinned
    row = (cache.get("providers") or {}).get(prov.get("name")) or {}
    picked = row.get("picked") if isinstance(row, dict) else None
    out, ids = [], set()
    for m in picked if isinstance(picked, list) else []:
        if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"] not in ids and \
                smoke_ok(cache, prov.get("name"), m["id"]) and not m.get("price_in") and not m.get("price_out"):
            out.append({**m, "catalog": True})
            ids.add(m["id"])
    for m in pinned:
        if m["id"] not in ids:
            out.append(m)
            ids.add(m["id"])
    return out
