"""A scripted OpenAI-compatible model for tests that run Hermes against it.

Host scripts import this module (stub_llm.py). Image drivers get its source as
hermes_image.FAKE_MODEL_PRELUDE, pasted ahead of the driver, so it stays stdlib
only and has no ``from __future__`` line.

``serve_fake_model(port, pick_reply)`` answers on 127.0.0.1:``port`` from a
daemon thread. ``GET .../models`` lists one model; ``POST .../chat/completions``
calls ``pick_reply(body)`` with the request body and answers with what it
returns, as one chat.completion or, when the request asks to stream, as SSE
chunks. ``pick_reply`` returns ``{"content": str | None, "tool_calls": [...]}``;
with a ``"pause"`` key the content streams one word per chunk, that many seconds
apart, instead of in one chunk. Any other path answers 404.

``model_config(port, extra="")`` is a Hermes config.yaml that points the
default model at it, with ``extra`` YAML appended.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAKE_MODEL = "fake-model"
FAKE_USAGE = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}


def model_config(port, extra=""):
    return ("model:\n"
            f"  default: {FAKE_MODEL}\n"
            "  provider: custom\n"
            f"  base_url: http://127.0.0.1:{port}/v1\n"
            "  api_key: local-llm\n" + extra)


def fake_model_handler(pick_reply, model=FAKE_MODEL, model_fields=None, log=None):
    """The request handler class. ``model_fields`` adds keys to the /models entry;
    ``log`` gets each request line (the default logs nothing)."""

    class FakeModelHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            if log is not None:
                log(fmt % args)

        def _json(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.path.rstrip("/").endswith("/models"):
                return self._json(404, {"error": {"message": "not found"}})
            entry = {"id": model, "object": "model", **(model_fields or {})}
            self._json(200, {"object": "list", "data": [entry]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if not self.path.rstrip("/").endswith("/chat/completions"):
                return self._json(404, {"error": {"message": "not found"}})
            reply = pick_reply(body)
            message = {"role": "assistant", "content": reply.get("content")}
            calls = reply.get("tool_calls")
            if calls:
                message["tool_calls"] = calls
            finish = "tool_calls" if calls else "stop"
            base = {"id": "c1", "created": 0, "model": model}
            if not body.get("stream"):
                return self._json(200, {**base, "object": "chat.completion", "usage": FAKE_USAGE,
                                        "choices": [{"index": 0, "message": message, "finish_reason": finish}]})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def chunk(delta, finish_reason=None, **extra):
                obj = {**base, "object": "chat.completion.chunk", **extra,
                       "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
                self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
                self.wfile.flush()

            if "pause" in reply:
                chunk({"role": "assistant", "content": ""})
                for word in (message["content"] or "").split(" "):
                    time.sleep(reply["pause"])
                    chunk({"content": word + " "})
            else:
                delta = dict(message)
                if calls:
                    delta["tool_calls"] = [dict(call, index=i) for i, call in enumerate(calls)]
                chunk(delta)
            chunk({}, finish, usage=FAKE_USAGE)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    return FakeModelHandler


def serve_fake_model(port, pick_reply, **handler_args):
    """Serve ``pick_reply`` on 127.0.0.1:``port`` from a daemon thread; returns the server."""
    srv = ThreadingHTTPServer(("127.0.0.1", port), fake_model_handler(pick_reply, **handler_args))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
