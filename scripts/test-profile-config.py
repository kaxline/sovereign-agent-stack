#!/usr/bin/env python3
"""compose/hermes/profile_config.py, the bootstrap's config.yaml editor.

Host: both bootstrap services mount it at /bootstrap/profile_config.py, the
bootstrap's inputs hash covers it, scripts/lib/hermes-yaml.sh mounts it, and
no bootstrap heredoc carries its own YAML import or writer any more.
Image (skips without the pinned image unless --image), as a non-root user like
hermes_set_platform_disabled: the three list policies, walk,
platform-disabled on a file with a duplicate platforms: block, and the has,
set-scalar, unset, mcp-entry and mcp-drop-url commands the bootstrap's
helpers run.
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
MOUNT = "- ./compose/hermes/profile_config.py:/bootstrap/profile_config.py:ro"


def host_checks() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    m = re.search(r"^  hermes-api-bootstrap:\n(.*?)(?=^  \S)", compose, re.S | re.M)
    expect(m is not None, "docker-compose.yml defines hermes-api-bootstrap")
    expect(MOUNT in m.group(1), "hermes-api-bootstrap mounts profile_config.py at /bootstrap")
    m = re.search(r"^  hermes-browser-bootstrap:\n(.*?)(?=^  \S)", compose, re.S | re.M)
    expect(m is not None and "      service: hermes-api-bootstrap\n" in m.group(1),
           "hermes-browser-bootstrap extends hermes-api-bootstrap, so it gets the same mount")

    text = BOOTSTRAP.read_text()
    m = re.search(r"^bootstrap_inputs_hash\(\) \{\n(.*?)^\}", text, re.S | re.M)
    expect(m is not None and 'cat "$PROFILE_CONFIG_PY"' in m.group(1),
           "bootstrap_inputs_hash covers profile_config.py, so editing it re-runs the bootstrap")
    for pattern, what in (
        (r"import hermes_yaml|import yaml\b", "a YAML import"),
        (r"atomic_yaml_write\(", "atomic_yaml_write"),
        (r"\byaml\.safe_(load|dump)\(", "yaml.safe_load or safe_dump"),
    ):
        hits = [n for n, line in enumerate(text.splitlines(), 1) if re.search(pattern, line)]
        expect(not hits, f"bootstrap heredocs use profile_config, not {what} (lines {hits})")

    yaml_sh = (ROOT / "scripts" / "lib" / "hermes-yaml.sh").read_text()
    expect("compose/hermes/profile_config.py:/bootstrap/profile_config.py:ro" in yaml_sh
           and "platform-disabled" in yaml_sh,
           "hermes_set_platform_disabled runs profile_config.py platform-disabled")
    print("ok host checks")


IMAGE_DRIVER = r'''
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/bootstrap")
import profile_config as pc
import hermes_yaml

def expect(cond, msg):
    if not cond:
        print(f"FAIL {msg}")
        raise SystemExit(1)

tmp = Path(tempfile.mkdtemp())
cfg = tmp / "profiles" / "browser" / "config.yaml"
cfg.parent.mkdir(parents=True)

def write(text):
    cfg.write_text(text)

def read():
    return hermes_yaml.safe_load(cfg.read_text())

def cli(*args):
    p = subprocess.run([sys.executable, "/bootstrap/profile_config.py", *args],
                       capture_output=True, text=True)
    return p.returncode, p.stdout.strip() + p.stderr.strip()

# superset: set when missing, leave a longer list, warn about another list.
write("model:\n  default: test\n")
rc, out = cli("list", "--policy", "superset", str(cfg), "skills.external_dirs", "/opt/skills")
expect(rc == 0 and out == "Setting skills.external_dirs (browser)", out)
expect(read()["skills"]["external_dirs"] == ["/opt/skills"], read())
rc, out = cli("list", "--policy", "superset", str(cfg), "skills.external_dirs", "/opt/skills")
expect(out == "skills.external_dirs (browser) already set", out)
write("skills:\n  external_dirs: [/opt/skills, /opt/more]\n")
rc, out = cli("list", "--policy", "superset", str(cfg), "skills.external_dirs", "/opt/skills")
expect(out.startswith("skills.external_dirs (browser) already includes"), out)
write("skills:\n  external_dirs: [/opt/skills-backup]\n")
rc, out = cli("list", "--policy", "superset", str(cfg), "skills.external_dirs", "/opt/skills")
expect(out.startswith("WARNING:") and read()["skills"]["external_dirs"] == ["/opt/skills-backup"], out)
write("skills:\n  external_dirs: /opt/skills\n")
rc, out = cli("list", "--policy", "superset", str(cfg), "skills.external_dirs", "/opt/skills")
expect(out == "Repairing skills.external_dirs (browser)", out)

# exact: replace any list that differs, naming what was dropped.
write("mcp_servers:\n  mail:\n    tools:\n      include: [search, send]\n")
rc, out = cli("list", "--policy", "exact", str(cfg), "mcp_servers.mail.tools.include", "search")
expect(out == "Replacing mcp_servers.mail.tools.include (browser) (dropped send)", out)
expect(read()["mcp_servers"]["mail"]["tools"]["include"] == ["search"], read())

# merge: a scalar becomes the first item; missing items are appended.
write("tools:\n  always_include: session_search\n")
rc, out = cli("list", "--policy", "merge", str(cfg), "tools.always_include", "a", "session_search", "b")
expect(out == "Adding a, b to tools.always_include (browser)", out)
expect(read()["tools"]["always_include"] == ["session_search", "a", "b"], read())
rc, out = cli("list", "--policy", "merge", str(cfg), "tools.always_include", "a")
expect(out.endswith("already includes a"), out)

# A missing file is an error for the list editors, as before.
rc, out = cli("list", "--policy", "merge", str(tmp / "nope.yaml"), "a.b", "c")
expect(rc == 1 and out.startswith("ERROR:"), (rc, out))

# walk
data = {"a": "scalar"}
node, leaf = pc.walk(data, "a.b.c")
expect(leaf == "c" and data == {"a": {"b": {}}} and node is data["a"]["b"], data)
expect(pc.walk({}, "x.y", create=False) == (None, "y"), "walk without create")
expect(pc.profile_label(tmp / "config.yaml", "k") == "k (default)", "default label")

# platform-disabled: duplicate platforms: blocks merge, and the file is
# rewritten even though signal was already off.
write("platforms:\n  signal:\n    enabled: false\nmodel:\n  default: t\nplatforms:\n  buzz:\n    enabled: true\n")
rc, out = cli("platform-disabled", str(cfg), "signal", "--name", "browser")
expect(out == "pinned platforms.signal.enabled=false on browser", out)
data = read()
expect(data["platforms"] == {"signal": {"enabled": False}, "buzz": {"enabled": True}}, data)
expect(cfg.read_text().count("platforms:") == 1, cfg.read_text())
rc, out = cli("platform-disabled", str(cfg), "signal")
expect(out == "platforms.signal.enabled already false", out)
before = cfg.read_text()
rc, out = cli("platform-disabled", str(cfg), "buzz")
expect(read()["platforms"]["buzz"] == {"enabled": False} and before != cfg.read_text(), out)
rc, out = cli("platform-disabled", str(tmp / "nope.yaml"), "signal")
expect(rc == 0 and out == "", (rc, out))

# has: exit status only; null counts as absent, a missing file too.
write("a:\n  b: 1\n  n: null\n")
expect(cli("has", str(cfg), "a.b") == (0, ""), "has a.b")
expect(cli("has", str(cfg), "a.n")[0] == 1 and cli("has", str(cfg), "a.b.c")[0] == 1, "has null / past a scalar")
expect(cli("has", str(tmp / "nope.yaml"), "a")[0] == 1, "has on a missing file")

# set-scalar: creates parents, silent when unchanged; --existing only where
# the parent mapping is there; --json for a list.
write("bot_desktop: auto\n")
rc, out = cli("set-scalar", str(cfg), "bot_desktop.placement", "gateway")
expect(rc == 0 and out == "Set bot_desktop.placement=gateway (browser)", out)
expect(read() == {"bot_desktop": {"placement": "gateway"}}, read())
before = cfg.read_text()
expect(cli("set-scalar", str(cfg), "bot_desktop.placement", "gateway") == (0, "") and cfg.read_text() == before,
       "unchanged set-scalar is silent and leaves the file alone")
write("mcp_servers:\n  crm-main:\n    url: http://x/mcp\n")
rc, out = cli("set-scalar", "--existing", str(cfg), "mcp_servers.crm-gone.trust", "untrusted")
expect((rc, out) == (0, "") and "crm-gone" not in read()["mcp_servers"], (rc, out, read()))
rc, out = cli("set-scalar", "--existing", str(cfg), "mcp_servers.crm-main.trust", "untrusted")
expect(out == "Set mcp_servers.crm-main.trust=untrusted (browser)", out)
rc, out = cli("set-scalar", "--json", "--existing", str(cfg), "mcp_servers.crm-main.search_keywords", '["crm", "deals"]')
expect(out == "Set mcp_servers.crm-main.search_keywords (browser)", out)
expect(read()["mcp_servers"]["crm-main"]["search_keywords"] == ["crm", "deals"], read())
expect(cli("set-scalar", "--existing", str(tmp / "nope.yaml"), "a.b", "c") == (0, ""), "--existing, missing file")
rc, out = cli("set-scalar", str(tmp / "nope.yaml"), "a.b", "c")
expect(rc == 1 and out.startswith("ERROR:"), (rc, out))

# unset: names what it removed, silent otherwise, missing file included.
write("terminal:\n  backend: ssh\n  ssh_host: w\n  env_passthrough: [A]\n")
rc, out = cli("unset", str(cfg), "terminal.ssh_host", "terminal.ssh_user", "terminal.env_passthrough")
expect(out == "Removed terminal.ssh_host, terminal.env_passthrough (browser)", out)
expect(read() == {"terminal": {"backend": "ssh"}}, read())
expect(cli("unset", str(cfg), "terminal.ssh_host", "nothing.here") == (0, ""), "unset nothing")
expect(cli("unset", str(tmp / "nope.yaml"), "a") == (0, ""), "unset on a missing file")

# mcp-entry: --header merges one header, --headers replaces them all; tools
# become tools.include; connect_timeout goes; other keys stay.
write("mcp_servers:\n  crm-main:\n    url: http://old/mcp\n    connect_timeout: 30\n    trust: untrusted\n"
      "    headers:\n      X-Extra: keep\n")
rc, out = cli("mcp-entry", "--header", "Authorization=Bearer ${CRM_MAIN_KEY}", str(cfg), "crm-main",
              "http://twenty/mcp", "60")
expect(out == "Wrote mcp_servers.crm-main", out)
entry = read()["mcp_servers"]["crm-main"]
expect(entry == {"url": "http://twenty/mcp", "trust": "untrusted", "timeout": 60,
                 "headers": {"X-Extra": "keep", "Authorization": "Bearer ${CRM_MAIN_KEY}"}}, entry)
before = cfg.read_text()
rc, out = cli("mcp-entry", "--header", "Authorization=Bearer ${CRM_MAIN_KEY}", str(cfg), "crm-main",
              "http://twenty/mcp", "60")
expect((rc, out) == (0, "") and cfg.read_text() == before, "an unchanged entry is not rewritten")
rc, out = cli("mcp-entry", "--headers", '{"X-Caldav-Url": "https://dav.example.com/"}', str(cfg),
              "caldav-personal", "http://caldav-mcp:8080/mcp", "60", "caldav_get_events", "caldav_list_calendars")
expect(out == "Wrote mcp_servers.caldav-personal (2 tools)", out)
entry = read()["mcp_servers"]["caldav-personal"]
expect(entry["headers"] == {"X-Caldav-Url": "https://dav.example.com/"}
       and entry["tools"] == {"include": ["caldav_get_events", "caldav_list_calendars"]}, entry)
rc, out = cli("mcp-entry", "--headers", "{}", str(cfg), "crm-main", "http://twenty/mcp", "60")
expect(read()["mcp_servers"]["crm-main"]["headers"] == {}, read())
rc, out = cli("mcp-entry", str(tmp / "nope.yaml"), "k", "http://x/mcp", "60")
expect(rc == 1 and out.startswith("ERROR:"), (rc, out))

# mcp-drop-url: every entry at the URL (trailing slash ignored) but --keep.
write("mcp_servers:\n  a:\n    url: http://sql-ro:8000/mcp/\n  b:\n    url: http://sql-ro:8000/mcp\n"
      "  c:\n    url: http://other/mcp\n")
rc, out = cli("mcp-drop-url", "--keep", "b", str(cfg), "http://sql-ro:8000/mcp")
expect(out == "Removed MCP server(s) a pointing at http://sql-ro:8000/mcp", out)
expect(sorted(read()["mcp_servers"]) == ["b", "c"], read())
rc, out = cli("mcp-drop-url", str(cfg), "http://sql-ro:8000/mcp")
expect(sorted(read()["mcp_servers"]) == ["c"], read())
expect(cli("mcp-drop-url", str(cfg), "http://none/mcp") == (0, ""), "nothing to drop")
expect(cli("mcp-drop-url", str(tmp / "nope.yaml"), "http://none/mcp") == (0, ""), "drop on a missing file")

# save writes what Hermes' own writer does: no sorting, block style.
write("")
pc.save(cfg, {"z": 1, "a": [1, 2]})
expect(cfg.read_text() == "z: 1\na:\n  - 1\n  - 2\n", repr(cfg.read_text()))
expect(pc.load(cfg) == {"z": 1, "a": [1, 2]} and (write("") or pc.load(cfg) == {}), "load")
print("image ok")
'''


def main() -> int:
    host_checks()
    hermes_image.maybe_run(IMAGE_DRIVER, docker_args=("--user", "1000:1000", "-e", "HOME=/tmp"))
    print("OK profile config")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
