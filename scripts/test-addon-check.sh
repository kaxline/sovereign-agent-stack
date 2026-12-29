#!/bin/sh
# The connection check in scripts/addon.sh: `connect` and `check`, against
# fixture add-ons in a scratch ROOT with host python3 and a stub docker.
# The host part answers the check's container with a canned protocol line; the
# image part runs scripts/lib/addon_probe.py against scripts/lib/fake_mcp_server.py
# in the pinned Hermes image, and `connect`, `check` and `access` of the shipped
# home-assistant add-on against scripts/lib/fake_home_assistant.py.
#
#   sh scripts/test-addon-check.sh [--host-only|--image]
# The probe lines are JSON, passed whole in the environment.
# shellcheck disable=SC2089,SC2090
set -eu

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${REPO}/scripts/lib/testkit.sh"
# shellcheck source=lib/hermes-image.sh
. "${REPO}/scripts/lib/hermes-image.sh"
BASH_UNDER_TEST=bash
[ -x /bin/bash ] && BASH_UNDER_TEST=/bin/bash

tmp="$(cd "$(mktemp -d)" && pwd -P)"
holder=""
trap '[ -z "$holder" ] || kill "$holder" 2> /dev/null || true; rm -rf "$tmp"' EXIT
root="${tmp}/stack"
addons="${tmp}/fix/addons"
mkdir -p "${tmp}/bin" "${tmp}/out" "${tmp}/hosttmp" "$addons"
testkit_addon_stack "$root" scripts/sync-profiles.sh scripts/fixture-connect.sh scripts/fixture-prepare.sh scripts/fixture-init.sh
cp "${REPO}/scripts/fixtures/addons-cli/docker-compose.yml" "${root}/docker-compose.yml"
cp "${REPO}/.env.example" "${root}/.env"
printf 'COMPOSE_PROJECT_NAME=fixtureproj\n' >> "${root}/.env"

# Five add-ons: `remote` (a tool as its check), `scripted` (a check.py),
# `hooked` (a connect hook, from the CLI fixtures), the shipped `caldav`, its
# server URL pointed at the stub, and the shipped `home-assistant` as it is.
python3 - "$addons" <<'PY'
import json, os, sys

def manifest(sid, check):
    flag = sid.upper() + "_ADDON_ENABLED"
    return {
        "manifestVersion": 1, "id": "io.github.kaxline.stack." + sid, "version": "1.0.0",
        "title": sid, "tagline": "A fixture", "description": "A fixture add-on.",
        "builtin": {"flag": flag, "profile": sid, "seed": False},
        "services": {"mcp": {"compose": sid + "-mcp", "port": 8080}},
        "instances": {
            "name": "account", "optional": True,
            "settings": {
                "url": {"type": "url", "label": "Server URL"},
                "zone": {"type": "string", "label": "Zone", "default": "example"},
                "password": {"type": "secret", "label": "Password"},
            },
            "errors": ["old_version"], "check": check,
        },
        "mcp": {
            "instances": {"name": sid + "-{slug}", "url": "{setting:url}/mcp",
                          "headers": {"Authorization": "Bearer {secret:password}", "X-Zone": "{setting:zone}"}},
            "transport": "http", "timeout": 60, "tools": ["list_things", "get_thing"], "writeTools": ["get_thing"],
            "profiles": {"default": "rw"},
        },
        "permissions": {"reads": [], "writes": [], "egress": ["internet"], "exposesToAgent": False},
        "store": {"dataLeaves": "Nothing."},
    }

for sid, check in (("remote", {"tool": "list_things"}), ("scripted", {"script": "check.py"})):
    os.makedirs(f"{sys.argv[1]}/{sid}")
    with open(f"{sys.argv[1]}/{sid}/addon.json", "w") as out:
        out.write(json.dumps(manifest(sid, check), indent=2, ensure_ascii=False) + "\n")
with open(sys.argv[1] + "/scripted/check.py", "w") as out:
    out.write('''def check(server, values):
    server.tools()
    if values["zone"] == "old":
        raise server.refuse("old_version", "Version 2 is needed")
    return {"result": {"version": server.get("/api/config")["version"]},
            "write_includes": [{"key": "locks", "label": "locks", "count": 2},
                               {"key": "doors", "label": "doors", "count": 0}]}
''')
PY
cp -R "${REPO}/scripts/fixtures/addons-cli/hooked" "${addons}/hooked"
cp -R "${REPO}/addons/caldav" "${addons}/caldav"
sed 's|http://caldav-mcp:8080/mcp|http://127.0.0.1:18080/mcp|' "${REPO}/addons/caldav/addon.json" > "${addons}/caldav/addon.json"
cp -R "${REPO}/addons/home-assistant" "${addons}/home-assistant"
# A manifest's check.py and hook scripts have to exist in the stack too.
for sid in scripted caldav home-assistant; do
  mkdir -p "${root}/addons/${sid}"
  if [ -f "${addons}/${sid}/check.py" ]; then cp "${addons}/${sid}/check.py" "${root}/addons/${sid}/check.py"; fi
done

# docker stub: logs argv. The check's container is answered in one of two ways:
# with PROBE_MODE unset it prints PROBE_LINE (empty: nothing), says
# PROBE_STDERR on stderr and exits PROBE_EXIT; with PROBE_MODE set it runs the
# real probe in the Hermes image beside fake_mcp_server.py in that mode, its
# tool answering PROBE_TEXT and its requests appended to RECORD_DIR/requests.
# PROBE_MODE home or home-admin serves fake_home_assistant.py instead, which
# takes HA_TOKEN only and answers as to a user or an administrator.
# PROBE_REQUEST keeps a copy of the request the container got on stdin.
REAL_DOCKER="$(command -v docker || true)"
export REAL_DOCKER HERMES_IMAGE
cat > "${tmp}/bin/docker" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${STUB_LOG}"
case "$*" in
  "compose run "*" hermes -I /stack/addon_probe.py") ;;
  "compose run"*) echo "container says hello"; exit 0 ;;
  *) exit 0 ;;
esac
cat > "${PROBE_REQUEST}"
# PROBE_SLEEP: a probe that is still running, its PID in that file.
if [ -n "${PROBE_SLEEP:-}" ]; then
  echo $$ > "${PROBE_SLEEP}"
  exec sleep 30
fi
if [ -z "${PROBE_MODE:-}" ]; then
  [ -z "${PROBE_STDERR:-}" ] || printf '%s\n' "$PROBE_STDERR" >&2
  [ -z "${PROBE_LINE:-}" ] || printf '%s\n' "$PROBE_LINE"
  exit "${PROBE_EXIT:-0}"
fi
mounts=()
while [ $# -gt 0 ]; do
  case "$1" in -v) mounts+=(-v "$2"); shift ;; esac
  shift
done
# The server and the probe share the container, which has no network.
exec "$REAL_DOCKER" run --rm -i --network none ${mounts[@]+"${mounts[@]}"} \
  -v "${REPO_UNDER_TEST}/scripts/lib/fake_mcp_server.py:/test/fake_mcp_server.py:ro" \
  -v "${REPO_UNDER_TEST}/scripts/lib/fake_home_assistant.py:/test/fake_home_assistant.py:ro" \
  -v "${RECORD_DIR}:/record" \
  -e PYTHONPATH=/test -e PROBE_MODE -e PROBE_TEXT -e ADDON_PROBE_TIMEOUT -e HA_TOKEN \
  --entrypoint python3 "$HERMES_IMAGE" -c '
import os, subprocess, sys
import fake_mcp_server as fake
mode = os.environ["PROBE_MODE"]
if mode.startswith("home"):
    import fake_home_assistant as ha
    entities = [{"names": "Zz " + domain + str(i), "domain": domain, "state": "unavailable",
                 "attributes": {"device_class": kind} if kind else {}}
                for i, (domain, kind) in enumerate((("lock", ""), ("lock", ""), ("cover", "garage"), ("cover", "")))]
    ha.start(port=18080, record="/record/requests", token=os.environ["HA_TOKEN"], admin=mode == "home-admin",
             entities=entities, scripts=["zz_goodnight", "zz_leave"])
else:
    fake.start(mode, port=18080, record="/record/requests", text=os.environ.get("PROBE_TEXT") or fake.TOOL_TEXT)
sys.exit(subprocess.call(["python3", "-I", "/stack/addon_probe.py"]))' < "${PROBE_REQUEST}"
STUB
cat > "${tmp}/bin/uname" <<'STUB'
#!/bin/sh
echo Darwin
STUB
cat > "${root}/scripts/vault.sh" <<'STUB'
#!/bin/sh
printf 'vault.sh %s\n' "$*" >> "${STUB_LOG}"
STUB
chmod +x "${tmp}/bin/docker" "${tmp}/bin/uname" "${root}/scripts/vault.sh"

export TMPDIR="${tmp}/hosttmp"
export PATH="${tmp}/bin:${PATH}"
export STACK_PYTHON=host
export ADDONS_DIR="$addons"
export STUB_LOG="${tmp}/stub.log"
export PROBE_REQUEST="${tmp}/request.json"
export REPO_UNDER_TEST="$REPO"
export RECORD_DIR="${tmp}/out"
unset ASSISTANT_DATA_ROOT COMPOSE_PROJECT_NAME PROBE_MODE PROBE_LINE PROBE_EXIT PROBE_STDERR PROBE_TEXT ADDON_PROBE_TIMEOUT 2> /dev/null || true

store="${root}/data/addons"
PASSWORD="pw-7c41d9-synthetic"
REMOTE='{"url":"http://127.0.0.1:18080","password":"'"$PASSWORD"'"}'
OWN='{"url":"http://remote-mcp:8080","password":"'"$PASSWORD"'"}'
DONE_LINE='{"phase":"done","result":{},"writeIncludes":[]}'

n=0
# addon STDIN ARGS...: addon.sh with STDIN on stdin, stdout in $out, stderr in
# $err and the exit status in $rc. The logs start empty.
addon() {
  n=$((n + 1))
  out="${tmp}/out/${n}"
  err="${tmp}/out/${n}.err"
  rc=0
  printf '%s' "$1" > "${tmp}/stdin"
  shift
  : > "$STUB_LOG"
  rm -f "$PROBE_REQUEST"
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" "$@" < "${tmp}/stdin" > "$out" 2> "$err" || rc=$?
}
shown() { sed 's/^/    /' "$out" "$err"; }
# present PATH...: the paths that exist, one per line. The lock is a symlink
# that points nowhere.
present() {
  for f in "$@"; do
    if [ -e "$f" ] || [ -L "$f" ]; then printf '%s\n' "$f"; fi
  done
}
# is NAME RC EXPR: the exit status is RC, and EXPR holds over `lines` (the
# parsed stdout lines), `last` and `steps` ((step, status) of setup lines).
# Every case also checks that the password is in no output or argv and that no
# lock, staging file or scratch directory is left.
is() {
  if [ "$rc" = "$2" ] && python3 -c 'import json, sys
lines = [json.loads(l) for l in open(sys.argv[1]).read().splitlines()]
last = lines[-1]
steps = [(l["step"], l["status"]) for l in lines if l["phase"] == "setup"]
sys.exit(0 if eval(sys.argv[2]) else 1)' "$out" "$3" 2> /dev/null; then
    ok "$1"
  else
    bad "$1: exit ${rc}, want $2"
    shown
  fi
  if grep -qF -- "$PASSWORD" "$out" "$err" "$STUB_LOG"; then bad "$1: the password is in the output or argv"; fi
  left="$(present "${store}/.lock" "$store"/.staging.* "$store"/.check.*)$(ls -A "${tmp}/hosttmp")"
  [ -z "$left" ] || bad "$1: left behind: ${left}"
}
probed() { grep -q ' hermes -I /stack/addon_probe.py$' "$STUB_LOG"; }
reloaded() { grep -q 'vault.sh reload-plugins' "$STUB_LOG"; }
stored() { [ -f "${store}/$1/instances/$2.json" ]; }
no_instance() { [ ! -e "${store}/$1/instances/$2.json" ] && [ ! -e "${store}/$1/secrets/$2.password" ]; }
# request EXPR: EXPR holds over `r`, the request the container got.
request() {
  python3 -c 'import json, sys
r = json.load(open(sys.argv[1]))
sys.exit(0 if eval(sys.argv[2]) else 1)' "$PROBE_REQUEST" "$1" 2> /dev/null
}
# want NAME CMD...: CMD succeeds.
want() {
  name="$1"
  shift
  if "$@"; then ok "$name"; else bad "$name"; sed 's/^/    /' "$STUB_LOG"; fi
}
not() { ! "$@"; }
STEPS='steps == [("check","running"),("check","done"),("register","running"),("register","done"),("reload","running"),("reload","done")]'

# --- the request ---------------------------------------------------------------
if python3 - "$REPO" <<'PY'; then ok "request: levels, headers, base, errors and check"; else bad "request: levels, headers, base, errors and check"; fi
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/scripts/lib")
import addon_check, addon_manifest as am

def manifest(sid):
    return next(m for p, m, _ in am.checked_dir(Path(sys.argv[1]) / "addons") if p.parent.name == sid)

def refused(*args):
    try:
        addon_check.request(*args)
    except addon_check.store.InputError as exc:
        return str(exc)
    raise AssertionError(f"accepted: {args[1:]}")

# A server with no key pair gets one level, ro, the secret in its header.
caldav = manifest("caldav")
r = addon_check.request(caldav, "work", {"url": "https://example.com/dav/", "username": "alice-example"},
                        {"password": "pw"}, {"CALDAV_MCP_ENABLED": "1"})
assert (r["script"], r["check"]) == ("/stack/addons/caldav/check.py", None), r
caldav["instances"]["check"] = {"tool": "caldav_list_calendars"}
values = {"url": "https://example.com/dav/", "username": "alice-example"}
on = {"CALDAV_MCP_ENABLED": "1"}
assert addon_check.request(caldav, "work", values, {"password": "pw"}, {}) is None
r = addon_check.request(caldav, "work", values, {"password": "pw"}, on)
assert r["levels"] == {"ro": {"url": "http://caldav-mcp:8080/mcp", "headers": {
    "X-Caldav-Url": "https://example.com/dav/", "X-Caldav-Username": "alice-example", "X-Caldav-Password": "pw"}}}, r
assert (r["id"], r["slug"], r["base"], r["script"]) == ("caldav", "work", "https://example.com/dav/", None), r
assert r["check"] == {"tool": "caldav_list_calendars"} and r["values"] == values, r
assert {"login_refused", "no_mcp", "check_failed"} <= set(r["errors"]), r
for secrets in ({"password": ""}, {"password": "a\nb"}, {}):
    said = refused(caldav, "work", values, secrets, on)
    assert said.startswith("password: ") and "a\nb" not in said, said

# A key pair: a level per key given, {setting:...} filled as the bootstrap does.
twenty = manifest("twenty")
del twenty["instances"]["connect"], twenty["instances"]["disconnect"]
on = {"TWENTY_MCP_ENABLED": "1"}
values = {"url": "https://crm.example.com/mcp/"}
r = addon_check.request(twenty, "sales", values, {"key_ro": "k-ro", "key_rw": "k-rw"}, on)
assert r["levels"] == {level: {"url": "https://crm.example.com/mcp?mode=meta",
                               "headers": {"Authorization": "Bearer k-" + level}} for level in ("ro", "rw")}, r
assert r["values"]["access"] == "read" and r["values"]["local"] is False, r
assert list(addon_check.request(twenty, "sales", values, {"key_ro": "k-ro"}, on)["levels"]) == ["ro"]
# The same key given twice is still a level each.
r = addon_check.request(twenty, "sales", values, {"key_ro": "k", "key_rw": "k"}, on)
assert list(r["levels"]) == ["ro", "rw"] and r["levels"]["ro"] == r["levels"]["rw"], r
refused(twenty, "sales", values, {}, on)
assert "k\n" not in refused(twenty, "sales", values, {"key_ro": "k\n"}, on)
refused(twenty, "sales", {"url": "ftp://crm.example.com"}, {"key_ro": "k"}, on)
refused(twenty, "sales", {"url": "https://u:p@crm.example.com"}, {"key_ro": "k"}, on)
# The bundled server, with its gate off and then on.
local = {"url": "http://twenty-server:3000", "local": True}
assert addon_check.request(twenty, "sales", local, {"key_ro": "k"}, on) is None
assert addon_check.request(twenty, "sales", local, {"key_ro": "k"}, {**on, "TWENTY_LOCAL_ENABLED": "1"})

# {access} in the URL gives each level its own.
actual = manifest("actual")
del actual["instances"]["connect"], actual["instances"]["disconnect"]
entry = am.mcp_entries(actual)[0]
entry["instances"].pop("auth", None)
r = addon_check.request(actual, "home", {"server": "local", "sync_id": "x"}, {}, {"ACTUAL_MCP_ENABLED": "1"})
assert [r["levels"][k]["url"] for k in ("ro", "rw")] == [
    "http://actual-mcp-ro:3000/home/mcp", "http://actual-mcp-rw:3000/home/mcp"], r
PY

# --- connect -------------------------------------------------------------------
export PROBE_LINE='{"phase":"done","result":{"version":"1.2.3","names":["x"],"note":"a\tb"},"writeIncludes":[{"key":"locks","label":"locks","count":0,"extra":1}]}'
addon "$REMOTE" connect remote --instance main --json
is "connect: check, register, reload" 0 "$STEPS and last['result'] == {'version': '1.2.3', 'note': 'a b'} and last['writeIncludes'] == [{'key': 'locks', 'label': 'locks', 'count': 0}] and 'checked' not in last"
want "connect: run --rm --no-deps -T with read-only mounts" grep -qF -- \
  "compose run --rm --no-deps -T -v ${root}/scripts/lib/addon_probe.py:/stack/addon_probe.py:ro -v ${addons}:/stack/addons:ro --entrypoint python3 hermes -I /stack/addon_probe.py" "$STUB_LOG"
want "connect: the request holds the key, on stdin" \
  request "r['levels']['ro']['headers']['Authorization'] == 'Bearer $PASSWORD'"
want "connect: the instance is stored" stored remote main

addon "$REMOTE" connect remote --instance main --json
is "connect on an existing slug is exists, with no check" 2 'last["error"] == "exists" and not steps'
want "connect on an existing slug runs no probe" not probed

export PROBE_EXIT=1 PROBE_LINE='{"phase":"error","error":"login_refused","message":"The server refused the key."}'
addon "$REMOTE" connect remote --instance bad --json
is "a refused login fails at step check" 4 'last["error"] == "login_refused" and last["step"] == "check" and last["message"] == "The server refused the key." and steps == [("check","running"),("check","error")]'
want "a refused login stores nothing" no_instance remote bad
want "a refused login doesn't reload" not reloaded

export PROBE_LINE='{"phase":"error","error":"old_version","message":"Version 2 is needed"}'
addon "$REMOTE" connect remote --instance bad --json
is "a name in instances.errors passes through" 4 'last["error"] == "old_version"'
export PROBE_LINE='{"phase":"error","error":"made_up","message":"secret thing"}'
addon "$REMOTE" connect remote --instance bad --json
is "an unknown name is command_failed" 4 'last["error"] == "command_failed" and "made_up" not in last["message"]'

export PROBE_EXIT=0
for includes in '{}' '[{"key":"a","label":"a","count":-1}]' '[{"key":"a","label":"a","count":true}]' '[{"key":1,"label":"a","count":1}]' '["a"]'; do
  export PROBE_LINE='{"phase":"done","result":{},"writeIncludes":'"$includes"'}'
  addon "$REMOTE" connect remote --instance bad --json
  is "writeIncludes ${includes} is refused" 4 'last["error"] == "command_failed" and last["step"] == "check"'
  want "writeIncludes ${includes} stores nothing" no_instance remote bad
done

export PROBE_LINE='' PROBE_EXIT=1 PROBE_STDERR="Error response from daemon: no such image ${PASSWORD}"
addon "$REMOTE" connect remote --instance bad --json
is "no protocol line is command_failed with the redacted log tail" 4 'last["error"] == "command_failed" and last["step"] == "check" and any("no such image [redacted]" in l for l in last["logTail"])'
unset PROBE_STDERR
export PROBE_EXIT=1 PROBE_LINE="$DONE_LINE"
addon "$REMOTE" connect remote --instance bad --json
is "a done line from a container that failed is command_failed" 4 'last["error"] == "command_failed"'
want "a failed container stores nothing" no_instance remote bad

export PROBE_EXIT=0 PROBE_LINE="$DONE_LINE"
addon '{"url":"http://127.0.0.1:18080","password":"a\nb"}' connect remote --instance bad --json
is "a key with a line break is bad_input at step check" 2 'last["error"] == "bad_input" and last["step"] == "check"'
want "a key with a line break runs no probe" not probed
want "a key with a line break stores nothing" no_instance remote bad

# A secret that can't be sent: bad_input naming the setting, never the value.
for case in "a trailing space=synth-9f21 " "a trailing newline=synth-9f21\\n" "a non-ASCII character=synth-9f21\\u00e9"; do
  what="${case%%=*}"
  addon '{"url":"http://127.0.0.1:18080","password":"'"${case#*=}"'"}' connect remote --instance bad --json
  is "a secret with ${what} is bad_input" 2 'last["error"] == "bad_input" and last["step"] == "check" and last["message"].startswith("password: ")'
  want "a secret with ${what} is not echoed" not grep -qF synth-9f21 "$out" "$err"
  want "a secret with ${what} runs no probe" not probed
  want "a secret with ${what} stores nothing" no_instance remote bad
done
addon '{"url":"http://127.0.0.1:18080","zone":"z\u00f6ne","password":"'"$PASSWORD"'"}' connect remote --instance bad --json
is "a header value that isn't ASCII is bad_input naming the setting" 2 'last["error"] == "bad_input" and last["message"].startswith("zone: ")'
want "a non-ASCII header value runs no probe" not probed
for url in 'http://[::1' 'http://127.0.0.1:99999' 'http://127.0.0.1:port'; do
  addon '{"url":"'"$url"'","password":"'"$PASSWORD"'"}' connect remote --instance bad --json
  is "the URL ${url} is bad_input naming url" 2 'last["error"] == "bad_input" and last["message"].startswith("url ")'
  want "the URL ${url} runs no probe" not probed
  want "the URL ${url} stores nothing" no_instance remote bad
done

addon "$REMOTE" connect remote --instance plain
if [ "$rc" = 0 ] && probed && stored remote plain && [ ! -s "$out" ]; then ok "human mode: connect checks and stores"; else bad "human mode: connect checks and stores"; shown; fi

# The add-on is off: a URL on its own service can't be checked.
addon "$OWN" connect remote --instance own --json
is "off, own service: stored unchecked" 0 'last["checked"] is False and ("check","running") not in steps'
want "off, own service: no probe" not probed
want "off, own service: stored" stored remote own
addon "" check remote --instance own --json
is "check: off, own service" 0 'last["checked"] is False and last["action"] == "check"'
printf 'REMOTE_ADDON_ENABLED=1\n' >> "${root}/.env"
addon "$OWN" connect remote --instance own --force --json
is "on, own service: checked" 0 "$STEPS and 'checked' not in last"
want "on, own service: the probe runs" probed

addon '{"host":"h"}' connect hooked --instance work --json
is "a connect hook replaces the check" 0 'last["action"] == "connect" and "checked" not in last'
want "a connect hook runs no probe" not probed
want "a connect hook's instance is stored" stored hooked work

# `bash -x` on a piped connect or a check must not trace the keys; `is` looks
# for the password in stderr.
traced() {
  BASH_UNDER_TEST_WAS="$BASH_UNDER_TEST"
  printf '#!/bin/sh\nexec %s -x "$@"\n' "$BASH_UNDER_TEST" > "${tmp}/bashx"
  chmod +x "${tmp}/bashx"
  BASH_UNDER_TEST="${tmp}/bashx"
  addon "$@"
  BASH_UNDER_TEST="$BASH_UNDER_TEST_WAS"
}
export PROBE_LINE="$DONE_LINE"
traced "$REMOTE" connect remote --instance traced --json
is "connect under bash -x traces no key" 0 "$STEPS"
traced "$REMOTE" check remote --instance draft --json
is "check under bash -x traces no key" 0 'last["action"] == "check"'
traced "" check remote --instance traced --json
is "check of a stored instance under bash -x traces no key" 0 'last["action"] == "check"'

# --- check ---------------------------------------------------------------------
export PROBE_LINE='{"phase":"done","result":{"version":"1.2.3"},"writeIncludes":[{"key":"locks","label":"locks","count":2}]}'
addon "$REMOTE" check remote --instance draft --json
is "check: values on stdin" 0 'steps == [("check","running"),("check","done")] and last["action"] == "check" and last["id"] == "remote" and last["mcp"] == [] and last["result"] == {"version": "1.2.3"} and last["writeIncludes"][0]["count"] == 2'
want "check: the probe runs" probed
want "check: stores nothing" no_instance remote draft
want "check: doesn't reload" not reloaded

export PROBE_LINE="$DONE_LINE"
addon "" check remote --instance main --json
is "check: a stored instance" 0 'last["action"] == "check" and "writeIncludes" not in last and "result" not in last'
want "check: the stored secret is used" \
  request "r['levels']['ro']['headers']['Authorization'] == 'Bearer $PASSWORD'"
addon "" check remote --instance main
if [ "$rc" = 0 ] && [ ! -s "$out" ] && grep -q '^Connected\.$' "$err"; then ok "check: human mode says Connected"; else bad "check: human mode says Connected"; shown; fi

export PROBE_LINE='{"phase":"done","result":{"version":"1.2.3","note":"Remote 1.2.3."},"writeIncludes":[{"key":"locks","label":"locks","count":2},{"key":"doors","label":"doors, garage doors or gates","count":1},{"key":"blinds","label":"blinds","count":0}]}'
addon "" check remote --instance main
if [ "$rc" = 0 ] && [ ! -s "$out" ] && grep -qx 'Connected\. Remote 1\.2\.3\.' "$err" \
  && grep -qx 'Write access would include: 2 locks; 1 doors, garage doors or gates' "$err"; then
  ok "check: human mode shows the note and the counts above zero"
else
  bad "check: human mode shows the note and the counts above zero"; shown
fi
export PROBE_LINE='{"phase":"done","result":{"note":7}}'
addon "" check remote --instance main
if [ "$rc" = 0 ] && grep -qx 'Connected\.' "$err"; then ok "check: a note that isn't text isn't shown"; else bad "check: a note that isn't text isn't shown"; shown; fi
export PROBE_LINE="$DONE_LINE"

addon "" check remote --instance nobody --json
is "check: an unknown slug is not_found" 2 'last["error"] == "not_found"'
addon "" check hooked --instance work --json
is "check: an add-on with a connect hook has none" 2 'last["error"] == "bad_input"'
addon '{"url":"http://127.0.0.1:18080"}' check remote --instance draft --json
is "check: an incomplete instance is bad_input" 2 'last["error"] == "bad_input" and "password" in last["message"]'
addon '{nonsense' check remote --instance draft --json
is "check: stdin that is not JSON is bad_input" 2 'last["error"] == "bad_input"'
printf '{"endpoint":"http://192.0.2.5:8080","access":"read"}\n' > "${store}/remote/instances/shared.json"
addon "" check remote --instance shared --json
is "check: an endpoint instance has none" 2 'last["error"] == "bad_input"'
rm "${store}/remote/instances/shared.json"

# check holds no lock.
sleep 30 &
holder=$!
ln -s "$holder" "${store}/.lock"
addon "$REMOTE" check remote --instance draft --json
if [ "$rc" = 0 ] && probed; then ok "check runs while the lock is held"; else bad "check runs while the lock is held"; shown; fi
kill "$holder"
wait "$holder" 2> /dev/null || true
rm -f "${store}/.lock"
# The lock holder removes the values a killed check left, not a running one's.
: > "${store}/.check.${holder}.stale"
: > "${store}/.check.$$.live"
dead="$holder"
holder=""
addon "$REMOTE" connect remote --instance sweep --json
want "a killed check's values are removed" [ ! -e "${store}/.check.${dead}.stale" ]
if [ "$(present "$store"/.check.*)" = "${store}/.check.$$.live" ]; then ok "only a dead check's values are removed"; else bad "only a dead check's values are removed: $(ls -A "$store")"; fi
rm -f "${store}/.check.$$.live"

# --- signals while the probe runs ----------------------------------------------
# A background job starts with SIGINT ignored, which bash can't trap again, so
# python3 puts the default back before addon.sh starts.
for signal in INT TERM; do
  out="${tmp}/out/${signal}"
  err="${tmp}/out/${signal}.err"
  printf '%s' "$REMOTE" > "${tmp}/stdin"
  : > "$STUB_LOG"
  rm -f "${tmp}/probe.pid"
  PROBE_SLEEP="${tmp}/probe.pid" python3 -c 'import os, signal, sys
signal.signal(signal.SIGINT, signal.SIG_DFL)
os.execvp(sys.argv[1], sys.argv[1:])' "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" \
    connect remote --instance stopped --json < "${tmp}/stdin" > "$out" 2> "$err" &
  apid=$!
  i=0
  while [ ! -s "${tmp}/probe.pid" ] && [ "$i" -lt 600 ]; do sleep 0.1; i=$((i + 1)); done
  held="$(present "${store}/.lock" "$store"/.staging.* | wc -l | tr -d ' ') $(find "${tmp}/hosttmp" -name 'request.*' | wc -l | tr -d ' ')"
  if [ "$held" = "2 1" ]; then ok "SIG${signal}: lock, staged values and request exist while the probe runs"; else bad "SIG${signal}: while the probe runs: ${held}"; shown; fi
  kill -"$signal" "$apid" 2> /dev/null || true
  rc=0
  wait "$apid" || rc=$?
  is "SIG${signal} during the check" 4 'last["error"] == "command_failed" and last["step"] == "check" and "SIG'"$signal"'" in last["message"]'
  want "SIG${signal} stores nothing" no_instance remote stopped
  want "SIG${signal} doesn't reload" not reloaded
  if [ -s "${tmp}/probe.pid" ] && ! kill -0 "$(cat "${tmp}/probe.pid")" 2> /dev/null; then ok "SIG${signal} stops the running compose call"; else bad "SIG${signal} stops the running compose call"; fi
done

# A host failure ends here: the image gate below can exit 0.
finish

# --- the real probe, in the Hermes image ---------------------------------------
hermes_image_gate "${1:-}" "image checks"
unset PROBE_LINE PROBE_EXIT

export PROBE_MODE=ok
addon "$REMOTE" connect remote --instance real --json
is "image: connect against ok" 0 "$STEPS"
want "image: the instance is stored" stored remote real

export PROBE_MODE=401
addon "$REMOTE" connect remote --instance refused --json
is "image: connect against 401" 4 'last["error"] == "login_refused" and last["step"] == "check"'
want "image: 401 stores nothing" no_instance remote refused

export PROBE_MODE=hang ADDON_PROBE_TIMEOUT=3
addon "$REMOTE" connect remote --instance slow --json
is "image: a server that never answers" 4 'last["error"] == "timeout" and last["step"] == "check"'
want "image: hang stores nothing" no_instance remote slow
unset ADDON_PROBE_TIMEOUT

export PROBE_MODE=ok
addon "$REMOTE" check scripted --instance draft --json
is "image: check.py's result and counts" 0 'last["result"] == {"version": "1.2.3"} and last["writeIncludes"] == [{"key":"locks","label":"locks","count":2},{"key":"doors","label":"doors","count":0}]'
addon '{"url":"http://127.0.0.1:18080","zone":"old","password":"'"$PASSWORD"'"}' check scripted --instance draft --json
is "image: check.py refuses with its own name" 4 'last["error"] == "old_version"'

# caldav/check.py against the two answers caldav-mcp gives, both without
# isError: status ok, and status error for details the calendar server refused.
CALDAV='{"url":"https://example.com/dav/","username":"alice-example","password":"'"$PASSWORD"'"}'
# urls: the X-Caldav-Url header of each tools/call the stub got.
urls() {
  python3 -c 'import json, sys
for r in map(json.loads, open(sys.argv[1])):
    if r["body"].get("method") == "tools/call" and r["body"]["params"]["name"] == "caldav_list_calendars":
        print(r["headers"]["x-caldav-url"])' "${RECORD_DIR}/requests"
}
rm -f "${RECORD_DIR}/requests"

export PROBE_TEXT='{"status":"error","message":"Internal error","data":null}'
addon "$CALDAV" connect caldav --instance work --json
is "image: caldav refuses a wrong password" 4 'last["error"] == "login_refused" and last["step"] == "check" and "URL, username and password" in last["message"]'
want "image: caldav stores nothing for a wrong password" no_instance caldav work

export PROBE_TEXT='{"status":"ok","message":"made up","data":[]}'
addon "$CALDAV" connect caldav --instance work --json
is "image: caldav connects with the right password" 0 "$STEPS"
want "image: caldav's instance is stored" stored caldav work
want "image: caldav's stored URL has no fragment" \
  grep -qF '"https://example.com/dav/"' "${store}/caldav/instances/work.json"

fresh="$(urls | grep -c '^https://example\.com/dav/#check-[0-9a-f]\{16\}$' || true)"
distinct="$(urls | sort -u | wc -l | tr -d ' ')"
if [ "$fresh $distinct" = "2 2" ]; then ok "image: each caldav check sends its own login"; else bad "image: caldav's X-Caldav-Url: $(urls)"; fi

for text in 'Welcome' '[]' '{"data":[]}' '{"status":"maybe"}'; do
  export PROBE_TEXT="$text"
  addon "$CALDAV" connect caldav --instance odd --json
  is "image: caldav answer ${text} is check_failed" 4 'last["error"] == "check_failed" and last["step"] == "check"'
  want "image: caldav answer ${text} stores nothing" no_instance caldav odd
done

# The shipped home-assistant add-on, its manifest and check.py as they are,
# against the stub Home Assistant. `is` holds the token to no output or argv.
unset PROBE_TEXT
export HA_TOKEN="$PASSWORD" PROBE_MODE=home
printf 'HOME_ASSISTANT_ENABLED=1\n' >> "${root}/.env"
HOME_VALUES='{"url":"http://127.0.0.1:18080","token":"'"$PASSWORD"'"}'
COUNTS='[(i["key"], i["count"]) for i in last["writeIncludes"]] == [("locks",2),("doors",1),("covers_other",1),("scripts",2)]'
# The level the bootstrap reads: a setting left at its default isn't stored.
home_is() {
  want "image: home-assistant $1: the stored access is $1" \
    python3 -c 'import json, sys
sys.exit(0 if json.load(open(sys.argv[1])).get("access", "read") == sys.argv[2] else 1)' \
    "${store}/home-assistant/instances/main.json" "$1"
}
# No entity or script name in what the last command printed or logged.
unnamed() {
  if grep -rqi 'zz' "$out" "$err" "$STUB_LOG" "$store"; then bad "$1: a name from the home"; else ok "$1: no name from the home"; fi
}

addon "$HOME_VALUES" connect home-assistant --instance main --json
is "image: home-assistant connects read-only with the counts" 0 "$STEPS and $COUNTS"
home_is read
unnamed "image: home-assistant connect"

addon "" check home-assistant --instance main --json
is "image: home-assistant check on the stored home" 0 'last["action"] == "check" and last["result"]["version"] == "2026.12.3" and last["result"]["entities"] == 4 and '"$COUNTS"
unnamed "image: home-assistant check"

addon "" access home-assistant --instance main write --json
is "image: home-assistant access write checks, then stores" 0 "$STEPS and last['action'] == 'access' and $COUNTS"
home_is write
want "image: home-assistant access write reloads" reloaded
unnamed "image: home-assistant access write"

addon "" access home-assistant --instance main read --json
is "image: home-assistant access read" 0 'last["action"] == "access" and "writeIncludes" not in last'
home_is read
want "image: home-assistant access read runs no check" not probed
want "image: home-assistant access read reloads" reloaded

export PROBE_MODE=home-admin
addon "$HOME_VALUES" connect home-assistant --instance office --json
is "image: home-assistant refuses an administrator's token" 4 'last["error"] == "admin_token" and last["step"] == "check"'
want "image: an administrator's token stores nothing" \
  [ -z "$(present "${store}/home-assistant/instances/office.json" "${store}/home-assistant/secrets/office.token")" ]
want "image: an administrator's token doesn't reload" not reloaded
unnamed "image: home-assistant refusal"

finish "OK addon.sh connection check"
