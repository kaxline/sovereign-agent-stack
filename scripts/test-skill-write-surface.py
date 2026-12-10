#!/usr/bin/env python3
"""No skill_manage where nobody can review a staged skill write (Boundary CR 0055 R3).

In the pinned Hermes image, patch-skill-write-surface.py is applied twice (idempotent). A fake
model records the tool names each request offers. On one profile, in one process per gate
setting:

- gate on (``skills.write_approval: true``): a cron fire through the gateway's
  ``session_cron.execute`` is offered no ``skill_manage`` but still ``skills_list`` and
  ``skill_view``; an interactive turn through the dashboard dispatcher (``prompt.submit``) is
  offered ``skill_manage``.
- gate off: the cron fire is offered ``skill_manage`` too.

Needs the pinned Hermes image (skips without it, unless --image).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402

PHASE = r'''
import asyncio, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

home, port, gate = sys.argv[1], int(sys.argv[2]), sys.argv[3]
os.environ["HERMES_HOME"] = home
os.makedirs(home, exist_ok=True)
open(home + "/config.yaml", "w").write(f"""model:
  default: fake-model
  provider: custom
  base_url: http://127.0.0.1:{port}/v1
  api_key: local-llm
skills:
  write_approval: {gate}
""")
report = os.fdopen(os.dup(1), "w")  # the gateway import points sys.stdout at stderr
offered = []  # tool names per model request that carried tools


class Model(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._json({"object": "list", "data": [{"id": "fake-model", "object": "model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if body.get("tools"):
            offered.append(sorted(t.get("function", {}).get("name", "") for t in body["tools"]))
        message = {"role": "assistant", "content": "OK"}
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not body.get("stream"):
            self._json({"id": "c", "object": "chat.completion", "created": 0, "model": "fake-model",
                        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}], "usage": usage})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in ({"choices": [{"index": 0, "delta": message, "finish_reason": None}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}):
            chunk.update({"id": "c", "object": "chat.completion.chunk", "model": "fake-model", "created": 0})
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


srv = ThreadingHTTPServer(("127.0.0.1", port), Model)
threading.Thread(target=srv.serve_forever, daemon=True).start()

sys.path.insert(0, "/opt/hermes")
from tui_gateway import server  # noqa: E402
from gateway import session_cron  # noqa: E402
from gateway.session_contract import SessionRef  # noqa: E402
from persistence.authority.vocabulary import CRON_PRINCIPAL_ID  # noqa: E402
from hermes_state_registry import acquire  # noqa: E402
import persistence_assembly as pa  # noqa: E402
sys.stdout = sys.stderr

db = acquire(Path(home) / "state.db")
authority = SimpleNamespace(db=db, sessions={}, pending_results={}, profile_id="default",
                            persistence=pa.open_persistence(pa.profile_scope(home=Path(home))))
job = {"id": "digest1", "name": "Morning digest", "prompt": "Summarise.", "schedule_display": "every 1d"}
sid = "cron_digest1_fire1"
db.create_session(sid, source="cron")
authority.sessions[sid] = SimpleNamespace(source=SimpleNamespace(user_id=CRON_PRINCIPAL_ID))
policy = SimpleNamespace(source="cron", request_json=json.dumps(
    {"cron_job": job, "extra_prompt": None, "request_id": "cron:digest1:exec1"}))
row = {"payload": {"text": ""}, "request_id": "cron:digest1:exec1", "principal_id": CRON_PRINCIPAL_ID,
       "admission_id": "adm1", "owner_epoch": 1, "generation": 1}
out = asyncio.run(session_cron.execute(authority, SessionRef("default", sid), row, policy))
assert offered, f"the cron fire reached no model: {out!r}"
cron_tools = offered[-1]

chat = None
if gate == "true":
    n = len(offered)
    csid = server.handle_request({"id": 1, "method": "session.create", "params": {}})["result"]["session_id"]
    resp = server.handle_request({"id": 2, "method": "prompt.submit", "params": {"session_id": csid, "text": "hi"}})
    assert resp.get("result", {}).get("status") == "streaming", resp
    deadline = time.time() + 90
    while time.time() < deadline and (len(offered) == n or (server._sessions.get(csid) or {}).get("running")):
        time.sleep(0.1)
    assert len(offered) > n, "the chat turn reached no model"
    chat = offered[n]
print(json.dumps({"gate": gate, "cron": cron_tools, "chat": chat}), file=report, flush=True)
report.flush()
os._exit(0)
'''

IMAGE_DRIVER = r'''
import json, os, subprocess, sys

if PATCH:
    outs = [run_patches(("patch-skill-write-surface.py",))["patch-skill-write-surface.py"] for _ in range(2)]
    assert "patched" in outs[0], outs[0]
    assert "already applied" in outs[1], outs[1]
open("/tmp/phase.py", "w").write(PHASE)


def phase(home, port, gate):
    out = subprocess.run([sys.executable, "/tmp/phase.py", home, str(port), gate], capture_output=True,
                         text=True, timeout=300, env=dict(os.environ, HERMES_HOME=home))
    lines = [ln for ln in out.stdout.splitlines() if ln.startswith('{"gate"')]
    if out.returncode != 0 or not lines:
        raise SystemExit(f"FAIL gate {gate} exited {out.returncode}:\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}")
    r = json.loads(lines[-1])
    print(json.dumps({"gate": gate, "cron_has_skill_manage": "skill_manage" in r["cron"],
                      "chat_has_skill_manage": r["chat"] and "skill_manage" in r["chat"]}), flush=True)
    return r


on = phase("/tmp/home-on", 18775, "true")
assert "skill_manage" not in on["cron"], "gate on: the cron fire is offered skill_manage"
assert {"skills_list", "skill_view"} <= set(on["cron"]), f"gate on: cron lost the read tools: {on['cron']}"
assert "skill_manage" in on["chat"], f"gate on: the interactive turn lost skill_manage: {on['chat']}"
off = phase("/tmp/home-off", 18776, "false")
assert "skill_manage" in off["cron"], f"gate off: the cron fire lost skill_manage: {off['cron']}"
print("image ok")
'''


def driver(patch: bool = True) -> str:
    return hermes_image.PATCH_PRELUDE + f"PATCH = {patch!r}\nPHASE = {PHASE!r}\n" + IMAGE_DRIVER


def main() -> None:
    hermes_image.maybe_run(driver(patch="--no-patch" not in sys.argv))


if __name__ == "__main__":
    main()
