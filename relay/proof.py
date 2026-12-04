"""A weekly proof that the router got better, on messages it never trained on (prototype, OFF unless config
"proof": {"enabled": true}). Standard library only; reads and writes nothing unless called.

Why: the nightly gate (nightly_improve.no_worse) scores every candidate on the same fixed third, night after night,
and adopts on a tie. A score that was used to choose the model is no longer a fair score of that model. This module
keeps the two jobs apart:

  seal      A coin fixed by the task's id (sha256 of a salt and the id) puts about 1 judged message in 4 aside.
            Sealed messages are never trained on. The coin cannot be re-tossed, so nobody chooses what is sealed.
  rule      Before a week's messages exist, the rule for that week (what "better" means, the baselines) is written
            to the ledger with its hash. The test is fixed before it runs.
  weekly    At the week's end the router as it was last Monday and the router as it is now both pick for that week's
            sealed messages, once. Counted: right, too weak, too strong, and net cost (a too-weak pick pays for the
            redo). Baselines every time: always Sonnet, and a Sonnet/Opus mix that costs the same as the router.
            An exact sign test on the messages where the two routers differ says whether the change is more than
            luck. A week that was scored is never scored again.
  ledger    Every rule and result is one line in data/proof_ledger.jsonl; each line carries the hash of the one
            before, so a changed or removed line shows (verify()).

Model steps: 0 Haiku, 1 Sonnet, 2 Opus.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import time
from pathlib import Path

SEAL_SHARE = 0.25
COST = (0.5, 10.0, 20.0)        # output price per million tokens (turn_cost.PRICES), used only as a ratio
RULE = ("better = on this week's sealed messages the new router has more right picks than last week's router, "
        "not more too-weak picks, and an exact one-sided sign test on the messages where they differ gives "
        "p <= 0.05. worse = the same with the routers swapped. anything else = no proof either way. "
        "baselines shown every week: always Sonnet; a Sonnet/Opus mix at the new router's cost.")


def enabled(cfg: dict | None) -> bool:
    return bool(((cfg or {}).get("proof") or {}).get("enabled"))


# ----------------------------------------------------------------------------------------------- the seal

def coin(task_key, salt: str) -> float:
    """A number in [0, 1) fixed by the task and the salt."""
    h = hashlib.sha256(f"{salt}:{task_key}".encode("utf-8")).digest()
    return int.from_bytes(h[:8], "big") / 2 ** 64


def is_sealed(task_key, salt: str, share: float = SEAL_SHARE) -> bool:
    return coin(task_key, salt) < share


def split(rows: list[dict], salt: str, share: float = SEAL_SHARE, key: str = "id") -> tuple[list[dict], list[dict]]:
    """(rows that may be trained on, sealed rows)."""
    train = [r for r in rows if not is_sealed(r[key], salt, share)]
    return train, [r for r in rows if is_sealed(r[key], salt, share)]


def salt(path: Path | None = None) -> str:
    """This PC's seal salt: made once, kept in data/proof_salt.txt. Changing it would re-toss every coin, so it is
    never rewritten."""
    path = path or ledger_path().with_name("proof_salt.txt")
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        import secrets
        value = secrets.token_hex(16)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
        return value


def training_rows(rows: list[dict], cfg: dict | None, salt_value: str | None = None) -> list[dict]:
    """The rows a retrain may use. Setting off: the same list, untouched, and nothing is read or written.
    Setting on: sealed messages are left out."""
    if not enabled(cfg):
        return rows
    return split(rows, salt_value or salt())[0]


def week_of(ts: float) -> str:
    y, w, _ = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isocalendar()
    return f"{y}-W{w:02d}"


# ----------------------------------------------------------------------------------------------- exact statistics

def binom_tail(k: int, n: int, p: float = 0.5) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    if k <= 0:
        return 1.0
    return min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1)))


def sign_test(wins: int, losses: int) -> float:
    """One-sided exact p-value that `wins` beats `losses` by luck alone (ties are left out)."""
    return binom_tail(wins, wins + losses)


def interval(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """Clopper-Pearson interval for a rate of k in n: the exact one, wide when n is small."""
    if n == 0:
        return 0.0, 1.0
    a = (1 - level) / 2

    low = 0.0 if k == 0 else _bisect(lambda p: binom_tail(k, n, p) - a)
    high = 1.0 if k == n else _bisect(lambda p: (1 - binom_tail(k + 1, n, p)) - a, falling=True)
    return low, high


def _bisect(f, falling: bool = False) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if (f(mid) > 0) != falling:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


# ----------------------------------------------------------------------------------------------- scoring

def tally(picks: list[int], truth: list[int]) -> dict:
    """Counts for one router: right, too weak, too strong, and net cost (a too-weak pick is paid, then the right
    model is paid as well: the message is done twice)."""
    right = sum(p == t for p, t in zip(picks, truth))
    weak = sum(p < t for p, t in zip(picks, truth))
    cost = sum(COST[p] + (COST[t] if p < t else 0.0) for p, t in zip(picks, truth))
    return {"n": len(truth), "right": right, "weak": weak, "strong": len(truth) - right - weak,
            "net_cost": round(cost, 3)}


def same_cost_mix(truth: list[int], pick_cost: float) -> dict:
    """The plain baseline a router has to beat: send a fixed share of messages to Opus and the rest to Sonnet, the
    share set so the bill before redos equals the router's. Expected counts, so no luck is involved."""
    n = len(truth)
    if n == 0:
        return {"n": 0, "right": 0.0, "weak": 0.0, "strong": 0.0, "net_cost": 0.0, "opus_share": 0.0}
    q = (pick_cost / n - COST[1]) / (COST[2] - COST[1])
    q = max(0.0, min(1.0, q))
    right = sum(q * (t == 2) + (1 - q) * (t == 1) for t in truth)
    weak = sum((1 - q) * (t == 2) for t in truth)
    cost = sum(q * COST[2] + (1 - q) * (COST[1] + (COST[2] if t == 2 else 0.0)) for t in truth)
    return {"n": n, "right": round(right, 2), "weak": round(weak, 2), "strong": round(n - right - weak, 2),
            "net_cost": round(cost, 3), "opus_share": round(q, 3)}


def compare(old_picks: list[int], new_picks: list[int], truth: list[int]) -> dict:
    """The week's result: both routers, both baselines, the sign test, and the verdict by RULE."""
    old, new = tally(old_picks, truth), tally(new_picks, truth)
    wins = sum(n == t and o != t for o, n, t in zip(old_picks, new_picks, truth))
    losses = sum(o == t and n != t for o, n, t in zip(old_picks, new_picks, truth))
    p_better, p_worse = sign_test(wins, losses), sign_test(losses, wins)
    if new["right"] > old["right"] and new["weak"] <= old["weak"] and p_better <= 0.05:
        verdict = "better"
    elif old["right"] > new["right"] and old["weak"] <= new["weak"] and p_worse <= 0.05:
        verdict = "worse"
    else:
        verdict = "no proof either way"
    lo, hi = interval(new["right"], new["n"])
    pick_cost = sum(COST[p] for p in new_picks)
    return {"n": new["n"], "last_week": old, "this_week": new, "wins": wins, "losses": losses,
            "p_better": round(p_better, 4), "p_worse": round(p_worse, 4), "verdict": verdict,
            "right_rate_95": [round(lo, 3), round(hi, 3)],
            "always_sonnet": tally([1] * len(truth), truth), "same_cost_mix": same_cost_mix(truth, pick_cost)}


# ----------------------------------------------------------------------------------------------- the ledger

def ledger_path() -> Path:
    base = os.environ.get("RELAY_DATA_DIR") or str(Path(__file__).resolve().parent / "data")
    return Path(base) / "proof_ledger.jsonl"


def _line_hash(entry: dict) -> str:
    return hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def read(path: Path | None = None) -> list[dict]:
    path = path or ledger_path()
    try:
        return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []


def append(entry: dict, path: Path | None = None) -> dict:
    """Add one line that carries the hash of the line before it."""
    path = path or ledger_path()
    rows = read(path)
    body = dict(entry, prev=rows[-1]["hash"] if rows else "")
    body["hash"] = _line_hash(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(body, sort_keys=True) + "\n")
    return body


def verify(path: Path | None = None) -> tuple[bool, str]:
    """Is every line intact and in its place?"""
    prev = ""
    for i, row in enumerate(read(path), 1):
        body = {k: v for k, v in row.items() if k != "hash"}
        if row.get("prev") != prev or _line_hash(body) != row.get("hash"):
            return False, f"line {i} was changed, moved or follows a removed line"
        prev = row["hash"]
    return True, "intact"


def register(week: str, weights_sha: str, path: Path | None = None, now: float | None = None) -> dict:
    """Write the rule and the frozen router's fingerprint for a week, before that week's messages exist.
    Once per week: a second call returns the first entry."""
    for row in read(path):
        if row.get("kind") == "rule" and row.get("week") == week:
            return row
    return append({"kind": "rule", "week": week, "rule_sha": hashlib.sha256(RULE.encode()).hexdigest(),
                   "weights_sha": weights_sha, "at": int(now if now is not None else time.time())}, path)


def weekly(week: str, rows: list[dict], path: Path | None = None, now: float | None = None) -> dict:
    """Score a week once. `rows`: sealed messages of that week as {"id", "ts", "truth", "old", "new"} (model steps;
    "old" = last Monday's frozen router's pick, "new" = this router's). Refuses a week with no rule written first,
    refuses messages older than the rule, and returns the stored result if the week was already scored."""
    rule = None
    for row in read(path):
        if row.get("week") == week and row.get("kind") == "result":
            return dict(row, already_scored=True)
        if row.get("week") == week and row.get("kind") == "rule":
            rule = row
    if rule is None:
        raise ValueError(f"no rule was registered for {week} before its messages: the test must be fixed first")
    early = [r["id"] for r in rows if r.get("ts", rule["at"]) < rule["at"]]
    if early:
        raise ValueError(f"{len(early)} message(s) are older than the week's rule, so they cannot prove anything")
    truth = [r["truth"] for r in rows]
    res = compare([r["old"] for r in rows], [r["new"] for r in rows], truth)
    ids = hashlib.sha256(",".join(sorted(str(r["id"]) for r in rows)).encode()).hexdigest()
    return append(dict(res, kind="result", week=week, ids_sha=ids,
                       at=int(now if now is not None else time.time())), path)


def trend(path: Path | None = None) -> dict:
    """All scored weeks together: the messages where the newer router was right and the older wrong, against the
    reverse. One sign test over every week says whether the weekly process improves the router at all."""
    results = [r for r in read(path) if r.get("kind") == "result"]
    wins, losses = sum(r["wins"] for r in results), sum(r["losses"] for r in results)
    return {"weeks": len(results), "messages": sum(r["n"] for r in results), "wins": wins, "losses": losses,
            "p_better": round(sign_test(wins, losses), 4),
            "verdicts": [r["verdict"] for r in results]}


def sealed_gate(new_right: list[bool], old_right: list[bool], p_max: float = 0.25) -> bool:
    """A stricter nightly gate for use on sealed rows: adopt only when the candidate wins more differing messages
    than it loses and luck alone would give that at most 1 time in 4. A tie is not adopted."""
    wins = sum(n and not o for n, o in zip(new_right, old_right))
    losses = sum(o and not n for n, o in zip(new_right, old_right))
    return wins > losses and sign_test(wins, losses) <= p_max


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "verify":
        ok, why = verify()
        print("ledger", why)
        sys.exit(0 if ok else 1)
    for r in read():
        if r.get("kind") == "result":
            print(r["week"], r["verdict"], f"right {r['this_week']['right']}/{r['n']}",
                  f"(last week's router {r['last_week']['right']})", f"p {r['p_better']}")
    print(json.dumps(trend(), indent=1))
