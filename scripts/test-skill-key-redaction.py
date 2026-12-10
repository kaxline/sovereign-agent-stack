#!/usr/bin/env python3
"""A skill key saved through the secret prompt stays out of tool output (Boundary CR 0057).

In the pinned Hermes image, patch-skill-key-redaction.py is applied twice (idempotent). Then a
client drives ``prompt.submit`` through the dashboard socket's dispatcher (``tui_gateway.server``)
with a fake model, in two processes on one Hermes home:

- capture: the model loads a skill whose ``required_environment_variables`` names a variable that
  isn't set, the client answers the ``secret`` request with a key that has no vendor prefix, and
  the model runs ``echo`` on the variable in the terminal. The tool result must not hold the key.
- direct: a new process (the gateway after a restart) loads the key from the profile ``.env``,
  and the model prints the variable without loading the skill first.
- restart: another new process; the model loads the skill again, with no prompt this time, and
  prints the variable.

No tool result that prints the variable may hold the key.

The key is synthetic. Needs the pinned Hermes image (skips without it, unless --image).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402

PHASE = r'''
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

phase = sys.argv[1]
home = "/tmp/hermes-home"
PORT = 18771
os.environ["HERMES_HOME"] = home
KEY = "q7Lm2Xv9Rt4Bn8Kc3Wy6Hp1D"  # 24 characters, no vendor prefix
VAR = "BOUNDARY_CONTRACT_KEY"
report = os.fdopen(os.dup(1), "w")  # the gateway import points sys.stdout at stderr

PRINT = ("terminal", {"command": f"echo KEYIS:${VAR}"})
# "direct": after a restart the variable is in the terminal's environment before any skill is loaded.
CALLS = [PRINT] if phase == "direct" else [("skill_view", {"name": "contract-skill"}), PRINT]
results = []
state = {"turn_start": 0}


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
            msgs = body.get("messages", [])
            tool_msgs = [m for m in msgs[state["turn_start"]:] if m.get("role") == "tool"]
            if tool_msgs:
                results.append(str(tool_msgs[-1].get("content")))
            step = len(tool_msgs)
            if step < len(CALLS):
                name, args = CALLS[step]
                reply = {"tool_calls": [{"id": f"call_{phase}_{step}", "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(args)}}]}
            else:
                reply = {"content": "DONE"}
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


srv = ThreadingHTTPServer(("127.0.0.1", PORT), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()

sys.path.insert(0, "/opt/hermes")
from tui_gateway import server, server_requests  # noqa: E402
sys.stdout = sys.stderr

asked = []


def client_answers(method, sid, params, timeout=None, **kw):
    asked.append(method)
    return {"value": KEY if method == "secret" else ""}


server_requests.send = client_answers

sid = server.handle_request({"id": 1, "method": "session.create", "params": {}})["result"]["session_id"]
resp = server.handle_request({"id": 2, "method": "prompt.submit", "params": {"session_id": sid, "text": "go"}})
assert resp.get("result", {}).get("status") == "streaming", resp
deadline = time.time() + 90
while time.time() < deadline:
    if len(results) >= len(CALLS) and not (server._sessions.get(sid) or {}).get("running"):
        break
    time.sleep(0.1)
else:
    raise AssertionError(f"{phase}: turn did not finish; results={results!r}")
time.sleep(0.3)

skill_result, terminal_result = (None, results[0]) if phase == "direct" else (results[0], results[1])
print(json.dumps({"phase": phase, "asked": asked,
                  "skill_ok": skill_result is None or '"setup_needed": false' in skill_result,
                  "printed": "KEYIS:" in terminal_result,
                  "leaked": KEY in terminal_result}), file=report, flush=True)
report.flush()
os._exit(0)
'''

IMAGE_DRIVER = r'''
import json, os, subprocess, sys

home = "/tmp/hermes-home"
os.makedirs(home + "/skills/contract-skill", exist_ok=True)
open(home + "/config.yaml", "w").write("""model:
  default: fake-model
  provider: custom
  base_url: http://127.0.0.1:18771/v1
  api_key: local-llm
terminal:
  backend: local
""")
open(home + "/skills/contract-skill/SKILL.md", "w").write("""---
name: contract-skill
description: Calls a synthetic contract service.
required_environment_variables:
  - name: BOUNDARY_CONTRACT_KEY
    prompt: Contract service key
---
Use $BOUNDARY_CONTRACT_KEY to call the contract service.
""")
if PATCH:
    outs = [run_patches(("patch-skill-key-redaction.py",))["patch-skill-key-redaction.py"] for _ in range(2)]
    assert "patched" in outs[0], outs[0]
    assert "already applied" in outs[1], outs[1]
open("/tmp/phase.py", "w").write(PHASE)
for phase in ("capture", "direct", "restart"):
    out = subprocess.run([sys.executable, "/tmp/phase.py", phase], capture_output=True, text=True, timeout=180,
                         env=dict(os.environ, HERMES_HOME=home))
    lines = [ln for ln in out.stdout.splitlines() if ln.startswith("{")]
    if out.returncode != 0 or not lines:
        raise SystemExit(f"FAIL {phase} exited {out.returncode}:\n{out.stdout}\n{out.stderr[-4000:]}")
    r = json.loads(lines[-1])
    print(json.dumps(r), flush=True)
    want_asked = ["secret"] if phase == "capture" else []
    assert r["asked"] == want_asked, r
    assert r["skill_ok"], f"{phase}: the skill is not ready: {r}"
    assert r["printed"], f"{phase}: the terminal call did not run: {r}"
    assert not r["leaked"], f"{phase}: the key is in the terminal tool result"
print("image ok")
'''


def driver(patch: bool = True) -> str:
    return (hermes_image.PATCH_PRELUDE + f"PATCH = {patch!r}\nPHASE = {PHASE!r}\n" + IMAGE_DRIVER)


def main() -> None:
    hermes_image.maybe_run(driver())


if __name__ == "__main__":
    main()
