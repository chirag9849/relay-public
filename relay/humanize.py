"""Humanize (rule 247, docs/2026-12-28-humanize-design.md): the jobs a ChatGPT tab picks up from the Relay server.

In memory only: nothing here is written to disk or logged.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from pathlib import Path

PROMPT_PATH = Path(__file__).resolve().parent / "ext" / "humanize_prompt.txt"   # the only copy of the request text
MAX_CHARS = 100_000
MAX_RESULT_CHARS = 2 * MAX_CHARS      # ChatGPT's answer may run a little longer than what it was given
MAX_JOBS = 20
TTL_SECONDS = 30 * 60
GONE_SECONDS = 60      # the helper asks every 1.5 s, on a very busy PC far less often; longer than this: it is gone
STATES = ("picked", "signin", "sent", "failed")


# Relay's own advice above an answer is no part of it (the same line as MODEL_ADVICE in ext/background.js).
_MODEL_ADVICE = re.compile(r"^[\s*_>]*(?:Relay:?\s*)?(?:Claude )?(?:Haiku|Sonnet|Opus)\b[^\n]{0,200}"
                           r"(?:model picker|would do this well)[^\n]{0,80}\n+(?=\S)")


def clean(text: str) -> str:
    return _MODEL_ADVICE.sub("", text, count=1)


def size_problem(text, limit: int = MAX_CHARS) -> int:
    """0 when the text may be kept, else the HTTP status: 400 (no text), 413 (too long)."""
    if not isinstance(text, str) or not text.strip():
        return 400
    return 413 if len(text) > limit else 0


def message(text: str) -> str:
    """What is typed into ChatGPT: the prompt file, then the text."""
    return PROMPT_PATH.read_text(encoding="utf-8") + text


class Jobs:
    def __init__(self, clock=time.time):
        self.clock = clock
        self._jobs: dict = {}               # id -> job, oldest first
        self._open = None                   # the id the helper waits for: the newest, until it closes it
        self._lock = threading.Lock()

    def _find(self, job_id):
        """The live job or None, after dropping the expired ones. Call with the lock held."""
        now = self.clock()
        for k in [k for k, j in self._jobs.items() if now - j["made"] >= TTL_SECONDS]:
            del self._jobs[k]
        return self._jobs.get(job_id) if isinstance(job_id, str) else None

    def add(self, text: str, chat: str = "") -> str:
        job_id = secrets.token_urlsafe(24)
        with self._lock:
            self._find(None)
            while len(self._jobs) >= MAX_JOBS:
                del self._jobs[next(iter(self._jobs))]
            self._jobs[job_id] = {"made": self.clock(), "text": text, "chat": chat, "state": "waiting", "result": None, "n": 0,
                                  "asked": self.clock()}
            self._open = job_id
        return job_id

    def todo(self, job_id):
        """{text, chat} still to be typed; None when unknown, expired or already sent. chat: which Claude chat, or ""."""
        with self._lock:
            job = self._find(job_id)
            return {"text": job["text"], "chat": job["chat"]} if job and job["text"] is not None else None

    def set_state(self, job_id, state: str) -> bool:
        with self._lock:
            job = self._find(job_id)
            if job is None:
                return False
            job["state"] = state
            if state == "sent":
                job["text"] = None          # ChatGPT has it: no reason to keep it
            return True

    def close(self, job_id) -> bool:
        with self._lock:
            if self._open is None or job_id != self._open:
                return False
            self._open = None
            return True

    def set_result(self, job_id, text: str) -> bool:
        with self._lock:
            job = self._find(job_id)
            if job is None or job_id != self._open or self.clock() - job["asked"] > GONE_SECONDS:       # nobody would send it to Claude
                return False
            job["result"], job["n"] = text, job["n"] + 1        # the newest wins
            return True

    def result(self, job_id):
        with self._lock:
            job = self._find(job_id)
            if job is None:
                return None
            job["asked"] = self.clock()
            return {"state": job["state"], "text": job["result"], "n": job["n"]}
