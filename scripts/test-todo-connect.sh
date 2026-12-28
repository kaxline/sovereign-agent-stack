#!/usr/bin/env bash
# scripts/todo.sh's commands that write or check the add-on's instance store:
# connect and disconnect (addon.sh's hooks), migrate, and init, against a stub
# Vikunja (MCP and REST) on 127.0.0.1. Docker is a stub; curl and python3 are
# wrappers that log their argv and run the real ones. Uses a temp .env and
# data root and host python3, and never touches the real stack.
#
# Every token and password is a recognisable string; the test fails when one
# reaches stdout, stderr, a log, or the argv of docker, curl or python3
# (init's account create and password reset take the password with -p, the
# Vikunja CLI's only non-interactive form, so that path is not exercised).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
todo="${ROOT}/scripts/todo.sh"
tmp="$(cd "$(mktemp -d)" && pwd -P)"
SERVER_PID="" TLS_PID=""
cleanup() {
  [ -z "$SERVER_PID" ] || kill "$SERVER_PID" 2>/dev/null || true
  [ -z "$TLS_PID" ] || kill "$TLS_PID" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT

REAL_PYTHON="$(command -v python3)"
REAL_CURL="$(command -v curl)"
export STACK_PYTHON=host
export ENV_FILE="$tmp/.env"
export ASSISTANT_DATA_ROOT="$tmp/data"
export TMPDIR="$tmp/tmpdir"
mkdir -p "$ASSISTANT_DATA_ROOT" "$TMPDIR" "$tmp/bin"
store="$ASSISTANT_DATA_ROOT/addons/vikunja"

# --- stubs ---
cat > "$tmp/server.py" <<'PY'
import json, re, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

manifest = json.load(open(sys.argv[1]))
tools = manifest["mcp"]["tools"]
writes = set(manifest["mcp"]["writeTools"])
reads = [t for t in tools if t not in writes]
BEHAVIOUR = {  # token -> (status, tools listed)
    "tk-rw-SECRET": (200, tools), "tk-ro-SECRET": (200, reads),
    "tk-rowrite-SECRET": (200, tools), "tk-rwweak-SECRET": (200, reads),
    "tk-bad-SECRET": (401, None), "tk-404-SECRET": (404, None),
    "tk-405-SECRET": (405, None), "tk-403-SECRET": (403, None),
    "tk-nolist-SECRET": (200, None),
}
TYPED = {"tasks": ["read_all", "read_one", "create", "update", "delete"],
         "projects": ["read_all", "read_one", "create", "update"]}
P = "/api/v1/projects/:project"
V = P + "/views/:view"
ROUTES = {"projects": {
    "b1": {"method": "GET", "path": V + "/buckets"}, "b2": {"method": "GET", "path": V + "/buckets/tasks"},
    "b3": {"method": "PUT", "path": V + "/buckets"}, "b4": {"method": "POST", "path": V + "/buckets/:bucket"},
    "b5": {"method": "DELETE", "path": V + "/buckets/:bucket"}, "b6": {"method": "POST", "path": V + "/buckets/:bucket/tasks"}}}
state = {"tokens": [], "next": 1}


class H(BaseHTTPRequestHandler):
    def send(self, status, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n) if n else b""
        body = json.loads(raw) if raw else None
        auth = self.headers.get("authorization", "")
        if self.path == "/api/v2/mcp" and self.command == "POST":
            status, listed = BEHAVIOUR.get(auth.removeprefix("Bearer "), (401, None))
            if status != 200:
                return self.send(status, {"message": "no"})
            if body["method"] == "tools/list" and listed is None:
                return self.send(200, {"jsonrpc": "2.0", "id": body["id"], "result": {}})
            if body["method"] == "initialize":
                msg = {"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": "2025-06-18"}}
            else:
                msg = {"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": t} for t in listed]}}
            return self.send(200, "event: message\ndata: " + json.dumps(msg) + "\n\n", "text/event-stream")
        if self.path == "/api/v1/login":
            return self.send(200, {"token": "jwt-SECRET"})
        if auth != "Bearer jwt-SECRET":
            return self.send(401, {"message": "no"})
        if self.path == "/api/v2/mcp/info":
            return self.send(200, {"presets": {"typed": TYPED}})
        if self.path == "/api/v1/routes":
            return self.send(200, ROUTES)
        if self.path == "/api/v1/tokens" and self.command == "GET":
            return self.send(200, [dict(t) for t in state["tokens"]])
        m = re.fullmatch(r"/api/v1/tokens/(\d+)", self.path)
        if m and self.command == "DELETE":
            state["tokens"] = [t for t in state["tokens"] if t["id"] != int(m.group(1))]
            return self.send(200, {"message": "ok"})
        if self.path == "/api/v1/tokens" and self.command == "PUT":
            tid = state["next"]
            state["next"] += 1
            state["tokens"].append({"id": tid, "title": body["title"]})
            return self.send(201, {"id": tid, "token": f"minted-SECRET{tid}"})
        return self.send(404, {"message": "nope"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), H)
open(sys.argv[2], "w").write(str(srv.server_port))
srv.serve_forever()
PY
"$REAL_PYTHON" -I "$tmp/server.py" "$ROOT/addons/vikunja/addon.json" "$tmp/port" > /dev/null 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do [ -s "$tmp/port" ] && break; sleep 0.1; done
[ -s "$tmp/port" ] || fail "the stub server did not start"
PORT="$(cat "$tmp/port")"
BASE="http://127.0.0.1:${PORT}"

export CALL_LOG="$tmp/calls.log"
cat > "$tmp/bin/curl" <<SH
#!/bin/sh
printf 'curl' >> "\$CALL_LOG"; printf ' %s' "\$@" >> "\$CALL_LOG"; printf '\n' >> "\$CALL_LOG"
for a in "\$@"; do
  case "\$a" in @*) cat "\${a#@}" >> "\$CALL_LOG.headers" ;; esac
done
if [ -n "\${CURL_FORCE_EXIT:-}" ]; then printf 000; exit "\$CURL_FORCE_EXIT"; fi
exec "$REAL_CURL" "\$@"
SH
cat > "$tmp/bin/python3" <<SH
#!/bin/sh
printf 'python3' >> "\$CALL_LOG"; printf ' %s' "\$@" >> "\$CALL_LOG"; printf '\n' >> "\$CALL_LOG"
exec "$REAL_PYTHON" "\$@"
SH
# docker: one account on the bundled server, and the calls compose makes.
cat > "$tmp/bin/docker" <<'SH'
#!/bin/sh
printf 'docker' >> "$CALL_LOG"; printf ' %s' "$@" >> "$CALL_LOG"; printf '\n' >> "$CALL_LOG"
case "$*" in
  "info") exit 0 ;;
  "compose ps --status running --services") echo vikunja; echo vikunja-proxy ;;
  *"user list"*) [ -n "${NO_USERS:-}" ] || printf '│ 1  │ keith │ keith@localhost.localdomain │ 2026-01-01 │\n' ;;
  "compose up -d --no-deps --force-recreate vikunja-proxy") ;;
  "compose exec -T vikunja-proxy nginx -s reload") ;;
  *"user create"*|*"user reset-password"*) ;;
  *) echo "unexpected docker call: $*" >&2; exit 9 ;;
esac
SH
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"

PW=abcdef0123456789abcdef0123456789abcdef0123456789
reset_env() {
  printf 'VIKUNJA_PORT=%s\n' "$PORT" > "$ENV_FILE"
  [ -z "${1:-}" ] || printf '%s\n' "$@" >> "$ENV_FILE"
  rm -rf "$ASSISTANT_DATA_ROOT" && mkdir -p "$ASSISTANT_DATA_ROOT"
  : > "$CALL_LOG"; : > "$CALL_LOG.headers"
}
out="$tmp/out"; err="$tmp/err"
last=""
# no_leak LABEL: no token or password in any output or logged argv, and no
# temp directory left behind.
no_leak() {
  if cat "$out" "$err" "$CALL_LOG" | grep -Eq "SECRET|$PW"; then
    fail "$1: a token or password reached stdout, stderr or an argv ($(grep -hE "SECRET|$PW" "$out" "$err" "$CALL_LOG" | head -2))"
  fi
  [ -z "$(ls -A "$TMPDIR")" ] || fail "$1: temp files left behind ($(ls "$TMPDIR"))"
}
jq_py() { "$REAL_PYTHON" -I -c 'import json,sys; v=json.load(open(sys.argv[1])); sys.exit(0 if eval(sys.argv[2]) else 1)' "$1" "$2"; }

# hook EXPECTED JSON ARGS...: pipes JSON to todo.sh ARGS; EXPECTED is "done" or
# the error name the last stdout line must carry. Stdout is only protocol lines
# (assert_json_lines), every setup line has a step, and the exit status is the
# error's (2 for bad_input, bad_slug and not_found, else 4).
hook() {
  local want="$1" json="$2" rc=0 wantrc=4
  shift 2
  : > "$CALL_LOG"
  printf '%s' "$json" | "$todo" "$@" > "$out" 2> "$err" || rc=$?
  no_leak "$* ($want)"
  if [ "$want" = "done" ]; then assert_json_lines "$out" "done"; else assert_json_lines "$out" error; fi
  "$REAL_PYTHON" -I -c '
import json, sys
for l in open(sys.argv[1]).read().splitlines():
    o = json.loads(l)
    if o["phase"] == "setup":
        assert isinstance(o.get("step"), str) and o["step"] and o["status"] in ("running", "done"), l
' "$out" || fail "$* ($want): a setup line has no step: $(cat "$out")"
  last="$(tail -1 "$out")"
  case "$want" in
    done) [ "$rc" = 0 ] || fail "$*: exit $rc for done ($(cat "$out" "$err"))"
      printf '%s' "$last" | grep -q '"phase":"done"' || fail "$*: want done, got $last" ;;
    *) case "$want" in bad_input | bad_slug | not_found) wantrc=2 ;; esac
      [ "$rc" = "$wantrc" ] || fail "$*: exit $rc for error $want, want $wantrc"
      printf '%s' "$last" | grep -q "\"error\":\"$want\"" || fail "$*: want $want, got $last"
      grep -q '^\[todo\] ERROR: ' "$err" || fail "$*: no [todo] ERROR line on stderr" ;;
  esac
}

# --- connect ---
reset_env VIKUNJA_LOCAL_ENABLED=1
before="$(find "$ASSISTANT_DATA_ROOT" | sort)"
c() { printf '{"url":"%s","access":"%s",%s}' "$1" "$2" "$3"; }
RW='"token_rw":"tk-rw-SECRET"'
RO='"token_ro":"tk-ro-SECRET"'

hook bad_slug "$(c "$BASE" write "$RW")" connect --slug Bad_1 --json
hook bad_input "$(c ftp://example.com write "$RW")" connect --slug team --json
hook bad_input "$(c "http://user:pw@example.com" write "$RW")" connect --slug team --json
hook bad_input "$(c "$BASE" write '"token_rw":"tk rw SECRET"')" connect --slug team --json
hook bad_input "$(c "$BASE" bogus "$RW")" connect --slug team --json
hook bad_input "$(c "$BASE" write "$RW,\"account\":\"keith\"")" connect --slug team --json
hook bad_input "$(c "$BASE" write "$RW,\"account_password\":\"$PW\"")" connect --slug team --json
grep -q 'set by todo.sh init' "$out" || fail "the account refusal points to init"
hook bad_input 'not json' connect --slug team --json
# access null or empty (omitting it means the manifest default, write): bad_input, exit 2.
hook bad_input '{"url":"'"$BASE"'","access":null,"token_rw":"tk-rw-SECRET"}' connect --slug team --json
grep -q 'access must be read or write' "$out" || fail "the missing access is named ($(cat "$out"))"
hook local_mismatch "$(c http://vikunja:3456 write "$RW")" connect --slug team --json
hook local_mismatch "$(c "$BASE" write "$RW,\"local\":true")" connect --slug team --json
reset_env VIKUNJA_LOCAL_ENABLED=0
hook local_off "$(c http://vikunja:3456 write "$RW,\"local\":true")" connect --slug main --json
reset_env VIKUNJA_LOCAL_ENABLED=1
hook missing_token "$(c "$BASE" write "$RO")" connect --slug team --json
hook missing_token "$(c "$BASE" read "$RW")" connect --slug team --json
hook missing_token "$(c "$BASE" write '"token_rw":""')" connect --slug team --json
hook login_refused "$(c "$BASE" write '"token_rw":"tk-bad-SECRET"')" connect --slug team --json
hook no_mcp "$(c "$BASE" write '"token_rw":"tk-404-SECRET"')" connect --slug team --json
hook no_mcp "$(c "$BASE" write '"token_rw":"tk-405-SECRET"')" connect --slug team --json
hook server_unreachable "$(c "$BASE" write '"token_rw":"tk-403-SECRET"')" connect --slug team --json
grep -q 'HTTP 403' "$out" || fail "an unexpected status is named ($(cat "$out"))"
hook server_unreachable "$(c http://127.0.0.1:9 write "$RW")" connect --slug team --json
# A server whose self-signed certificate the probe doesn't trust answers, so
# it is certificate_untrusted (AS-0526), with the address and curl's reason.
cat > "$tmp/tls.py" <<'PY'
import socketserver, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from testkit import serve_self_signed
srv = socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler)
if serve_self_signed(srv, Path(sys.argv[2])) is None:
    sys.exit(3)
Path(sys.argv[2], "port").write_text(str(srv.server_address[1]))
srv.serve_forever()
PY
mkdir -p "$tmp/tls"
"$REAL_PYTHON" -I "$tmp/tls.py" "$ROOT/scripts/lib" "$tmp/tls" > /dev/null 2>&1 &
TLS_PID=$!
for _ in $(seq 1 50); do [ -s "$tmp/tls/port" ] || ! kill -0 "$TLS_PID" 2>/dev/null || sleep 0.1; done
if [ -s "$tmp/tls/port" ]; then
  TLS_BASE="https://127.0.0.1:$(cat "$tmp/tls/port")"
  hook certificate_untrusted "$(c "$TLS_BASE" write "$RW")" connect --slug team --json
  grep -q "can't verify the certificate of Vikunja at ${TLS_BASE}" "$out" || fail "certificate_untrusted names the address ($(cat "$out"))"
  ! grep -q 'curl exit' "$out" || fail "certificate_untrusted carries curl's reason, not only the exit ($(cat "$out"))"
  kill "$TLS_PID" 2>/dev/null || true
else
  soft_skip "no openssl command: the certificate_untrusted connect check is left out"
fi
CURL_FORCE_EXIT=60 hook certificate_untrusted "$(c "$BASE" write "$RW")" connect --slug team --json
grep -q 'curl exit 60' "$out" || fail "without curl's text, certificate_untrusted names the exit ($(cat "$out"))"
CURL_FORCE_EXIT=35 hook server_unreachable "$(c "$BASE" write "$RW")" connect --slug team --json
CURL_FORCE_EXIT=28 hook timeout "$(c "$BASE" write "$RW")" connect --slug team --json
hook ro_can_write "$(c "$BASE" read '"token_ro":"tk-rowrite-SECRET"')" connect --slug team --json
grep -q 'tasks_create' "$out" || fail "ro_can_write names the write tools ($(cat "$out"))"
hook rw_cant_write "$(c "$BASE" write '"token_rw":"tk-rwweak-SECRET"')" connect --slug team --json
# A bad ro token is refused even when access is write and rw is fine.
hook login_refused "$(c "$BASE" write "$RW,\"token_ro\":\"tk-bad-SECRET\"")" connect --slug team --json
hook ro_can_write "$(c "$BASE" write "$RW,\"token_ro\":\"tk-rowrite-SECRET\"")" connect --slug team --json

hook no_mcp "$(c "$BASE" write '"token_rw":"tk-nolist-SECRET"')" connect --slug team --json
grep -q 'token_rw' "$out" || fail "no_mcp names the token ($(cat "$out"))"
hook no_mcp "$(c "$BASE" read '"token_ro":"tk-nolist-SECRET"')" connect --slug team --json
grep -q 'token_ro' "$out" || fail "no_mcp names token_ro ($(cat "$out"))"

hook "done" "$(c "$BASE" write "$RW,$RO")" connect --slug team --json
for st in check-token-rw check-token-ro check-tools-rw check-tools-ro; do
  grep -q "\"step\":\"$st\",\"status\":\"done\"" "$out" || fail "connect reports step $st ($(cat "$out"))"
done
printf '%s' "$last" | grep -qx '{"phase":"done","account":"team","mcp":\["todos-team"\]}' || fail "done line: $last"
[ "$(grep -c 'api/v2/mcp' "$CALL_LOG")" -ge 4 ] || fail "connect probes both tokens and lists their tools ($(cat "$CALL_LOG"))"
hook "done" "$(c "$BASE" read "$RO")" connect --slug team --replace --json
hook "done" "$(c "$BASE/" write "$RW")" connect --slug team --json
hook "done" "$(c "$BASE/api/v2/mcp" write "$RW")" connect --slug team --json
hook "done" "$(c "$BASE/api/v2/mcp/" read "$RO")" connect --slug team --json
grep -q "${BASE}/api/v2/mcp " "$CALL_LOG" || fail "the MCP path is added once ($(grep -h 'curl' "$CALL_LOG" | tail -1))"
grep -q "/api/v2/mcp/api/v2/mcp" "$CALL_LOG" && fail "the MCP path was doubled"
# The local server is probed on the published port, from the host.
hook "done" "$(c http://vikunja:3456 write "$RW,\"local\":true")" connect --slug main --json
grep -q "${BASE}/api/v2/mcp" "$CALL_LOG" || fail "the bundled server is probed on VIKUNJA_PORT"
grep -q 'vikunja:3456' "$CALL_LOG" && fail "the host probed the container name"
[ "$(find "$ASSISTANT_DATA_ROOT" | sort)" = "$before" ] || fail "connect writes nothing to the store"
grep -q 'Authorization: Bearer' "$CALL_LOG.headers" || fail "the token goes in a header file"

# --- disconnect ---
mkdir -p "$store/instances"
printf '{\n  "url": "%s",\n  "local": false\n}\n' "$BASE" > "$store/instances/team.json"
printf '{\n  "url": "http://vikunja:3456",\n  "local": true\n}\n' > "$store/instances/main.json"
hook "done" '' disconnect --slug team --json
printf '%s' "$last" | grep -q 'message' && fail "a remote disconnect has no note"
hook "done" '' disconnect --slug main --json
printf '%s' "$last" | grep -q 'account and its lists stay' || fail "a local disconnect says the account stays ($last)"
hook bad_slug '' disconnect --slug Bad_1 --json
rc=0
"$todo" connect --slug x < /dev/null > "$out" 2> "$err" || rc=$?
[ "$rc" = 2 ] || fail "connect without --json should exit 2 ($rc)"
[ ! -s "$out" ] || fail "connect without --json prints nothing on stdout ($(cat "$out"))"
grep -q '^\[todo\] ERROR: ' "$err" || fail "connect without --json says why on stderr"

# --- migrate ---
LEGACY_ENV=("VIKUNJA_MCP_ENABLED=1" "VIKUNJA_USERNAME=keith" "VIKUNJA_PASSWORD=$PW"
  "VIKUNJA_MCP_TOKEN_RO=legacy-ro-SECRET" "VIKUNJA_MCP_TOKEN_RW=legacy-rw-SECRET")
reset_env "${LEGACY_ENV[@]}"
"$todo" migrate > "$out" 2> "$err" || fail "migrate failed ($(cat "$out" "$err"))"
no_leak migrate
grep -qx 'VIKUNJA_LOCAL_ENABLED=1' "$ENV_FILE" || fail "migrate copies VIKUNJA_MCP_ENABLED to VIKUNJA_LOCAL_ENABLED"
grep -qx 'VIKUNJA_MCP_ENABLED=1' "$ENV_FILE" || fail "migrate leaves VIKUNJA_MCP_ENABLED"
for k in VIKUNJA_USERNAME VIKUNJA_PASSWORD VIKUNJA_MCP_TOKEN_RO VIKUNJA_MCP_TOKEN_RW; do
  grep -q "^$k=" "$ENV_FILE" && fail "migrate leaves $k in .env"
  grep -q "$k" "$err" || fail "migrate names $k in its log on stderr"
done
jq_py "$store/instances/main.json" 'v == {"url": "http://vikunja:3456", "local": True, "access": "write", "account": "keith"}' \
  || fail "instance main holds the bundled server ($(cat "$store/instances/main.json"))"
[ "$(cat "$store/secrets/main.token_rw")" = legacy-rw-SECRET ] || fail "token_rw moved"
[ "$(cat "$store/secrets/main.token_ro")" = legacy-ro-SECRET ] || fail "token_ro moved"
[ "$(cat "$store/secrets/main.account_password")" = "$PW" ] || fail "the password moved"
for f in token_rw token_ro account_password; do
  [ "$(mode_of "$store/secrets/main.$f")" = 600 ] || fail "main.$f is not 0600"
done
map="$store/proxy/login-map.conf"
[ "$(mode_of "$map")" = 600 ] || fail "the login map is not 0600"
want_json="{\"username\":\"keith\",\"password\":\"$PW\",\"long_token\":true}"
[ "$(cat "$map")" = "$(printf '"" '"'"'%s'"'"';\nmain '"'"'%s'"'"';' "$want_json" "$want_json")" ] || fail "login map content: $(cat "$map")"
# The proxy is running (the stub says so), so a map written by migrate is reloaded.
grep -qx 'docker compose exec -T vikunja-proxy nginx -s reload' "$CALL_LOG" || fail "migrate reloads a running vikunja-proxy ($(grep docker "$CALL_LOG"))"
# Idempotent: a second run changes nothing and moves nothing.
snap() { { cat "$ENV_FILE"; find "$store" -type f | sort | xargs cat; } | cksum; }
s1="$(snap)"
"$todo" migrate > "$out" 2> "$err" || fail "second migrate failed"
[ "$(snap)" = "$s1" ] || fail "a second migrate changed something"
grep -q 'Moved' "$err" && fail "a second migrate logs a move"
[ ! -s "$out" ] || fail "migrate prints nothing on stdout ($(cat "$out"))"
# A removed map is rebuilt from main.
rm "$map"
"$todo" migrate > "$out" 2> "$err"
[ -f "$map" ] || fail "migrate rebuilds a missing login map"

# --json runs end in exactly one done line, and an unknown command in an error line.
"$todo" migrate --json > "$out" 2> "$err" || fail "migrate --json failed ($(cat "$out" "$err"))"
assert_json_lines "$out" "done"
[ "$(cat "$out")" = '{"phase":"done"}' ] || fail "migrate --json: $(cat "$out")"
rc=0
"$todo" frob --json > "$out" 2> "$err" || rc=$?
[ "$rc" = 2 ] || fail "an unknown command exits 2 ($rc)"
assert_json_lines "$out" error
grep -q '"error":"bad_input"' "$out" || fail "an unknown command is bad_input ($(cat "$out"))"

# Flag defaults.
reset_env
"$todo" migrate > "$out" 2>&1
grep -qx 'VIKUNJA_LOCAL_ENABLED=0' "$ENV_FILE" || fail "with VIKUNJA_MCP_ENABLED unset the local flag is 0"
reset_env VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=0
"$todo" migrate > "$out" 2>&1
grep -qx 'VIKUNJA_LOCAL_ENABLED=0' "$ENV_FILE" || fail "an existing local flag is kept"
[ ! -e "$store/instances/main.json" ] || fail "no legacy keys, no instance"
# A partial set stays in .env for init to take over.
reset_env VIKUNJA_USERNAME=keith "VIKUNJA_PASSWORD=$PW"
"$todo" migrate > "$out" 2>&1
grep -q '^VIKUNJA_USERNAME=keith' "$ENV_FILE" || fail "a partial set is left in .env"
[ ! -e "$store/instances/main.json" ] || fail "a partial set writes no instance"
# A password that is not hex is stored, but the login map is not written.
reset_env VIKUNJA_MCP_ENABLED=1 VIKUNJA_USERNAME=keith 'VIKUNJA_PASSWORD=has space' \
  VIKUNJA_MCP_TOKEN_RO=legacy-ro-SECRET VIKUNJA_MCP_TOKEN_RW=legacy-rw-SECRET
"$todo" migrate > "$out" 2> "$err" || fail "migrate with a non-hex password failed"
[ "$(cat "$store/secrets/main.account_password")" = "has space" ] || fail "the odd password is stored"
[ ! -e "$map" ] || fail "no login map for a non-hex password"
grep -q 'login map not written' "$err" || fail "the refusal is logged ($(cat "$err"))"
# A complete local main is not overwritten; stale legacy keys are dropped.
reset_env "${LEGACY_ENV[@]}"
mkdir -p "$store/instances" "$store/secrets"
printf '{"url": "http://vikunja:3456", "local": true, "access": "write", "account": "other"}\n' > "$store/instances/main.json"
printf 'kept-SECRET' > "$store/secrets/main.token_rw"
printf 'kept-ro-SECRET' > "$store/secrets/main.token_ro"
printf 'kept-pw' > "$store/secrets/main.account_password"
"$todo" migrate > "$out" 2>&1
[ "$(cat "$store/secrets/main.token_rw")" = kept-SECRET ] || fail "migrate overwrote main's token"
grep -q '^VIKUNJA_PASSWORD=' "$ENV_FILE" && fail "stale legacy keys stay in .env"
# main.json without its secrets (a write that stopped half way): keys stay.
reset_env "${LEGACY_ENV[@]}"
mkdir -p "$store/instances"
printf '{"url": "http://vikunja:3456", "local": true, "access": "write", "account": "keith"}\n' > "$store/instances/main.json"
"$todo" migrate > "$out" 2> "$err" || fail "migrate with a half-written main failed"
no_leak "migrate half-written main"
grep -q '^VIKUNJA_MCP_TOKEN_RW=' "$ENV_FILE" || fail "legacy keys are kept while main lacks its secrets"
grep -q 'keeping' "$err" || fail "the kept keys are warned about ($(cat "$err"))"
# A remote main is left alone and the keys stay.
reset_env "${LEGACY_ENV[@]}"
mkdir -p "$store/instances" "$store/secrets"
printf '{"url": "https://vikunja.example.com", "local": false, "access": "write"}\n' > "$store/instances/main.json"
printf 'remote-rw-SECRET' > "$store/secrets/main.token_rw"
printf 'remote-ro-SECRET' > "$store/secrets/main.token_ro"
"$todo" migrate > "$out" 2> "$err" || fail "migrate with a remote main failed"
grep -q '^VIKUNJA_PASSWORD=' "$ENV_FILE" || fail "a remote main doesn't clear the legacy keys"
[ "$(cat "$store/secrets/main.token_rw")" = remote-rw-SECRET ] || fail "a remote main was overwritten"
jq_py "$store/instances/main.json" 'v["url"] == "https://vikunja.example.com"' || fail "a remote main's URL changed"

# --- init ---
# Account kept in instance main: the stub login accepts it, so init mints the
# tokens and stores them without creating or resetting anything.
reset_env VIKUNJA_MCP_ENABLED=0 VIKUNJA_LOCAL_ENABLED=1
mkdir -p "$store/instances" "$store/secrets"
printf '{"url": "http://vikunja:3456", "local": true, "access": "write", "account": "keith"}\n' > "$store/instances/main.json"
printf '%s' "$PW" > "$store/secrets/main.account_password"
"$todo" init --json > "$out" 2> "$err" || fail "init failed ($(cat "$out" "$err"))"
no_leak init
assert_json_lines "$out" "done"
[ "$(tail -1 "$out")" = '{"phase":"done","account":"keith","mcp":["todos-main"]}' ] || fail "init's done line: $(cat "$out")"
for st in account tokens store proxy; do
  grep -q "\"step\":\"$st\",\"status\":\"done\"" "$out" || fail "init reports step $st ($(cat "$out"))"
done
[ "$(cat "$store/secrets/main.token_rw")" = minted-SECRET1 ] || fail "init stores token_rw"
[ "$(cat "$store/secrets/main.token_ro")" = minted-SECRET2 ] || fail "init stores token_ro"
[ "$(mode_of "$store/secrets/main.token_rw")" = 600 ] || fail "token_rw is not 0600"
grep -qx 'VIKUNJA_MCP_ENABLED=1' "$ENV_FILE" || fail "init turns VIKUNJA_MCP_ENABLED on"
grep -qx 'VIKUNJA_LOCAL_ENABLED=1' "$ENV_FILE" || fail "init leaves VIKUNJA_LOCAL_ENABLED on"
grep -Eq '^VIKUNJA_(USERNAME|PASSWORD|MCP_TOKEN)' "$ENV_FILE" && fail "init writes no account or token to .env"
[ -f "$map" ] || fail "init writes the login map"
grep -qx 'docker compose up -d --no-deps --force-recreate vikunja-proxy' "$CALL_LOG" || fail "init recreates vikunja-proxy ($(grep docker "$CALL_LOG"))"
grep -Eq 'user (create|reset-password)' "$CALL_LOG" && fail "an account that logs in is left alone"
# A second run replaces the tokens by title.
"$todo" init --json > "$out" 2> "$err" || fail "second init failed"
no_leak "second init"
[ "$(cat "$store/secrets/main.token_rw")" = minted-SECRET3 ] || fail "a second init mints new tokens ($(cat "$store/secrets/main.token_rw"))"

# A stored password that is not hex still logs in; init replaces it through the
# CLI and stores the hex one before minting.
reset_env VIKUNJA_LOCAL_ENABLED=1
mkdir -p "$store/instances" "$store/secrets"
printf '{"url": "http://vikunja:3456", "local": true, "access": "write", "account": "keith"}\n' > "$store/instances/main.json"
printf 'has space' > "$store/secrets/main.account_password"
"$todo" init --json > "$out" 2> "$err" || fail "init with a non-hex password failed ($(cat "$out" "$err"))"
grep -q 'user reset-password' "$CALL_LOG" || fail "a non-hex password is reset through the CLI"
assert_json_lines "$out" "done"
grep -q "generated hex form" "$err" || fail "the reset says why ($(cat "$err"))"
grep -Eq '^[0-9a-f]{48}$' "$store/secrets/main.account_password" || fail "the stored password is hex ($(cat "$store/secrets/main.account_password"))"
# New account: the password is in main as soon as the CLI made it.
reset_env VIKUNJA_LOCAL_ENABLED=1
NO_USERS=1 "$todo" init --json > "$out" 2> "$err" || fail "init creating an account failed ($(cat "$out" "$err"))"
grep -q 'user create' "$CALL_LOG" || fail "init creates the account"
grep -Eq '^[0-9a-f]{48}$' "$store/secrets/main.account_password" || fail "the new password is stored"
case "$(cat "$store/secrets/main.token_rw")" in minted-SECRET*) ;; *) fail "tokens follow the create" ;; esac
# If minting fails after the create, the password is already stored.
reset_env VIKUNJA_LOCAL_ENABLED=1
printf 'VIKUNJA_PORT=9\nVIKUNJA_LOCAL_ENABLED=1\n' > "$ENV_FILE"
NO_USERS=1 "$todo" init --json > "$out" 2> "$err" && fail "init should fail without a server"
assert_json_lines "$out" error
grep -Eq '^[0-9a-f]{48}$' "$store/secrets/main.account_password" || fail "the password survives a failed token mint"
printf 'VIKUNJA_PORT=%s\nVIKUNJA_LOCAL_ENABLED=1\n' "$PORT" > "$ENV_FILE"

# Takeover: account and password still in .env, nothing in the store.
reset_env VIKUNJA_MCP_ENABLED=1 VIKUNJA_USERNAME=keith "VIKUNJA_PASSWORD=$PW"
"$todo" init --json > "$out" 2> "$err" || fail "init with an .env account failed ($(cat "$out" "$err"))"
no_leak "init takeover"
jq_py "$store/instances/main.json" 'v["account"] == "keith" and v["local"] is True' || fail "the .env account moved into main"
[ "$(cat "$store/secrets/main.account_password")" = "$PW" ] || fail "the .env password moved into main"
grep -q '^VIKUNJA_USERNAME=\|^VIKUNJA_PASSWORD=' "$ENV_FILE" && fail "init removes the .env account"

# The bundled server off: init touches nothing, starts nothing and exits 0.
reset_env VIKUNJA_MCP_ENABLED=0 VIKUNJA_LOCAL_ENABLED=0
"$todo" init --json > "$out" 2> "$err" || fail "init with the bundled server off failed ($(cat "$out" "$err"))"
assert_json_lines "$out" "done"
grep -q '"skipped":true' "$out" || fail "init with the server off says it was skipped ($(cat "$out"))"
grep -q '"mcp":\[\]' "$out" || fail "init with the server off registers no server ($(cat "$out"))"
grep -qx 'VIKUNJA_LOCAL_ENABLED=0' "$ENV_FILE" || fail "init leaves VIKUNJA_LOCAL_ENABLED off"
grep -qx 'VIKUNJA_MCP_ENABLED=0' "$ENV_FILE" || fail "init leaves VIKUNJA_MCP_ENABLED off"
grep '^docker ' "$CALL_LOG" | grep -Eq 'compose|user ' && fail "init with the server off calls docker compose ($(grep docker "$CALL_LOG"))"
[ ! -f "$store/instances/main.json" ] || fail "init with the server off writes no instance"
"$todo" init > "$out" 2> "$err" || fail "init without --json and the server off failed"
grep -q 'VIKUNJA_LOCAL_ENABLED' "$err" || fail "init says how to turn the server on on stderr ($(cat "$err"))"
[ ! -s "$out" ] || fail "init without --json prints nothing on stdout ($(cat "$out"))"

# A remote Vikunja named main is never overwritten by init.
reset_env VIKUNJA_LOCAL_ENABLED=1
mkdir -p "$store/instances" "$store/secrets"
printf '{"url": "https://vikunja.example.com", "local": false, "access": "read"}\n' > "$store/instances/main.json"
printf 'remote-ro-SECRET' > "$store/secrets/main.token_ro"
"$todo" init --json > "$out" 2> "$err" && fail "init over a remote main should fail"
assert_json_lines "$out" error
grep -q '"error":"bad_input","step":null' "$out" || fail "init over a remote main is bad_input at no step ($(cat "$out"))"
jq_py "$store/instances/main.json" 'v["url"] == "https://vikunja.example.com"' || fail "init changed a remote main"
[ "$(cat "$store/secrets/main.token_ro")" = remote-ro-SECRET ] || fail "init touched a remote main's token"

# connect refuses main unless it is the bundled server.
reset_env VIKUNJA_LOCAL_ENABLED=1
hook bad_input "$(c "$BASE" write "$RW")" connect --slug main --json
grep -q 'bundled server' "$out" || fail "the main refusal says why ($(cat "$out"))"

# The usage text names every command.
usage_text="$("$todo" --help)"
for w in prepare ensure init migrate connect disconnect open; do
  printf '%s' "$usage_text" | grep -q "$w" || fail "usage names $w"
done
# open is for the bundled server.
reset_env VIKUNJA_LOCAL_ENABLED=0
rc=0; "$todo" open < /dev/null > "$out" 2> "$err" || rc=$?
# shellcheck disable=SC2015  # fail never returns
[ "$rc" = 2 ] && grep -q 'VIKUNJA_LOCAL_ENABLED is off' "$err" || fail "open with the bundled server off is refused ($rc $(cat "$out" "$err"))"
# --json on a command without one, an unknown option and a missing value are
# one bad_input line, exit 2; no command prints usage, exit 2.
for args in "open --json" "ensure --json" "init --bogus --json" "connect --bogus --slug a --json" "connect --json --slug"; do
  rc=0
  # shellcheck disable=SC2086  # the words are the arguments
  "$todo" $args < /dev/null > "$out" 2> "$err" || rc=$?
  [ "$rc" = 2 ] || fail "todo.sh $args exits 2 ($rc)"
  assert_json_lines "$out" error
  grep -q '"error":"bad_input"' "$out" || fail "todo.sh $args is bad_input ($(cat "$out"))"
done
rc=0; "$todo" < /dev/null > "$out" 2> "$err" || rc=$?
[ "$rc" = 2 ] || fail "todo.sh with no command exits 2 ($rc)"
grep -q 'prepare' "$err" || fail "todo.sh with no command prints usage"
echo "ok: todo.sh connect, disconnect, migrate and init"
