"""Create, show or remove a triage cron job inside the hermes container.

Run by scripts/lib/triage-cron.sh (for mail-triage-cron.sh and
messages-triage-cron.sh) as the hermes user with the venv Python, with one
JSON argument naming the job and its tool list. A request without them gets
mail-triage with the mail tools. Uses Hermes's own
cronjob tool so the job record is exactly what Hermes would write, then reads
it back and fails if the tool allowlist didn't stick. Prints job settings,
never prompts of other jobs. See docs/email.md and docs/messages.md.

The job's monitor is a script, <name>-watermark.py in HERMES_HOME/scripts,
that prints the MCP's /watermark. Hermes v0.23.6 and later refuse a
monitor_url on a private address (the SSRF check in cron/monitor.py) and have
no per-host allowance, so a monitor_url job failed on every tick. The script
is written here and removed with the job.
"""

import json
import sys

from cron.jobs import get_job
from hermes_constants import get_hermes_home
from tools.cronjob_tools import cronjob

NAME = "mail-triage"
TOOLSETS = ["mail"]


# stdout is hashed and shown to the model as the monitor output, so it is the
# watermark line as served; any failure exits non-zero and Hermes skips the tick.
WATERMARK_SCRIPT = """\
# Written by the stack's triage-cron.sh for the {name} cron job; it removes it.
import sys
import urllib.request

with urllib.request.urlopen({url!r}, timeout=10) as resp:
    sys.stdout.write(resp.read(4096).decode("utf-8", "replace"))
"""


def script_name(name: str) -> str:
    return f"{name}-watermark.py"


def script_path(name: str):
    return get_hermes_home() / "scripts" / script_name(name)


def write_script(name: str, url: str) -> str:
    path = script_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(WATERMARK_SCRIPT.format(name=name, url=url))
    tmp.chmod(0o644)
    tmp.replace(path)
    return script_name(name)


def call(**kwargs) -> dict:
    return json.loads(cronjob(**kwargs))


def job_id(job: dict) -> str:
    return job.get("job_id") or job.get("id")


def mine(name: str = NAME) -> list:
    listed = call(action="list", include_disabled=True)
    if not listed.get("success", True):
        raise SystemExit(f"listing cron jobs failed: {listed.get('error')}")
    return [j for j in listed.get("jobs", []) if j.get("name") == name]


def summary(job: dict) -> dict:
    return {k: job.get(k) for k in ("id", "name", "schedule_display", "deliver", "enabled_toolsets",
                                     "monitor_script", "enabled", "next_run_at")}


def main() -> int:
    req = json.loads(sys.argv[1])
    name, toolsets = req.get("name", NAME), req.get("toolsets", TOOLSETS)
    existing = mine(name)
    if req["action"] == "show":
        print(json.dumps([summary(get_job(job_id(j)) or {}) for j in existing], indent=2))
        return 0
    for job in existing:
        removed = call(action="remove", job_id=job_id(job))
        if not removed.get("success"):
            raise SystemExit(f"removing the old {name} job failed: {removed.get('error')}")
    if req["action"] == "remove":
        script_path(name).unlink(missing_ok=True)
        print(json.dumps({"removed": len(existing)}))
        return 0
    monitor = write_script(name, req["watermark_url"])
    created = call(action="create", name=name, schedule=req["schedule"], prompt=req["prompt"],
                   deliver=req["deliver"], enabled_toolsets=toolsets, monitor_script=monitor)
    if not created.get("success"):
        raise SystemExit(f"creating the {name} job failed: {created.get('error')}")
    stored = get_job(created["job_id"]) or {}
    if stored.get("enabled_toolsets") != toolsets or stored.get("monitor_script") != monitor:
        call(action="remove", job_id=created["job_id"])
        raise SystemExit(f"Hermes didn't store the {'/'.join(toolsets)}-only tool allowlist or the monitor script; "
                         "removed the job. This Hermes version may handle cron jobs differently.")
    print(json.dumps({"replaced": len(existing), "job": summary(stored)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
