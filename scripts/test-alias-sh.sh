#!/usr/bin/env bash
# shellcheck disable=SC2015  # "A && B || fail" is the check: fail runs when either test is false
# scripts/alias.sh against the stub SimpleLogin and addy.io services in
# scripts/lib/fake_alias_service.py: connect (addon.sh's hook) with a good key,
# a wrong key, a stopped service, a private URL and an unknown extra mailbox;
# then list, disable, enable and delete on a stored instance, the refusal of an
# alias the stack didn't make, and a missing key file. Uses a temp .env and
# data root and host python3; python3 is a wrapper that logs its argv. The API
# key must reach no stdout, stderr or argv.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
alias_sh="${ROOT}/scripts/alias.sh"
tmp="$(cd "$(mktemp -d)" && pwd -P)"
PIDS=""
cleanup() {
  for p in $PIDS; do kill "$p" 2>/dev/null || true; done
  rm -rf "$tmp"
}
trap cleanup EXIT

KEY="TESTKEY-alias-5f3a"
REAL_PYTHON="$(command -v python3)"
export STACK_PYTHON=host
export ENV_FILE="$tmp/.env"
export ASSISTANT_DATA_ROOT="$tmp/data"
export TMPDIR="$tmp/tmpdir"
# The stubs listen on 127.0.0.1; this lets the client through to them.
export ALIAS_ALLOW_LOOPBACK=1
mkdir -p "$ASSISTANT_DATA_ROOT" "$TMPDIR" "$tmp/bin" "$tmp/out"
: > "$ENV_FILE"
store="$ASSISTANT_DATA_ROOT/addons/email-alias"

export CALL_LOG="$tmp/calls.log"
cat > "$tmp/bin/python3" <<SH
#!/bin/sh
printf 'python3' >> "\$CALL_LOG"; printf ' %s' "\$@" >> "\$CALL_LOG"; printf '\n' >> "\$CALL_LOG"
exec "$REAL_PYTHON" "\$@"
SH
chmod +x "$tmp/bin/python3"
export PATH="$tmp/bin:$PATH"

# start_fake SERVICE NAME: runs a stub, URL in $tmp/NAME.url, PID in $tmp/NAME.pid.
# The control file lets the test seed and read the stub's state.
start_fake() {
  cat > "$tmp/$2.py" <<PY
import json, sys, threading, time
sys.path.insert(0, "${ROOT}/scripts/lib")
import fake_alias_service as f
fake = f.start("$1", "$KEY")
open("$tmp/$2.url", "w").write(fake.url)
ctl = "$tmp/$2.ctl"
while True:
    # A command file: "seed NOTE" adds an alias, "dump" writes the state.
    try:
        cmd = open(ctl).read()
    except FileNotFoundError:
        time.sleep(0.05); continue
    import os; os.remove(ctl)
    if cmd.startswith("seed "):
        a = fake.add_alias(note=cmd[5:].strip())
        open("$tmp/$2.seeded", "w").write(a["id"])
    open("$tmp/$2.state", "w").write(json.dumps({"aliases": fake.aliases, "writes": fake.writes()}))
PY
  "$REAL_PYTHON" -I "$tmp/$2.py" > /dev/null 2>&1 &
  echo $! > "$tmp/$2.pid"
  PIDS="$PIDS $!"
  for _ in $(seq 1 50); do [ -s "$tmp/$2.url" ] && break; sleep 0.1; done
  [ -s "$tmp/$2.url" ] || fail "the $1 stub did not start"
}

# ctl NAME COMMAND: runs COMMAND in stub NAME and waits for its state file.
ctl() {
  rm -f "$tmp/$1.state"
  printf '%s' "$2" > "$tmp/$1.ctl"
  for _ in $(seq 1 50); do [ -s "$tmp/$1.state" ] && break; sleep 0.1; done
  [ -s "$tmp/$1.state" ] || fail "stub $1 did not answer $2"
}

# run NAME STDIN ARGS...: alias.sh ARGS with STDIN; stdout in out/NAME, stderr
# in out/NAME.err, exit status in $rc.
run() {
  local name="$1" input="$2"
  shift 2
  rc=0
  printf '%s' "$input" | "$alias_sh" "$@" > "$tmp/out/$name" 2> "$tmp/out/$name.err" || rc=$?
}

# field NAME EXPR: a Python expression over the last line `d` of out/NAME.
field() {
  "$REAL_PYTHON" -c 'import json,sys; d=json.loads(open(sys.argv[1]).read().splitlines()[-1]); print(eval(sys.argv[2]))' \
    "$tmp/out/$1" "$2"
}

start_fake simplelogin sl
start_fake addy addy
SL="$(cat "$tmp/sl.url")"
ADDY="$(cat "$tmp/addy.url")"

values() {  # values SERVICE URL KEY [EXTRA_JSON]
  printf '{"service":"%s","url":"%s","api_key":"%s"%s}' "$1" "$2" "$3" "${4:-}"
}

# --- connect ---
run c-ok "$(values simplelogin "$SL" "$KEY")" connect --slug home --json
[ "$rc" = 0 ] || fail "connect with the right key exits 0 ($rc): $(cat "$tmp/out/c-ok.err")"
assert_json_lines "$tmp/out/c-ok" "done"
[ "$(field c-ok 'd["account"], d["mcp"]')" = "('home', ['alias-home'])" ] \
  || fail "connect's done line: $(cat "$tmp/out/c-ok")"

run c-addy "$(values addy "$ADDY" "$KEY")" connect --slug shop --replace --json
[ "$rc" = 0 ] && [ "$(field c-addy 'd["mcp"]')" = "['alias-shop']" ] || fail "addy connect: $(cat "$tmp/out/c-addy")"

run c-bad "$(values simplelogin "$SL" wrong-key)" connect --slug home --json
assert_json_lines "$tmp/out/c-bad" error
[ "$rc" != 0 ] && [ "$(field c-bad 'd["error"]')" = login_refused ] || fail "wrong key: $(cat "$tmp/out/c-bad")"

run c-priv "$(values simplelogin "http://192.168.1.2" "$KEY")" connect --slug home --json
[ "$rc" = 2 ] && [ "$(field c-priv 'd["error"]')" = bad_input ] || fail "private url ($rc): $(cat "$tmp/out/c-priv")"

run c-nourl "$(values simplelogin "" "$KEY")" connect --slug home --json
[ "$rc" = 2 ] && [ "$(field c-nourl 'd["error"]')" = bad_input ] || fail "simplelogin without url: $(cat "$tmp/out/c-nourl")"

run c-box "$(values addy "$ADDY" "$KEY" ',"extra_mailbox":"nobody@example.org"')" connect --slug shop --json
[ "$(field c-box 'd["error"]')" = no_mailbox ] || fail "unknown extra_mailbox: $(cat "$tmp/out/c-box")"

run c-box-ok "$(values addy "$ADDY" "$KEY" ',"extra_mailbox":"second@example.org"')" connect --slug shop --json
[ "$rc" = 0 ] || fail "a verified extra_mailbox connects: $(cat "$tmp/out/c-box-ok")"

run c-slug "$(values addy "$ADDY" "$KEY")" connect --slug Bad_Slug --json
[ "$(field c-slug 'd["error"]')" = bad_slug ] || fail "bad slug: $(cat "$tmp/out/c-slug")"

run c-stdin "not json" connect --slug home --json
[ "$rc" = 2 ] && [ "$(field c-stdin 'd["error"]')" = bad_input ] || fail "stdin not JSON: $(cat "$tmp/out/c-stdin")"

run disc "" disconnect --slug home --json
[ "$rc" = 0 ] && [ "$(field disc 'd["account"], d["message"]')" = "('home', 'Aliases stay on the service')" ] \
  || fail "disconnect: $(cat "$tmp/out/disc")"

# --- client commands on a stored instance ---
mkdir -p "$store/instances" "$store/secrets"
printf '{\n  "service": "simplelogin",\n  "url": "%s"\n}\n' "$SL" > "$store/instances/home.json"
printf '%s' "$KEY" > "$store/secrets/home.api_key"
ctl sl "seed Created by the assistant stack for news.example.com on 2026-12-01"
mine="$(cat "$tmp/sl.seeded")"
ctl sl "seed my own alias"
own="$(cat "$tmp/sl.seeded")"

run l1 "" list --slug home --json
assert_json_lines "$tmp/out/l1" "done"
[ "$(field l1 '[(a["id"], a["origin"], a["created"], a["enabled"]) for a in d["aliases"]]')" \
  = "[('$mine', 'news.example.com', '2026-12-01', True)]" ] || fail "list: $(cat "$tmp/out/l1")"

run dis "" disable --slug home --id "$mine" --json
[ "$rc" = 0 ] && [ "$(field dis 'd["id"], d["enabled"]')" = "('$mine', False)" ] || fail "disable: $(cat "$tmp/out/dis")"
ctl sl dump
[ "$("$REAL_PYTHON" -c 'import json,sys; s=json.load(open(sys.argv[1])); print([a["enabled"] for a in s["aliases"] if a["id"]==sys.argv[2]])' "$tmp/sl.state" "$mine")" = "[False]" ] \
  || fail "disable reached the service"

run en "" enable --slug home --id "$mine" --json
[ "$rc" = 0 ] && [ "$(field en 'd["enabled"]')" = True ] || fail "enable: $(cat "$tmp/out/en")"

run del-own "" delete --slug home --id "$own" --json
[ "$rc" = 2 ] && [ "$(field del-own 'd["error"]')" = not_found ] || fail "delete of a foreign alias ($rc): $(cat "$tmp/out/del-own")"
ctl sl dump
"$REAL_PYTHON" -c 'import json,sys; s=json.load(open(sys.argv[1])); sys.exit(0 if any(a["id"]==sys.argv[2] for a in s["aliases"]) else 1)' \
  "$tmp/sl.state" "$own" || fail "the foreign alias was deleted"

run del "" delete --slug home --id "$mine" --json
[ "$rc" = 0 ] && [ "$(field del 'd["id"], d["deleted"]')" = "('$mine', True)" ] || fail "delete: $(cat "$tmp/out/del")"

run noid "" disable --slug home --json
[ "$rc" = 2 ] && [ "$(field noid 'd["error"]')" = bad_input ] || fail "disable without --id: $(cat "$tmp/out/noid")"

run noinst "" list --slug nobody --json
[ "$(field noinst 'd["error"]')" = not_found ] || fail "unknown instance: $(cat "$tmp/out/noinst")"

rm "$store/secrets/home.api_key"
run nokey "" list --slug home --json
assert_json_lines "$tmp/out/nokey" error
[ "$rc" = 2 ] && [ "$(field nokey 'd["error"]')" = bad_input ] && grep -q home "$tmp/out/nokey" \
  || fail "missing key file ($rc): $(cat "$tmp/out/nokey")"
if grep -q Traceback "$tmp/out/nokey" "$tmp/out/nokey.err"; then fail "a traceback reached the output"; fi

# --- the stub stopped ---
printf '%s' "$KEY" > "$store/secrets/home.api_key"
kill "$(cat "$tmp/sl.pid")"
sleep 0.3
run gone "" list --slug home --json
[ "$(field gone 'd["error"]')" = server_unreachable ] || fail "stopped service: $(cat "$tmp/out/gone")"
run c-gone "$(values simplelogin "$SL" "$KEY")" connect --slug home --json
[ "$(field c-gone 'd["error"]')" = server_unreachable ] || fail "connect to a stopped service: $(cat "$tmp/out/c-gone")"

run usage "" bogus
[ "$rc" = 2 ] && grep -q "alias.sh list" "$tmp/out/usage.err" || fail "usage: $(cat "$tmp/out/usage.err")"

# --- the key stays out of output and argv ---
if grep -rl "$KEY" "$tmp/out" "$CALL_LOG"; then fail "the API key reached output or argv"; fi
grep -q alias_cli.py "$CALL_LOG" || fail "alias.sh never ran alias_cli.py through python3"

echo "ok: alias.sh"
