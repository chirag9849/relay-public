"""PreToolUse hook (matcher "Agent"): keeps helper agents off Opus unless he or the brief asks for it.

1. Fork helpers and agent types whose definition pins a model (~/.claude/agents/<type>.md with a `model:` line, the
   built-in Explore, web-fetch, claude-code-guide, statusline-setup) are left alone.
2. If his own latest typed message names a model for helpers (opus, sonnet, haiku), nothing is changed.
3. No model, or "inherit": the helper gets "sonnet".
4. Explicit "opus": only changed to "sonnet" when level.read() says the brief is specified, level 1 or 2 and not
   risky. A brief that starts with "OPUS NEEDED:" always keeps Opus. level.py missing or any error: left alone.
5. The one-week Haiku-first test (haiku_helpers.py, config haiku_helpers.enabled, 4 Dec 2026): a helper that step 3
   or 4 would give Sonnet goes to Haiku when its brief is clear and carries its own check; "RELAY CHECK <id>:" and
   "SONNET REDO <id>:" helpers always run on Sonnet. No API call.

6. Free offload push (offload.push, owner's own copy only, 13 Dec 2026; config offload.helper_redirect, default
   true): a helper whose whole brief is one fitting pure-compute task (a summary, translation, conversion, rewrite,
   extraction, test data, docstring, regex or error explanation, with its data in the brief) that passes Relay's
   privacy gate is stopped once with a deny that tells Claude to send the brief to `offload` instead. A brief whose
   first line starts "RELAY KEEP:" always runs as a helper. Logged as event "redirect" in data/offload_log.jsonl.

7. Lean helpers (13 Dec 2026, owner: "the orchestrator gives a little more information, and the helper agent just does
   the job without much reading"; config helpers.lean and helpers.lean_explore, default true): after steps 1 to 6,
   lean() adds one footer line to the brief (work from the brief's facts, open only the files it names, stop once
   answered), and a read-only search brief for a general helper (find, locate, list, read and report; no edit, build,
   run, review, debug or analysis words) becomes the built-in Explore type with the model decided above, so the helper
   starts without the project notes (CLAUDE.md files) Claude Code gives other helpers. A brief whose first line starts
   "FULL HELPER:" is left as written. Logged as "lean": "explore" | "footer".

The output has updatedInput (the complete input) and no permissionDecision, so his permission prompts are not
skipped; only step 6 denies, and only to send the work to `offload`. Fails open: any error prints nothing and exits 0. Standard library only, well under 3 s.
Config switch: config.json helpers.model_hook (default true), read on every run. helpers.rewrite false (24 Dec 2026):
the hook never changes a call (steps 3 to 5 and 7 are off), only step 6 may stop one. Claude Code's auto mode refuses
a call that a hook changed after it was reviewed.
Log: data/helper_model.jsonl (RELAY_DATA_DIR honoured), counts only: time, type, from, to, reason. No prompt text.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


RELAY_DIR = Path(__file__).resolve().parent.parent
BUILTIN_PINNED = {"explore", "web-fetch", "claude-code-guide", "statusline-setup"}
TAIL_BYTES = 600_000
# The app puts its own note in front of some typed messages; what follows it was typed.
APP_NOTES_RE = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.S)
MODEL_WORD = re.compile(r"\b(opus|sonnet|haiku)\b", re.I)
NOT_TYPED = ("<system-reminder", "<command-", "<local-command", "<task-notification", "<user-prompt-submit-hook",
             "[Relay router]", "Caveat:", "[SYSTEM NOTIFICATION", "Stop hook feedback", "[Request", "<ide_", "<cross-session",
             "This session is being")
OPUS_NEEDED = re.compile(r"^\s*OPUS NEEDED:", re.I)
# Judging, grading, security, design work and test arms stay on the model asked for (checked on 67 real Opus briefs, 29 Nov).
KEEP = re.compile(r"\b(?:opus|judg\w*|grad(?:e|es|ing|er)|labels?|labell?ing|scor(?:e|es|ing)|reviews?|reviewing|audit\w*|"
                  r"benchmark\w*|design\w*|architect\w*|security|test set|blind)\b", re.I)
NOTE = ("Relay changed this helper from Opus to Sonnet because its brief is specified and low risk. If it truly "
        "needs Opus, start the brief's first line with \"OPUS NEEDED: <reason>\" and send it again.")


def _config() -> dict:
    try:
        if str(RELAY_DIR) not in sys.path:
            sys.path.insert(0, str(RELAY_DIR))
        import config_file                       # config.json with config.local.json over it, as the server reads it
        return config_file.load(RELAY_DIR, strict=False)
    except Exception:
        return {}


def enabled(cfg: dict) -> bool:
    h = cfg.get("helpers")
    if isinstance(h, dict) and "model_hook" in h:
        return bool(h["model_hook"])
    return True


def rewrites(cfg: dict) -> bool:
    """helpers.rewrite (default true). False: no updatedInput, so auto mode does not refuse the call."""
    h = cfg.get("helpers")
    return not (isinstance(h, dict) and h.get("rewrite") is False)


def _agent_dirs(event: dict) -> list[Path]:
    dirs = [Path(os.path.expanduser("~")) / ".claude" / "agents"]
    cwd = event.get("cwd")
    if cwd:
        dirs.append(Path(str(cwd)) / ".claude" / "agents")
    return dirs


def pinned(subagent_type: str, event: dict) -> bool:
    t = (subagent_type or "").strip()
    low = t.lower()
    if low == "fork" or low in BUILTIN_PINNED or ":" in low:   # a plugin agent: its definition is not read, so left alone
        return True
    if not t or not re.fullmatch(r"[\w.\-]+", t):
        return False
    for d in _agent_dirs(event):
        f = d / (t + ".md")
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        head = text.split("---")[1] if text.lstrip().startswith("---") and text.count("---") >= 2 else text[:2000]
        if re.search(r"^\s*model\s*:\s*\S+", head, re.M):
            return True
    return False


def _text_of(content) -> str | None:
    """The typed text of a user message, or None when it is a tool result or has no text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                return None
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(str(b.get("text") or ""))
        return "\n".join(parts) if parts else None
    return None


def last_typed_message(transcript_path, count: int = 10) -> str:
    """His latest typed messages (the last 10, so "use opus for this" still holds some messages later): not a tool
    result, an injected reminder or a command wrapper."""
    found = []
    try:
        p = Path(str(transcript_path))
        with p.open("rb") as f:
            size = p.stat().st_size
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return ""
    for line in reversed(lines):
        if '"user"' not in line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("type") != "user" or rec.get("isMeta") or rec.get("isSidechain") or rec.get("isCompactSummary"):
            continue
        text = _text_of((rec.get("message") or {}).get("content"))
        if text is None:
            continue
        text = APP_NOTES_RE.sub("", text).strip()
        if not text or text.startswith(NOT_TYPED):
            continue
        found.append(text)
        if len(found) == count:
            break
    return chr(10).join(found)


def owner_named_model(transcript_path) -> bool:
    return bool(MODEL_WORD.search(last_typed_message(transcript_path)))


def _level(prompt: str, cfg: dict):
    try:
        sys.path.insert(0, str(RELAY_DIR))
        import level  # lazy: the hook works without it
        return level.read(prompt, None, cfg)
    except Exception:
        return None


def _haiku_mod():
    if str(RELAY_DIR) not in sys.path:
        sys.path.insert(0, str(RELAY_DIR))
    import haiku_helpers
    return haiku_helpers


def _haiku_first(ti: dict, label: str, model_from: str, cfg: dict):
    """The one-week Haiku-first test (haiku_helpers.py, config haiku_helpers.enabled): a helper that would go to
    Sonnet and has a clear brief with its own check goes to Haiku, and the main chat is told to have Sonnet check it.
    None when it is off, not eligible, or anything fails (then the helper goes to Sonnet as before)."""
    if KEEP.search(str(ti.get("description") or "")) or KEEP.search(str(ti.get("prompt") or "")[:600]):
        return None                         # judging, grading, review: never Haiku (rule 137)
    try:
        res = _haiku_mod().start_haiku(ti, label, model_from, cfg)
    except Exception:
        return None
    if not res:
        return None
    new, text = res
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new, "additionalContext": text},
           "systemMessage": "Relay: this helper runs on Haiku (one-week test); a Sonnet helper checks it before use."}
    return out, {"type": label, "from": model_from, "to": "haiku", "reason": "haiku_first_test"}


def _haiku_tag(ti: dict, label: str, cfg: dict):
    """A "RELAY CHECK <id>:" or "SONNET REDO <id>:" helper of that test always runs on Sonnet (rule 137: Haiku never
    decides what is good or bad). None when the test is off or the brief has no tag."""
    try:
        hh = _haiku_mod()
        if not hh.settings(cfg).get("enabled"):
            return None
        tag = hh.tag_of(str(ti.get("prompt") or ""))
        if not tag:
            return None
        was = str(ti.get("model") or "inherit")
        new = hh.force_sonnet(ti, label)
        if tag[0] == "redo":
            hh.maybe_stop(cfg)
    except Exception:
        return None
    rec = {"type": label, "from": was, "to": "sonnet", "reason": "haiku_test_" + tag[0]}
    if was.lower() == "sonnet":
        return None, rec
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new}}, rec


RELAY_KEEP = re.compile(r"^\s*(?:RELAY KEEP:|RELAY CHECK\b|SONNET REDO\b)", re.I)   # kept, and the Haiku test's tags
REDIRECT_KINDS = ("summarize", "translate", "convert", "rewrite", "extract", "test_data", "docstring", "regex",
                  "explain_error")
REDIRECT_MIN_DATA = 80          # characters of data after the instruction: a brief with no data is not compute
REDIRECT_TEXT = (
    "Relay offload push (the owner wants free models to do as much of the work as they can): this helper's brief is "
    "one self-contained {kind} task that passed Relay's privacy gate, so do not start a helper for it. Call relay "
    "`offload` (mcp__relay__offload) with the brief as `task` (a short impersonal instruction, then the data), with a "
    "`check` if you can, then review the draft and call record_comparison. If offload answers \"not offloaded\" or "
    "the draft is poor, start this helper again with \"RELAY KEEP:\" as the first line of its brief.")


def _push_may_be_on(cfg: dict) -> bool:
    """Cheap check before offload.py is imported (most helper calls never need it): offload.push is true and
    helper_redirect is not false in this config, and offload is switched on there or `relay offload on|off` was used.
    offload.push_on and offload.active then decide."""
    o = (cfg or {}).get("offload") or {}
    if not isinstance(o, dict) or o.get("push") is not True or o.get("helper_redirect") is False:
        return False
    if o.get("enabled") is True:
        return True
    return (Path(os.environ.get("RELAY_DATA_DIR") or (RELAY_DIR / "data")) / "offload.json").is_file()


def _offload_mod():
    if str(RELAY_DIR) not in sys.path:
        sys.path.insert(0, str(RELAY_DIR))
    import offload
    return offload


def offload_redirect(ti: dict, cfg: dict):
    """(hook output, log record) that sends a fitting helper brief to `offload`, or None. Only with offload.push on
    (the owner's own copy), offload active (on, not paused, a provider key) and offload.helper_redirect not false.
    The brief must not start "RELAY KEEP:", must not be judging or review work, must be one of REDIRECT_KINDS with a
    data block, and must pass offload.gate under the privacy setting in use (which fails closed). Never raises; any
    doubt is None, and the helper runs as before."""
    try:
        prompt = str(ti.get("prompt") or "")
        if not prompt.strip() or RELAY_KEEP.match(prompt):
            return None
        if KEEP.search(str(ti.get("description") or "")) or KEEP.search(prompt[:600]):
            return None
        if not _push_may_be_on(cfg):
            return None
        off = _offload_mod()
        s = off.settings(cfg)
        if s.get("helper_redirect") is False or not off.push_on(s):
            return None
        kind = off.task_kind(prompt)
        if kind not in REDIRECT_KINDS:
            return None
        import offload_gate
        _, data = offload_gate.split_task(prompt)
        if len(data.strip()) < REDIRECT_MIN_DATA:
            return None
        ok, _ = off.gate(prompt, "", privacy=s.get("privacy"), max_chars=int(s.get("max_task_chars") or 0))
        if not ok:
            return None
        if not off.active(cfg):
            return None
    except Exception:
        return None
    off.log_event("redirect", kind=kind)
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                  "permissionDecisionReason": REDIRECT_TEXT.format(kind=kind.replace("_", " "))},
           "systemMessage": "Relay: this helper's task goes to a free model first (offload push)."}
    return out, {"type": str(ti.get("subagent_type") or "general-purpose"), "from": str(ti.get("model") or "inherit"),
                 "to": "offload", "reason": "offload_push"}


FULL_HELPER = re.compile(r"^\s*FULL HELPER:", re.I)
LEAN_MARK = "[Relay lean helper]"
LEAN_FOOTER = ("\n\n" + LEAN_MARK + " Work from the facts in this brief and do not look again for what it already "
               "states. Open only the files it names, or the fewest needed. Stop as soon as the task is done and report "
               "what was asked, no more.")
NO_FOOTER_TYPES = BUILTIN_PINNED - {"explore"}     # web pages, the guide and the status line read no project files
EXPLORE_FROM = {"", "general-purpose"}
EXPLORE_MODELS = {"sonnet", "opus", "haiku"}        # Explore pins its own model: switch only with one named here
READ_WORDS = re.compile(r"\b(?:find|finds|locate|search|grep|look\s+(?:up|for|at|through|in)|list|where|which|read|"
                        r"check\s+(?:whether|if|that|which)|report|count|show)\b", re.I)
NEGATED = re.compile(r"\b(?:do not|don'?t|never|without|nothing|not|no)\b[^.\n;:]{0,60}", re.I)
ACT_WORDS = re.compile(
    r"\b(?:edit\w*|writ(?:e|es|ing)|wrote|creat\w*|add(?:s|ed|ing)?|chang\w*|modif\w*|fix\w*|implement\w*|build\w*|"
    r"commit\w*|push\w*|delet\w*|remov\w*|renam\w*|install\w*|run|runs|running|execut\w*|tested|testing|"
    r"test\s+(?:it|that|whether|if|the)|refactor\w*|updat\w*|patch\w*|deploy\w*|generat\w*|draft\w*|compos\w*|"
    r"apply|applies|merg\w*|mov(?:e|es|ing)|replac\w*|insert\w*|send\w*|post|posts|posting|publish\w*|download\w*|"
    r"fetch\w*|brows\w*|web|url|https?|plan\w*|propos\w*|suggest\w*|recommend\w*|compar\w*|evaluat\w*|assess\w*|"
    r"analy[sz]\w*|explain\w*|summar\w*|why|cause\w*|debug\w*|diagnos\w*|reason\w*|decid\w*|verif\w*)\b", re.I)


def lean_settings(cfg: dict) -> tuple[bool, bool]:
    """(footer on, Explore switch on). helpers.lean false turns both off; helpers.lean_explore false only the switch."""
    h = (cfg or {}).get("helpers")
    h = h if isinstance(h, dict) else {}
    on = h.get("lean") is not False
    return on, on and h.get("lean_explore") is not False


def read_only_search(prompt: str, description: str = "") -> bool:
    """A brief that only finds, reads and reports: a search word near the start, and no word that edits, runs,
    reviews, reasons or fetches anywhere (a negated one, "do not edit", does not count). Doubt is False."""
    text = (description + "\n" + prompt).strip()
    if not text or not READ_WORDS.search(text[:600]) or KEEP.search(text):
        return False
    return not ACT_WORDS.search(NEGATED.sub(" ", text))


def lean(event: dict, cfg: dict, out, rec):
    """Step 7 on what decide() returned: the footer and the Explore switch. Never raises; on any doubt the result
    of decide() is returned unchanged."""
    try:
        if event.get("tool_name") != "Agent" or not isinstance(event.get("tool_input"), dict):
            return out, rec
        footer_on, explore_on = lean_settings(cfg)
        if not footer_on:
            return out, rec
        spec = (out or {}).get("hookSpecificOutput") or {}
        if spec.get("permissionDecision"):
            return out, rec                          # an offload redirect: the helper does not start
        ti = spec.get("updatedInput") if isinstance(spec.get("updatedInput"), dict) else event["tool_input"]
        prompt = str(ti.get("prompt") or "")
        stype = str(ti.get("subagent_type") or "")
        low = stype.strip().lower()
        if not prompt.strip() or FULL_HELPER.match(prompt) or LEAN_MARK in prompt:
            return out, rec
        if low in NO_FOOTER_TYPES or ":" in low:
            return out, rec
        new = dict(ti)
        what = "footer"
        model = str(new.get("model") or "").strip().lower()
        if (explore_on and low in EXPLORE_FROM and model in EXPLORE_MODELS
                and read_only_search(prompt, str(ti.get("description") or ""))):
            new["subagent_type"] = "Explore"
            what = "explore"
        new["prompt"] = prompt + LEAN_FOOTER
        if out is None:
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new}}
        else:
            out = {**out, "hookSpecificOutput": {**spec, "updatedInput": new}}
        m = str(ti.get("model") or "inherit")
        rec = {**(rec or {"type": stype or "general-purpose", "from": m, "to": m, "reason": "lean"}), "lean": what}
        return out, rec
    except Exception:
        return out, rec


def decide(event: dict, cfg: dict) -> tuple[dict | None, dict | None]:
    """(hook output or None, log record or None)."""
    if event.get("tool_name") != "Agent":
        return None, None
    ti = event.get("tool_input")
    if not isinstance(ti, dict):
        return None, None
    stype = str(ti.get("subagent_type") or "")
    if pinned(stype, event):
        return None, None
    redirect = offload_redirect(ti, cfg)
    if redirect:
        return redirect
    if not rewrites(cfg):
        return None, None
    tagged = _haiku_tag(ti, stype or "general-purpose", cfg)
    if tagged is not None:
        return tagged
    model = str(ti.get("model") or "").strip()
    low = model.lower()
    if low and low != "inherit" and "opus" not in low:
        return None, None  # sonnet, haiku or anything else he or Claude chose
    if owner_named_model(event.get("transcript_path")):
        return None, {"type": stype or "general-purpose", "from": model or "inherit", "to": model or "inherit",
                      "reason": "owner_named_model"}
    label = stype or "general-purpose"
    if not low or low == "inherit":
        haiku = _haiku_first(ti, label, model or "inherit", cfg)
        if haiku:
            return haiku
        new = dict(ti)
        new["model"] = "sonnet"
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new}}
        return out, {"type": label, "from": model or "inherit", "to": "sonnet", "reason": "no_model"}
    prompt = str(ti.get("prompt") or "")
    if OPUS_NEEDED.match(prompt):
        return None, {"type": label, "from": model, "to": model, "reason": "opus_needed"}
    if KEEP.search(str(ti.get("description") or "")) or KEEP.search(prompt[:600]):
        return None, {"type": label, "from": model, "to": model, "reason": "kind_keeps_opus"}
    lv = _level(prompt, cfg)
    if not (isinstance(lv, dict) and lv.get("specified") is True and lv.get("risky") is False
            and isinstance(lv.get("level"), int) and lv["level"] <= 2):
        return None, {"type": label, "from": model, "to": model, "reason": "level_keeps_opus"}
    haiku = _haiku_first(ti, label, model, cfg)
    if haiku:
        return haiku
    new = dict(ti)
    new["model"] = "sonnet"
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new, "additionalContext": NOTE},
           "systemMessage": NOTE}
    return out, {"type": label, "from": model, "to": "sonnet", "reason": "specified_low_level"}


def log(rec: dict) -> None:
    try:
        d = Path(os.environ.get("RELAY_DATA_DIR") or (RELAY_DIR / "data"))
        d.mkdir(parents=True, exist_ok=True)
        row = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), **rec}
        with (d / "helper_model.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except Exception:
        pass


def main() -> None:
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")  # not the console's code page: the prompt goes back
        cfg = _config()
        if not enabled(cfg):
            return
        import pause
        if pause.is_paused():
            return
        out, rec = decide(event, cfg)
        if rewrites(cfg):
            out, rec = lean(event, cfg, out, rec)
        if rec:
            log(rec)
        if out:
            print(json.dumps(out))
    except Exception:
        pass


if __name__ == "__main__":
    main()
