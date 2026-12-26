#!/usr/bin/env bash
# scripts/todo.sh key (member keys for Boundary) against a stub Vikunja on
# 127.0.0.1: create, list and revoke on the bundled server (main) and on a
# remote instance with --owner-stdin, and each error the contract names.
# Docker is a stub; python3 is a wrapper that logs its argv and runs the real
# one. Uses a temp .env and data root and host python3, and never touches the
# real stack.
#
# Every token and password is a recognisable string; the test fails when one
# reaches stderr or the argv of docker or python3, or stdout of any command but
# create (whose done line carries the new token by design). Every --json run's
# stdout goes through assert_json_lines.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
todo="${ROOT}/scripts/todo.sh"
tmp="$(cd "$(mktemp -d)" && pwd -P)"
SERVER_PID=""
cleanup() {
  [ -z "$SERVER_PID" ] || kill "$SERVER_PID" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT

REAL_PYTHON="$(command -v python3)"
export STACK_PYTHON=host
export ENV_FILE="$tmp/.env"
export ASSISTANT_DATA_ROOT="$tmp/data"
export TMPDIR="$tmp/tmpdir"
mkdir -p "$ASSISTANT_DATA_ROOT" "$TMPDIR" "$tmp/bin"
store="$ASSISTANT_DATA_ROOT/addons/vikunja"

PW=abcdef0123456789abcdef0123456789abcdef0123456789

# --- stubs ---
cat > "$tmp/server.py" <<'PY'
import json, re, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

LOGINS = {("keith", sys.argv[3]): "jwt-local-SECRET", ("owner", "ownerpw-SECRET-1"): "jwt-owner-SECRET"}
TYPED = {"tasks": ["read_all", "read_one", "create", "update", "delete"],
         "projects": ["read_all", "read_one", "create", "update"]}
P = "/api/v1/projects/:project"
V = P + "/views/:view"
ROUTES = {"projects": {
    "b1": {"method": "GET", "path": V + "/buckets"}, "b2": {"method": "GET", "path": V + "/buckets/tasks"},
    "b3": {"method": "PUT", "path": V + "/buckets"}, "b4": {"method": "POST", "path": V + "/buckets/:bucket"},
    "b5": {"method": "DELETE", "path": V + "/buckets/:bucket"}, "b6": {"method": "POST", "path": V + "/buckets/:bucket/tasks"}}}
# Tokens per account JWT. id 900 is one of Hermes' own.
state = {jwt: [{"id": 900, "title": "assistant-hermes-rw"}] for jwt in LOGINS.values()}
state["next"] = 1
perms = {}


class H(BaseHTTPRequestHandler):
    def send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n) if n else b""
        body = json.loads(raw) if raw else None
        url = urlsplit(self.path)
        path = url.path
        if path == "/__perms":
            return self.send(200, perms)
        if path == "/api/v1/login":
            jwt = LOGINS.get((body.get("username"), body.get("password")))
            return self.send(200, {"token": jwt}) if jwt else self.send(401, {"message": "no"})
        jwt = self.headers.get("authorization", "").removeprefix("Bearer ")
        if jwt not in LOGINS.values():
            return self.send(401, {"message": "no"})
        if path == "/api/v2/mcp/info":
            return self.send(200, {"presets": {"typed": TYPED}})
        if path == "/api/v1/routes":
            return self.send(200, ROUTES)
        if path == "/api/v1/tokens" and self.command == "GET":
            return self.send(200, [dict(t) for t in state[jwt]])
        m = re.fullmatch(r"/api/v1/tokens/(\d+)", path)
        if m and self.command == "DELETE":
            state[jwt] = [t for t in state[jwt] if t["id"] != int(m.group(1))]
            return self.send(200, {"message": "ok"})
        if path == "/api/v1/tokens" and self.command == "PUT":
            tid = state["next"]
            state["next"] += 1
            state[jwt].append({"id": tid, "title": body["title"]})
            perms[body["title"]] = body["permissions"]
            perms[body["title"] + "#expires"] = body["expires_at"]
            tok = f"minted-SECRET{tid}" + ("x" * 600 if body["title"].startswith("member:long:") else "")
            return self.send(201, {"id": tid, "title": body["title"], "token": tok})
        return self.send(404, {"message": "nope"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), H)
open(sys.argv[2], "w").write(str(srv.server_port))
srv.serve_forever()
PY
"$REAL_PYTHON" -I "$tmp/server.py" x "$tmp/port" "$PW" > /dev/null 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do [ -s "$tmp/port" ] && break; sleep 0.1; done
[ -s "$tmp/port" ] || fail "the stub server did not start"
PORT="$(cat "$tmp/port")"
BASE="http://127.0.0.1:${PORT}"

export CALL_LOG="$tmp/calls.log"
cat > "$tmp/bin/python3" <<SH
#!/bin/sh
printf 'python3' >> "\$CALL_LOG"; printf ' %s' "\$@" >> "\$CALL_LOG"; printf '\n' >> "\$CALL_LOG"
case "\$*" in *vikunja_store*) [ -z "\${PY_FAIL:-}" ] || exit 7 ;; esac
exec "$REAL_PYTHON" "\$@"
SH
cat > "$tmp/bin/docker" <<'SH'
#!/bin/sh
printf 'docker' >> "$CALL_LOG"; printf ' %s' "$@" >> "$CALL_LOG"; printf '\n' >> "$CALL_LOG"
case "$*" in
  "info") exit 0 ;;
  "compose ps --status running --services") [ -n "${PROXY_DOWN:-}" ] || { echo vikunja; echo vikunja-proxy; } ;;
  *) echo "unexpected docker call: $*" >&2; exit 9 ;;
esac
SH
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"

# --- the store: main (bundled, account keith), team (remote), down (remote, nothing listens) ---
mkdir -p "$tmp/seed"
(umask 077 && printf '%s' "$PW" > "$tmp/seed/account_password" && printf 'tk-rw' > "$tmp/seed/token_rw" && printf 'tk-ro' > "$tmp/seed/token_ro")
VK_ACCOUNT=keith "$REAL_PYTHON" -I "${ROOT}/scripts/lib/vikunja_store.py" write-main "$tmp/seed" > /dev/null
ASSISTANT_DATA_ROOT="$ASSISTANT_DATA_ROOT" "$REAL_PYTHON" -I - "$ROOT" "$BASE" <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/scripts/lib")
import addon_store, os
m = json.load(open(sys.argv[1] + "/addons/vikunja/addon.json"))
root = Path(os.environ["ASSISTANT_DATA_ROOT"])
addon_store.apply_instance(m, root, "team", {"url": sys.argv[2], "access": "write", "token_rw": "tk-team"})
addon_store.apply_instance(m, root, "down", {"url": "http://127.0.0.1:9", "access": "write", "token_rw": "tk-down"})
# Stored as entered: addon.sh keeps the URL as connect received it.
addon_store.apply_instance(m, root, "slashed", {"url": sys.argv[2] + "/api/v2/mcp/", "access": "write", "token_rw": "tk-slashed"})
PY
[ -f "$store/instances/team.json" ] || fail "the test store has no instance team"

reset_log() { printf 'VIKUNJA_PORT=%s\nVIKUNJA_LOCAL_ENABLED=%s\n' "$PORT" "${1:-1}" > "$ENV_FILE"; : > "$CALL_LOG"; }
out="$tmp/out"; err="$tmp/err"
rc=0

# run STDIN-OR-"" ARGS...: runs todo.sh key ARGS --json (PLAIN=1: without
# --json), sets rc; stdout in $out.
run() {
  local input="$1" flag=--json
  shift
  [ -z "${PLAIN:-}" ] || flag=""
  : > "$CALL_LOG"
  rc=0
  if [ -n "$input" ]; then
    printf '%s' "$input" | "$todo" key "$@" $flag > "$out" 2> "$err" || rc=$?
  else
    "$todo" key "$@" $flag > "$out" 2> "$err" < /dev/null || rc=$?
  fi
  # Neither the password nor a token on stderr or in an argv.
  if cat "$err" "$CALL_LOG" | grep -Eq "SECRET|$PW"; then
    fail "key $*: a token or password reached stderr or an argv ($(grep -hE "SECRET|$PW" "$err" "$CALL_LOG" | head -2))"
  fi
  [ -z "$(ls -A "$TMPDIR")" ] || fail "key $*: temp files left behind"
  if [ -n "$flag" ]; then
    if [ "$rc" = 0 ]; then assert_json_lines "$out" "done"; else assert_json_lines "$out" error; fi
  fi
}
ok() { [ "$rc" = 0 ] || fail "key: exit $rc ($(cat "$out" "$err"))"; }
# fails CODE: the protocol's error line with that name and its exit status
# (2 for bad_input, bad_slug and not_found, else 4), and the stderr line.
fails() {
  local want=4
  case "$1" in bad_input | bad_slug | not_found) want=2 ;; esac
  [ "$rc" = "$want" ] || fail "want exit $want for $1, got $rc ($(cat "$out" "$err"))"
  "$REAL_PYTHON" -I -c '
import json, sys
v = json.loads(open(sys.argv[1]).read().splitlines()[-1])
assert v["phase"] == "error" and v["error"] == sys.argv[2], v
assert v["step"] is None and isinstance(v["message"], str) and v["logTail"] == [], v
' "$out" "$1" || fail "want error $1, got $(cat "$out")"
  grep -q '^\[todo\] ERROR: ' "$err" || fail "$1: no [todo] ERROR line on stderr ($(cat "$err"))"
  if grep -Eq "SECRET|$PW" "$out"; then fail "$1: the error line holds a secret"; fi
}
quiet() { [ "$(cat "$out")" = '{"phase":"done"}' ] || fail "want a bare done line ($(cat "$out"))"; }
json_get() { "$REAL_PYTHON" -I -c 'import json,sys; print(json.loads(open(sys.argv[1]).read().splitlines()[-1])[sys.argv[2]])' "$out" "$1"; }

OWNER='{"username":"owner","password":"ownerpw-SECRET-1"}'

# --- main: create, list, revoke ---
reset_log
run "" create --name alice --access write; ok
printf '%s' "$(cat "$out")" | grep -Eq '^\{"phase":"done","id":"[0-9]+","token":"minted-SECRET[0-9]+"\}$' || fail "create line: $(cat "$out")"
[ "$(wc -l < "$out" | tr -d ' ')" = 1 ] || fail "create prints one line"
alice_rw="$(json_get id)"
run "" create --name alice --access read; ok
alice_ro="$(json_get id)"
run "" create --name ab --access read; ok
ab_ro="$(json_get id)"

# The permission maps and expiry are Hermes' own: rw has write actions, ro only reads.
"$REAL_PYTHON" -I - "$BASE" <<'PY' || fail "token permissions or expiry"
import json, sys, urllib.request
p = json.load(urllib.request.urlopen(sys.argv[1] + "/__perms"))
rw, ro = p["member:alice:rw"], p["member:alice:ro"]
assert "create" in rw["tasks"] and rw["mcp"] == ["access"], rw
assert ro["tasks"] == ["read_all", "read_one"] and ro["mcp"] == ["access"], ro
assert "views_buckets" not in rw and any(a for a in rw["projects"] if a == "b3"), rw["projects"]
assert not any(a in ro["projects"] for a in ("b3", "b4", "b5", "b6")), ro["projects"]
assert p["member:alice:rw#expires"] == "2099-12-31T00:00:00Z"
PY

# keys_of NAME...: the "id:name" pairs of the last list line's keys.
keys_of() { "$REAL_PYTHON" -I -c '
import json, sys
v = json.loads(open(sys.argv[1]).read().splitlines()[-1])
assert sorted(v) == ["keys", "phase"], v
for k in v["keys"]:
    assert sorted(k) == ["id", "name"], k
    print(k["id"] + ":" + k["name"])
' "$out"; }

run "" list --name alice; ok
[ "$(keys_of | wc -l | tr -d ' ')" = 2 ] || fail "list alice: want two keys ($(cat "$out"))"
keys_of | grep -qx "${alice_rw}:alice" || fail "list lacks the rw key: $(cat "$out")"
keys_of | grep -qx "${alice_ro}:alice" || fail "list lacks the ro key: $(cat "$out")"
run "" list --name a; ok
[ "$(cat "$out")" = '{"phase":"done","keys":[]}' ] || fail "list a: $(cat "$out")"
run "" list --name ab; ok
[ "$(cat "$out")" = "{\"phase\":\"done\",\"keys\":[{\"id\":\"${ab_ro}\",\"name\":\"ab\"}]}" ] || fail "list ab: $(cat "$out")"
run "" list --name nobody; ok
[ "$(cat "$out")" = '{"phase":"done","keys":[]}' ] || fail "list nobody: $(cat "$out")"

# Without --json: the token alone, "id name" lines, nothing for revoke.
PLAIN=1 run "" create --name plain --access write; ok
[ "$(wc -l < "$out" | tr -d ' ')" = 1 ] || fail "plain create prints one line ($(cat "$out"))"
grep -Eqx 'minted-SECRET[0-9]+' "$out" || fail "plain create prints the token alone ($(cat "$out"))"
PLAIN=1 run "" list --name plain; ok
grep -Eqx '[0-9]+ plain' "$out" || fail "plain list: $(cat "$out")"
plain_id="$(cut -d' ' -f1 "$out")"
PLAIN=1 run "" revoke --id "$plain_id"; ok
[ ! -s "$out" ] || fail "plain revoke prints nothing ($(cat "$out"))"
PLAIN=1 run "" revoke --id "$plain_id"; [ "$rc" = 2 ] || fail "plain failure exits 2 ($rc)"
[ ! -s "$out" ] || fail "a plain failure prints nothing on stdout ($(cat "$out"))"
grep -q '^\[todo\] ERROR: ' "$err" || fail "a plain failure says so on stderr ($(cat "$err"))"

# A 600-character token comes through whole (the cut is for messages only).
run "" create --name long --access read; ok
long_token="$(json_get token)"
[ "${#long_token}" -gt 600 ] || fail "a long token was cut (${#long_token} characters)"
[ "${long_token#minted-SECRET}" != "$long_token" ] && [ "${long_token%xxxxxxxxxx}" != "$long_token" ] || fail "the long token changed"

# Hermes' own token is not a member key.
run "" revoke --id 900; fails not_found
run "" revoke --id 99999; fails not_found
run "" revoke --id abc; fails not_found
run "" revoke --id "$alice_rw"; ok
quiet
run "" list --name alice; ok
[ "$(keys_of | wc -l | tr -d ' ')" = 1 ] || fail "revoke removed exactly one key ($(cat "$out"))"
run "" revoke --id "$alice_rw"; fails not_found

# --- names ---
run "" create --name 'a b' --access read; fails bad_input
run "" create --name 'a:b' --access read; fails bad_input
run "" create --name $'bob\n' --access read; fails bad_input
run "" create --name "$(printf 'a%.0s' $(seq 1 65))" --access read; fails bad_input
run "" create --name "$(printf 'a%.0s' $(seq 1 64))" --access read; ok

# --- remote instance with --owner-stdin ---
run "$OWNER" create --name carol --access write --slug team --owner-stdin; ok
carol="$(json_get id)"
run "$OWNER" list --name carol --slug team --owner-stdin; ok
keys_of | grep -qx "${carol}:carol" || fail "remote list: $(cat "$out")"
# The owner's tokens are not main's: main sees none of carol's.
run "" list --name carol; ok
[ "$(cat "$out")" = '{"phase":"done","keys":[]}' ] || fail "main sees carol's key: $(cat "$out")"
run "$OWNER" revoke --id 900 --slug team --owner-stdin; fails not_found
run "$OWNER" revoke --id "$carol" --slug team --owner-stdin; ok
quiet
# A URL stored with a trailing slash or /api/v2/mcp signs in at the base.
run "$OWNER" create --name erin --access read --slug slashed --owner-stdin; ok
erin="$(json_get id)"
run "$OWNER" revoke --id "$erin" --slug slashed --owner-stdin; ok
quiet
# A remote instance without --owner-stdin is bad_input, exit 2.
run "" create --name carol --access write --slug team; fails bad_input
run "" list --name carol --slug team; fails bad_input
# An instance another stack shares is refused before a login is asked for.
printf '{"endpoint":"http://host.docker.internal:45123","access":"read","trust":"trusted"}' > "$store/instances/lent.json"
run "" list --name carol --slug lent; fails bad_input
grep -q 'shared by another stack' "$out" || fail "the shared refusal says why ($(cat "$out"))"
rm -f "$store/instances/lent.json"
run "not json" create --name carol --access write --slug team --owner-stdin; fails bad_input
run '{"username":"owner"}' create --name carol --access write --slug team --owner-stdin; fails bad_input
run '{"username":"owner","password":"wrong-SECRET"}' create --name carol --access write --slug team --owner-stdin; fails login_refused
run "$OWNER" create --name carol --access write --slug down --owner-stdin; fails server_unreachable
run "$OWNER" create --name carol --access write --slug nope --owner-stdin; fails not_found
# A local instance signs in with its stored account, not a login on stdin.
run "$OWNER" create --name carol --access write --owner-stdin; fails bad_input
run "" create --name carol --access write --slug Bad_1; fails bad_slug

# --- local_off and a refused stored login ---
reset_log 0
run "" create --name dave --access read; fails local_off
reset_log 1
PROXY_DOWN=1 run "" create --name dave --access read; fails local_off
run "" create --name dave --access read; ok
# A stored password the server no longer accepts.
printf 'badbad' > "$store/secrets/main.account_password"
run "" create --name dave --access read; fails login_refused

# A failure inside a captured helper ends the run with one error line, not two.
PY_FAIL=1 run "" create --name dave --access read; fails command_failed
[ "$(grep -c '"phase":"error"' "$out")" = 1 ] || fail "two error lines ($(cat "$out"))"

# --- usage errors are bad_input, exit 2 ---
run "" create --access read; fails bad_input
run "" create --name x --access admin; fails bad_input
run "" create --name x --access read --id 5; fails bad_input
run "" revoke --id 5 --name x; fails bad_input
run "" frob; fails bad_input
run "" create --name x --access read --bogus; fails bad_input

printf 'ok: todo.sh key\n'
