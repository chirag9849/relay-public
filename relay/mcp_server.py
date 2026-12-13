"""Relay MCP server: lets Claude hand self-contained subtasks to free models.

Claude (in the Claude desktop app's Code tab) calls the `delegate` tool, and Relay sends the
task to the free cloud tier or the local Ollama model, so the user's Claude usage is saved.
File contents passed by path are read here and go straight to the free model; they never
enter Claude's context.

Transport: MCP over stdio, newline-delimited JSON-RPC 2.0. stdout carries only protocol
messages; logs go to stderr. Python standard library only.

Register (one line):
  python "C:\\path\\to\\relay\\mcp_server.py"
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

log = logging.getLogger("relay_mcp")

SERVER_NAME = "relay"
SERVER_VERSION = "1.0.0"
SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_VERSION = "2025-06-18"

FILE_CHAR_CAP = 200_000
TOTAL_CHAR_CAP = 400_000

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

CLAUDE_TIER_MESSAGE = ("Relay's router judged this needs Claude-level work. "
                       "No free model was used; handle it yourself.")

INSTRUCTIONS = (
    "Relay saves the user's Claude usage by running each message on the right Claude model (Haiku, "
    "Sonnet or Opus). Claude chats use no free models by default, so never call "
    "`delegate` unless the user asks for a free or local model themselves. In the Chat tab call `route_advice` "
    "as the user's standing instructions say.\n"
    "When the user does ask for one: tiers are local (this PC: private, offline, weak, slow) and cloud "
    "(stronger free models; providers may use prompts; daily caps). Fit: summaries of files (pass paths "
    "in `files`), drafts, rewrites, translation, simple code. Never: work needing this chat, the user's PC, or "
    "high-stakes accuracy.\n"
    "PERMISSION RULE: when a [Relay router] note says mode free, follow it without asking. Otherwise ask "
    "the user in one short line naming the task and tier before `delegate`, and wait for a yes, unless they "
    "already said to delegate it or said \"auto-delegate\" for this session.\n"
    "Relay never sends sensitive details to a cloud model. Pass task_id from the router note to "
    "`delegate`, `record_comparison` and `feedback`. The free model cannot see this chat: put everything "
    "it needs in `prompt`; use private=true for personal data; check its output and say which tier "
    "produced it. `relay_status` shows which tiers are ready."
)

TOOLS: list[dict] = [
    {
        "name": "delegate",
        "title": "Delegate to a free model",
        "description": (
            "Send a self-contained task to a free model (free cloud tier or the local model on "
            "this PC) to save the user's Claude usage. Ask the user first in one short line "
            "naming the task and tier, unless they already said to delegate it or said "
            "\"auto-delegate\". Pass file paths in `files` so their contents go to the free "
            "model without entering this conversation; PDFs, Word, PowerPoint and Excel files are "
            "converted to text automatically. The first line of the result says "
            "which tier and model answered; check the answer before relying on it. A local "
            "call can take several minutes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "The complete task. The free model cannot see this conversation, "
                                   "so include everything it needs.",
                },
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Absolute paths of files (text, PDF, Word, PowerPoint, Excel and "
                                   "similar; converted to text automatically) whose contents Relay "
                                   "reads and appends to the prompt, so the content never enters "
                                   "Claude's context. Up to 200,000 characters per file and 400,000 "
                                   "in total.",
                },
                "tier": {
                    "type": "string",
                    "enum": ["auto", "local", "cloud"],
                    "default": "cloud",
                    "description": "cloud: stronger free models (default). local: the model on this "
                                   "PC (private, slow). auto: Relay's router picks.",
                },
                "private": {
                    "type": "boolean",
                    "description": "Force the local model; nothing leaves the PC. Use for personal "
                                   "or sensitive data.",
                },
                "think": {
                    "type": "boolean",
                    "description": "Let the local model reason before answering (slower, better).",
                },
                "system": {
                    "type": "string",
                    "description": "Optional system instructions for the free model.",
                },
                "task_id": {
                    "type": ["integer", "string"],
                    "description": "The task number from the Relay router note, so the answer feeds learning.",
                },
            },
            "required": ["prompt"],
        },
        "annotations": {
            "title": "Delegate to a free model",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "relay_status",
        "title": "Relay status",
        "description": "Show which free tiers are ready: whether the local model is ready, each "
                       "cloud provider's key and free quota used today, and blocked models.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {
            "title": "Relay status",
            "readOnlyHint": True,
            "openWorldHint": False,
        },
    },
]


# --------------------------------------------------------------------------- small helpers

class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _error(mid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _result(mid: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _text_result(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "1", "yes", "on"):
            return True
        if v in ("false", "0", "no", "off", ""):
            return False
    raise ValueError(f"expected true or false, got {value!r}")


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} bytes"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


# --------------------------------------------------------------------------- files

def read_files(paths: list) -> tuple[str, list[str]]:
    """Read the files for a delegate call.

    Returns (appendix, notes): appendix is the text to add after the prompt (empty if no file
    was readable), notes are one-line descriptions of what happened to each file.
    """
    blocks: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()
    remaining = TOTAL_CHAR_CAP
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            notes.append(f"skipped {raw!r} (not a file path)")
            continue
        path = os.path.expanduser(raw.strip().strip('"').strip())
        if not os.path.isabs(path):
            notes.append(f"skipped {path} (not an absolute path)")
            continue
        path = os.path.normpath(path)
        key = os.path.normcase(path)
        if key in seen:
            notes.append(f"skipped {path} (listed twice)")
            continue
        seen.add(key)
        if not os.path.exists(path):
            notes.append(f"skipped {path} (file not found)")
            continue
        if os.path.isdir(path):
            notes.append(f"skipped {path} (a folder, not a file)")
            continue
        if remaining <= 0:
            notes.append(f"skipped {path} (the {TOTAL_CHAR_CAP:,} character total for all files was already used)")
            continue
        limit = min(FILE_CHAR_CAP, remaining)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        import relay as relay_core  # lazy, like make_relay_factory
        text, note = relay_core.document_text(path, limit)
        if not text and note:  # skipped: binary, unreadable, converter missing, failed or timed out
            notes.append(f"skipped {path} ({note})")
            continue
        truncated = "truncated to" in note
        converted = note.startswith("converted")
        remaining -= len(text)
        if truncated:
            why = (f"the {FILE_CHAR_CAP:,} character limit per file" if limit == FILE_CHAR_CAP
                   else f"the {TOTAL_CHAR_CAP:,} character total for all files")
            how = "; converted with MarkItDown" if converted else ""
            notes.append(f"truncated {path} to its first {len(text):,} characters "
                         f"(file is {_human_size(size)}; {why}{how})")
            body = text + f"\n[Relay: the file was cut here after {len(text):,} characters.]"
        else:
            how = "; converted with MarkItDown" if converted else ""
            notes.append(f"included {path} ({len(text):,} characters{how})")
            body = text if text else "[Relay: this file is empty.]"
        blocks.append(f"===== FILE: {path} =====\n{body}\n===== END OF FILE: {path} =====")
    if not blocks:
        return "", notes
    intro = (f"The contents of {len(blocks)} file{'s' if len(blocks) != 1 else ''} follow. Each one "
             "starts with a line '===== FILE: <path> =====' and ends with '===== END OF FILE: <path> ====='.")
    return "\n\n" + intro + "\n\n" + "\n\n".join(blocks), notes


# --------------------------------------------------------------------------- tools

def tool_delegate(args: dict, relay_factory: Callable[[], Any]) -> dict:
    prompt = args.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return _text_result("delegate needs a non-empty `prompt`: the complete task for the free model.", True)
    tier = args.get("tier", "cloud")
    if tier is None:
        tier = "cloud"
    if not isinstance(tier, str) or tier.strip().lower() not in ("auto", "local", "cloud"):
        return _text_result(f"`tier` must be one of auto, local or cloud (got {tier!r}).", True)
    tier = tier.strip().lower()
    try:
        private = bool(_as_bool(args.get("private")))
        think = _as_bool(args.get("think"))
    except ValueError as e:
        return _text_result(f"Invalid argument: {e}", True)
    system = args.get("system")
    if system is not None and not isinstance(system, str):
        return _text_result("`system` must be a string.", True)
    system = system or None

    files = args.get("files") or []
    if isinstance(files, str):
        files = [files]
    if not isinstance(files, list):
        return _text_result("`files` must be a list of absolute file paths.", True)
    appendix, file_notes = read_files(files) if files else ("", [])
    full_prompt = prompt + appendix

    try:
        task_id = _task_id(args.get("task_id"))
    except ValueError as e:
        return _text_result(f"Invalid argument: {e}", True)

    try:
        relay = relay_factory()
        t0 = time.time()
        result = relay.ask(full_prompt, tier=tier, private=private, think=think, system=system)
        log.info("delegate done in %.1fs via %s/%s", time.time() - t0,
                 result.get("provider"), result.get("model"))
    except Exception as e:  # never let a tool failure crash the loop
        log.exception("delegate failed")
        lines = [f"[Relay] failed: {type(e).__name__}: {e}"]
        lines += [f"[Relay] file {n}" for n in file_notes]
        return _text_result("\n".join(lines), True)
    out = format_delegate_result(result, tier, private, file_notes, len(full_prompt), relay)
    task_id = _log_delegate(task_id, prompt, result, full_prompt, private)
    if task_id and not out.get("isError"):
        out["content"][0]["text"] = f"[Relay] task #{task_id}" + chr(10) + out["content"][0]["text"]
    return out


def _is_sensitive(text: str) -> bool:
    try:
        import privacy
        return bool(privacy.is_sensitive(text, privacy.load_terms()))
    except Exception:
        return True          # cannot tell: treat it as sensitive


def _log_delegate(task_id, prompt: str, result: dict, full_prompt: str, private: bool):
    """Tie the answer to its learning task (a new one if Claude passed none). Never fails the call.
    RELAY_FAKE (tests) never touches the real learning store."""
    if os.environ.get("RELAY_FAKE") == "1" or os.environ.get("RELAY_NO_LEARNING") == "1":
        return task_id
    try:
        learning, learn = _learn()
        if not task_id:
            task_id = learn.log_task("mcp", learning.categorize(prompt), result.get("tier"), "delegate", prompt,
                                     sensitive=private or _is_sensitive(full_prompt))
        learn.update_task(task_id, routed_to=result.get("tier"), model=result.get("model"))
    except Exception as e:
        log.warning("could not log the delegate task: %s", e)
    return task_id


def format_delegate_result(result: dict, requested_tier: str, private: bool, file_notes: list[str],
                           prompt_chars: int = 0, relay: Any = None) -> dict:
    tier_used = result.get("tier")
    if tier_used == "claude":
        return _text_result(CLAUDE_TIER_MESSAGE)
    provider, model = result.get("provider"), result.get("model")
    reason = result.get("reason") or ""
    head = f"[Relay] {tier_used or 'unknown tier'}"
    if provider or model:
        head += f" via {provider or '?'}/{model or '?'}"
    if reason:
        head += f" ({reason})"
    lines = [head]
    for fb in result.get("fallbacks") or []:
        lines.append(f"[Relay] {fb.get('from', '?')} failed, so Relay tried the next option: {fb.get('error', '')}")
    if (tier_used == "local" and not private and requested_tier != "local"
            and (result.get("fell_back_to_local") or "cloud" in reason.lower() or result.get("fallbacks"))):
        lines.append("[Relay] Note: the free cloud tier was unavailable, so this answer came from the "
                     "local fallback model (weaker and slower). Check it carefully.")
    if tier_used == "cloud" and result.get("fell_back_to_cloud"):
        lines.append("[Relay] Note: the local model was unavailable, so a free cloud model answered. "
                     "The task text left this PC; tell the user.")
    if tier_used == "local":
        cfg = getattr(relay, "cfg", None)
        max_chars = None
        if isinstance(cfg, dict):
            max_chars = (cfg.get("local") or {}).get("max_input_chars")
        if isinstance(max_chars, int) and prompt_chars > max_chars:
            lines.append(f"[Relay] Warning: the input was {prompt_chars:,} characters, more than the local "
                         f"model's comfortable limit of {max_chars:,}, so it may have seen only part of it.")
    lines += [f"[Relay] file {n}" for n in file_notes]
    text = result.get("text") or ""
    errors = [str(e) for e in (result.get("errors") or [])]
    if not text.strip():
        lines.append("[Relay] No answer was produced." + (" Errors:" if errors else ""))
        lines += [f"- {e}" for e in errors]
        lines.append("Do the task yourself or ask the user to check `relay_status`.")
        return _text_result("\n".join(lines), True)
    lines += [f"[Relay] Warning: {e}" for e in errors]
    return _text_result("\n".join(lines) + "\n\n" + text)


def format_status(st: dict) -> str:
    lines: list[str] = []
    loc = st.get("local") or {}
    model = loc.get("model", "?")
    if loc.get("running") and loc.get("model_installed"):
        lines.append(f"Local: ready ({model} via Ollama; private and offline, but slow).")
    elif loc.get("running"):
        lines.append(f"Local: NOT ready. Ollama is running but {model} is not downloaded "
                     f"(run: ollama pull {model}).")
    else:
        detail = str(loc.get("detail") or "no detail")[:200]
        lines.append(f"Local: NOT ready. Ollama is not reachable ({detail}).")
    ready = st.get("cloud_ready", 0)
    lines.append(f"Cloud options ready now: {ready}")
    for p in st.get("cloud") or []:
        name = p.get("name", "?")
        label = p.get("label") or name
        has_key = bool(p.get("has_key"))
        bits = [f"key {'yes' if has_key else 'no'}"]
        if p.get("enabled") is False:
            bits.append("disabled in config.json")
        limit = p.get("daily_limit")
        bits.append(f"used today {p.get('used_today', 0)} / {limit if limit else 'no overall limit'}")
        if p.get("blocked"):
            bits.append(f"blocked: {p['blocked']}")
        if not has_key:
            if sys.platform == "win32":
                hint = f"set user env var {p.get('key_env')}"
            else:
                import relay as relay_core  # lazy, like make_relay_factory
                hint = relay_core.key_hint(p.get("key_env", ""))
            if p.get("signup"):
                hint += f"; get a key at {p['signup']}"
            bits.append(hint)
        lines.append(f"- {label} [{name}]: " + ", ".join(bits))
        for m in p.get("models") or []:
            mlimit = m.get("daily_limit")
            row = f"    {m.get('id', '?')}: used today {m.get('used_today', 0)} / {mlimit if mlimit else 'no limit'}"
            if m.get("blocked"):
                row += f", blocked: {m['blocked']}"
            lines.append(row)
    if not ready:
        lines.append("No free cloud model can answer right now, so delegate calls will use the local model.")
    return "\n".join(lines)


def tool_relay_status(args: dict, relay_factory: Callable[[], Any]) -> dict:
    try:
        st = relay_factory().status()
        text = format_status(st)
        line = _offload_status_line()  # free offload (2 Dec 2026): one line, only when switched on
        cs = _chatsearch_line()
        return _text_result(text + ("\n" + line if line else "") + ("\n" + cs if cs else ""))
    except Exception as e:
        log.exception("relay_status failed")
        return _text_result(f"[Relay] status failed: {type(e).__name__}: {e}", True)


# --------------------------------------------------------------------------- Relay v2: learning tools

def _hook():
    hooks_dir = str(HERE / "hooks")
    if hooks_dir not in sys.path:
        sys.path.insert(0, hooks_dir)
    import route_hook
    return route_hook


def _learn():
    rh = _hook()
    import learning
    return learning, learning.Learning(rh.DATA_DIR / "learning.db", config=rh._config())


def _task_id(value) -> int | None:
    if value in (None, "", "last"):
        return None
    try:
        return int(str(value).lstrip("#"))
    except (TypeError, ValueError):
        raise ValueError(f"task_id must be a number like 42 (got {value!r})")


VERDICTS = ("free_better", "same", "claude_better", "both_bad", "not_delegable")
RATINGS = ("best", "good", "ok", "bad", "worst")


def tool_set_mode(args: dict, relay_factory) -> dict:
    mode = str(args.get("mode") or "").strip().lower()
    if mode not in ("free", "decider", "claude"):
        return _text_result("`mode` must be free, decider or claude.", True)
    session = str(args.get("session") or "").strip()
    if not session:
        return _text_result("`session` is needed (the session id from the Relay router note).", True)
    try:
        make_default = bool(_as_bool(args.get("default")))
    except ValueError as e:
        return _text_result(f"Invalid argument: {e}", True)
    rh = _hook()
    state = rh.load_state()
    sess = state.setdefault("sessions", {}).setdefault(session, {})
    sess["mode"] = mode
    sess["ts"] = time.time()
    if make_default:
        state["default_mode"] = mode
    rh.save_state(state, session=session, default=make_default)
    lines = [f"[Relay] Routing mode for this chat: {mode} ({rh.MODE_LABELS[mode]})."]
    try:
        learning, learn = _learn()
        task = _task_id(args.get("task_id")) or sess.get("last_task")
        prompt = str(args.get("prompt") or "")
        category = learning.categorize(prompt) if prompt else "unknown"
        if task:
            row = next((r for r in learn.export_rows() if r.get("id") == task), None)
            if row:
                category = row.get("category") or category
        sensitive = rh._sensitive(prompt) if prompt else []
        rec = learn.recommend(category, mode, sensitive=bool(sensitive))
        lines.append(rh.instructions(mode, task, category, rec, sensitive, learn.shadow_active(), session))
    except Exception as e:
        log.warning("set_mode: no learning instructions: %s", e)
    return _text_result("\n".join(lines))


def tool_record_comparison(args: dict, relay_factory) -> dict:
    if args.get("offload_id") not in (None, "") and _offload_active():  # free offload (2 Dec 2026)
        return _offload_verdict(args)
    verdict = str(args.get("verdict") or "").strip().lower()
    if verdict not in VERDICTS:
        return _text_result(f"`verdict` must be one of {', '.join(VERDICTS)}.", True)
    try:
        task = _task_id(args.get("task_id"))
        _, learn = _learn()
        task = task or learn.last_task()
        if not task:
            return _text_result("No task to record against; pass task_id.", True)
        learn.record_outcome(task, "claude", verdict, candidate=args.get("candidate") or None,
                             note=str(args.get("note") or "")[:500])
    except Exception as e:
        return _text_result(f"[Relay] could not record: {type(e).__name__}: {e}", True)
    return _text_result(f"[Relay] recorded Claude's verdict \"{verdict}\" for task #{task}.")


def tool_feedback(args: dict, relay_factory) -> dict:
    rating = str(args.get("rating") or "").strip().lower().replace(" ", "_")
    aliases = {"free_model": "free_better", "about_the_same": "same", "claude": "claude_better"}
    rating = aliases.get(rating, rating)
    if rating not in VERDICTS + RATINGS:
        return _text_result(f"`rating` must be one of {', '.join(RATINGS + VERDICTS[:4])}.", True)
    try:
        task = _task_id(args.get("task_id"))
        _, learn = _learn()
        task = task or learn.last_task()
        if not task:
            return _text_result("No task to rate; pass task_id.", True)
        # "[mcp]" (fable_pick.MCP_NOTE): this row came through a tool the model calls, so the Fable pick does not
        # read it as the user's own bad mark (rule 221); typed rating words are recorded by the route hook instead
        learn.record_outcome(task, "user", rating, candidate=args.get("candidate") or None,
                             note=("[mcp] " + str(args.get("note") or "")).strip()[:500])
    except Exception as e:
        return _text_result(f"[Relay] could not record: {type(e).__name__}: {e}", True)
    return _text_result(f"[Relay] recorded the user's rating \"{rating}\" for task #{task}. Thank the user in a few words at most.")


def tool_route_advice(args: dict, relay_factory) -> dict:
    """For chats without the hook and mod (the Claude desktop Chat tab): Relay's pick among Haiku, Sonnet and
    Opus for this message, with how sure it is and the effort, for Claude to show in one line (rule 47).
    The Chat tab cannot switch models by itself, so the user switches with the model picker if they want to. No free
    cloud models in Claude chats."""
    prompt = args.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return _text_result("route_advice needs `prompt`: the user's message.", True)
    session = str(args.get("session") or "chat")
    rh = _hook()
    try:
        learning, learn = _learn()
        category = learning.categorize(prompt)
        sensitive = rh._sensitive(prompt[:20000])
        nc = bool(learning.needs_context(prompt, True))
        rec, options = rh.plan_options(category, prompt, {"context": 0, "warm": {}}, nc, learn, learning,
                                       rh._config())
        task = learn.log_task("claude-chat", category, rec, "ask", prompt, session=session,
                              sensitive=bool(sensitive), shadow=False)
    except Exception as e:
        return _text_result(f"[Relay] advice unavailable ({type(e).__name__}: {e}); just answer.", True)
    import choices   # the effort word shown: xhigh is "extra", as the Claude app names it
    names = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus"}
    pct = {m: f"{round(o['conf'] * 100)}%" for m, o in options.items()}
    word = {m: choices.LABEL.get(o["effort"], o["effort"]) for m, o in options.items()}
    every = ", ".join(f"{names[m]} {pct[m]} ({word[m]} effort)" for m in ("haiku", "sonnet", "opus"))
    pick = names[rec]
    lines = [
        f"[Relay router] task #{task} | type: {category} | best fit: {pick}, {pct[rec]} sure, "
        f"{word[rec]} effort | all: {every}",
        f"- If you are a bigger model than {pick}, start your reply with one short line: \"Relay: {pick} "
        f"({word[rec]} effort) would do this well, {pct[rec]} sure. Pick it in the model picker "
        f"to save usage.\" Then answer normally. If you are {pick} or smaller, say nothing about models.",
        "- No other Relay call is needed for this message.",
    ]
    return _text_result(chr(10).join(lines))


def tool_remember(args: dict, relay_factory) -> dict:
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return _text_result("remember needs `text`: one fact or preference in a sentence.", True)
    try:
        import memory_pack
        personal = _as_bool(args.get("personal"))
        memory_pack.MemoryPack().remember(text.strip()[:2000], personal=True if personal is None else personal)
    except Exception as e:
        return _text_result(f"[Relay] could not save: {type(e).__name__}: {e}", True)
    return _text_result("[Relay] saved to the local memory; the free models will know it from now on.")


def tool_learning_report(args: dict, relay_factory) -> dict:
    try:
        _, learn = _learn()
        return _text_result(learn.report_text())
    except Exception as e:
        return _text_result(f"[Relay] report unavailable: {type(e).__name__}: {e}", True)


_TASK_ID_PROP = {"type": ["integer", "string"], "description": "The task number from the Relay router note."}

TOOLS += [
    {"name": "set_mode", "title": "Set routing mode",
     "description": "Set this chat's routing mode after asking the user: free (free models where good enough), "
                    "decider (Claude only: Haiku or Sonnet) or claude (the user's selected model). Returns how to act.",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["free", "decider", "claude"]},
         "session": {"type": "string", "description": "Session id from the Relay router note."},
         "task_id": _TASK_ID_PROP,
         "prompt": {"type": "string", "description": "The user's first message, so the advice fits it."},
         "default": {"type": "boolean", "description": "Also use this mode for all new chats."}},
         "required": ["mode", "session"]},
     "annotations": {"title": "Set routing mode", "readOnlyHint": False, "openWorldHint": False}},
    {"name": "record_comparison", "title": "Record Claude's judgement",
     "description": "Record your own judgement of a routed task: how the free or cheaper model's answer "
                    "compared with yours (free_better, same, claude_better, both_bad), or not_delegable.",
     "inputSchema": {"type": "object", "properties": {
         "task_id": _TASK_ID_PROP,
         "verdict": {"type": "string", "enum": list(VERDICTS)},
         "candidate": {"type": "string", "description": "What answered: local, cloud, haiku or sonnet."},
         "note": {"type": "string", "description": "One-line reason."}},
         "required": ["task_id", "verdict"]},
     "annotations": {"title": "Record Claude's judgement", "readOnlyHint": False, "openWorldHint": False}},
    {"name": "feedback", "title": "Record the user's rating",
     "description": "Record the user's rating of an answer (best, good, ok, bad, worst) or their pick in a side-by-side "
                    "(free_better, same, claude_better, both_bad).",
     "inputSchema": {"type": "object", "properties": {
         "task_id": _TASK_ID_PROP,
         "rating": {"type": "string"},
         "candidate": {"type": "string"},
         "note": {"type": "string"}},
         "required": ["rating"]},
     "annotations": {"title": "Record the user's rating", "readOnlyHint": False, "openWorldHint": False}},
    {"name": "route_advice", "title": "Routing advice",
     "description": "For chats without the Relay hook (Chat tab): call with the user's first message (and when the "
                    "topic changes) to get Relay's best-fit Claude model (Haiku, Sonnet or Opus) with how sure it "
                    "is and the effort to use.",
     "inputSchema": {"type": "object", "properties": {
         "prompt": {"type": "string"},
         "mode": {"type": "string", "enum": ["free", "decider", "claude"]},
         "session": {"type": "string"}},
         "required": ["prompt"]},
     "annotations": {"title": "Routing advice", "readOnlyHint": False, "openWorldHint": False}},
    {"name": "remember", "title": "Save to the local memory",
     "description": "Save a lasting fact or preference the user states, so the free models know it too "
                    "(stored on this PC only).",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"},
         "personal": {"type": "boolean", "description": "False for a general rule with no personal facts."}},
         "required": ["text"]},
     "annotations": {"title": "Save to the local memory", "readOnlyHint": False, "openWorldHint": False}},
    {"name": "learning_report", "title": "What Relay has learned",
     "description": "Show what Relay has learned so far: per task type, how often the free and cheaper models "
                    "matched Claude, and where it now routes each type.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"title": "What Relay has learned", "readOnlyHint": True, "openWorldHint": False}},
]

TOOL_HANDLERS = {"delegate": tool_delegate, "relay_status": tool_relay_status, "set_mode": tool_set_mode,
                 "record_comparison": tool_record_comparison, "feedback": tool_feedback,
                 "route_advice": tool_route_advice, "remember": tool_remember,
                 "learning_report": tool_learning_report}


# --------------------------------------------------------------------------- free offload (2 Dec 2026, offload.py)
# Everything below is inert until offload is switched on AND a provider has a key: tools/list, the instructions
# and record_comparison stay exactly as before, and a call to `offload` is refused.

def _offload():
    import offload
    return offload


def _offload_active() -> bool:
    try:
        return _offload().active()
    except Exception as e:
        log.warning("offload check failed: %s", e)
        return False


def _chatsearch_line() -> str | None:
    try:
        import chatsearch_bridge
        return chatsearch_bridge.status_line()
    except Exception:
        return None


def _offload_status_line() -> str | None:
    try:
        return _offload().status_line()
    except Exception:
        return None


def tool_offload(args: dict, relay_factory) -> dict:
    if not _offload_active():
        return _text_result("[Relay offload] off (not switched on, or no free provider key). Do the task yourself.",
                            True)
    try:
        text, is_error = _offload().tool_offload(args)
    except Exception as e:
        log.exception("offload failed")
        return _text_result(f"[Relay offload] not offloaded: Relay error ({type(e).__name__}). Do it yourself.", True)
    return _text_result(text, is_error)


def _offload_verdict(args: dict) -> dict:
    try:
        v = _offload().Offloader().record_verdict(args.get("offload_id"), args.get("verdict"))
    except ValueError as e:
        return _text_result(f"[Relay offload] {e}", True)
    except Exception as e:
        return _text_result(f"[Relay offload] could not record: {type(e).__name__}: {e}", True)
    return _text_result(f"[Relay offload] recorded \"{v}\" for offload #{str(args.get('offload_id')).lstrip('#')}.")


def _tools_list() -> list[dict]:
    if not _offload_active():
        return TOOLS
    import copy
    tools = copy.deepcopy(TOOLS)
    for t in tools:
        if t.get("name") == "record_comparison":
            props = t["inputSchema"]["properties"]
            props["verdict"]["enum"] = list(props["verdict"]["enum"]) + list(_offload().VERDICTS)
            props["offload_id"] = {"type": ["integer", "string"],
                                   "description": "For an `offload` result: its offload_id (verdict accepted, fixed "
                                                  "or rejected; task_id is then not needed)."}
            t["inputSchema"]["required"] = ["verdict"]
    return tools + [_offload().tool_spec()]


def _instructions() -> str:
    if not _offload_active():
        return INSTRUCTIONS
    off = _offload()
    text = off.mcp_instructions()
    try:
        first = off.instructions_first()
    except Exception:
        first = False
    return text + INSTRUCTIONS if first else INSTRUCTIONS + text   # push on: the offload words first



# --------------------------------------------------------------------------- JSON-RPC

def _call_tool(params: dict, relay_factory) -> dict:
    name = params.get("name")
    handler = TOOL_HANDLERS.get(name)
    if handler is None and name == "offload" and _offload_active():  # free offload: only a tool while it is on
        handler = tool_offload
    if handler is None:
        raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
    args = params.get("arguments")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return _text_result("Tool arguments must be a JSON object.", True)
    import activation
    import pause
    locked = activation.block_message() or (pause.PAUSED_TEXT + " Carry on without it." if pause.is_paused() else None)
    if locked:
        return _text_result(locked, True)
    return handler(args, relay_factory)


def handle_message(msg: Any, relay_factory: Callable[[], Any]) -> dict | list | None:
    """Handle one parsed JSON-RPC message. Returns the response, or None for notifications."""
    if isinstance(msg, list):  # JSON-RPC batch (older protocol versions)
        if not msg:
            return _error(None, INVALID_REQUEST, "Invalid Request: empty batch")
        out = [r for r in (handle_message(m, relay_factory) for m in msg) if r is not None]
        return out or None
    if not isinstance(msg, dict):
        return _error(None, INVALID_REQUEST, "Invalid Request: expected a JSON object")
    has_id = "id" in msg
    mid = msg.get("id")
    method = msg.get("method")
    if method is None:
        if "result" in msg or "error" in msg:
            return None  # a response from the client; we never send requests, so ignore it
        return _error(mid, INVALID_REQUEST, "Invalid Request: no method")
    if not isinstance(method, str):
        return _error(mid, INVALID_REQUEST, "Invalid Request: method must be a string") if has_id else None
    if not has_id:
        return None  # notification: notifications/initialized, cancelled, anything else
    params = msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _error(mid, INVALID_PARAMS, "Invalid params: expected an object")
    try:
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in SUPPORTED_VERSIONS else DEFAULT_VERSION
            return _result(mid, {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": _instructions(),
            })
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": _tools_list()})
        if method == "tools/call":
            return _result(mid, _call_tool(params, relay_factory))
        return _error(mid, METHOD_NOT_FOUND, f"Method not found: {method}")
    except RpcError as e:
        return _error(mid, e.code, e.message)
    except Exception as e:
        log.exception("request %r failed", method)
        return _error(mid, INTERNAL_ERROR, f"Internal error: {type(e).__name__}: {e}")


def handle_line(line: str | bytes, relay_factory: Callable[[], Any]) -> dict | list | None:
    """Parse one line from stdin and handle it. Malformed JSON gives error -32700 with id null."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    line = line.strip().lstrip("﻿").strip()  # some Windows tools prefix a BOM
    if not line:
        return None
    try:
        msg = json.loads(line)
    except (json.JSONDecodeError, ValueError) as e:
        return _error(None, PARSE_ERROR, f"Parse error: {e}")
    return handle_message(msg, relay_factory)


# --------------------------------------------------------------------------- relay factories

class DemoRelay:
    """Stand-in for relay.Relay used by --fake / RELAY_FAKE=1 (tests). No network, no files."""

    cfg = {"local": {"max_input_chars": 45000}}

    def __init__(self, delay: float = 0.0):
        self.delay = delay

    def ask(self, prompt, tier="auto", private=False, think=None, system=None, history=None):
        if self.delay:
            time.sleep(self.delay)
        used = "local" if private or tier == "local" else "cloud"
        provider, model = ("ollama", "fake-local") if used == "local" else ("fakecloud", "fake-model:free")
        first = prompt.splitlines()[0] if prompt else ""
        return {"text": f"FAKE ANSWER: received {len(prompt)} characters. First line: {first[:80]}",
                "tier": used, "provider": provider, "model": model,
                "reason": "you picked this tier" if not private else "private mode: nothing leaves this PC",
                "handoff": None, "errors": [], "fallbacks": []}

    def status(self):
        return {"local": {"running": True, "model_installed": True, "model": "fake-local"},
                "cloud": [{"name": "fakecloud", "label": "Fake cloud", "has_key": True, "key_env": "FAKE_KEY",
                           "signup": None, "enabled": True, "used_today": 1, "daily_limit": 50, "blocked": None,
                           "models": [{"id": "fake-model:free", "used_today": 1, "daily_limit": None,
                                       "blocked": None}]}],
                "cloud_ready": 1, "today": []}


def make_relay_factory(fake: bool = False) -> Callable[[], Any]:
    if fake:
        delay = float(os.environ.get("RELAY_FAKE_DELAY", "0") or 0)
        demo = DemoRelay(delay)
        return lambda: demo
    lock = threading.Lock()
    cache: dict = {}

    def factory():
        with lock:
            if "relay" not in cache:
                import relay as relay_core  # imported lazily so a broken core never kills the server
                cache["relay"] = relay_core.Relay()
            return cache["relay"]

    return factory


# --------------------------------------------------------------------------- stdio loop

class StdioServer:
    def __init__(self, relay_factory, out, progress_seconds: float = 20.0):
        self.factory = relay_factory
        self.out = out
        self.progress_seconds = progress_seconds
        self.write_lock = threading.Lock()
        self.cancelled: set = set()
        self.workers: list[threading.Thread] = []

    def send(self, obj) -> None:
        data = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
        with self.write_lock:
            try:
                self.out.write(data + "\n")
                self.out.flush()
            except (OSError, ValueError) as e:
                log.error("cannot write to stdout: %s", e)

    def _run_call(self, msg: dict) -> None:
        mid = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        token = meta.get("progressToken")
        box: dict = {}
        done = threading.Event()

        def work():
            try:
                box["resp"] = handle_message(msg, self.factory)
            except Exception as e:  # handle_message already catches; this is a last guard
                box["resp"] = _error(mid, INTERNAL_ERROR, f"Internal error: {e}")
            finally:
                done.set()

        if token is None:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()
            n, t0 = 0, time.time()
            while not done.wait(self.progress_seconds):
                if mid in self.cancelled:
                    break
                n += 1
                self.send({"jsonrpc": "2.0", "method": "notifications/progress",
                           "params": {"progressToken": token, "progress": n,
                                      "message": f"Relay is still working ({int(time.time() - t0)} s)"}})
            done.wait()
        if mid in self.cancelled:
            self.cancelled.discard(mid)
            return
        if box.get("resp") is not None:
            self.send(box["resp"])

    def serve(self, inp) -> None:
        log.info("relay MCP server started")
        while True:
            raw = inp.readline()
            if not raw:
                break
            try:
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
                line = line.strip().lstrip("﻿").strip()  # some Windows tools prefix a BOM
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except (json.JSONDecodeError, ValueError) as e:
                    self.send(_error(None, PARSE_ERROR, f"Parse error: {e}"))
                    continue
                if isinstance(msg, dict) and msg.get("method") == "notifications/cancelled":
                    rid = (msg.get("params") or {}).get("requestId") if isinstance(msg.get("params"), dict) else None
                    if rid is not None:
                        self.cancelled.add(rid)
                    continue
                if isinstance(msg, dict) and msg.get("method") == "tools/call" and "id" in msg:
                    # Tool calls can take minutes (local model), so run them off the read loop
                    # and keep answering ping and other requests meanwhile.
                    t = threading.Thread(target=self._run_call, args=(msg,), daemon=True)
                    self.workers = [w for w in self.workers if w.is_alive()] + [t]
                    t.start()
                    continue
                resp = handle_message(msg, self.factory)
                if resp is not None:
                    self.send(resp)
            except Exception:
                log.exception("unexpected error in the read loop")
        for w in self.workers:
            w.join(timeout=5)
        log.info("stdin closed, relay MCP server stopping")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    fake = "--fake" in argv or os.environ.get("RELAY_FAKE") == "1"
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="[relay-mcp] %(asctime)s %(levelname)s %(message)s")
    out = sys.stdout
    try:
        out.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    sys.stdout = sys.stderr  # any stray print() goes to stderr, never into the protocol stream
    try:
        progress = float(os.environ.get("RELAY_PROGRESS_SECONDS", "20") or 20)
    except ValueError:
        progress = 20.0
    server = StdioServer(make_relay_factory(fake), out, progress_seconds=max(progress, 0.05))
    try:
        server.serve(sys.stdin.buffer)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
