"""A scriptable fake OpenAI-compatible server for Phase 3 black-box tests.

Runs in-process on a background thread (stdlib http.server, no network beyond
127.0.0.1). Serves POST {base}/chat/completions (plain JSON or `stream: true`
SSE chunks) and GET {base}/models. Every request is recorded so tests can
assert on exactly what the backend sent to the "provider".

Script it per test with `fake.script(reply, reply, ..., then=reply)` (a queue,
then a default) or `fake.script_fn(fn)` where fn(Call) -> Reply.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class Reply:
    status: int = 200
    content: str | None = ""
    finish_reason: str = "stop"
    reasoning: str | None = None
    error_body: dict | None = None
    delay: float = 0.0


@dataclass
class Call:
    path: str
    headers: dict
    raw: str
    body: dict = field(default_factory=dict)
    at: float = 0.0

    @property
    def messages(self) -> list[dict]:
        return list(self.body.get("messages") or [])

    def texts(self) -> list[tuple[str, str]]:
        """(role, text) for every message, with list-of-parts content flattened."""
        out = []
        for m in self.messages:
            c = m.get("content")
            if isinstance(c, list):
                c = "\n".join(p.get("text", "") for p in c if isinstance(p, dict))
            out.append((m.get("role", ""), c or ""))
        return out


# ---------- reply constructors ----------


def answer_json(sql, explanation="Answers the question.", chart_spec=None) -> str:
    return json.dumps({"sql": sql, "explanation": explanation, "chart_spec": chart_spec})


def answer(sql, explanation="Answers the question.", chart_spec=None, wrap="plain") -> Reply:
    body = answer_json(sql, explanation, chart_spec)
    if wrap == "think":
        return Reply(content=f"<think>\nLet me think {{not json}} about it.\n</think>\n{body}")
    if wrap == "reasoning":
        return Reply(content=body, reasoning="Thinking about the schema {not json}.")
    if wrap == "fence":
        return Reply(content=f"Here you go:\n```json\n{body}\n```\n")
    return Reply(content=body)


def raw(content: str, finish_reason: str = "stop") -> Reply:
    return Reply(content=content, finish_reason=finish_reason)


def truncated() -> Reply:
    return Reply(content='{"sql": "SELECT', finish_reason="length")


def filtered() -> Reply:
    return Reply(content="", finish_reason="content_filter")


def empty() -> Reply:
    return Reply(content="")


def http_error(status: int, message: str = "fake provider error") -> Reply:
    kind = {401: "invalid_api_key", 402: "insufficient_quota", 429: "rate_limit_exceeded"}
    return Reply(
        status=status,
        error_body={"error": {"message": message, "type": kind.get(status, "server_error")}},
    )


def slow(seconds: float, then: Reply | None = None) -> Reply:
    r = then or answer("SELECT 1 AS one")
    return Reply(r.status, r.content, r.finish_reason, r.reasoning, r.error_body, seconds)


DEFAULT = answer("SELECT 1 AS one", "Returns one.")


# ---------- server ----------


class FakeLLM:
    def __init__(self, name: str, port: int = 0):
        self.name = name
        self.calls: list[Call] = []
        self.other: list[Call] = []  # requests to any other path
        self.failed = False  # a non-200 or slow reply was served since reset()
        self._lock = threading.Lock()
        self._queue: list[Reply] = []
        self._then: Reply = DEFAULT
        self._fn: Callable[[Call], Reply] | None = None
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
            self.port = s.getsockname()[1]
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), _handler(self))
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def reset(self):
        with self._lock:
            self.calls.clear()
            self.other.clear()
            self.failed = False
            self._queue, self._then, self._fn = [], DEFAULT, None

    def script(self, *replies: Reply, then: Reply | None = None):
        """Serve `replies` in order, then `then` (default: repeat the last one)."""
        with self._lock:
            self._fn = None
            self._queue = list(replies)
            self._then = then or (replies[-1] if replies else DEFAULT)

    def script_fn(self, fn: Callable[[Call], Reply]):
        with self._lock:
            self._fn = fn

    def _next(self, call: Call) -> Reply:
        with self._lock:
            self.calls.append(call)
            if self._fn is not None:
                r = self._fn(call)
            elif self._queue:
                r = self._queue.pop(0)
            else:
                r = self._then
            if r.status != 200 or r.delay:
                self.failed = True
            return r

    def bodies_text(self) -> str:
        return "\n".join(c.raw for c in self.calls + self.other)


def _completion(model: str, r: Reply) -> dict:
    msg = {"role": "assistant", "content": r.content}
    if r.reasoning is not None:
        msg["reasoning_content"] = r.reasoning
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": msg, "finish_reason": r.finish_reason}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


def _chunks(model: str, r: Reply) -> list[dict]:
    base = {"id": "chatcmpl-fake", "object": "chat.completion.chunk",
            "created": int(time.time()), "model": model}
    out = []
    if r.reasoning is not None:
        out.append({**base, "choices": [{"index": 0, "delta": {
            "role": "assistant", "reasoning_content": r.reasoning}, "finish_reason": None}]})
    text = r.content or ""
    pieces = [text[i:i + 40] for i in range(0, len(text), 40)] or [""]
    for p in pieces:
        out.append({**base, "choices": [{"index": 0, "delta": {"content": p},
                                          "finish_reason": None}]})
    out.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": r.finish_reason}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})
    return out


def _handler(fake: FakeLLM):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep test output quiet
            pass

        def _send(self, status: int, payload: dict | None, ctype="application/json"):
            data = json.dumps(payload or {}).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _record(self) -> Call:
            n = int(self.headers.get("Content-Length") or 0)
            raw_body = self.rfile.read(n).decode("utf-8", errors="replace") if n else ""
            try:
                body = json.loads(raw_body) if raw_body else {}
            except ValueError:
                body = {}
            return Call(self.path, {k.lower(): v for k, v in self.headers.items()},
                        raw_body, body if isinstance(body, dict) else {}, time.time())

        def do_GET(self):
            call = self._record()
            fake.other.append(call)
            if self.path.rstrip("/").endswith("/models"):
                self._send(200, {"object": "list", "data": [
                    {"id": "fake-model", "object": "model", "owned_by": fake.name}]})
            else:
                self._send(404, {"error": {"message": "not found"}})

        def do_POST(self):
            call = self._record()
            if not self.path.rstrip("/").endswith("/chat/completions"):
                fake.other.append(call)
                self._send(404, {"error": {"message": "not found"}})
                return
            r = fake._next(call)
            try:
                if r.delay:
                    time.sleep(r.delay)
                if r.status != 200:
                    self._send(r.status, r.error_body or {"error": {"message": "error"}})
                    return
                model = str(call.body.get("model") or "unknown")
                if call.body.get("stream"):
                    data = b"".join(
                        b"data: " + json.dumps(c).encode() + b"\n\n" for c in _chunks(model, r)
                    ) + b"data: [DONE]\n\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self._send(200, _completion(model, r))
            except (BrokenPipeError, ConnectionError, OSError):
                pass  # the backend gave up on us (timeouts); that is fine

    return Handler
