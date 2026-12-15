#!/usr/bin/env python3
"""compose/hermes/cron_fence.py, the module behind the bootstrap's cron fence.

Host: hermes-api-bootstrap mounts it at /bootstrap/cron_fence.py,
fence_mail_from_cron runs it, and the bootstrap's inputs hash covers it.
Image (skips without the pinned image unless --image), as a non-root user,
with a stub add-on manifest module: a fresh list leaves out mail, fenced
add-ons and the browser and is recorded; a second run changes nothing; a
missing manifest module keeps the recorded list; Hermes' own files land in a
scratch home, not beside config.yaml. The fence's rules against the real
manifests are in test-addon-cron-fence.sh.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402
from testkit import expect  # noqa: E402

BOOTSTRAP = ROOT / "compose" / "hermes" / "bootstrap-api-profile.sh"
MOUNT = "- ./compose/hermes/cron_fence.py:/bootstrap/cron_fence.py:ro"


def host_checks() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    m = re.search(r"^  hermes-api-bootstrap:\n(.*?)(?=^  \S)", compose, re.S | re.M)
    expect(m is not None and MOUNT in m.group(1), "hermes-api-bootstrap mounts cron_fence.py at /bootstrap")
    text = BOOTSTRAP.read_text()
    m = re.search(r"^fence_mail_from_cron\(\) \{\n(.*?)^\}", text, re.S | re.M)
    expect(m is not None and 'python3 "$CRON_FENCE_PY" "$_fmc_cfg"' in m.group(1),
           "fence_mail_from_cron runs cron_fence.py")
    m = re.search(r"^bootstrap_inputs_hash\(\) \{\n(.*?)^\}", text, re.S | re.M)
    expect(m is not None and '"$CRON_FENCE_PY"' in m.group(1), "bootstrap_inputs_hash covers cron_fence.py")
    print("ok host checks")


IMAGE_DRIVER = r'''
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/bootstrap")
import hermes_yaml

def expect(cond, msg):
    if not cond:
        print(f"FAIL {msg}")
        raise SystemExit(1)

tmp = Path(tempfile.mkdtemp())
home = tmp / "profiles" / "agent"
home.mkdir(parents=True)
cfg = home / "config.yaml"
state = home / ".mail-cron-toolsets.json"
manifest = tmp / "addon_manifest.py"
manifest.write_text(
    "def cron_fence(addons_dir, data_dir=None):\n"
    "    return ['crm-main'], ['http://actual-mcp-rw:3000/mcp']\n"
    "def cron_fence_toolsets(addons_dir):\n    return []\n"
    "def cron_client_allow(addons_dir):\n    return []\n")

def run(manifest_py=manifest):
    p = subprocess.run([sys.executable, "/bootstrap/cron_fence.py", str(cfg), str(manifest_py),
                        str(tmp / "addons"), str(tmp / "data")], capture_output=True, text=True)
    expect(p.returncode == 0, p.stderr)
    return p.stdout.strip().splitlines()

def cron():
    return (hermes_yaml.safe_load(cfg.read_text()).get("platform_toolsets") or {}).get("cron")

cfg.write_text("""mcp_servers:
  mail:
    url: http://mail-mcp:8000/mcp
  crm-main:
    url: http://twenty-server:3000/mcp
  budget-main:
    url: http://actual-mcp-rw:3000/main/mcp
  searxng:
    url: http://searxng-mcp:8000/mcp
  off:
    url: http://other:8000/mcp
    enabled: false
""")
out = run()
expect(len(out) == 1 and out[0].startswith("pinned platform_toolsets.cron on agent without "
                                           "budget-main, crm-main, mail, browser: "), out)
pinned = cron()
expect(pinned[-1] == "searxng" and "browser" not in pinned and "terminal" in pinned, pinned)
expect(not {"mail", "crm-main", "budget-main", "off"} & set(pinned), pinned)
expect(json.loads(state.read_text()) == pinned, "the pinned list is recorded")
expect(not (home / "SOUL.md").exists(), "Hermes' import writes into a scratch home")

before = cfg.read_text()
expect(run() == ["cron jobs on agent already can't reach budget-main, crm-main, mail, browser unless they ask"],
       "a second run changes nothing")
expect(cfg.read_text() == before, "a second run leaves the file as it was")

out = run(tmp / "missing.py")
expect(out[0].startswith("warning: add-on cron fence unavailable:")
       and out[1] == "kept platform_toolsets.cron on agent as it was", out)
expect(cron() == pinned, "without the manifests the recorded list stays")

p = subprocess.run([sys.executable, "/bootstrap/cron_fence.py", str(cfg)], capture_output=True, text=True)
expect(p.returncode == 2 and "usage" in p.stderr, p.stderr)
print("image ok")
'''


def main() -> int:
    host_checks()
    hermes_image.maybe_run(IMAGE_DRIVER, docker_args=("--user", "1000:1000", "-e", "HOME=/tmp"))
    print("OK cron fence module")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
