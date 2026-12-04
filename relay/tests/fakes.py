"""Fake HTTP server for Relay tests.

One ThreadingHTTPServer on 127.0.0.1, port 0, emulates both Ollama and any number of
OpenAI-compatible providers. Each provider lives under its own path prefix:

  http://127.0.0.1:PORT/ollama/api/tags          Ollama model list
  http://127.0.0.1:PORT/ollama/api/chat          Ollama streaming chat (NDJSON)
  http://127.0.0.1:PORT/<name>/chat/completions  OpenAI-compatible streaming chat (SSE)
  http://127.0.0.1:PORT/<name>/models            OpenAI-compatible model list

Responses are scripted per (route, endpoint) and optionally per model id. Every request
is recorded (method, path, lower-cased headers, parsed JSON body).
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --------------------------------------------------------------------------- response builders


def json_resp(obj, status: int = 200, headers: dict | None = None) -> dict:
    return {"kind": "raw", "status": status, "ctype": "application/json",
            "body": json.dumps(obj, ensure_ascii=False).encode("utf-8"), "headers": headers or {}}


def http_error(status: int, body="", headers: dict | None = None) -> dict:
    """A plain HTTP error with a JSON or text body."""
    if isinstance(body, (dict, list)):
        body = json.dumps(body, ensure_ascii=False)
    return {"kind": "raw", "status": status, "ctype": "application/json",
            "body": str(body).encode("utf-8"), "headers": headers or {}}


def close_now() -> dict:
    """Close the connection without sending any response (server looks down)."""
    return {"kind": "close"}


def hang(seconds: float) -> dict:
    """Send nothing for a while, then close (client should time out first)."""
    return {"kind": "hang", "seconds": seconds}


def stream(lines: list[str], *, status: int = 200, ctype: str = "text/event-stream", newline: str = "\n",
           end: str = "ok", split: int | None = None, stall: float = 0.0) -> dict:
    """A chunked streaming body.

    end: "ok"    finish the chunked body properly
         "drop"  stop mid-stream and close the socket (no terminating chunk)
         "stall" after the lines, wait `stall` seconds, then drop
    split: if set, send the bytes in pieces of this many bytes (splits UTF-8 characters).
    """
    return {"kind": "stream", "status": status, "ctype": ctype, "lines": lines, "newline": newline,
            "end": end, "split": split, "stall": stall}


def sse(chunks: list[str], *, usage: dict | None = None, comments: bool = False, crlf: bool = False,
        done: bool = True, error=None, end: str = "ok", split: int | None = None, stall: float = 0.0) -> dict:
    """OpenAI-compatible SSE stream: one data event per chunk, optional usage chunk, [DONE]."""
    lines: list[str] = []
    if comments:
        lines += [": keep-alive", ""]
    for i, c in enumerate(chunks):
        obj = {"id": "chatcmpl-fake", "object": "chat.completion.chunk",
               "choices": [{"index": 0, "delta": {"role": "assistant", "content": c}, "finish_reason": None}]}
        lines += ["data: " + json.dumps(obj, ensure_ascii=False), ""]
        if comments and i == 0:
            lines += [": OPENROUTER PROCESSING", ""]
    if error is not None:
        lines += ["data: " + json.dumps({"error": error}, ensure_ascii=False), ""]
    if usage is not None:
        lines += ["data: " + json.dumps({"id": "chatcmpl-fake", "choices": [], "usage": usage}), ""]
    if done:
        lines += ["data: [DONE]", ""]
    return stream(lines, newline="\r\n" if crlf else "\n", end=end, split=split, stall=stall)


def ndjson(chunks: list[str], *, prompt_eval_count: int = 11, eval_count: int = 7, done: bool = True,
           error=None, end: str = "ok", crlf: bool = False, split: int | None = None) -> dict:
    """Ollama /api/chat stream: one JSON object per line, then a done line with token counts."""
    lines = [json.dumps({"model": "fake", "message": {"role": "assistant", "content": c}, "done": False},
                        ensure_ascii=False) for c in chunks]
    if error is not None:
        lines.append(json.dumps({"error": error}, ensure_ascii=False))
    if done:
        lines.append(json.dumps({"model": "fake", "message": {"role": "assistant", "content": ""}, "done": True,
                                 "done_reason": "stop", "prompt_eval_count": prompt_eval_count,
                                 "eval_count": eval_count}))
    return stream(lines, ctype="application/x-ndjson", newline="\r\n" if crlf else "\n", end=end, split=split)


# --------------------------------------------------------------------------- server


def _parse(path: str) -> tuple[str, str]:
    """'/ollama/api/chat' -> ('ollama', 'chat'); '/gemini/chat/completions' -> ('gemini', 'chat')."""
    parts = [p for p in path.split("?")[0].split("/") if p]
    if not parts:
        return "", ""
    route, rest = parts[0], "/".join(parts[1:])
    endpoint = {"api/chat": "chat", "api/tags": "tags", "chat/completions": "chat", "models": "models"}.get(rest, rest)
    return route, endpoint


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output clean
        pass

    def do_GET(self):
        self._handle(None)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = {"_raw": raw}
        self._handle(body)

    def _handle(self, body):
        fake: FakeServer = self.server.fake  # type: ignore[attr-defined]
        route, endpoint = _parse(self.path)
        rec = {"method": self.command, "path": self.path, "route": route, "endpoint": endpoint,
               "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
        fake._record(rec)
        model = body.get("model") if isinstance(body, dict) else None
        self._send(fake._pick(route, endpoint, model))

    # ---------------- writers

    def _send(self, r: dict):
        kind = r["kind"]
        self.close_connection = True
        if kind == "close":
            return
        if kind == "hang":
            self.server.fake.stop_event.wait(r["seconds"])  # type: ignore[attr-defined]
            return
        if kind == "raw":
            self.send_response(r["status"])
            self.send_header("Content-Type", r["ctype"])
            for k, v in r["headers"].items():
                self.send_header(k, str(v))
            self.send_header("Content-Length", str(len(r["body"])))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(r["body"])
            self.wfile.flush()
            return
        # streaming
        self.send_response(r["status"])
        self.send_header("Content-Type", r["ctype"])
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        payload_pieces = [(line + r["newline"]).encode("utf-8") for line in r["lines"]]
        if r["split"]:
            blob = b"".join(payload_pieces)
            n = r["split"]
            payload_pieces = [blob[i:i + n] for i in range(0, len(blob), n)]
        try:
            for piece in payload_pieces:
                if piece:
                    self.wfile.write(b"%X\r\n" % len(piece) + piece + b"\r\n")
                    self.wfile.flush()
            if r["end"] == "ok":
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            elif r["end"] == "stall":
                self.server.fake.stop_event.wait(r["stall"])  # type: ignore[attr-defined]
            # "drop": just return; the server closes the socket with no terminating chunk
        except (ConnectionError, OSError):
            pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False


class FakeServer:
    def __init__(self):
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self.httpd: _Server | None = None
        self.thread: threading.Thread | None = None
        self.base = ""
        self.reset()

    # ---------------- lifecycle

    def start(self) -> "FakeServer":
        self.httpd = _Server(("127.0.0.1", 0), _Handler)
        self.httpd.fake = self  # type: ignore[attr-defined]
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stop_event.set()
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
        if self.thread:
            self.thread.join(5)

    def reset(self):
        with self._lock:
            self.requests: list[dict] = []
            self.queues: dict[tuple, list[dict]] = {}
            self.defaults: dict[tuple, dict] = {}
            self.models: dict[str, list[str]] = {}
            self.tags = {"models": [{"name": "qwen3.8:27b"}]}

    # ---------------- scripting

    def on(self, route: str, endpoint: str, *responses: dict, model: str | None = None):
        """Queue responses (used once each, in order) for route/endpoint, optionally only for one model."""
        with self._lock:
            self.queues.setdefault((route, endpoint, model), []).extend(responses)

    def default(self, route: str, endpoint: str, response: dict):
        with self._lock:
            self.defaults[(route, endpoint)] = response

    def _pick(self, route: str, endpoint: str, model) -> dict:
        with self._lock:
            for key in ((route, endpoint, model), (route, endpoint, None)):
                q = self.queues.get(key)
                if q:
                    return q.pop(0)
            if (route, endpoint) in self.defaults:
                return self.defaults[(route, endpoint)]
            if route == "ollama" and endpoint == "tags":
                return json_resp(self.tags)
            if route == "ollama" and endpoint == "api/ps":
                return json_resp(self.tags)  # by default the model counts as loaded
            if route == "ollama" and endpoint == "api/version":
                return json_resp({"version": "0.0.0-fake"})  # by default Ollama is running
            if route == "ollama" and endpoint == "chat":
                return ndjson(["local ", "answer"])
            if endpoint == "chat":
                return sse([f"{route} ", "answer"])
            if endpoint == "models":
                return json_resp({"object": "list", "data": [{"id": i, "object": "model"}
                                                             for i in self.models.get(route, [])]})
            return http_error(404, {"error": "no such fake endpoint"})

    def _record(self, rec: dict):
        with self._lock:
            self.requests.append(rec)

    # ---------------- inspection

    def chat_requests(self, route: str | None = None) -> list[dict]:
        with self._lock:
            return [r for r in self.requests if r["endpoint"] == "chat" and (route is None or r["route"] == route)]

    def calls(self) -> list[tuple[str, str]]:
        """(route, model) for every chat request, in order."""
        return [(r["route"], (r["body"] or {}).get("model")) for r in self.chat_requests()]
