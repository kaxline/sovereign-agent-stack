#!/usr/bin/env python3
"""The prompt names the session's working directory on the ssh backend (Boundary CR 0056 R1).

A throwaway hermes-worker (built from compose/hermes/worker) runs sshd on a private Docker
network. In the pinned Hermes image, patch-remote-cwd-hint.py is applied twice (idempotent), then
a client drives the dashboard socket's dispatcher (``tui_gateway.server``) with a fake model that
runs ``pwd`` in the terminal once per turn. For each turn the test reads the system prompt the
model was sent and the ``pwd`` result.

- warm: one process, one session; ``session.cwd.set`` to /opt/projects/alpha, then
  /opt/projects/beta, then /srv/workeronly (a folder only the worker has), one turn each.
- resume: a new process resumes that session, moves it to /opt/projects/alpha and runs a turn
  (the stored prompt names /srv/workeronly and must be rebuilt).
- local: a profile on the local backend moves between two folders; the second turn's prompt must
  name the second folder (upstream keeps the first).

Every turn: ``pwd`` prints the folder, and the prompt's ``Current working directory`` line names it.
--host-only skips everything. Needs Docker, ssh-keygen and the pinned image (skips without the
image, unless --image).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402

PHASE = r'''
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

home, port, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3]
dirs = sys.argv[4:]
os.environ["HERMES_HOME"] = home
report = os.fdopen(os.dup(1), "w")  # the gateway import points sys.stdout at stderr
turns = []
LABEL = "Current working directory:"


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
            last_user = max(i for i, m in enumerate(msgs) if m.get("role") == "user")
            tool_msgs = [m for m in msgs[last_user:] if m.get("role") == "tool"]
            if not tool_msgs:
                system = next((m.get("content") for m in msgs if m.get("role") == "system"), "")
                turns.append({"system": system if isinstance(system, str) else json.dumps(system),
                              "result": None})
                reply = {"tool_calls": [{"id": f"call_{len(turns)}", "type": "function",
                                         "function": {"name": "terminal",
                                                      "arguments": json.dumps({"command": "pwd"})}}]}
            else:
                turns[-1]["result"] = str(tool_msgs[-1].get("content"))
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
                        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                        "usage": usage})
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


srv = ThreadingHTTPServer(("127.0.0.1", port), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()

sys.path.insert(0, "/opt/hermes")
from tui_gateway import server, server_requests  # noqa: E402
sys.stdout = sys.stderr
server_requests.send = lambda method, sid, params, timeout=None, **kw: {"value": ""}

if mode == "new":
    sid = server.handle_request({"id": 1, "method": "session.create", "params": {}})["result"]["session_id"]
else:
    r = server.handle_request({"id": 1, "method": "session.resume", "params": {"session_id": mode}})
    assert "result" in r, r
    sid = r["result"]["session_id"]
out = []
for i, d in enumerate(dirs):
    r = server.handle_request({"id": 10 + i, "method": "session.cwd.set", "params": {"session_id": sid, "cwd": d}})
    assert "result" in r, r
    n = len(turns)
    resp = server.handle_request({"id": 20 + i, "method": "prompt.submit",
                                  "params": {"session_id": sid, "text": "where?"}})
    assert resp.get("result", {}).get("status") == "streaming", resp
    deadline = time.time() + 120
    while time.time() < deadline:
        if (len(turns) > n and turns[-1]["result"] is not None
                and not (server._sessions.get(sid) or {}).get("running")):
            break
        time.sleep(0.1)
    else:
        raise AssertionError(f"turn {i} did not finish: {turns!r}")
    time.sleep(0.3)
    t = turns[-1]
    lines = [ln[len(LABEL):].strip() for ln in t["system"].splitlines() if ln.startswith(LABEL)]
    out.append({"set": d, "pwd": json.loads(t["result"]).get("output", "").strip(), "cwd_lines": lines,
                "says_unlisted": "working directory are not listed" in t["system"]})
stored = (server._sessions.get(sid) or {}).get("session_key") or ""
print(json.dumps({"mode": mode, "stored": stored, "turns": out}), file=report, flush=True)
report.flush()
os._exit(0)
'''

IMAGE_DRIVER = r'''
import json, os, shutil, subprocess, sys

def write_config(home, port, terminal):
    os.makedirs(home, exist_ok=True)
    open(home + "/config.yaml", "w").write(f"""model:
  default: fake-model
  provider: custom
  base_url: http://127.0.0.1:{port}/v1
  api_key: local-llm
terminal:
{terminal}""")

shutil.copyfile("/probe-key/id_ed25519", "/tmp/worker-key")
os.chmod("/tmp/worker-key", 0o600)
write_config("/tmp/home-ssh", 18773, f"""  backend: ssh
  ssh_host: {WORKER}
  ssh_user: hermes
  ssh_port: 22
  ssh_key: /tmp/worker-key
  cwd: /opt/projects
""")
os.makedirs("/tmp/local-a", exist_ok=True)
os.makedirs("/tmp/local-b", exist_ok=True)
write_config("/tmp/home-local", 18774, "  backend: local\n  cwd: /tmp\n")

if PATCH:
    outs = [run_patches(("patch-remote-cwd-hint.py",))["patch-remote-cwd-hint.py"] for _ in range(2)]
    assert outs[0].count("patched") == 3, outs[0]
    assert outs[1].count("already applied") == 3, outs[1]
open("/tmp/phase.py", "w").write(PHASE)


def phase(home, port, mode, *dirs):
    out = subprocess.run([sys.executable, "/tmp/phase.py", home, str(port), mode, *dirs],
                         capture_output=True, text=True, timeout=400, env=dict(os.environ, HERMES_HOME=home))
    lines = [ln for ln in out.stdout.splitlines() if ln.startswith('{"mode"')]
    if out.returncode != 0 or not lines:
        raise SystemExit(f"FAIL {mode} exited {out.returncode}:\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}")
    r = json.loads(lines[-1])
    print(json.dumps(r), flush=True)
    return r


def check(name, r, remote):
    for t in r["turns"]:
        assert t["pwd"] == t["set"], f"{name}: pwd printed {t['pwd']!r} after session.cwd.set {t['set']!r}"
        assert t["cwd_lines"] == [t["set"]], (
            f"{name}: prompt names {t['cwd_lines']!r} as the working directory, session is in {t['set']!r}")
        if remote:
            assert not t["says_unlisted"], f"{name}: the ssh hint still says the working directory is not listed"


warm = phase("/tmp/home-ssh", 18773, "new", "/opt/projects/alpha", "/opt/projects/beta", "/srv/workeronly")
check("warm", warm, True)
resumed = phase("/tmp/home-ssh", 18773, warm["stored"], "/opt/projects/alpha")
check("resume", resumed, True)
local = phase("/tmp/home-local", 18774, "new", "/tmp/local-a", "/tmp/local-b")
check("local", local, False)
print("image ok")
'''


def driver(worker: str, patch: bool = True) -> str:
    return (hermes_image.PATCH_PRELUDE + f"PATCH = {patch!r}\nWORKER = {worker!r}\nPHASE = {PHASE!r}\n"
            + IMAGE_DRIVER)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def main(patch: bool = True) -> None:
    tag = hermes_image.image_gate()
    if tag is None:
        return
    suffix = uuid.uuid4().hex[:8]
    net, worker, image = f"remote-cwd-{suffix}", f"remote-cwd-worker-{suffix}", "assistant-test-hermes-worker:local"
    with tempfile.TemporaryDirectory() as tmp:
        keydir, projects = Path(tmp, "key"), Path(tmp, "projects")
        keydir.mkdir()
        for name in ("alpha", "beta"):
            (projects / name).mkdir(parents=True)
        os.chmod(projects, 0o777)
        for p in projects.iterdir():
            os.chmod(p, 0o777)
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(keydir / "id_ed25519")])
        os.chmod(keydir / "id_ed25519", 0o644)  # read by the image's user through a bind mount
        run(["docker", "build", "-q", "-t", image, str(ROOT / "compose" / "hermes" / "worker")], timeout=600)
        run(["docker", "network", "create", net])
        try:
            # The host's uid, as compose/hermes/terminal-ssh.yml passes it: on Linux the
            # bind-mounted key keeps the host owner, and sshd refuses an authorized_keys
            # owned by anyone but root or the login user.
            run(["docker", "run", "-d", "--name", worker, "--network", net,
                 "-e", f"HERMES_UID={os.getuid()}", "-e", f"HERMES_GID={os.getgid()}",
                 "-v", f"{keydir / 'id_ed25519.pub'}:/etc/hermes-worker/authorized_keys:ro",
                 "-v", f"{projects}:/opt/projects", image])
            run(["docker", "exec", worker, "sh", "-c",
                 "mkdir -p /srv/workeronly && chmod 777 /srv/workeronly && "
                 "for i in $(seq 50); do nc -z 127.0.0.1 22 && exit 0; sleep 0.2; done; exit 1"])
            hermes_image.run_driver(driver(worker, patch), tag=tag,
                                    mounts=[(str(keydir), "/probe-key"), (str(projects), "/opt/projects")],
                                    docker_args=["--network", net])
        finally:
            subprocess.run(["docker", "rm", "-f", worker], capture_output=True)
            subprocess.run(["docker", "network", "rm", net], capture_output=True)


if __name__ == "__main__":
    main(patch="--no-patch" not in sys.argv)
