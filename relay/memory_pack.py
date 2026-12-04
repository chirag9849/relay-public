"""Memory pack for Relay: a short plain-text "About the user" section for a free model's system prompt.

Python standard library only. Nothing is ever written except Relay's own data/memory.jsonl
(by `remember`). Every other source is opened read-only.

Sources (all optional, tolerated when missing, locked or in an unexpected shape):
  claude_md      global CLAUDE.md                              (personal)
  memory_glob    Claude Code memory files, MEMORY.md skipped   (personal)
  claude_mem_db  claude-mem SQLite, opened mode=ro             (personal)
                 tables read: observations (title, subtitle, facts, narrative, created_at_epoch)
                 and session_summaries (request, learned, completed, next_steps, created_at_epoch)
  data/memory.jsonl  notes saved with remember()               (personal unless saved with personal=False)
  style          relay/context/style.md writing digest         (never personal)

Audiences (the design lists "local" and "cloud"; there are three here):
  "local"             the model runs on this PC: style digest plus all matching items.
  "cloud_no_training" a cloud provider that does not train on prompts (config no_training):
                      style digest plus matching items that privacy.is_sensitive says are clean.
  "cloud"             a provider that may train on prompts: style digest plus only items he saved
                      with personal=False that are also clean. No personal item ever. Any
                      unknown audience name is treated as "cloud".

Parsed sources are cached by file mtime and size, so a repeat build only stats the files.
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path

import privacy

DATA = Path(os.environ.get("RELAY_DATA_DIR") or Path(__file__).resolve().parent / "data")
ROOT = Path(__file__).resolve().parent
HEADER = "About the user (from his saved Claude memory):"
AUDIENCES = ("local", "cloud_no_training", "cloud")

_MAX_CHUNK = 500
_MAX_LINE = 400
_DB_TIMEOUT = 0.3
_DB_OBS_LIMIT = 400
_DB_SUM_LIMIT = 100

_STOP = set("""the and for are but not you your with that this from have has had was were will would can could
 about into than then them they their his her him she its our out all any are who what when where which how why
 also just more most some such only over very per via did does doing been being too own same off""".split())


def default_sources() -> dict:
    home = Path.home()
    return {
        "claude_md": home / ".claude" / "CLAUDE.md",
        "memory_glob": str(home / ".claude" / "projects" / "*" / "memory" / "*.md"),
        "claude_mem_db": home / ".claude-mem" / "claude-mem.db",
        "style": ROOT / "context" / "style.md",
    }


def _tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if len(w) < 3 or w in _STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def _one_line(text: str, limit: int = _MAX_LINE) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    return t if len(t) <= limit else t[: limit - 3].rstrip() + "..."


def _chunks(text: str, max_len: int = _MAX_CHUNK) -> list[str]:
    """Split markdown into paragraph-sized pieces. Headings are dropped, long pieces are split."""
    out: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        lines = [ln for ln in para.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        if not lines:
            continue
        cur = ""
        for ln in lines:
            ln = ln.strip()
            if cur and len(cur) + len(ln) + 1 > max_len:
                out.append(cur)
                cur = ""
            cur = (cur + " " + ln).strip()
        if cur:
            out.append(cur)
    return out


def _sig(paths) -> tuple:
    sig = []
    for p in paths:
        try:
            st = Path(p).stat()
            sig.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((str(p), None, None))
    return tuple(sig)


class MemoryPack:
    def __init__(self, sources: dict | None = None, data_dir: Path = DATA):
        self.sources = default_sources() if sources is None else dict(sources)
        self.data_dir = Path(data_dir)
        self._cache: dict[str, tuple] = {}       # source name -> (signature, items)
        self._version = 0
        self._index_sig = None
        self._index = None
        self._sens: dict[int, bool] = {}
        self._terms_sig = None
        self._terms: list[str] = []

    # ------------------------------------------------------------------ source readers

    @property
    def _jsonl(self) -> Path:
        return self.data_dir / "memory.jsonl"

    def _read_text(self, path) -> str:
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _read_claude_md(self, path) -> list[dict]:
        ts = self._mtime(path)
        return [{"text": c, "source": "claude_md", "personal": True, "ts": ts}
                for c in _chunks(self._read_text(path))]

    def _read_memory_file(self, path) -> list[dict]:
        text = self._read_text(path)
        desc = ""
        m = re.match(r"\A---\s*\n(.*?)\n---\s*\n?", text, re.S)
        if m:
            text = text[m.end():]
            d = re.search(r"^description:\s*(.+)$", m.group(1), re.M)
            desc = d.group(1).strip() if d else ""
        chunks = _chunks(text)
        if desc and chunks:
            chunks[0] = desc + ". " + chunks[0]
        elif desc:
            chunks = [desc]
        ts = self._mtime(path)
        return [{"text": c, "source": "memory_files", "personal": True, "ts": ts} for c in chunks]

    def _read_jsonl(self) -> list[dict]:
        items = []
        for line in self._read_text(self._jsonl).splitlines():
            try:
                rec = json.loads(line)
                text = str(rec["text"]).strip()
            except (ValueError, KeyError, TypeError):
                continue
            if text:
                items.append({"text": text, "source": "remembered", "personal": bool(rec.get("personal", True)),
                              "ts": float(rec.get("ts") or 0)})
        return items

    def _read_db(self, path) -> list[dict]:
        """Read recent observations and session summaries, read-only. Never raises."""
        p = Path(path)
        if not p.is_file():
            return []
        items: list[dict] = []
        try:
            con = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=_DB_TIMEOUT)
        except sqlite3.Error:
            return []
        try:
            con.execute("PRAGMA query_only = 1")
            items += self._db_table(con, "observations", ["title", "subtitle", "narrative", "facts"],
                                    "claude_mem_observations", _DB_OBS_LIMIT, self._obs_text)
            items += self._db_table(con, "session_summaries", ["request", "learned", "completed", "next_steps"],
                                    "claude_mem_summaries", _DB_SUM_LIMIT, self._summary_text)
        except sqlite3.Error:
            pass
        finally:
            con.close()
        return items

    @staticmethod
    def _db_table(con, table, wanted, source, limit, render) -> list[dict]:
        try:
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        except sqlite3.Error:
            return []
        use = [c for c in wanted if c in cols]
        if not use:
            return []
        has_ts = "created_at_epoch" in cols
        order = "created_at_epoch" if has_ts else ("id" if "id" in cols else None)
        sql = f"SELECT {', '.join(use)}{', created_at_epoch' if has_ts else ''} FROM {table}"
        if order:
            sql += f" ORDER BY {order} DESC"
        sql += f" LIMIT {int(limit)}"
        items = []
        try:
            rows = con.execute(sql).fetchall()
        except sqlite3.Error:
            return []
        for row in rows:
            rec = dict(zip(use, row))
            text = render(rec)
            if text:
                ts = float(row[-1] or 0) if has_ts else 0.0
                if ts > 1e11:  # milliseconds
                    ts /= 1000.0
                items.append({"text": text, "source": source, "personal": True, "ts": ts})
        return items

    @staticmethod
    def _obs_text(rec: dict) -> str:
        parts = []
        if rec.get("title"):
            parts.append(str(rec["title"]).strip().rstrip(".") + ".")
        if rec.get("subtitle"):
            parts.append(str(rec["subtitle"]).strip())
        if rec.get("narrative"):
            parts.append(str(rec["narrative"]).strip())
        facts = rec.get("facts")
        if facts:
            try:
                data = json.loads(facts)
                facts = "; ".join(str(f) for f in data) if isinstance(data, list) else str(data)
            except (ValueError, TypeError):
                facts = str(facts)
            parts.append(facts)
        return re.sub(r"\s+", " ", " ".join(parts)).strip()[:900]

    @staticmethod
    def _summary_text(rec: dict) -> str:
        labels = {"request": "Request", "learned": "Learned", "completed": "Done", "next_steps": "Next"}
        parts = [f"{labels[k]}: {str(v).strip()}" for k, v in rec.items() if v and str(v).strip()]
        return re.sub(r"\s+", " ", " ".join(parts)).strip()[:900]

    @staticmethod
    def _mtime(path) -> float:
        try:
            return Path(path).stat().st_mtime
        except OSError:
            return 0.0

    # ------------------------------------------------------------------ cache and index

    def _style_text(self) -> str:
        path = self.sources.get("style")
        return self._read_text(path).strip() if path else ""

    def _memory_files(self) -> list[str]:
        pattern = self.sources.get("memory_glob")
        if not pattern:
            return []
        return sorted(f for f in glob.glob(str(pattern)) if Path(f).name.lower() != "memory.md")

    def _cached(self, name: str, paths: list, loader) -> list[dict]:
        sig = _sig(paths)
        hit = self._cache.get(name)
        if hit and hit[0] == sig:
            return hit[1]
        items = loader()
        self._cache[name] = (sig, items)
        self._version += 1
        return items

    def _items(self) -> list[dict]:
        items: list[dict] = []
        md = self.sources.get("claude_md")
        if md:
            items += self._cached("claude_md", [md], lambda: self._read_claude_md(md))
        files = self._memory_files()
        if self.sources.get("memory_glob"):
            def load_files():
                out = []
                for f in files:
                    out += self._read_memory_file(f)
                return out
            items += self._cached("memory_files", files, load_files)
        db = self.sources.get("claude_mem_db")
        if db:
            items += self._cached("claude_mem", [db, str(db) + "-wal"], lambda: self._read_db(db))
        items += self._cached("remembered", [self._jsonl], self._read_jsonl)
        return items

    def _get_index(self):
        items = self._items()
        sig = self._version
        if self._index is not None and self._index_sig == sig:
            return self._index
        postings: dict[str, list[tuple[int, int]]] = {}
        lengths = []
        for i, it in enumerate(items):
            toks = _tokens(it["text"])
            lengths.append(max(len(toks), 1))
            counts: dict[str, int] = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            for t, c in counts.items():
                postings.setdefault(t, []).append((i, c))
        avg = (sum(lengths) / len(lengths)) if lengths else 1.0
        self._index = (items, postings, lengths, avg)
        self._index_sig = sig
        self._sens = {}
        return self._index

    def _sensitive(self, idx: int, items: list[dict]) -> bool:
        path = self.data_dir / "private_terms.txt"
        sig = _sig([path])
        if sig != self._terms_sig:
            self._terms_sig = sig
            self._terms = privacy.load_terms(path)
            self._sens = {}
        if idx not in self._sens:
            self._sens[idx] = privacy.is_sensitive(items[idx]["text"], self._terms)
        return self._sens[idx]

    # ------------------------------------------------------------------ public API

    def build(self, prompt: str, audience: str = "local", budget_chars: int = 4000) -> str:
        items, postings, lengths, avg = self._get_index()
        style = self._style_text()
        out = HEADER
        if budget_chars <= len(out):
            return out[:max(budget_chars, 0)]
        if style:
            room = budget_chars - len(out) - 1
            out += "\n" + (style if len(style) <= room else style[:max(room, 0)].rstrip())

        ranked = self._rank(prompt, items, postings, lengths, avg)
        lines = []
        for idx in ranked:
            it = items[idx]
            if audience == "local":
                pass
            elif audience == "cloud_no_training":
                if self._sensitive(idx, items):
                    continue
            else:
                if it["personal"] or self._sensitive(idx, items):
                    continue
            lines.append("- " + _one_line(it["text"]))
        if lines:
            heading = "Relevant notes:"
            used = len(out)
            added = []
            for ln in lines:
                extra = len(ln) + 1 + (len(heading) + 2 if not added else 0)
                if used + extra <= budget_chars:
                    added.append(ln)
                    used += extra
            if added:
                out += "\n\n" + heading + "\n" + "\n".join(added)
        return out if (style or "Relevant notes:" in out) else ""

    def _rank(self, prompt, items, postings, lengths, avg) -> list[int]:
        n = len(items)
        if not n:
            return []
        k1, b = 1.5, 0.75
        scores: dict[int, float] = {}
        for term in set(_tokens(prompt or "")):
            plist = postings.get(term)
            if not plist:
                continue
            df = len(plist)
            idf = max(0.0, (n - df + 0.5) / (df + 0.5))
            idf = math.log(1.0 + idf)
            for i, tf in plist:
                denom = tf + k1 * (1 - b + b * lengths[i] / avg)
                scores[i] = scores.get(i, 0.0) + idf * (tf * (k1 + 1)) / denom
        return sorted(scores, key=lambda i: (-round(scores[i], 6), -items[i]["ts"], i))

    def remember(self, text: str, personal: bool = True) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.time(), "text": text, "personal": bool(personal)}
        with open(self._jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def stats(self) -> dict:
        items = self._items()
        counts = {"claude_md": 0, "memory_files": 0, "claude_mem_observations": 0,
                  "claude_mem_summaries": 0, "remembered": 0}
        for it in items:
            counts[it["source"]] = counts.get(it["source"], 0) + 1
        counts["style"] = 1 if self._style_text() else 0
        return counts
