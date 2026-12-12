"""Stub OpenAI-compatible server for the client-gateway oracle: a fixed reply,
streamed one word per chunk or not streamed. A last user message containing
SLOW streams one word every 2 s, so a turn can be cancelled mid-stream. Logs
request paths and counts only. The server itself is fake_model.py.

Run: python3 stub_llm.py PORT"""
import json
import sys
from http.server import ThreadingHTTPServer

from fake_model import fake_model_handler

REPLY = "STUB-REPLY: hello from the stub model."
MODEL = "stub-model"


def pick_reply(body):
    msgs = body.get("messages") or []
    sys.stderr.write("stub POST stream=%s msgs=%d tools=%d\n" % (
        body.get("stream"), len(msgs), len(body.get("tools") or [])))
    last_user = next((m for m in reversed(msgs) if m.get("role") == "user"), {})
    content = last_user.get("content")
    slow = "SLOW" in (content if isinstance(content, str) else json.dumps(content))
    return {"content": REPLY, "pause": 2 if slow else 0}


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    handler = fake_model_handler(pick_reply, model=MODEL,
                                 model_fields={"owned_by": "stub", "context_length": 131072, "max_model_len": 131072},
                                 log=lambda line: sys.stderr.write("stub %s\n" % line))
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
