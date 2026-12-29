#!/usr/bin/env python3
"""Checks for the Home Assistant connection check (addons/home-assistant/check.py).

It runs in the pinned Hermes image with no network, through
scripts/lib/addon_probe.py as addon.sh runs it: the driver starts
scripts/lib/fake_home_assistant.py on 127.0.0.1 and runs one probe per case.
No run may print the token or the name of an entity, area or script.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402
from addon_manifest import SHARED_ERRORS  # noqa: E402

IMAGE_DRIVER = r'''
import json, subprocess, sys

import fake_home_assistant as fake
from testkit import Checks, free_port

checks = Checks()
TOKEN = "tok-ha-made-up-5d1c9e"
ERRORS = json.load(sys.stdin) + ["admin_token", "old_version", "bad_input"]


def entity(names, domain, state="closed", device_class=None, **more):
    attributes = {"device_class": device_class} if device_class else {}
    return {"names": names, "domain": domain, "state": state, "attributes": attributes, **more}


HOUSE = [entity("Zzfront lock", "lock", "locked"), entity("Zzback lock", "lock", "unavailable"),
         entity("Zzgarage", "cover", device_class="garage", areas="Zzcarport"),
         entity("Zzblind", "cover", "unavailable", device_class="blind"),
         entity("Zzhatch", "cover"),
         # A door sensor isn't a door the agent can move.
         entity("Zzsensor", "binary_sensor", "'off'", device_class="door")]
SCRIPTS = ["zzgoodnight", "zzleave_home", "zzwater_beds", "zzparty"]
NAMES = [e["names"] for e in HOUSE] + SCRIPTS + ["Zzcarport", "Zzside door", "Zzdrive gate", "Zzporch", "Zzopener"]


def probe(case, url, entry_url=None, absent=()):
    """Runs the probe as for one stored instance and returns its line."""
    entry_url = entry_url or url.rstrip("/") + "/api/mcp/assist"
    request = {"id": "home-assistant", "slug": "main", "base": url, "values": {"url": url, "access": "read"},
               "levels": {"ro": {"url": entry_url, "headers": {"Authorization": "Bearer " + TOKEN}}},
               "check": None, "script": "/stack/addons/home-assistant/check.py", "errors": ERRORS}
    out = subprocess.run(["python3", "-I", "/stack/addon_probe.py"], input=json.dumps(request),
                         capture_output=True, text=True, timeout=60)
    text = out.stdout + out.stderr
    for secret in (TOKEN, "Traceback", *NAMES, *absent):
        checks.expect(secret not in text, f"{case}: {secret} in the output: {text}")
    checks.expect(out.stderr == "", f"{case}: stderr: {out.stderr}")
    lines = out.stdout.splitlines()
    if not checks.expect(len(lines) == 1, f"{case}: not one line: {out.stdout!r}"):
        return {}
    return json.loads(lines[0])


def asked(server):
    """What the stub was asked, in order."""
    out = []
    for request in server.requests:
        body = request["body"]
        if request["path"] == "/api/mcp/assist":
            out.append(body["method"])
        elif request["path"].startswith("/api/mcp/"):
            out.append("unknown id")
        else:
            out.append(request["method"] + " " + request["path"])
    return out


ALL = ["GET /api/config", "initialize", "notifications/initialized", "tools/list", "unknown id", "tools/call"]
LABELS = (("locks", "locks"), ("doors", "doors, garage doors or gates"),
          ("covers_other", "other covers (blinds, or no type set)"),
          ("scripts", "scripts, which can do anything they were written to do"))
WIDER = " Write access covers everything exposed; a switch, scene or group can also move a door."
EXPOSE = " Choose what to expose in Home Assistant under Settings > Voice assistants > Expose."


def counts(case, line, entities, numbers, note, version=fake.VERSION):
    expected = {"phase": "done",
                "result": {"version": version, "entities": entities, "note": note},
                "writeIncludes": [{"key": key, "label": label, "count": n}
                                  for (key, label), n in zip(LABELS, numbers)]}
    checks.expect(line == expected, f"{case}: {line}, expected {expected}")


def error_is(case, line, name, *words):
    checks.expect(line.get("phase") == "error" and line.get("error") == name, f"{case}: {line}, expected {name}")
    for word in words:
        checks.expect(word in line.get("message", ""), f"{case}: message lacks {word!r}: {line}")


def run(case, **stub):
    server = fake.start(token=TOKEN, **stub)
    return server, probe(case, server.url)


server, line = run("house", entities=HOUSE, scripts=SCRIPTS)
counts("house", line, 6, (2, 1, 2, 4), "Home Assistant 2026.12.3; 6 entities and 4 scripts are exposed to Assist." + WIDER)
checks.expect(asked(server) == ALL, f"house: requests {asked(server)}")
call = server.requests[-1]["body"]["params"]
checks.expect(call == {"name": "homeassistant__GetLiveContext", "arguments": {}}, f"house: call {call}")

# Every door class, one of each thing, a trailing slash on the URL.
doors = [entity("Zzside door", "cover", device_class="door"), entity("Zzdrive gate", "cover", device_class="gate"),
         entity("Zzgarage", "cover", device_class="garage")]
server = fake.start(token=TOKEN, entities=doors)
line = probe("door classes", server.url + "/", entry_url=server.url + "/api/mcp/assist")
counts("door classes", line, 3, (0, 3, 0, 0), "Home Assistant 2026.12.3; 3 entities are exposed to Assist." + WIDER)

_, line = run("one of each", entities=[entity("Zzporch", "light", "'off'")], scripts=SCRIPTS[:1])
counts("one of each", line, 1, (0, 0, 0, 1), "Home Assistant 2026.12.3; 1 entity and 1 script are exposed to Assist." + WIDER)
_, line = run("one entity", entities=HOUSE[:1])
counts("one entity", line, 1, (1, 0, 0, 0), "Home Assistant 2026.12.3; 1 entity is exposed to Assist." + WIDER)

_, line = run("switch only", entities=[entity("Zzopener", "switch", "'off'")])
counts("switch only", line, 1, (0, 0, 0, 0), "Home Assistant 2026.12.3; 1 entity is exposed to Assist." + WIDER)

server, line = run("nothing")
counts("nothing", line, 0, (0, 0, 0, 0), "Home Assistant 2026.12.3; nothing is exposed to Assist yet." + EXPOSE)
checks.expect(asked(server) == ALL, f"nothing: requests {asked(server)}")
_, line = run("only scripts", scripts=SCRIPTS)
counts("only scripts", line, 0, (0, 0, 0, 4),
       "Home Assistant 2026.12.3; 4 scripts are exposed to Assist and no entities are.")
_, line = run("only one script", scripts=SCRIPTS[:1])
counts("only one script", line, 0, (0, 0, 0, 1),
       "Home Assistant 2026.12.3; 1 script is exposed to Assist and no entities are.")

for version in ("2026.12.1", "2025.12.9", "2026.2.0"):
    server, line = run(version, version=version, entities=HOUSE)
    error_is(version, line, "old_version", version, "2026.12.2")
    checks.expect(asked(server) == ["GET /api/config"], f"{version}: requests {asked(server)}")
for version in ("2026.12.2", "2027.1.0b3", "2027.1.0.dev202612290230"):
    _, line = run(version, version=version, entities=HOUSE[:1])
    counts(version, line, 1, (1, 0, 0, 0), f"Home Assistant {version}; 1 entity is exposed to Assist." + WIDER, version)
for version in ("Zzporch", "2026.12", "2026.12.3 Zzporch", "2026.12.3\n", "2026.12.3" + "a" * 60, 2027, None):
    server, line = run(f"version {version!r}", version=version)
    error_is(f"version {version!r}", line, "check_failed", "version")
    checks.expect(asked(server) == ["GET /api/config"], f"version {version!r}: requests {asked(server)}")

server = fake.start(token="another-token")
line = probe("refused token", server.url)
error_is("refused token", line, "login_refused")
checks.expect(asked(server) == ["GET /api/config"], f"refused token: requests {asked(server)}")

server, line = run("no integration", mcp=False, entities=HOUSE)
error_is("no integration", line, "no_mcp", "Model Context Protocol Server", "integration")
checks.expect(asked(server) == ["GET /api/config", "initialize"], f"no integration: requests {asked(server)}")

server, line = run("administrator", admin=True, entities=HOUSE)
error_is("administrator", line, "admin_token", "administrator")
checks.expect(asked(server) == ALL[:-1], f"administrator: requests {asked(server)}")

server, line = run("no live context tool", tools=("llm__GetDateTime",), entities=HOUSE, scripts=SCRIPTS)
error_is("no live context tool", line, "check_failed", "tools")

for status in (200, 401, 500):
    server, line = run(f"unknown id {status}", unknown_status=status, entities=HOUSE)
    error_is(f"unknown id {status}", line, "check_failed", str(status))
    checks.expect(asked(server) == ALL[:-1], f"unknown id {status}: requests {asked(server)}")

# Anything but the two known answers is a failure, never a count of zero.
lead = fake.LEAD + "\n"
ok = "- names: Zzporch\n  domain: lock\n  state: locked\n"


def listed(body):
    return json.dumps({"result": lead + body}), False


for case, live in (
        ("other error", (json.dumps({"error": "Zzporch went wrong"}), True)),
        ("plain text error", ("Error calling tool Zzporch", True)),
        ("phrase outside an error", ("Zzporch: expose entities", True)),
        ("phrase in another field", (json.dumps({"message": "expose entities"}), True)),
        ("not JSON", (lead + ok, False)),
        ("not an object", (json.dumps([ok]), False)),
        ("result not text", (json.dumps({"result": ["Zzporch"]}), False)),
        ("no lead line", (json.dumps({"result": ok}), False)),
        ("not YAML", listed("- names: [Zzporch\n")),
        ("a mapping", listed("names: Zzporch\ndomain: lock\n")),
        ("empty", listed("")),
        ("empty list", listed("[]\n")),
        ("list of text", listed("- Zzporch\n")),
        ("one bad entry", listed(ok + "- Zzporch\n")),
        ("no domain", listed("- names: Zzporch\n  state: locked\n")),
        ("domain not text", listed("- names: Zzporch\n  domain: 3\n")),
        ("attributes not a mapping", listed("- names: Zzporch\n  domain: cover\n  attributes: garage\n"))):
    _, line = run(case, live=live, scripts=SCRIPTS)
    error_is(case, line, "check_failed", "exposed")

# Refused before any request, and nothing the URL carried is repeated.
server = fake.start(token=TOKEN, entities=HOUSE)
host = server.url.removeprefix("http://")
for case, url, carried in (
        ("path", f"{server.url}/lovelace/0", "lovelace"),
        ("two slashes", f"{server.url}//", None),
        ("query", f"{server.url}/?auth=qq-7c41", "qq-7c41"),
        ("fragment", f"{server.url}#qq-7c41", "qq-7c41"),
        ("bare question mark", f"{server.url}?", None),
        ("bare hash", f"{server.url}/#", None),
        ("user name", f"http://qq-user@{host}", "qq-user"),
        ("password", f"http://qq-user:qq-pass-7c41@{host}", "qq-pass-7c41"),
        ("empty user name", f"http://@{host}", None)):
    line = probe(f"url with {case}", url, absent=[carried] if carried else [])
    error_is(f"url with {case}", line, "bad_input", "http://192.0.2.10:8123")
checks.expect(not server.requests, f"refused URLs: requests {asked(server)}")

for url in ("http://homeassistant.local:8123", "http://HomeAssistant.LOCAL.:8123"):
    error_is(url, probe(url, url), "server_unreachable", "IP address", "router")
line = probe("unknown host", "http://homeassistant.invalid:8123")
error_is("unknown host", line, "server_unreachable")
checks.expect("IP address" not in line.get("message", ""), f"unknown host: {line}")
line = probe("refused port", f"http://127.0.0.1:{free_port()}")
error_is("refused port", line, "server_unreachable")

checks.finish("image ok")
'''


def main() -> None:
    tag = hermes_image.image_gate()
    if tag is None:
        return
    lib = ROOT / "scripts" / "lib"
    mounts = [(lib / "fake_mcp_server.py", "/stack-lib/fake_mcp_server.py"),
              (lib / "fake_home_assistant.py", "/stack-lib/fake_home_assistant.py"),
              (lib / "addon_probe.py", "/stack/addon_probe.py"),
              (ROOT / "addons" / "home-assistant", "/stack/addons/home-assistant")]
    hermes_image.run_driver(IMAGE_DRIVER, tag=tag, mounts=mounts, docker_args=("--network", "none"),
                            stdin=json.dumps(sorted(SHARED_ERRORS)))


if __name__ == "__main__":
    main()
