#!/usr/bin/env python3
"""The triage cron jobs poll their watermark through a monitor_script.

Hermes v0.23.6 and later refuse a ``monitor_url`` on a private address (the
SSRF check in ``cron/monitor.py``) and offer no per-host allowance, so a job
watching ``http://mail-mcp:8000/watermark`` failed on every tick. The job now
gets a script in HERMES_HOME/scripts that fetches the watermark.

Host part: triage-cron.sh passes the watermark URL as ``watermark_url`` and
hermes_triage_cron.py never creates a job with ``monitor_url``.

With the pinned Hermes image (or --image), hermes_triage_cron.py runs against a
scratch HERMES_HOME and a local watermark server:

- ``create`` stores ``monitor_script`` and no ``monitor_url``, and writes the
  script;
- Hermes's own ``check_monitor`` runs the script and sees the watermark, where
  ``monitor_url`` on the same address is blocked;
- a second ``create`` replaces the job; ``remove`` deletes it and its script.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect  # noqa: E402

import hermes_image  # noqa: E402

LIB = ROOT / "scripts" / "lib"


def host_checks() -> None:
    shell = (LIB / "triage-cron.sh").read_text()
    request = (LIB / "triage_request.py").read_text()
    expect("triage_request.py" in shell and ":8000/watermark" in shell, "triage-cron.sh passes the watermark URL to triage_request.py")
    expect("watermark_url=watermark_url" in request, "triage_request.py sends watermark_url")
    expect("monitor_url" not in shell, "triage-cron.sh no longer builds a monitor_url")
    py = (LIB / "hermes_triage_cron.py").read_text()
    expect(not re.search(r"monitor_url\s*=\s*req", py), "hermes_triage_cron.py never creates a monitor_url job")
    expect("monitor_script=" in py, "hermes_triage_cron.py creates the job with monitor_script")
    print("ok: host wiring")


IMAGE_DRIVER = r'''
import http.server, importlib.util, io, json, os, sys, tempfile, threading
from contextlib import redirect_stdout
from pathlib import Path

home = tempfile.mkdtemp()
os.environ["HERMES_HOME"] = home

def fail(msg):
    print("FAIL " + msg)
    sys.exit(1)

class Handler(http.server.BaseHTTPRequestHandler):
    body = b"newest_id=7"
    def do_GET(self):
        self.send_response(200 if self.path == "/watermark" else 404)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(Handler.body)
    def log_message(self, *a):
        pass

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}/watermark"

spec = importlib.util.spec_from_file_location("htc", "/lib-under-test/hermes_triage_cron.py")
htc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(htc)

def run(req):
    sys.argv = ["htc", json.dumps(req)]
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = htc.main()
    if rc != 0:
        fail(f"{req['action']} exited {rc}: {buf.getvalue()}")
    return json.loads(buf.getvalue())

create = {"action": "create", "name": "mail-triage", "toolsets": ["mail"], "schedule": "every 15m",
          "deliver": "local", "prompt": "Check the watermark.", "watermark_url": url}
out = run(create)
from cron.jobs import get_job, load_jobs
job = get_job(out["job"]["id"])
if job.get("monitor_url"):
    fail(f"job still has monitor_url {job.get('monitor_url')!r}")
script = job.get("monitor_script") or ""
if not script:
    fail("job has no monitor_script")
path = Path(home) / "scripts" / script
if not path.is_file():
    fail(f"no script at {path}")
if job.get("enabled_toolsets") != ["mail"]:
    fail(f"toolsets {job.get('enabled_toolsets')!r}")

from cron import monitor
outcome = monitor.check_monitor(job)
if not outcome.ok:
    fail(f"check_monitor failed: {outcome.error}")
if not outcome.changed or "newest_id=7" not in (outcome.context_block or ""):
    fail(f"first check should show the watermark: {outcome!r}")
ok, err = monitor._fetch_monitor_url(url)
if ok or "blocked" not in err:
    fail(f"monitor_url on 127.0.0.1 should be blocked (the reason for the script): {ok} {err}")

Handler.body = b""
srv.shutdown()
srv.server_close()
ok, err = monitor._run_monitor_source(job)
if ok:
    fail("the script should fail when the watermark server is down")

out2 = run(create)
if out2.get("replaced") != 1:
    fail(f"second create should replace one job: {out2}")
names = [j.get("name") for j in load_jobs()]
if names.count("mail-triage") != 1:
    fail(f"jobs after replace: {names}")

out3 = run({"action": "remove", "name": "mail-triage", "toolsets": ["mail"]})
if out3.get("removed") != 1 or path.exists():
    fail(f"remove should delete the job and its script: {out3}, exists={path.exists()}")
print("image ok")
'''


def main() -> None:
    host_checks()
    hermes_image.maybe_run(IMAGE_DRIVER, mounts=[(str(LIB), "/lib-under-test")])


if __name__ == "__main__":
    main()
