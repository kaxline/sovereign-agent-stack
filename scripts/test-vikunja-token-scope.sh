#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# Which Vikunja token and pins hermes-*-bootstrap hand each profile: the
# bootstrap's generic mcp.instances registration, run on the host against the
# real addons/vikunja/addon.json and a synthetic instance store. The read-only
# token goes to api-server, the access setting picks the token for default and
# browser, and the token lands in the profile's .env as TODOS_<SLUG>_KEY. No
# tools.include: the token's scopes decide. Also checks the search keywords on
# each instance and the removal of the pre-0.3.21 todos entry.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
bootstrap="${ROOT}/compose/hermes/bootstrap-api-profile.sh"

# Only Vikunja's manifest.
REG_KEYWORDS=1
registration_harness vikunja
tmp="$REG_TMP"
trap 'rm -rf "$REG_TMP"' EXIT
logs=""  # filled by run_instances
ADDON_DATA_DIR="${tmp}/addon-data"
store="${ADDON_DATA_DIR}/vikunja"
mkdir -p "${store}/instances" "${store}/secrets"

# run PROFILE: the recorded calls in $calls, each ended by ;, the log in $logs.
run() {
  run_instances "$1"
  [ -z "$calls" ] || calls="$(printf '%s\n' "$calls" | tr '\n' ';')"
}

has() {
  case "$calls" in *"$1"*) return 0 ;; *) return 1 ;; esac
}

instance() { printf '%s\n' "$2" > "${store}/instances/$1.json"; }
token() { printf '%s' "$2" > "${store}/secrets/$1"; }

URL="http://vikunja:3456/api/v2/mcp"
KW='{"*": ["vikunja"], "*_create": ["add", "new"], "projects_*": ["list"]}'
PIN_RO="tasks_list tasks_read projects_list"
PIN_RW="tasks_list tasks_read tasks_create tasks_update projects_list projects_create"
SPEC="todos-=$(printf '%s' "$PIN_RW" | tr ' ' ',')"

instance main '{"url": "http://vikunja:3456", "access": "write", "local": true}'
token main.token_ro ro-secret-main
token main.token_rw rw-secret-main
instance remote '{"url": "https://todos.example.com/", "access": "read", "local": false}'
token remote.token_ro ro-secret-remote
token remote.token_rw rw-secret-remote

# The add-on flag off: nothing registers.
export VIKUNJA_LOCAL_ENABLED=1
for flag in 0 "" false; do
  export VIKUNJA_MCP_ENABLED="$flag"
  run browser
  if has "bearer:"; then fail "VIKUNJA_MCP_ENABLED='${flag}' must register nothing ($calls)"; fi
done

export VIKUNJA_MCP_ENABLED=1
unset VIKUNJA_MCP_TIMEOUT 2>/dev/null || true
for profile in "" browser; do
  p="${profile:-default}"
  run "$profile"
  has "env:${p}:TODOS_MAIN_KEY=rw-secret-main;" || fail "${p}: main gets the read/write token ($calls)"
  has "bearer:${p}:todos-main:${URL}:TODOS_MAIN_KEY:60:Authorization Bearer;" \
    || fail "${p}: todos-main with a Bearer header from TODOS_MAIN_KEY ($calls)"
  has "kw:${p}:todos-main:${KW};" || fail "${p}: todos-main gets the manifest's keywords ($calls)"
  has "pin:${p}:todos-main:${PIN_RW};" || fail "${p}: todos-main pins the read/write set ($calls)"
  # access read hands out the read-only token even on an interactive profile.
  has "env:${p}:TODOS_REMOTE_KEY=ro-secret-remote;" || fail "${p}: remote (access read) gets the read-only token"
  has "bearer:${p}:todos-remote:https://todos.example.com/api/v2/mcp:TODOS_REMOTE_KEY:" \
    || fail "${p}: trailing slash stripped from the remote URL ($calls)"
  has "pin:${p}:todos-remote:${PIN_RO};" || fail "${p}: todos-remote pins the read-only set"
  if has "tools.include"; then fail "no tools.include ($calls)"; fi
  has "reconcile:${p}:${SPEC} todos-main todos-remote;" || fail "${p}: reconcile keeps main and remote ($calls)"
done

run api-server
has "env:api-server:TODOS_MAIN_KEY=ro-secret-main;" || fail "api-server: main gets the read-only token ($calls)"
has "pin:api-server:todos-main:${PIN_RO};" || fail "api-server: read-only pins ($calls)"
if has "rw-secret"; then fail "api-server must never receive a read/write token ($calls)"; fi

# A missing read-only token never falls back to the read/write one.
rm "${store}/secrets/main.token_ro"
run api-server
if has "todos-main:"; then fail "api-server: no read-only token, no entry ($calls)"; fi
if has "rw-secret"; then fail "api-server must not fall back to the read/write token ($calls)"; fi
token main.token_ro ro-secret-main

# reconcile_stack_eager_tools re-pins under both names.
want=""
for t in $PIN_RO; do want="${want} ${t} mcp__todos_main__${t}"; done
case "$(addon_instance_pin_args api-server)" in *"$want"*) ;; *) fail "pin args for api-server" ;; esac

# Log output and the plan never carry a token.
run browser
case "$logs" in *-secret-*) fail "log output must not contain a token" ;; esac
plan="$(env VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1 python3 "$ADDON_MANIFEST_PY" instances-plan "$ADDONS_DIR" "$ADDON_DATA_DIR" default 2>&1)"
case "$plan" in *-secret-*) fail "instances-plan output must not contain a token" ;; esac

# The local gate off: main is skipped, the remote still registers.
VIKUNJA_LOCAL_ENABLED=0 run browser
if has "todos-main:"; then fail "VIKUNJA_LOCAL_ENABLED=0 must skip main ($calls)"; fi
has "bearer:browser:todos-remote:" || fail "the remote registers without the bundled server ($calls)"

# The bootstrap carries no Vikunja-specific registration.
grep -q 'register_vikunja_mcp_servers\|VIKUNJA_MCP_TOKEN' "$bootstrap" \
  && fail "Vikunja registration must come from the manifest only"

printf 'OK vikunja token scope\n'
