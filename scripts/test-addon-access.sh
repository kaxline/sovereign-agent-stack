#!/bin/sh
# `addon.sh access`, and the note `configure --instance` prints, against
# fixture add-ons and the shipped `actual` and `caldav` in a scratch ROOT, with
# host python3 and a stub docker that answers the connection check with a
# canned protocol line. The terminal cases are in test-addon-connect-tty.py.
#
#   sh scripts/test-addon-access.sh
# The probe lines are JSON, passed whole in the environment.
# shellcheck disable=SC2089,SC2090
set -eu

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${REPO}/scripts/lib/testkit.sh"
BASH_UNDER_TEST=bash
[ -x /bin/bash ] && BASH_UNDER_TEST=/bin/bash

tmp="$(cd "$(mktemp -d)" && pwd -P)"
holder=""
trap '[ -z "$holder" ] || kill "$holder" 2> /dev/null || true; rm -rf "$tmp"' EXIT
root="${tmp}/stack"
addons="${tmp}/fix/addons"
mkdir -p "${tmp}/bin" "${tmp}/out" "${tmp}/hosttmp" "$addons"
# scripts/budget.sh: actual's manifest names it as its connect hook.
testkit_addon_stack "$root" scripts/sync-profiles.sh scripts/budget.sh
cp "${REPO}/scripts/fixtures/addons-cli/docker-compose.yml" "${root}/docker-compose.yml"
# The first line for a flag wins, so caldav's from the example goes first.
grep -v '^CALDAV_MCP_ENABLED=' "${REPO}/.env.example" > "${root}/.env"
printf 'COMPOSE_PROJECT_NAME=fixtureproj\nKEYED_ADDON_ENABLED=1\nCALDAV_MCP_ENABLED=1\n' >> "${root}/.env"

# `keyed` has an access setting and a key per level, `plain` has one access
# level. `actual` (the level in `bind`, a connect hook) and `caldav` (in `bind`,
# a check) are the shipped ones.
python3 - "$addons" <<'PY'
import json, os, sys

def manifest(sid, settings, entry, writes):
    mcp = {"instances": {"name": sid + "-{slug}", **entry}, "transport": "http", "timeout": 60,
           "tools": ["list_things", "add_thing"], "profiles": {"default": "rw", "api-server": "ro"}}
    if writes:
        mcp["writeTools"] = ["add_thing"]
    return {
        "manifestVersion": 1, "id": "io.github.kaxline.stack." + sid, "version": "1.0.0",
        "title": sid, "tagline": "A fixture", "description": "A fixture add-on.",
        "builtin": {"flag": sid.upper() + "_ADDON_ENABLED", "profile": sid, "seed": False},
        "services": {"mcp": {"compose": sid + "-mcp", "port": 8080}},
        "instances": {"name": "account", "optional": True, "settings": settings,
                      "check": {"tool": "list_things"}},
        "mcp": mcp,
        "permissions": {"reads": [], "writes": [], "egress": ["internet"], "exposesToAgent": False},
        "store": {"dataLeaves": "Nothing."},
    }

url = {"type": "url", "label": "Server URL"}
keyed = manifest("keyed", {
    "url": url,
    "access": {"type": "choice", "options": ["read", "write"], "default": "read", "label": "Access"},
    "key_ro": {"type": "secret", "optional": True, "label": "Read-only API key"},
    "key_rw": {"type": "secret", "optional": True, "label": "Read-write API key"},
}, {"url": "{setting:url}/mcp", "access": "{setting:access}",
    "auth": {"header": "Authorization", "scheme": "Bearer", "secret": {"ro": "key_ro", "rw": "key_rw"}}}, True)
plain = manifest("plain", {"url": url}, {"url": "{setting:url}/mcp"}, False)
for m in (keyed, plain):
    sid = m["id"].rsplit(".", 1)[1]
    os.makedirs(f"{sys.argv[1]}/{sid}")
    with open(f"{sys.argv[1]}/{sid}/addon.json", "w") as out:
        out.write(json.dumps(m, indent=2) + "\n")
PY
# actual's data paths and prepare hook need the real compose files; the rest of
# its manifest is used as shipped.
mkdir -p "${addons}/actual"
python3 - "${REPO}/addons/actual/addon.json" "${addons}/actual/addon.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
del m["data"], m["hooks"]
with open(sys.argv[2], "w") as out:
    out.write(json.dumps(m, indent=2) + "\n")
PY
cp -R "${REPO}/addons/caldav" "${addons}/caldav"
mkdir -p "${root}/addons/caldav"
cp "${REPO}/addons/caldav/check.py" "${root}/addons/caldav/check.py"

# docker stub. The check's container prints PROBE_LINE; a bootstrap exits
# BOOT_EXIT. It and vault.sh note in LOCK_SEEN whether the add-on lock was held.
cat > "${tmp}/bin/docker" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${STUB_LOG}"
held() { if [ -L "${LOCK}" ]; then echo "$1 locked" >> "${LOCK_SEEN}"; else echo "$1 unlocked" >> "${LOCK_SEEN}"; fi; }
case "$*" in
  "compose run "*" hermes -I /stack/addon_probe.py")
    held probe
    cat > "${PROBE_REQUEST}"
    printf '%s\n' "${PROBE_LINE}"
    case "${PROBE_LINE}" in *'"phase":"error"'*) exit 1 ;; esac ;;
  "compose run "*bootstrap) held bootstrap; exit "${BOOT_EXIT:-0}" ;;
esac
exit 0
STUB
cat > "${tmp}/bin/uname" <<'STUB'
#!/bin/sh
echo Darwin
STUB
cat > "${root}/scripts/vault.sh" <<'STUB'
#!/bin/sh
printf 'vault.sh %s\n' "$*" >> "${STUB_LOG}"
if [ -L "${LOCK}" ]; then echo "vault locked" >> "${LOCK_SEEN}"; else echo "vault unlocked" >> "${LOCK_SEEN}"; fi
exit "${VAULT_EXIT:-0}"
STUB
chmod +x "${tmp}/bin/docker" "${tmp}/bin/uname" "${root}/scripts/vault.sh"

store="${root}/data/addons"
export TMPDIR="${tmp}/hosttmp"
export PATH="${tmp}/bin:${PATH}"
export STACK_PYTHON=host
export ADDONS_DIR="$addons"
export STUB_LOG="${tmp}/stub.log"
export PROBE_REQUEST="${tmp}/request.json"
export LOCK="${store}/.lock"
export LOCK_SEEN="${tmp}/lock-seen"
unset ASSISTANT_DATA_ROOT COMPOSE_PROJECT_NAME PROBE_LINE BOOT_EXIT VAULT_EXIT 2> /dev/null || true

KEY_RO="key-ro-91ac44"
KEY_RW="key-rw-37bd02"
OK_LINE='{"phase":"done","result":{"version":"1.2.3"},"writeIncludes":[{"key":"locks","label":"locks","count":2}]}'
DOWN_LINE='{"phase":"error","error":"server_unreachable","message":"No answer."}'
export PROBE_LINE="$OK_LINE"

# instance SID SLUG JSON [SECRET=VALUE...]: a stored instance, alone.
instance() {
  dir="${store}/$1"
  mkdir -p "${dir}/instances" "${dir}/secrets"
  rm -f "${dir}/instances/$2.json" "${dir}/secrets/$2".*
  printf '%s\n' "$3" > "${dir}/instances/$2.json"
  slug_="$2"
  shift 3
  for pair in "$@"; do printf '%s' "${pair#*=}" > "${dir}/secrets/${slug_}.${pair%%=*}"; done
}
keyed() { instance keyed main "$1" "key_ro=${KEY_RO}" "key_rw=${KEY_RW}"; }
URL='{"url":"http://192.0.2.10:8080"}'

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
  : > "$LOCK_SEEN"
  rm -f "$PROBE_REQUEST"
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" "$@" < "${tmp}/stdin" > "$out" 2> "$err" || rc=$?
}
access() { sid="$1" slug="$2"; shift 2; addon "" access "$sid" --instance "$slug" "$@"; }
shown() { sed 's/^/    /' "$out" "$err"; }
# is NAME RC EXPR: the exit status is RC, and EXPR holds over `lines` (the
# parsed stdout lines), `last` and `steps` ((step, status) of setup lines).
# Every case also checks that no key is in the output or argv, that the lock
# was held wherever a stub looked, and that no lock or scratch directory is left.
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
  if grep -qF -e "$KEY_RO" -e "$KEY_RW" "$out" "$err" "$STUB_LOG"; then bad "$1: a key is in the output or argv"; fi
  if grep -q ' unlocked$' "$LOCK_SEEN"; then bad "$1: ran without the lock: $(cat "$LOCK_SEEN")"; fi
  left="$(if [ -L "$LOCK" ]; then echo lock; fi)$(ls -A "${tmp}/hosttmp")"
  [ -z "$left" ] || bad "$1: left behind: ${left}"
}
# stored SID SLUG EXPR: EXPR holds over `v`, the instance file.
stored() {
  python3 -c 'import json, sys
v = json.load(open(sys.argv[1]))
sys.exit(0 if eval(sys.argv[2]) else 1)' "${store}/$1/instances/$2.json" "$3" 2> /dev/null
}
# want NAME CMD...: CMD succeeds.
want() {
  name="$1"
  shift
  if "$@"; then ok "$name"; else bad "$name"; sed 's/^/    /' "$STUB_LOG"; fi
}
not() { ! "$@"; }
probed() { grep -q ' hermes -I /stack/addon_probe.py$' "$STUB_LOG"; }
reloads() { [ "$(grep -c 'vault.sh reload-plugins' "$STUB_LOG")" = "$1" ]; }
# untouched NAME JSON: the keyed instance still holds JSON and nothing reloaded.
untouched() {
  want "$1: nothing stored" [ "$(cat "${store}/keyed/instances/main.json")" = "$2" ]
  want "$1: no reload" reloads 0
}
STORE_STEPS='[("register","running"),("register","done"),("reload","running"),("reload","done")]'
CHECK_STEPS='[("check","running"),("check","done")]'
RO_BIND='{"default":"ro","browser":"ro"}'

# --- an access setting ---------------------------------------------------------
keyed "$URL"
access keyed main write --json
is "write: check, store, reload" 0 "steps == $CHECK_STEPS + $STORE_STEPS and last['action'] == 'access' and last['id'] == 'keyed' and last['mcp'] == [] and last['writeIncludes'] == [{'key': 'locks', 'label': 'locks', 'count': 2}] and last['result'] == {'version': '1.2.3'} and 'checked' not in last"
want "write: stored in the access setting" stored keyed main "v == {'url': 'http://192.0.2.10:8080', 'access': 'write'}"
want "write: one reload" reloads 1
want "write: the lock is held from the check to the end of the reload" \
  [ "$(cut -d ' ' -f 1 "$LOCK_SEEN" | tr '\n' ' ')" = "probe bootstrap bootstrap vault " ]

access keyed main write --json
is "write again: the same level stores and reloads" 0 "steps == $CHECK_STEPS + $STORE_STEPS"
want "write again: one reload" reloads 1

export PROBE_LINE="$DOWN_LINE"
access keyed main read --json
is "read with the server down" 0 "steps == $STORE_STEPS and 'writeIncludes' not in last and 'checked' not in last"
want "read: stored" stored keyed main "v['access'] == 'read'"
want "read: no probe" not probed
want "read: one reload" reloads 1

keyed "$URL"
access keyed main write --json
is "write with the server down fails at step check" 4 'last["error"] == "server_unreachable" and last["step"] == "check"'
untouched "write with the server down" "$URL"
export PROBE_LINE="$OK_LINE"

access keyed main
if [ "$rc" = 2 ] && grep -q '^error: usage: ' "$err"; then ok "no level is a usage error"; else bad "no level is a usage error"; shown; fi
access keyed main admin --json
is "another level is bad_input" 2 'last["error"] == "bad_input"'
access keyed main read write --json
is "two levels are bad_input" 2 'last["error"] == "bad_input"'
untouched "a usage error" "$URL"

access keyed main write
if [ "$rc" = 0 ] && [ ! -s "$out" ] && probed && reloads 1 && grep -q '^Connected\.$' "$err" \
  && grep -q '^keyed main now has write access\.$' "$err" && ! grep -q 'Let the agent' "$err"; then
  ok "no terminal and no --json: write applies without asking"
else
  bad "no terminal and no --json: write applies without asking"
  shown
fi

# --- refusals, all before the server is contacted ------------------------------
instance keyed main "$URL" "key_ro=${KEY_RO}"
access keyed main write --json
is "write with no read-write key" 2 'last["error"] == "bad_input" and last["step"] is None and "Read-write API key" in last["message"]'
untouched "write with no read-write key" "$URL"
want "write with no read-write key: no probe" not probed

instance keyed main "$URL" "key_rw=${KEY_RW}"
access keyed main read --json
is "read with no read-only key" 2 'last["error"] == "bad_input" and "Read-only API key" in last["message"]'
untouched "read with no read-only key" "$URL"

SHARED='{"endpoint":"http://192.0.2.5:8080","access":"read","bind":{"default":"ro"}}'
instance keyed main "$SHARED" "key_ro=${KEY_RO}"
access keyed main write --json
is "shared read-only refuses write" 2 'last["error"] == "bad_input" and "read-only" in last["message"]'
untouched "shared read-only" "$SHARED"
want "shared read-only: no probe" not probed

instance plain main "$URL"
access plain main write --json
is "a one-level add-on" 2 'last["error"] == "bad_input" and "one access level" in last["message"]'
want "a one-level add-on: nothing stored" [ "$(cat "${store}/plain/instances/main.json")" = "$URL" ]
want "a one-level add-on: no reload" reloads 0

access keyed nobody write --json
is "an unknown slug is not_found" 2 'last["error"] == "not_found"'
access nothing main write --json
is "an unknown add-on is bad_input" 2 'last["error"] == "bad_input"'

for bind in '{}' '{"api-server":"ro"}'; do
  NOBODY='{"url":"http://192.0.2.10:8080","bind":'"$bind"'}'
  keyed "$NOBODY"
  access keyed main write --json
  is "write with bind ${bind}" 2 'last["error"] == "bad_input" and last["message"].startswith("bind: ")'
  untouched "write with bind ${bind}" "$NOBODY"
  want "write with bind ${bind}: no probe" not probed
done

# --- an access setting and a stored bind --------------------------------------
# level PROFILE: "on:<the key the bootstrap's plan gives PROFILE>:<write tool>", or off.
level() {
  KEYED_ADDON_ENABLED=1 python3 "${REPO}/scripts/lib/addon_manifest.py" instances-plan "$addons" "$store" "$1" \
    | awk -F'|' '$1 == "keyed-main" { if ($3 != 1) { print "off"; next }
        n = split($6, part, "."); print "on:" part[n] ":" (index(" " $13 " ", " add_thing ") ? "add" : "noadd") }'
}
keyed '{"url":"http://192.0.2.10:8080","bind":{"default":"ro","api-server":"ro"}}'
want "a ro bind starts at the read-only key" [ "$(level default)" = "on:key_ro:noadd" ]
access keyed main write --json
is "access setting and a ro bind: write" 0 "steps == $CHECK_STEPS + $STORE_STEPS"
want "ro bind: the plan gives default write access" [ "$(level default)" = "on:key_rw:add" ]
want "ro bind: api-server stays read-only" [ "$(level api-server)" = "on:key_ro:noadd" ]
access keyed main read --json
want "read lowers it" [ "$(level default)" = "on:key_ro:noadd" ]
want "read leaves the bind" stored keyed main "v['bind'] == {'default': 'rw', 'api-server': 'ro'} and v['access'] == 'read'"

keyed '{"url":"http://192.0.2.10:8080","bind":{"default":"ro"}}'
access keyed main write --json
want "a narrower bind: no profile is added" stored keyed main "v['bind'] == {'default': 'rw'}"
want "a narrower bind: api-server gets nothing" [ "$(level api-server)" = "off" ]

# --- xtrace ----------------------------------------------------------------------
keyed "$URL"
: > "$STUB_LOG"
: > "$LOCK_SEEN"
rc=0
out="${tmp}/out/xtrace"
err="${tmp}/out/xtrace.err"
"$BASH_UNDER_TEST" -x "${root}/scripts/addon.sh" access keyed --instance main write --json > "$out" 2> "$err" < /dev/null || rc=$?
is "access under bash -x traces no key" 0 'last["action"] == "access"'

# --- an endpoint instance: no check, the level in bind -------------------------
instance keyed main '{"endpoint":"http://192.0.2.5:8080","access":"write","bind":{"default":"ro"}}' \
  "key_ro=${KEY_RO}" "key_rw=${KEY_RW}"
access keyed main write --json
is "endpoint: write" 0 "steps == $STORE_STEPS and 'checked' not in last"
want "endpoint: no probe" not probed
want "endpoint: in bind, with no api-server added" stored keyed main "v['bind'] == {'default': 'rw'} and v['access'] == 'write'"

# --- bind ----------------------------------------------------------------------
instance actual home '{"server":"local","sync_id":"made-up-id"}' "session_token=tok-synthetic"
access actual home write --json
is "actual: write" 0 "steps == $STORE_STEPS and 'checked' not in last"
want "actual: the bind budget.sh access writes" \
  stored actual home "v['bind'] == {'default': 'rw', 'browser': 'rw', 'api-server': 'ro'}"
want "actual: a connect hook means no probe" not probed
want "actual: one reload" reloads 1
access actual home read --json
want "actual: read" stored actual home "v['bind'] == {'default': 'ro', 'browser': 'ro', 'api-server': 'ro'}"

instance actual home '{"endpoint":"http://192.0.2.5:8080","access":"write","bind":{"default":"ro","browser":"ro"}}' \
  "endpoint_ro=${KEY_RO}" "endpoint_rw=${KEY_RW}"
access actual home write --json
is "actual shared by another stack" 0 "steps == $STORE_STEPS"
want "shared: api-server stays absent" stored actual home "v['bind'] == {'default': 'rw', 'browser': 'rw'}"

instance caldav work '{"url":"https://example.com/dav/","username":"alice-example"}' "password=${KEY_RO}"
access caldav work read --json
is "caldav: read" 0 "steps == $STORE_STEPS"
want "caldav: bind at ro" stored caldav work "v['bind'] == $RO_BIND"
access caldav work write --json
is "caldav: write is checked" 0 "steps == $CHECK_STEPS + $STORE_STEPS"
want "caldav: bind at rw" stored caldav work "v['bind'] == {'default': 'rw', 'browser': 'rw'}"

# --- the add-on's own service is off --------------------------------------------
sed 's/^KEYED_ADDON_ENABLED=1$/KEYED_ADDON_ENABLED=0/' "${root}/.env" > "${tmp}/env" && cp "${tmp}/env" "${root}/.env"
keyed '{"url":"http://keyed-mcp:8080"}'
access keyed main write --json
is "off, own service: stored unchecked" 0 "steps == $STORE_STEPS and last['checked'] is False"
want "off, own service: stored" stored keyed main "v['access'] == 'write'"
want "off, own service: no probe" not probed

# --- the reload fails ------------------------------------------------------------
STILL='is stored but Hermes still has the old tools'
keyed "$URL"
export BOOT_EXIT=1
access keyed main write --json
is "a failed bootstrap" 1 'last["error"] == "compose_failed" and last["step"] == "reload" and "write access '"$STILL"'" in last["message"] and "again" in last["message"]'
want "a failed bootstrap: the level stays" stored keyed main "v['access'] == 'write'"
unset BOOT_EXIT
export VAULT_EXIT=1
access keyed main read --json
is "a failed reload-plugins" 4 'last["error"] == "command_failed" and "read access '"$STILL"'" in last["message"] and "again" in last["message"]'
want "a failed reload-plugins: the level stays" stored keyed main "v['access'] == 'read'"
unset VAULT_EXIT

# --- the lock ---------------------------------------------------------------------
keyed "$URL"
sleep 30 &
holder=$!
ln -s "$holder" "$LOCK"
access keyed main write --json
if [ "$rc" = 1 ] && grep -q '"error":"busy"' "$out" && ! probed && reloads 0; then ok "a held lock is busy"; else bad "a held lock is busy"; shown; fi
kill "$holder"
wait "$holder" 2> /dev/null || true
holder=""
rm -f "$LOCK"

# --- configure --instance ---------------------------------------------------------
NOTE="note: Hermes isn't reloaded; addon.sh access does both"
# note NAME JSON WANT: configure exits 0 with no stdout, and stderr is WANT.
note() {
  addon "$2" configure keyed --instance main
  if [ "$rc" = 0 ] && [ ! -s "$out" ] && [ "$(cat "$err")" = "$3" ] && reloads 0; then ok "$1"; else bad "$1: exit ${rc}"; shown; fi
}
keyed "$URL"
note "configure with access prints the note" '{"access":"write"}' "$NOTE"
note "configure with bind prints the note" '{"bind":{"default":"rw"}}' "$NOTE"
note "configure with neither prints nothing" '{"url":"http://192.0.2.11:8080"}' ""
addon '{"access":"admin"}' configure keyed --instance main
if [ "$rc" = 2 ] && ! grep -qF "$NOTE" "$err"; then ok "a refused configure prints no note"; else bad "a refused configure prints no note"; shown; fi
instance actual home '{"server":"local","sync_id":"made-up-id"}'
addon '{"bind":{"default":"rw"}}' configure actual --instance home
if [ "$rc" = 0 ] && [ ! -s "$out" ] && [ "$(cat "$err")" = "$NOTE" ]; then ok "configure with bind on an add-on with no access setting"; else bad "configure with bind on an add-on with no access setting"; shown; fi

finish "OK addon.sh access"
