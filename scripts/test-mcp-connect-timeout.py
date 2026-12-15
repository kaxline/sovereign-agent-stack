#!/usr/bin/env python3
"""The bootstrap writes no mcp_servers.<key>.connect_timeout and removes an old one.

Hermes v1.0.0 deprecated the key and logs a warning for each server that has
it; its built-in connect timeout is 60 s.

Host: register_mcp_server and both header writers (profile_config.py
mcp-entry) never write the key, and
SEARXNG_MCP_CONNECT_TIMEOUT is gone.
Image (skips without the pinned image unless --image): register_mcp_server
through config_flush, on a default-profile config.yaml whose searxng entry has
connect_timeout: 30 from an older bootstrap, sets url and timeout and removes
connect_timeout, leaves a foreign entry's key alone, and a second flush with
nothing queued changes nothing.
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


def host_checks() -> None:
    text = BOOTSTRAP.read_text()
    expect("SEARXNG_MCP_CONNECT_TIMEOUT" not in text, "SEARXNG_MCP_CONNECT_TIMEOUT is gone")
    expect(not re.search(r'entry\["connect_timeout"\]\s*=', text),
           "no header writer sets entry['connect_timeout']")
    expect(not re.search(r'hermes_config_set [^\n]*\.connect_timeout"', text),
           "register_mcp_server doesn't set connect_timeout")
    for name in ("write_bearer_mcp_entry", "write_headers_mcp_entry"):
        m = re.search(rf"^{name}\(\) {{\n(.*?)^}}", text, re.S | re.M)
        expect(m is not None and "profile_config mcp-entry" in m.group(1),
               f"{name} writes through profile_config.py mcp-entry")
    pc = (ROOT / "compose" / "hermes" / "profile_config.py").read_text()
    m = re.search(r"^def mcp_entry\(.*?(?=^def )", pc, re.S | re.M)
    expect(m is not None and 'entry.pop("connect_timeout", None)' in m.group(0),
           "profile_config.mcp_entry drops connect_timeout")


IMAGE_DRIVER = r'''
import re
import subprocess
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
import hermes_yaml as yaml

src = Path("/bootstrap/bootstrap-api-profile.sh").read_text()

def func(name):
    m = re.search(rf"^{name}\(\) {{\n.*?^}}\n(?=\n|#|[a-z_]+\(\) {{)", src, re.S | re.M)
    if not m:
        raise SystemExit(f"FAIL function {name} not found")
    return m.group(0)

def expect(cond, msg):
    if not cond:
        raise SystemExit(f"FAIL {msg}")

home = Path(tempfile.mkdtemp())
cfg = home / "config.yaml"
cfg.write_text(yaml.safe_dump({"mcp_servers": {
    "searxng": {"url": "http://old:1/mcp", "timeout": 60, "connect_timeout": 30},
    "boundary": {"url": "http://host.docker.internal:9/mcp", "connect_timeout": 45},
}}))

script = (
    "set -eu\n"
    f"HERMES_HOME={home}\nPROFILE_CONFIG_PY=/bootstrap/profile_config.py\n"
    'CONFIG_QUEUE="$(mktemp)"\nCONFIG_UNSET_QUEUE="$(mktemp)"\n'
    "log() { :; }\n"
    + "".join(func(n) for n in ("config_path_for", "hermes_config_set", "hermes_config_unset",
                                "config_flush", "profile_config", "set_yaml_list", "register_mcp_server"))
    + "python3() { config_flush || exit 1; command python3 \"$@\"; }\n"
    + 'register_mcp_server "" searxng SearXNG http://mcp-searxng:3000/mcp 60 searxng_web_search\n'
    + "config_flush\nconfig_flush\n"
)
out = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
if out.returncode != 0:
    raise SystemExit(f"FAIL bootstrap: {out.stdout}{out.stderr}")
expect("Removed 1 config key(s) on 'default'" in out.stderr, f"flush reports the removal ({out.stderr!r})")
servers = yaml.safe_load(cfg.read_text())["mcp_servers"]
s = servers["searxng"]
expect(s.get("url") == "http://mcp-searxng:3000/mcp", f"searxng url set ({s!r})")
expect(str(s.get("timeout")) == "60", f"searxng timeout kept ({s!r})")
expect("connect_timeout" not in s, f"searxng connect_timeout removed ({s!r})")
expect((s.get("tools") or {}).get("include") == ["searxng_web_search"], f"searxng tools ({s!r})")
expect(servers["boundary"].get("connect_timeout") == 45, "foreign boundary entry keeps its connect_timeout")
print("image ok")
'''


def main() -> None:
    host_checks()
    print("host ok")
    hermes_image.maybe_run(IMAGE_DRIVER)


if __name__ == "__main__":
    main()
