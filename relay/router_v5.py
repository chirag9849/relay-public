"""Relay router v5: a learned model and effort picker for one message. Pure Python, no network, no key.

    pick(text, context) -> {"model": "haiku"|"sonnet"|"opus", "effort": "low"|"medium"|"high"|"xhigh",
                            "conf": float, "enough_conf": float, "effort_conf": float,
                            "probs": {...}, "mode": "lr"|"haiku"|"rag", "risk": "safe"|"balanced"|"loose"}

`context` is a dict, every key optional:
    first        True for the first message of a chat (default True)
    current      the model the chat is on: "haiku" | "sonnet" | "opus" | None
    attachments  number of files attached (default: counted from the text)
    risk         "safe" | "balanced" (default) | "loose": how often a too-weak pick is tolerated (about 3%, 6%, 10%)
    haiku        optional answer of a Haiku router call, {"model": ..., "effort": ...}; its weight is added to the
                 learned probabilities (mode "haiku")
    haiku_rag    True when that Haiku answer came from the prompt with 8 retrieved labelled examples (mode "rag")

What it is: a softmax classifier over cheap features of the message (the rules category from learning.py, length,
words and word pairs, code and paste markers, attachments, follow-up wording, whether the chat is new, the model it
is on), trained on his labelled prompts. The model is chosen as the cheapest one whose cumulative probability of being
strong enough is at least q (q depends on risk and mode). The weights live in eval/router_v5_weights.json (written by
eval/router_v5_train.py). `conf` (the pick is exactly right), `enough_conf` (the pick is not too weak) and
`effort_conf` are isotonic-calibrated on out-of-fold predictions; eval/router_v5_calibration.py checks them on the
held-out third and eval/router_v5_report.md gives the numbers and their limits.

It predicts the IDEAL model for the message ignoring prompt-cache cost. For a follow-up the rules keep the chat on
its model on purpose; the caller decides whether to switch (this file never does that).

Nothing here reads or writes a file other than the weights file, and nothing is logged.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEIGHTS_PATH = ROOT / "eval" / "router_v5_weights.json"
if not WEIGHTS_PATH.exists() and (ROOT / "router_v5_weights.json").exists():
    WEIGHTS_PATH = ROOT / "router_v5_weights.json"  # the friend pack ships its weights next to this file

MODELS = ("haiku", "sonnet", "opus")
EFFORTS = ("low", "medium", "high", "xhigh")
RANK = {"haiku": 1, "sonnet": 2, "opus": 3}

try:  # the rules category is one of the features; without learning.py every message counts as "chat"
    import learning as _learning
except Exception:  # pragma: no cover
    _learning = None

CATEGORIES = [
    "chat", "rewrite_edit", "summarise_extract", "translate", "explain_concept", "factual_qa",
    "brainstorm", "writing_long", "simple_code", "coding_agentic", "debugging", "analysis_reasoning",
    "research_current", "finance_valuation", "legal_medical", "planning_personal", "file_document",
    "deliverable",
]

_TOKEN_RE = re.compile(r"[a-z][a-z']+")
_ATTACH_ANY_RE = re.compile(r"@\"[^\"]+\.\w{2,5}\"|@\S+\.\w{2,5}\b")
_ATTACH_DOC_RE = re.compile(
    r"@\"[^\"]+\.(?:pdf|xlsx?|xlsm|docx?|pptx?|csv)\"|@\S+\.(?:pdf|xlsx?|xlsm|docx?|pptx?|csv)\b", re.I)
_PASTE_RE = re.compile(r"<pasted_content|```|^\s{2,}\S", re.M)
_CODE_RE = re.compile(r"`[^`\n]+`|\bdef \w+\(|\bfunction\b|=>|\{\s*\n|;\s*$|\bimport \w+|\bSELECT\b|</?\w+>", re.M)
_TRACE_RE = re.compile(r"traceback|\b\w*error\b|exception|errno|exit code|\bat line \d+|\bfailed\b|\bcrash", re.I)
_PATH_RE = re.compile(r"[A-Za-z]:[\\/]|~/|\b[\w.-]+\.(?:py|js|ts|json|zip|txt|md|bat|ps1|exe|log|cmd|html|css)\b")
_URL_RE = re.compile(r"https?://|www\.")
_SKILL_RE = re.compile(r"(?:^|\s)/[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b")
_FOLLOW_RE = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|no|nope|ok|okay|done|sure|right|so|and|but|also|now|then|still|again|wait|hmm|nice|"
    r"great|perfect|cool|thanks|thank you|go ahead|do it|continue|proceed|next|why|how come|what about|what if)\b",
    re.I)
_REF_RE = re.compile(r"\b(this|that|these|those|it|them|above|earlier|before|previous|again|still|same|instead)\b", re.I)
_NUM_RE = re.compile(r"\d")
_WORD_BUCKETS = (3, 8, 20, 40, 80, 150, 300)


def _rules_features(text: str) -> dict:
    """The few things worth taking from learning.py; all of them are pure functions of the text."""
    out = {}
    cat = "chat"
    if _learning is not None:
        try:
            cat = _learning.categorize(text)
            out["stuck"] = 1.0 if _learning.looks_stuck(text) else 0.0
            out["stakes"] = 1.0 if _learning.looks_high_stakes(text) else 0.0
            out["think"] = 1.0 if _learning._THINK_RE.search(text) else 0.0
            out["needs_ctx_first"] = 1.0 if _learning.needs_context(text, True) else 0.0
            out["needs_ctx_follow"] = 1.0 if _learning.needs_context(text, False) else 0.0
        except Exception:
            cat = "chat"
    out["cat:" + (cat if cat in CATEGORIES else "chat")] = 1.0
    return out


def tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(str(text)[:4000].lower())


def ngrams(text: str) -> set[str]:
    toks = tokens(text)
    grams = set(toks)
    grams.update(a + " " + b for a, b in zip(toks, toks[1:]))
    return grams


def dense_features(text: str, context: dict | None) -> dict:
    """Named numeric features that do not depend on the vocabulary."""
    ctx = context or {}
    text = text if isinstance(text, str) else ""
    first = ctx.get("first", True)
    first = True if first is None else bool(first)
    words = len(text.split())
    f = _rules_features(text)
    f["bias_first" if first else "bias_follow"] = 1.0
    f["lw"] = math.log1p(words) / 6.0
    f["lc"] = math.log1p(len(text)) / 9.0
    f["lw_first"] = f["lw"] if first else 0.0
    f["lw_follow"] = 0.0 if first else f["lw"]
    for i, b in enumerate(_WORD_BUCKETS):
        if words <= b:
            f[f"wb{i}"] = 1.0
            f[f"wb{i}_{'f' if first else 'u'}"] = 1.0
            break
    else:
        f["wb7"] = 1.0
        f[f"wb7_{'f' if first else 'u'}"] = 1.0
    f["nl"] = min(text.count("\n"), 20) / 20.0
    f["q"] = min(text.count("?"), 5) / 5.0
    f["excl"] = min(text.count("!"), 5) / 5.0
    f["digits"] = min(len(_NUM_RE.findall(text)), 30) / 30.0
    atts = ctx.get("attachments")
    n_att = len(_ATTACH_ANY_RE.findall(text)) if atts is None else int(atts or 0)
    n_doc = len(_ATTACH_DOC_RE.findall(text))
    f["att"] = min(n_att, 5) / 5.0
    f["att_doc"] = min(n_doc, 5) / 5.0
    f["att_any"] = 1.0 if n_att else 0.0
    f["paste"] = 1.0 if _PASTE_RE.search(text) else 0.0
    f["code"] = 1.0 if _CODE_RE.search(text) else 0.0
    f["trace"] = 1.0 if _TRACE_RE.search(text) else 0.0
    f["path"] = 1.0 if _PATH_RE.search(text) else 0.0
    f["url"] = 1.0 if _URL_RE.search(text) else 0.0
    f["skill"] = 1.0 if _SKILL_RE.search(text) else 0.0
    f["follow_word"] = 1.0 if _FOLLOW_RE.search(text) else 0.0
    f["ref_word"] = 1.0 if _REF_RE.search(text[:300]) else 0.0
    f["short_follow"] = 1.0 if (not first and words <= 8) else 0.0
    cur = ctx.get("current")
    if cur in MODELS:
        f["prev:" + cur] = 1.0
    return f


def gram_key(g: str) -> str:
    """The vocabulary key of a word or word pair in the friend pack's weights (weights["vocab_hashed"] is true):
    the readable gram is replaced by this hash, so the file does not spell out words from the owner's prompts."""
    return "h" + hashlib.sha256(g.encode("utf-8")).hexdigest()[:16]


def build_vector(text: str, context: dict | None, vocab: dict, dense_names: dict, hashed: bool = False) -> dict:
    """Sparse vector {feature index: value} for one message. hashed=True: `vocab` is keyed by gram_key(gram)."""
    vec = {}
    for name, v in dense_features(text, context).items():
        i = dense_names.get(name)
        if i is not None and v:
            vec[i] = v
    if hashed:
        grams = [k for k in map(gram_key, ngrams(text)) if k in vocab]
    else:
        grams = [g for g in ngrams(text) if g in vocab]
    if grams:
        scale = 1.0 / math.sqrt(len(grams))
        for g in grams:
            vec[vocab[g]] = scale
    return vec


def _softmax(z: list[float]) -> list[float]:
    m = max(z)
    e = [math.exp(v - m) for v in z]
    s = sum(e)
    return [v / s for v in e]


def _scores(vec: dict, head: dict) -> list[float]:
    W, b = head["W"], head["b"]
    z = list(b)
    for i, v in vec.items():
        row = W[i]
        for k in range(len(z)):
            z[k] += row[k] * v
    t = head.get("temperature", 1.0)
    return [v / t for v in z]


_CACHE: dict = {}


def load_weights(path: Path | str | None = None) -> dict | None:
    p = Path(path) if path else WEIGHTS_PATH
    key = str(p)
    if key not in _CACHE:
        try:
            _CACHE[key] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _CACHE[key] = None
    return _CACHE[key]


def _calibrated(conf: float, table: list | None) -> float:
    """Map a raw top probability to the accuracy seen on held-out data for that confidence (piecewise linear
    through (raw, observed) points, monotone)."""
    if not table:
        return conf
    pts = sorted((float(a), float(b)) for a, b in table)
    if conf <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if conf <= x1:
            return y0 + (y1 - y0) * (conf - x0) / (x1 - x0) if x1 > x0 else y1
    return pts[-1][1]


def probabilities(text: str, context: dict | None = None, weights: dict | None = None) -> dict | None:
    w = weights or load_weights()
    if not w:
        return None
    vec = build_vector(text, context, w["vocab"], w["dense"], bool(w.get("vocab_hashed")))
    pm = _softmax(_scores(vec, w["model"]))
    first = (context or {}).get("first", True)
    first = True if first is None else bool(first)
    return {"model": dict(zip(MODELS, pm)), "vec": vec, "first": first}


def decide_model(pm: dict, q: float) -> str:
    """The cheapest model that is at least `q` likely to be strong enough (the probability that the ideal model
    is this one or a weaker one). q is the risk setting: 0.5 is the plain best guess, higher is safer and dearer."""
    cum = 0.0
    for m in MODELS:
        cum += pm[m]
        if cum >= q:
            return m
    return "opus"


RISKS = ("safe", "balanced", "loose")


def pick(text: str, context: dict | None = None) -> dict:
    """The model and effort for this message and how sure the router is (see the module docstring).

    context keys (all optional):
      first, current, attachments   as in the module docstring
      risk         "safe" (tuned for at most 3% too-weak picks), "balanced" (6%, the default) or "loose" (10%)
      haiku        an answer the caller already has from the Haiku router: {"model": ..., "effort": ...}; it is
                   combined with the learned probabilities
      haiku_rag    True when that answer came from Haiku with retrieved similar examples (a little more accurate)
    Result: model, effort, conf (calibrated chance the model is exactly right), enough_conf (calibrated chance it is
    right or stronger than needed, i.e. not too weak), effort_conf, probs, mode ("lr", "haiku" or "rag"), risk."""
    w = load_weights()
    ctx = context or {}
    risk = ctx.get("risk") if ctx.get("risk") in RISKS else "balanced"
    if not w or not isinstance(text, str) or not text.strip():
        return {"model": "sonnet", "effort": "medium", "conf": 0.0, "enough_conf": 0.0, "effort_conf": 0.0,
                "probs": {}, "mode": "none", "risk": risk}
    h = ctx.get("haiku")
    mode = "lr"
    if isinstance(h, dict) and h.get("model") in MODELS:
        mode = "rag" if ctx.get("haiku_rag") else "haiku"
    cfg = w["levels"][mode][risk]
    vec = build_vector(text, ctx, w["vocab"], w["dense"], bool(w.get("vocab_hashed")))
    pm = _softmax(_scores(vec, w["model"]))
    if mode != "lr":
        pm[MODELS.index(h["model"])] += float(cfg["w"])
        total = sum(pm)
        pm = [v / total for v in pm]
    probs = dict(zip(MODELS, pm))
    model = decide_model(probs, float(cfg["q"]))
    if ctx.get("force_model") in MODELS:  # the caller keeps this model (rules pick); effort is still chosen for it
        model = ctx["force_model"]
    enough = sum(probs[m] for m in MODELS if RANK[m] <= RANK[model])
    n = len(w["effort"]["W"]) - len(MODELS)  # dense + vocabulary columns (the friend copy keeps dropped columns at zero)
    evec = dict(vec)
    evec[n + MODELS.index(model)] = 1.0
    pe = _softmax(_scores(evec, w["effort"]))
    if mode != "lr" and h.get("effort") in EFFORTS:
        pe[EFFORTS.index(h["effort"])] += float(cfg["we"])
        total = sum(pe)
        pe = [v / total for v in pe]
    pe = dict(zip(EFFORTS, pe))
    effort = max(EFFORTS, key=lambda e: pe[e])
    cal = w["calibration"][mode][risk]
    return {"model": model, "effort": effort,
            "conf": round(_calibrated(probs[model], cal["right"]), 4),
            "enough_conf": round(_calibrated(enough, cal["enough"]), 4),
            "effort_conf": round(_calibrated(pe[effort], w["effort_calibration"][mode]), 4),
            "probs": {k: round(v, 4) for k, v in probs.items()}, "mode": mode, "risk": risk}
