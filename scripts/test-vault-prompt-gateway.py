#!/usr/bin/env python3
"""The stack's vault prompts reach a gateway client's chat (Boundary CR 0050).

Host part: ``prompt_refusal`` names the check that refused (``no_slot``, ``no_user_can_answer``,
``no_callback``). With --image (or when Docker and the pinned Hermes image are present and
--host-only is not given), a client drives ``prompt.submit`` through the dashboard socket's
dispatcher (``tui_gateway.server``), a fake model calls ``browser_vault`` ``create_login`` and
``capture_secret``, and the client must receive ``vault.create_login`` and
``vault.capture_secret``. The page is faked: the browser is not what this checks. A refused call
logs one line naming the check, with no identifier, origin or value.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "hermes"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import Checks  # noqa: E402

import hermes_image  # noqa: E402
import vault_prompt_slot as slot  # noqa: E402

checks = Checks()


def test_prompt_refusal() -> None:
    def cb(*a, **k):
        return ""

    def old_style():  # before v0.23.2 can_prompt_here took no argument and looked at the unlock prompt
        return False

    def new_style(prompt=None):
        return prompt is not None

    nobody, someone = (lambda: True), (lambda: False)
    checks.expect(slot.prompt_refusal(new_style, None, someone) == "no_slot", "no slot")
    checks.expect(slot.prompt_refusal(new_style, None, nobody) == "no_slot", "no slot wins")
    checks.expect(slot.prompt_refusal(new_style, cb, nobody) == "no_user_can_answer", "unattended")
    checks.expect(slot.prompt_refusal(old_style, cb, someone) == "no_callback", "no callback")
    checks.expect(slot.prompt_refusal(new_style, cb, someone) == "", "can ask")


IMAGE_DRIVER = r'''
import json, logging, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

home = "/tmp/hermes-home"
PORT = 18768
os.environ["HERMES_HOME"] = home
os.makedirs(home, exist_ok=True)
for _ in range(2):
    out = run_patches(("patch-vault-create-login.py", "patch-vault-capture-secret.py"))
src = open("/opt/hermes/tui_gateway/agent_callbacks.py").read()
assert src.count("# assistant-stack: vault prompt slots (sidecar)") == 1, "one sidecar install block"

report = os.fdopen(os.dup(1), "w")  # the gateway import points sys.stdout at stderr


def say(*a):
    print(*a, file=report, flush=True)


SECRET = "sk-test-" + "Q7f3" * 8
CALLS = [
    ("create_login", {"action": "create_login", "identifier": "new@example.com"}),
    ("capture_secret", {"action": "capture_secret", "name": "PRACTICE_API_KEY", "destination": "viewer"}),
]
turns, results = [], []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self._json({"object": "list", "data": [{"id": "fake-model", "object": "model"}]})

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if body.get("tools"):
            turns.append(body)
            tool_msgs = [m for m in body.get("messages", []) if m.get("role") == "tool"]
            if tool_msgs:
                results.append(str(tool_msgs[-1].get("content")))
            _, args = CALLS[current["call"]]
            if tool_msgs and tool_msgs[-1].get("tool_call_id") == current["id"]:
                reply = {"content": "DONE"}
            else:
                reply = {"tool_calls": [{"id": current["id"], "type": "function", "function": {
                    "name": "browser_vault", "arguments": json.dumps(args)}}]}
        else:
            reply = {"content": "Title"}
        message = {"role": "assistant", "content": reply.get("content")}
        if reply.get("tool_calls"):
            message["tool_calls"] = reply["tool_calls"]
        finish = "tool_calls" if reply.get("tool_calls") else "stop"
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not body.get("stream"):
            self._json({"id": "c", "object": "chat.completion", "created": 0, "model": "fake-model",
                        "choices": [{"index": 0, "message": message, "finish_reason": finish}], "usage": usage})
            return
        delta = dict(message)
        if reply.get("tool_calls"):
            delta["tool_calls"] = [dict(c, index=i) for i, c in enumerate(reply["tool_calls"])]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in ({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}], "usage": usage}):
            chunk.update({"id": "c", "object": "chat.completion.chunk", "model": "fake-model", "created": 0})
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


current = {"call": 0, "id": "call_0"}
srv = ThreadingHTTPServer(("127.0.0.1", PORT), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
open(home + "/config.yaml", "w").write(f"""model:
  default: fake-model
  provider: custom
  base_url: http://127.0.0.1:{PORT}/v1
  api_key: local-llm
""")

sys.path.insert(0, "/opt/hermes")
from tui_gateway import server, server_requests  # noqa: E402
sys.stdout = sys.stderr

# A sign-up page and a page showing a key, without Chromium.
import tools.browser_vault_tool as vt  # noqa: E402
import tools.vault_capture_secret as vcs  # noqa: E402
import tools.vault_create_login as vcl  # noqa: E402
ORIGIN = "https://practice.example.com"
vt._focus_bound_origin = lambda *a, **k: None
vt._current_page_origin = lambda tid: ORIGIN
vcl._inspect = lambda v, tid: (None, [{"autocomplete": "new-password"}])
vcl._write = lambda v, tid, origin, pw: ({"filled": 1}, [{}])
vcs._scan = lambda v, tid, selector: (None, [{"value": SECRET, "where": "main"}])

records = []


class Capture(logging.Handler):
    def emit(self, record):
        records.append(record.getMessage())


for name in ("tools.vault_create_login", "tools.vault_capture_secret", "tools.vault_prompt_slot"):
    logging.getLogger(name).addHandler(Capture())
    logging.getLogger(name).setLevel(logging.INFO)

# The client: answers every vault request and records what it was asked.
asked = []
ANSWERS = {"vault.create_login": '{"generate": true}', "vault.capture_secret": "approve"}


def client_answers(method, sid, params, timeout=None, **kw):
    asked.append((method, sid, dict(params)))
    return {"value": ANSWERS.get(method, "")}


server_requests.send = client_answers

sid = server.handle_request({"id": 1, "method": "session.create", "params": {}})["result"]["session_id"]


def run_turn(index):
    current.update(call=index, id=f"call_{index}")
    start = len(turns)
    resp = server.handle_request({"id": 2, "method": "prompt.submit", "params": {"session_id": sid, "text": "go"}})
    assert resp.get("result", {}).get("status") == "streaming", resp
    deadline = time.time() + 60
    while time.time() < deadline:
        if len(turns) >= start + 2 and not (server._sessions.get(sid) or {}).get("running"):
            time.sleep(0.3)
            return results[-1]
        time.sleep(0.1)
    raise AssertionError(f"turn {index} did not finish")


created = run_turn(0)
assert [a[0] for a in asked] == ["vault.create_login"], asked
assert asked[0][1] == sid and asked[0][2]["identifier"] == "new@example.com", asked
assert asked[0][2]["origin"] == ORIGIN, asked
assert '"success": true' in created and "prompt_unavailable" not in created, created
say("create_login reached the client")

captured = run_turn(1)
assert [a[0] for a in asked] == ["vault.create_login", "vault.capture_secret"], asked
assert asked[1][2]["destination"] == "viewer" and asked[1][2]["capture_id"], asked
assert '"success": true' in captured and SECRET not in captured, captured
say("capture_secret reached the client")
assert not [r for r in records if "prompt_unavailable" in r], records

# R2: a refusal logs which check refused. Outside a turn no slot is installed.
from tools.vault_prompt_slot import install, reset  # noqa: E402
before = len(records)
out = json.loads(vcl.browser_vault_create_login(identifier="new@example.com", task_id="t"))
assert out["error_type"] == "prompt_unavailable", out
line = records[before:]
assert len(line) == 1 and "check=no_slot" in line[0] and "create_login" in line[0], line

# An api_server session has a slot but nobody to answer it.
from gateway.session_context import set_session_vars, clear_session_vars  # noqa: E402
tokens = install(lambda method, params, timeout: "")
ctx = set_session_vars(platform="api_server", session_id="api-1")
try:
    before = len(records)
    out = json.loads(vcs.browser_vault_capture_secret(name="PRACTICE_API_KEY", destination="viewer", task_id="t"))
    assert out["error_type"] == "prompt_unavailable", out
finally:
    clear_session_vars(ctx)
    reset(tokens)
line = records[before:]
assert len(line) == 1, line
assert "check=no_user_can_answer" in line[0] and "platform=api_server" in line[0] and "session=api-1" in line[0], line
for text in records:
    assert "new@example.com" not in text and ORIGIN not in text and SECRET not in text, text
say("refusals logged by check")
say("image ok")
report.flush()
os._exit(0)
'''


def main() -> None:
    test_prompt_refusal()
    checks.finish("ok")
    hermes_image.maybe_run(hermes_image.PATCH_PRELUDE + IMAGE_DRIVER)


if __name__ == "__main__":
    main()
