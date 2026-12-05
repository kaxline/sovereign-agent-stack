#!/usr/bin/env bash
# Twenty CRM (crm profile or a remote instance): workspaces Hermes can use.
# See docs/crm.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"
# shellcheck source=lib/secret.sh
source "${ROOT}/scripts/lib/secret.sh"
# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/mcp-probe.sh
source "${ROOT}/scripts/lib/mcp-probe.sh"
# shellcheck source=lib/addon-human.sh
source "${ROOT}/scripts/lib/addon-human.sh"
# shellcheck source=lib/json-lines.sh
source "${ROOT}/scripts/lib/json-lines.sh"
# shellcheck disable=SC2034  # read by lib/json-lines.sh
JL_PREFIX=crm
JL_JSON=0
jl_init
JL_STEP=""

ENV_PATH="${ENV_FILE:-.env}"
LOCAL_URL="http://twenty-server:3000"
ADDONS="${ADDONS_DIR:-${ROOT}/addons}"
# ASSISTANT_DATA_ROOT from the environment wins over the env file, as it does
# for compose.
DATA_ROOT="$(resolve_data_root_path)"
# The Twenty add-on's instance store (scripts/lib/addon_store.py): one
# instances/<slug>.json per workspace, keys in secrets/<slug>.key_ro|key_rw.
STORE="${DATA_ROOT}/addons/twenty"
# STEP_FILE: init's pipeline subshells record the step they last reported here.
STEP_FILE=""

usage() {
  cat <<'EOF'
Usage: scripts/crm.sh <command> [options]

  init [--slug S] [--display-name N] [--rotate] [--json]
        Local instance: owner account, workspace S (default main), the two
        Hermes roles and keys, stored as Twenty add-on instance S. Without
        --slug in single-workspace mode, a stored local workspace under
        another slug is the one init works on.
        Re-running for an existing slug does nothing unless --rotate is given.
        --json is addon.sh's init hook: JSON lines on stdout (steps login,
        grant-admin, workspace, roles, keys).
  add --slug S --url URL [--force]
        A workspace on a remote Twenty. Keys come from TWENTY_KEY_RW and
        TWENTY_KEY_RO, or are asked for (hidden) when run in a terminal.
        TWENTY_ACCESS=read gives Hermes chats the read-only key. Runs
        addon.sh connect twenty: each key is checked with an MCP initialize,
        nothing is written if one fails, and Hermes is reloaded.
  remove --slug S   Delete a workspace and its keys from the store and reload
                    Hermes (addon.sh disconnect twenty)
  access --slug S read|write
        What chats may do in a workspace: look things up (read) or make
        changes (write). Reloads Hermes. crm init keeps it.
  open [--slug S]   Open a workspace in the browser, signed in when it's local
  login-link [--slug S]
        Local workspace: print a URL that signs a browser in as the owner,
        good for 15 minutes. Only the URL goes to stdout.
  key create --name NAME --access read|write [--slug S [--owner-stdin]] [--json]
  key revoke --id ID [--slug S [--owner-stdin]] [--json]
  key list --name NAME [--slug S [--owner-stdin]] [--json]
        One person's Twenty API key, for Boundary. With --json, create prints
        {"phase":"done","id","token"}, revoke {"phase":"done"} and list
        {"phase":"done","keys":[{"id","name","revoked"}]} (active keys with
        that name; revoked keys are not listed). Without it, create prints
        the token, list prints "id name" per key and revoke nothing. A
        failure is the error line of docs/extending.md#json-lines; crm.sh's
        own error names are in docs/crm.md. Progress goes to stderr, and the
        token never does. Slug main (the default) is the
        local instance, signed in as the owner from .env. Another slug uses
        its stored url, with the owner login from TWENTY_OWNER_EMAIL and
        TWENTY_OWNER_PASSWORD in the environment, or with --owner-stdin
        from one JSON object {"email","password"} on stdin, which keeps
        the login off every command line and environment.
  mode 0|1          Single- (0) or multi-workspace (1) local instance
  ensure            Create data dirs and sync flags (run by make ensure-local)
  connect --slug S [--replace] --json
                    addon.sh's connect hook: checks the values on stdin (JSON)
                    and each key with an MCP initialize. Stores nothing.
  disconnect --slug S --json
                    addon.sh's disconnect hook. Stores nothing.

After init or mode: make hermes-reload
EOF
}

# JSON lines and stderr text follow docs/extending.md#json-lines. Results go
# to fd 3, the stdout jl_init saved; json_mode sends stray stdout to stderr.
json_mode() {
  JL_JSON=1
  exec 1>&2
}

# True when a value can go into the JSON crm.sh builds: no quote, backslash
# or control character. URLs, workspace ids and Twenty's keys never have one.
json_safe() {
  case "$1" in
    *\"* | *\\*) return 1 ;;
  esac
  [[ "$1" != *[[:cntrl:]]* ]]
}

# scripts/lib/addon_cli.py, called as scripts/addon.sh's cli() calls it. It
# takes no lock.
addon_cli() {
  local mounts=(--mount "$DATA_ROOT")
  path_is_inside "$ADDONS" "$ROOT" || mounts+=(--mount "$ADDONS")
  stack_python "${mounts[@]}" "${ROOT}/scripts/lib/addon_cli.py" \
    --addons-dir "$ADDONS" --data-root "$DATA_ROOT" "$@"
}

stored() {
  [[ -f "${STORE}/instances/${1}.json" ]]
}

# The stored workspaces, one line each from twenty_admin.py list: slug, local
# (1/0), access, url, workspace_url, workspace_id, has key_ro, has key_rw,
# tab-separated, "-" for empty. Loaded once per run, in the main shell, so
# command substitutions reuse it. No instance files: no container.
ROWS=""
ROWS_LOADED=""
load_rows() {
  [[ -z "$ROWS_LOADED" ]] || return 0
  local f any=""
  for f in "${STORE}/instances"/*.json; do
    [[ -f "$f" ]] && { any=1; break; }
  done
  if [[ -n "$any" ]]; then
    local mounts=(--mount "$DATA_ROOT")
    path_is_inside "$ADDONS" "$ROOT" || mounts+=(--mount "$ADDONS")
    ROWS="$(ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" stack_python "${mounts[@]}" \
      --env ASSISTANT_DATA_ROOT --env ADDONS_DIR -I "${ROOT}/scripts/twenty_admin.py" list)" \
      || jl_die "can't read the workspaces in ${STORE}"
  fi
  ROWS_LOADED=1
}

# row_get SLUG N: field N (1-based) of SLUG's row, empty for "-" or no row.
row_get() {
  local v
  v="$(printf '%s\n' "$ROWS" | awk -F'\t' -v s="$1" -v n="$2" '$1 == s { print $n; exit }')"
  [[ "$v" == - ]] && v=""
  printf '%s' "$v"
}

has_row() {
  printf '%s\n' "$ROWS" | awk -F'\t' -v s="$1" '$1 == s { f = 1 } END { exit !f }'
}

# Slugs of workspaces on the local instance.
local_slugs() {
  printf '%s\n' "$ROWS" | awk -F'\t' '$2 == "1" { print $1 }'
}

is_local_slug() {
  [[ "$(row_get "$1" 2)" == 1 ]]
}

data_dir() {
  resolve_data_root_path "$(env_get TWENTY_DATA_DIR ./data/twenty)"
}

sync_bool() {
  if env_true TWENTY_MULTIWORKSPACE; then
    upsert_env "$ENV_PATH" TWENTY_MULTIWORKSPACE_BOOL true
  else
    upsert_env "$ENV_PATH" TWENTY_MULTIWORKSPACE_BOOL false
  fi
}

server_running() {
  command -v docker >/dev/null 2>&1 || return 1
  svc_running twenty-server
}

require_running() {
  docker info >/dev/null 2>&1 || jl_die "Docker daemon is not running" server_unreachable
  server_running \
    || jl_die "twenty-server is not running — ./scripts/setup.sh --crm (or TWENTY_LOCAL_ENABLED=1), then make up" server_unreachable
  [[ "$(service_health twenty-server)" == healthy ]] && return 0
  jl_log "Waiting for twenty-server to finish starting (first start runs migrations)"
  wait_service_healthy twenty-server 300 \
    || jl_die "twenty-server did not become healthy — docker compose logs twenty-server" server_unreachable
}

twenty_psql() {
  docker compose exec -T twenty-db psql -X -q -At -v ON_ERROR_STOP=1 -U twenty -d twenty "$@"
}

cmd_grant_admin() {
  [[ -n "${1:-}" ]] || jl_die "usage: crm.sh grant-admin EMAIL" bad_input
  twenty_psql -v email="$1" <<'SQL'
UPDATE core."user" SET "canAccessFullAdminPanel" = true, "canImpersonate" = true WHERE email = :'email';
SQL
}

# Run twenty_admin.py in the Hermes image on the crm network, so the host
# needs no python3. Reads the caller's username, password and password_file
# (bash's dynamic scope); the values reach the container as environment, not
# argv.
crm_admin() {
  local base="http://twenty-server:3000" data pf="$password_file" name
  data="$(data_dir)"
  local opts=(--network-of twenty-server --mount "$data" --mount "$STORE")
  path_is_inside "$ADDONS" "$ROOT" || opts+=(--mount "$ADDONS")
  if [[ -n "$pf" ]]; then
    [[ "$pf" == /* ]] || pf="${ROOT}/${pf}"
    opts+=(--mount "$(dirname "$pf")")
  fi
  for name in TWENTY_BASE_URL TWENTY_USERNAME TWENTY_PASSWORD TWENTY_PASSWORD_FILE \
    TWENTY_MULTIWORKSPACE ASSISTANT_DATA_ROOT ADDONS_DIR TWENTY_DATA_DIR; do
    opts+=(--env "$name")
  done
  [[ "${STACK_PYTHON:-}" == host ]] && base="http://127.0.0.1:$(env_get TWENTY_PORT 3000)"
  TWENTY_BASE_URL="$base" \
  TWENTY_USERNAME="$username" \
  TWENTY_PASSWORD="$password" \
  TWENTY_PASSWORD_FILE="$pf" \
  TWENTY_MULTIWORKSPACE="$(env_get TWENTY_MULTIWORKSPACE 0)" \
  ASSISTANT_DATA_ROOT="$DATA_ROOT" \
  ADDONS_DIR="$ADDONS" \
  TWENTY_DATA_DIR="$data" \
    stack_python "${opts[@]}" -I "${ROOT}/scripts/twenty_admin.py" "$@"
}

# Reads the owner login from .env into the caller's username, password and
# password_file, which crm_admin passes on (bash's dynamic scope). Dies when
# both password settings are set; with --require, also when there is no
# username or no password setting.
owner_env_check() {
  username="$(env_get TWENTY_USERNAME)"
  password="$(env_get TWENTY_PASSWORD)"
  password_file="$(env_get TWENTY_PASSWORD_FILE)"
  if [[ -n "$password" && -n "$password_file" ]]; then
    jl_die "set TWENTY_PASSWORD or TWENTY_PASSWORD_FILE in .env, not both" bad_input
  fi
  if [[ "${1:-}" == --require && ( -z "$username" || -z "${password}${password_file}" ) ]]; then
    jl_die "no owner account in ${ENV_PATH} — make crm-init" missing_settings
  fi
}

# Twenty limits creating workspaces to server admins, and an API signup isn't
# one, so init grants it between twenty_admin.py's two passes. Prints the
# step lines init_step turns into phases.
grant_admin_step() {
  printf '[crm] server admin: running\n'
  cmd_grant_admin "$username" >/dev/null || return
  printf '[crm] server admin: done\n'
}

# One step of init: its "[crm] <label>: running|done" lines go to stderr and,
# with --json, become setup lines (see to_phases). A failure ends init with
# MESSAGE as the error, at the step that last reported.
init_step() { # init_step STEP MESSAGE COMMAND...
  local step="$1" why="$2"
  shift 2
  : > "$STEP_FILE"
  "$@" | to_phases || {
    JL_STEP="$(cat "$STEP_FILE")"
    [[ -n "$JL_STEP" ]] || JL_STEP="$step"
    jl_die "$why"
  }
}

# step_name LABEL: the step name for a label in twenty_admin.py's and
# grant_admin_step's progress lines, empty for any other line.
step_name() {
  case "$1" in
    "owner account") echo login ;;
    "server admin") echo grant-admin ;;
    workspace) echo workspace ;;
    roles) echo roles ;;
    keys) echo keys ;;
  esac
}

# Turns "[crm] <label>: running|done ..." lines (label optionally led by
# "<slug>: ") into setup lines; every line also goes to stderr. Records the
# step in STEP_FILE for init_step.
to_phases() {
  local line msg label step status
  while IFS= read -r line; do
    printf '%s\n' "$line" >&2
    msg="${line#\[crm\] }"
    case "$msg" in
      *": running") label="${msg%: running}"; status=running ;;
      *": done" | *": done "*) label="${msg%%: done*}"; status="done" ;;
      *) continue ;;
    esac
    step="$(step_name "${label##*: }")"
    [[ -n "$step" ]] || continue
    printf '%s' "$step" > "$STEP_FILE"
    jl_setup "$step" "$status" ",\"message\":$(jl_str "$msg")"
  done
}

# The MCP server names the bootstrap would register for the stored instances,
# sorted, one per line. The rules (key present, local instances need
# TWENTY_LOCAL_ENABLED) are addon_manifest.py's instances-plan; this takes the
# names it marks on for the default and api-server profiles. $1 is the
# add-on's flag value (1 after init has turned it on). Returns 1 with no output
# when the plan can't be read. Key values never leave the plan.
registered_mcp() {
  local mounts=(--mount "$DATA_ROOT") profile plan="" one
  path_is_inside "$ADDONS" "$ROOT" || mounts+=(--mount "$ADDONS")
  for profile in default api-server; do
    one="$(TWENTY_MCP_ENABLED="$1" TWENTY_LOCAL_ENABLED="$(env_get TWENTY_LOCAL_ENABLED 0)" \
      stack_python "${mounts[@]}" --env TWENTY_MCP_ENABLED --env TWENTY_LOCAL_ENABLED \
      -I "${ROOT}/scripts/lib/addon_manifest.py" instances-plan "$ADDONS" "${DATA_ROOT}/addons" "$profile")" \
      || return 1
    plan="${plan}${one}"$'\n'
  done
  printf '%s' "$plan" | awk -F'|' '$3 == "1" && $1 !~ /\*$/ { print $1 }' | sort -u
}

# registered_mcp $1 as a JSON list body: "crm-a","crm-b". Never fails: when the
# plan can't be read it warns and gives an empty list.
registered_mcp_json() {
  local names n out=""
  if ! names="$(registered_mcp "$1")"; then
    jl_log "warning: couldn't work out the registered servers; mcp is empty"
    return 0
  fi
  while IFS= read -r n; do
    [[ -n "$n" ]] && out="${out:+${out},}$(jl_value "$n")"
  done <<< "$names"
  printf '%s' "$out"
}

cmd_init() {
  local slug="main" slug_given="" display="" rotate="" json=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; slug_given=1; shift 2 ;;
      --display-name) jl_need_value "$@"; display="$2"; shift 2 ;;
      --rotate) rotate="--rotate"; shift ;;
      --json) json=1; shift ;;
      *) jl_die "unknown option for init: $1" bad_input ;;
    esac
  done
  [[ -n "$json" ]] && json_mode
  valid_slug "$slug" || jl_die "slug '${slug}' must use lowercase letters, digits and hyphens" bad_slug
  if [[ -n "$json" ]] && ! env_true TWENTY_LOCAL_ENABLED; then
    jl_done "\"message\":\"local instance off\",\"mcp\":[$(registered_mcp_json "$(env_get TWENTY_MCP_ENABLED 0)")]"
    exit 0
  fi
  # addon.sh enable runs init without --slug. In single-workspace mode the
  # local instance holds one workspace, and the stored one may have any slug;
  # init with main would refuse it as a second one.
  if [[ -z "$slug_given" ]] && ! env_true TWENTY_MULTIWORKSPACE; then
    load_rows
    if ! is_local_slug "$slug"; then
      local first
      first="$(local_slugs | head -1)"
      # Several stored and none main: keep main, so twenty_admin.py refuses it
      # as a second workspace instead of init picking one of them.
      [[ "$(local_slugs | grep -c .)" -gt 1 ]] && first=""
      if [[ -n "$first" ]]; then
        slug="$first"
        jl_log "Using the local workspace '${slug}'; single-workspace mode has one"
      fi
    fi
  fi
  require_running
  STEP_FILE="$(mktemp)"
  trap 'rm -f "$STEP_FILE"' EXIT

  local username password password_file
  owner_env_check
  if [[ -z "$username" ]]; then
    username="owner@crm.localhost"
    upsert_env "$ENV_PATH" TWENTY_USERNAME "$username"
  fi
  # With TWENTY_PASSWORD_FILE, twenty_admin.py reads or generates the file and
  # the password never goes into .env.
  if [[ -z "$password" && -z "$password_file" ]]; then
    # Saved before any call, so a failed run signs in next time instead of
    # creating a second account. Twenty accepts 8 to 50 characters.
    password="$(random_value hex 16)Aa1!"
    upsert_env "$ENV_PATH" TWENTY_PASSWORD "$password"
    jl_log "Generated the owner password (TWENTY_PASSWORD in .env)"
  fi

  local args=(init --slug "$slug" --display-name "${display:-$slug}")
  [[ -n "$rotate" ]] && args+=("$rotate")
  # The server-admin grant runs here, between a pass that only creates or
  # signs in to the owner and the full one, because twenty_admin.py's
  # container has no docker CLI. Every step is safe to repeat.
  init_step login "owner account setup failed; see the log above" crm_admin "${args[@]}" --owner-only
  init_step grant-admin "the server-admin grant failed" grant_admin_step
  init_step workspace "workspace setup failed; see the log above" crm_admin "${args[@]}"

  if ! env_true TWENTY_MCP_ENABLED; then
    upsert_env "$ENV_PATH" TWENTY_MCP_ENABLED 1
    jl_log "Set TWENTY_MCP_ENABLED=1"
  fi
  jl_log "Next: make hermes-reload, then ask Hermes about your CRM. make crm-open opens it."
  jl_done "\"account\":$(jl_value "$slug"),\"mcp\":[$(registered_mcp_json 1)]"
}

# Values for addon_cli configure, from stdin JSON, parsed in the Hermes image
# (stack_python) so the host needs no python3. Prints "name<TAB>value" lines
# with shell-safe values only: url ("-" when unusable), access, local (1, 0,
# "-" when absent, "bad" when not a bool), has_ro and has_rw (1/0), or one
# "error<TAB>message" line. Each key is written to a 0600 file in the
# directory given as argv[1]; no key is printed.
# shellcheck disable=SC2016
CONNECT_PY='
import json, os, re, sys
out = sys.argv[1]
try:
    v = json.loads(sys.stdin.buffer.read().decode("utf-8"))
except (UnicodeDecodeError, ValueError):
    v = None
if not isinstance(v, dict):
    print("error\tstdin is not a JSON object")
    sys.exit(0)
url = v.get("url")
safe = re.compile(r"^https?://[^\s\"\\\\`$\x27]+$")
if isinstance(url, str) and re.match(r"^[A-Za-z]+://[^/?#]*@", url):
    print("error\turl holds a user name or password before the host")
    sys.exit(0)
for name in ("key_ro", "key_rw"):
    key = v.get(name)
    if key is not None and not (isinstance(key, str) and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key)):
        print("error\t" + name + " must be text without whitespace or control characters")
        sys.exit(0)
print("url\t" + (url if isinstance(url, str) and safe.match(url) else "-"))
access = v.get("access", "read")
print("access\t" + (access if access in ("read", "write") else "-"))
local = v.get("local")
print("local\t" + ("-" if local is None else "1" if local is True else "0" if local is False else "bad"))
for name in ("key_ro", "key_rw"):
    key = v.get(name)
    ok = isinstance(key, str) and key != ""
    if ok:
        fd = os.open(os.path.join(out, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key)
    print("has_" + name[4:] + "\t" + ("1" if ok else "0"))
'

# addon.sh's connect hook. Checks the values on stdin and each key against
# <url>/mcp; stores nothing (addon.sh writes the instance after this passes).
cmd_connect() {
  local slug="" json=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --json) json=1; shift ;;
      # addon.sh connect --force: the hook checks the new values as for a
      # new workspace, and addon.sh replaces the stored one.
      --replace) shift ;;
      *) jl_die "unknown option for connect: $1" bad_input ;;
    esac
  done
  [[ -n "$json" ]] || jl_die "connect is addon.sh's hook: crm.sh connect --slug S --json, values on stdin" bad_input
  json_mode
  valid_slug "$slug" || jl_fail bad_slug "" "slug '${slug}' must use lowercase letters, digits and hyphens, a letter first"

  local tmpd
  tmpd="$(umask 077 && mktemp -d)"
  # shellcheck disable=SC2064  # the path is fixed now
  trap "rm -rf '$tmpd'" EXIT
  local parsed
  parsed="$(stack_python --mount "$tmpd" -I -c "$CONNECT_PY" "$tmpd")" \
    || jl_fail bad_input "" "couldn't read the values on stdin"
  local name value url="" access="" local_="" has_ro="" has_rw=""
  while IFS="$(printf '\t')" read -r name value; do
    case "$name" in
      error) jl_fail bad_input "" "$value" ;;
      url) url="$value" ;;
      access) access="$value" ;;
      local) local_="$value" ;;
      has_ro) has_ro="$value" ;;
      has_rw) has_rw="$value" ;;
    esac
  done <<EOF
$parsed
EOF
  [[ "$url" != - && -n "$url" ]] || jl_fail bad_input "" "url must be an http(s) URL"
  [[ "$access" != - && -n "$access" ]] || jl_fail bad_input "" "access must be read or write"
  [[ "$local_" != bad ]] || jl_fail bad_input "" "local must be true or false"
  [[ "$local_" == 1 ]] || local_=0

  url="$(jl_norm_url "$url")"
  local is_local_url=0
  [[ "$url" == "$LOCAL_URL" ]] && is_local_url=1
  if [[ "$local_" == 1 && "$is_local_url" == 0 ]]; then
    jl_fail local_mismatch "$JL_STEP" "local is true, but the URL isn't ${LOCAL_URL}"
  fi
  if [[ "$local_" == 0 && "$is_local_url" == 1 ]]; then
    jl_fail local_mismatch "$JL_STEP" "${LOCAL_URL} is the local instance; send local: true"
  fi
  if [[ "$local_" == 1 ]] && ! env_true TWENTY_LOCAL_ENABLED; then
    jl_fail local_off "$JL_STEP" "the local instance is off (TWENTY_LOCAL_ENABLED=0)"
  fi
  if [[ "$access" == write && "$has_rw" != 1 ]]; then
    jl_fail missing_key "$JL_STEP" "write access needs key_rw"
  fi
  if [[ "$access" == read && "$has_ro" != 1 ]]; then
    jl_fail missing_key "$JL_STEP" "read access needs key_ro"
  fi

  # The host reaches the local instance on its published port.
  local check="$url"
  [[ "$local_" == 1 ]] && check="http://127.0.0.1:$(env_get TWENTY_PORT 3000)"
  local kind code
  for kind in key_rw key_ro; do
    [[ -f "${tmpd}/${kind}" ]] || continue
    JL_STEP="check-${kind//_/-}"
    jl_setup "$JL_STEP" running ",\"message\":$(jl_str "${kind}: checking")"
    code="$(mcp_status "$check" "${tmpd}/${kind}")"
    case "$code" in
      200) jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "${kind}: Twenty accepts it")" ;;
      401) jl_fail login_refused "$JL_STEP" "Twenty rejects ${kind} (HTTP 401)" ;;
      403) jl_fail no_access "$JL_STEP" "Twenty refuses ${kind} (HTTP 403)" ;;
      timeout) jl_fail timeout "$JL_STEP" "no answer from ${url}/mcp within ${MCP_PROBE_TIMEOUT} seconds" ;;
      000) jl_fail server_unreachable "$JL_STEP" "no answer from ${url}/mcp; check the URL" ;;
      *) jl_fail server_unreachable "$JL_STEP" "${url}/mcp answered HTTP ${code} for ${kind}" ;;
    esac
  done
  for kind in key_rw key_ro; do
    [[ -f "${tmpd}/${kind}" ]] || continue
    JL_STEP="check-tools"
    jl_setup "$JL_STEP" running ",\"message\":$(jl_str "checking the tools Twenty lists")"
    local tools
    tools="$(catalog_check "$check" "${tmpd}/${kind}")"
    case "$tools" in
      ok\ *) jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "Twenty lists the catalog tools (${tools#ok } tools)")" ;;
      missing\ *)
        tools="${tools#missing }"
        jl_fail no_catalog "$JL_STEP" "${url}/mcp?mode=meta lists ${tools%% *} tools but not ${tools#* }; Hermes reaches records through those" ;;
      *) jl_log "warning: couldn't check the tools Twenty lists: ${tools#unknown }" ;;
    esac
    break
  done
  JL_STEP=""
  jl_done "\"account\":$(jl_value "$slug"),\"mcp\":[$(jl_value "crm-${slug}")]"
}

# addon.sh's disconnect hook. addon.sh removes the instance files afterwards;
# for a local workspace the note says the workspace stays in Twenty.
cmd_disconnect() {
  local slug="" json=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --json) json=1; shift ;;
      *) jl_die "unknown option for disconnect: $1" bad_input ;;
    esac
  done
  [[ -n "$json" ]] || jl_die "disconnect is addon.sh's hook: crm.sh disconnect --slug S --json (crm.sh remove forgets a workspace)" bad_input
  json_mode
  valid_slug "$slug" || jl_fail bad_slug "" "slug '${slug}' must use lowercase letters, digits and hyphens, a letter first"
  # Read straight from the file (addon_store writes json.dumps(indent=2)), so
  # an unreadable store can't fail the hook.
  if grep -Eq '"local": *true' "${STORE}/instances/${slug}.json" 2>/dev/null; then
    jl_done "\"account\":$(jl_value "$slug"),\"message\":$(jl_str "The workspace and its keys still exist in Twenty; delete them there if you're done with them")"
  else
    jl_done "\"account\":$(jl_value "$slug")"
  fi
}

# JSON string content for values crm.sh sends on: backslash and quote
# escaped. A control character is left as it is, so the JSON doesn't parse
# and addon.sh refuses it.
json_escape() {
  local v="$1"
  v="${v//\\/\\\\}"
  v="${v//\"/\\\"}"
  printf '%s' "$v"
}

# add (make crm-add): asks for the keys in a terminal and pipes the
# workspace's JSON to addon.sh connect, which checks it, runs the connect hook
# (each key's MCP initialize and the catalog tools), stores it and reloads
# Hermes. TWENTY_KEY_RW and TWENTY_KEY_RO in the environment are used instead
# of asking, and the keys travel on pipes only.
cmd_add() {
  local slug="" url="" force=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --url) jl_need_value "$@"; url="$2"; shift 2 ;;
      --force) force=--force; shift ;;
      *) jl_die "unknown option for add: $1" bad_input ;;
    esac
  done
  valid_slug "$slug" || jl_die "--slug must use lowercase letters, digits and hyphens" bad_slug
  [[ -n "$url" ]] || jl_die "usage: crm.sh add --slug S --url URL [--force]" bad_input
  # Before asking for keys, which addon.sh would refuse to store anyway.
  if stored "$slug" && [[ -z "$force" ]]; then
    jl_die "workspace '${slug}' exists (${STORE}/instances/${slug}.json); pass --force (make crm-add FORCE=1) to replace it" exists
  fi
  url="$(jl_norm_url "$url")"
  local access="${TWENTY_ACCESS:-write}"

  local rw="${TWENTY_KEY_RW:-}" ro="${TWENTY_KEY_RO:-}"
  if [[ -z "$rw" && -z "${TWENTY_KEY_RW+x}" && -t 0 ]]; then
    printf 'Read/write API key for %s%s: ' "$slug" "$( [[ "$access" == read ]] && echo ' (Enter to skip)')" >&2
    IFS= read -rs rw
    printf '\n' >&2
  fi
  if [[ -z "$ro" && -z "${TWENTY_KEY_RO+x}" && -t 0 ]]; then
    printf 'Read-only API key%s: ' "$( [[ "$access" == write ]] && echo ' (Enter to keep this CRM off unattended runs)')" >&2
    IFS= read -rs ro
    printf '\n' >&2
  fi
  if [[ ! -t 0 ]] && { [[ "$access" == write && -z "$rw" ]] || [[ "$access" == read && -z "$ro" ]]; }; then
    jl_die "set TWENTY_KEY_$([[ "$access" == write ]] && echo RW || echo RO) (no terminal to ask in)" missing_settings
  fi

  local local_=false body
  [[ "$url" == "$LOCAL_URL" ]] && local_=true
  body="{\"url\":\"$(json_escape "$url")\",\"access\":\"$(json_escape "$access")\",\"local\":${local_}"
  body="${body},\"workspace_url\":\"$(json_escape "${TWENTY_WORKSPACE_URL:-${url}/}")\""
  [[ -z "$ro" ]] || body="${body},\"key_ro\":\"$(json_escape "$ro")\""
  [[ -z "$rw" ]] || body="${body},\"key_rw\":\"$(json_escape "$rw")\""
  local rc=0
  printf '%s}' "$body" | addon_human crm twenty connect "$slug" ${force:+"$force"} >&2 || rc=$?
  rw=""; ro=""; body=""
  [[ "$rc" == 0 ]] || exit "$rc"
  # addon.sh registers the workspace while the add-on's flag is on; with it
  # off, set it and reload by hand.
  if ! env_true TWENTY_MCP_ENABLED; then
    upsert_env "$ENV_PATH" TWENTY_MCP_ENABLED 1
    jl_log "Set TWENTY_MCP_ENABLED=1"
    jl_log "Next: make hermes-reload"
  fi
}

# remove (make crm-remove): addon.sh disconnect, which removes the workspace
# and its keys and reloads Hermes.
cmd_remove() {
  local slug=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      *) jl_die "unknown option for remove: $1" bad_input ;;
    esac
  done
  [[ -n "$slug" ]] || jl_die "usage: crm.sh remove --slug S" bad_input
  addon_human crm twenty disconnect "$slug" < /dev/null >&2
}

# access (make crm-access): stores the access setting with addon.sh configure
# and reloads Hermes, as budget.sh access does. Refused when the workspace
# lacks the key that access calls for.
cmd_access() {
  local slug="" access=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      read | write) access="$1"; shift ;;
      *) jl_die "usage: crm.sh access --slug S read|write" bad_input ;;
    esac
  done
  valid_slug "$slug" || jl_die "--slug must use lowercase letters, digits and hyphens" bad_slug
  [[ -n "$access" ]] || jl_die "usage: crm.sh access --slug S read|write" bad_input
  stored "$slug" || jl_die "no workspace '${slug}' in ${STORE}" not_found
  load_rows
  if [[ "$access" == read && "$(row_get "$slug" 7)" != 1 ]]; then
    jl_die "${slug} has no TWENTY_KEY_RO; read access needs one" missing_key
  fi
  if [[ "$access" == write && "$(row_get "$slug" 8)" != 1 ]]; then
    jl_die "${slug} has no TWENTY_KEY_RW; write access needs one" missing_key
  fi
  local errf rrc=0
  errf="$(mktemp)"
  # shellcheck disable=SC2064  # the path is fixed now
  trap "rm -f '$errf'" EXIT
  printf '{"access":"%s"}' "$access" | "${ADDON_SH:-${ROOT}/scripts/addon.sh}" configure twenty --instance "$slug" > /dev/null 2> "$errf" \
    || jl_die "couldn't store the access setting for ${slug}: $(grep -v '^[[:space:]]*$' "$errf" | tail -1 || true)"
  jl_log "Set TWENTY_ACCESS=${access} for ${slug}"
  hermes_reload "$errf" || rrc=$?
  [[ "$rrc" != 1 ]] || jl_die "stored the access, but a Hermes bootstrap failed: $(grep -v '^[[:space:]]*$' "$errf" | tail -1 || true)"
  [[ "$rrc" != 2 ]] || jl_log "warning: vault.sh reload-plugins failed; run make hermes-reload"
}

# The slug open and login-link use without --slug: main, else the only
# local workspace. Needs load_rows first.
default_slug() {
  if has_row main; then
    printf 'main'
    return
  fi
  local all
  all="$(local_slugs)"
  [[ "$(printf '%s' "$all" | grep -c .)" -eq 1 ]] || jl_die "several workspaces; pass SLUG=name" bad_input
  printf '%s' "$all"
}

# Prints a URL that signs a browser in to a local workspace as the owner, and
# nothing else on stdout. Twenty accepts it for LOGIN_TOKEN_EXPIRES_IN (15
# minutes by default).
cmd_login_link() {
  local slug=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      *) jl_die "unknown option for login-link: $1" bad_input ;;
    esac
  done
  [[ -z "$slug" ]] || valid_slug "$slug" || jl_die "--slug must use lowercase letters, digits and hyphens" bad_slug
  load_rows
  [[ -n "$slug" ]] || slug="$(default_slug)"
  valid_slug "$slug" || jl_die "--slug must use lowercase letters, digits and hyphens" bad_slug
  has_row "$slug" || jl_die "no workspace '${slug}' — make crm-init" not_found
  is_local_slug "$slug" || jl_die "'${slug}' isn't on the local instance; sign in on its own Twenty" bad_input
  require_running >&2

  local username password password_file
  owner_env_check --require
  crm_admin login-link --slug "$slug"
}

# key_finish ACTION JSON RC OUT: ends a key command from twenty_admin.py key's
# stdout. On success OUT is "id<TAB>token" lines for create, "id<TAB>name<TAB>
# revoked(0|1)" lines for list and empty for revoke; on failure one
# "CODE<TAB>message" line (anything else is command_failed).
key_finish() {
  local action="$1" json="$2" rc="$3" out="$4" line code msg id token name revoked list="" sep=""
  if [[ "$rc" != 0 ]]; then
    line="${out%%$'\n'*}"
    code=command_failed
    msg="twenty_admin.py key ${action} failed (exit ${rc})"
    if [[ "$line" == *$'\t'* && "${line%%$'\t'*}" =~ ^[a-z_]+$ ]]; then
      code="${line%%$'\t'*}"
      msg="${line#*$'\t'}"
    fi
    jl_fail "$code" "" "$msg"
  fi
  case "$action" in
    create)
      IFS=$'\t' read -r id token <<< "$out"
      [[ -n "$id" && -n "$token" ]] || jl_fail command_failed "" "the key helper returned no token"
      if [[ "$json" == 1 ]]; then
        jl_done "\"id\":$(jl_value "$id"),\"token\":$(jl_value "$token")"
      else
        printf '%s\n' "$token" >&3
      fi ;;
    revoke) jl_done "" ;;
    list)
      while IFS=$'\t' read -r id name revoked; do
        [[ -n "$id" ]] || continue
        if [[ "$json" == 1 ]]; then
          list="${list}${sep}{\"id\":$(jl_value "$id"),\"name\":$(jl_value "$name"),\"revoked\":$([[ "$revoked" == 1 ]] && echo true || echo false)}"
          sep=,
        else
          printf '%s %s\n' "$id" "$name" >&3
        fi
      done <<< "$out"
      jl_done "\"keys\":[${list}]" ;;
  esac
}

# One person's API key on the local instance or a hosted workspace, run by
# Boundary. The result goes to fd 3: with --json one done line, without it the
# token (create) or "id name" lines (list). A failure is the protocol's error
# line (docs/crm.md lists the names).
cmd_key() {
  local action="${1:-}" name="" access="" id="" slug="main" owner_stdin="" login="" a json=0
  for a in "$@"; do
    # shellcheck disable=SC2034  # read by lib/json-lines.sh
    [[ "$a" != --json ]] || { JL_JSON=1; json=1; }
  done
  [[ $# -eq 0 ]] || shift
  case "$action" in
    create | revoke | list) ;;
    *) jl_die "usage: crm.sh key create|revoke|list (crm.sh --help)" bad_input ;;
  esac
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --name) jl_need_value "$@"; name="$2"; shift 2 ;;
      --access) jl_need_value "$@"; access="$2"; shift 2 ;;
      --id) jl_need_value "$@"; id="$2"; shift 2 ;;
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --owner-stdin) owner_stdin=1; shift ;;
      --json) shift ;;
      *) jl_die "unknown option for key ${action}: $1" bad_input ;;
    esac
  done
  exec 1>&2
  valid_slug "$slug" || jl_die "--slug must use lowercase letters, digits and hyphens" bad_slug
  local args=(key "$action" --slug "$slug")
  case "$action" in
    create)
      [[ -n "$name" ]] || jl_die "key create needs --name" bad_input
      [[ "$access" == read || "$access" == write ]] || jl_die "key create needs --access read or write" bad_input
      [[ -z "$id" ]] || jl_die "unknown option for key create: --id" bad_input
      args+=(--name "$name" --access "$access") ;;
    revoke)
      [[ -n "$id" ]] || jl_die "key revoke needs --id" bad_input
      [[ -z "$name$access" ]] || jl_die "key revoke takes only --id and --slug" bad_input
      args+=(--id "$id") ;;
    list)
      [[ -n "$name" ]] || jl_die "key list needs --name" bad_input
      [[ -z "$id$access" ]] || jl_die "key list takes only --name and --slug" bad_input
      args+=(--name "$name") ;;
  esac
  if [[ -n "$owner_stdin" ]]; then
    [[ "$slug" != main ]] || jl_die "--owner-stdin is for a workspace other than main; main signs in with the owner in .env" bad_input
    # Read with the builtin, before anything else can consume stdin. The login
    # then travels only through this shell's memory and a pipe to
    # twenty_admin.py: no argv, no environment, no container env.
    IFS= read -r -d '' login || true
    [[ -n "${login//[[:space:]]/}" ]] || jl_die "--owner-stdin needs {\"email\", \"password\"} on stdin; stdin is empty" bad_input
    args+=(--owner-stdin)
  fi
  load_rows
  has_row "$slug" || jl_die "no workspace '${slug}' — make crm-init or make crm-add" not_found

  if [[ "$slug" == main ]] || is_local_slug "$slug"; then
    server_running || jl_fail local_off "" "the local Twenty isn't running; make up"
  fi
  local out rc=0
  if [[ "$slug" == main ]]; then
    local username password password_file
    owner_env_check --require
    out="$(crm_admin "${args[@]}")" || rc=$?
    key_finish "$action" "$json" "$rc" "$out"
    return
  fi
  local opts=(--mount "$DATA_ROOT" --env ASSISTANT_DATA_ROOT --env ADDONS_DIR)
  path_is_inside "$ADDONS" "$ROOT" || opts+=(--mount "$ADDONS")
  is_local_slug "$slug" && opts+=(--network-of twenty-server)
  if [[ -n "$owner_stdin" ]]; then
    # printf is a builtin: the pipe's writer is a subshell, not a new program.
    out="$(printf '%s' "$login" | ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" \
      stack_python "${opts[@]}" -I "${ROOT}/scripts/twenty_admin.py" "${args[@]}")" || rc=$?
    key_finish "$action" "$json" "$rc" "$out"
    return
  fi
  [[ -n "${TWENTY_OWNER_EMAIL:-}" && -n "${TWENTY_OWNER_PASSWORD:-}" ]] \
    || jl_die "set TWENTY_OWNER_EMAIL and TWENTY_OWNER_PASSWORD in the environment for workspace '${slug}'" missing_settings
  opts+=(--env TWENTY_OWNER_EMAIL --env TWENTY_OWNER_PASSWORD)
  out="$(ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" \
    stack_python "${opts[@]}" -I "${ROOT}/scripts/twenty_admin.py" "${args[@]}")" || rc=$?
  key_finish "$action" "$json" "$rc" "$out"
}

cmd_open() {
  local slug=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      *) jl_die "unknown option for open: $1" bad_input ;;
    esac
  done
  load_rows
  [[ -n "$slug" ]] || slug="$(default_slug)"
  local url
  has_row "$slug" || jl_die "no workspace '${slug}' — make crm-init or make crm-add" not_found
  url="$(row_get "$slug" 5)"
  [[ -n "$url" ]] || url="http://localhost:$(env_get TWENTY_PORT 3000)/"
  if is_local_slug "$slug"; then
    local link
    # Signed in when it works; otherwise the sign-in page and where the password is.
    if link="$(cmd_login_link --slug "$slug" 2>/dev/null)" && [[ "$link" == http* ]]; then
      url="$link"
    else
      local where="TWENTY_PASSWORD in .env"
      [[ -n "$(env_get TWENTY_PASSWORD_FILE)" ]] && where="in $(env_get TWENTY_PASSWORD_FILE)"
      jl_log "Couldn't sign you in (./scripts/crm.sh login-link says why)"
      jl_log "Sign in as $(env_get TWENTY_USERNAME owner@crm.localhost); the password is ${where}"
    fi
  fi
  if command -v open >/dev/null 2>&1; then
    open "$url"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1
  else
    printf '%s\n' "$url"
  fi
}

# After a mode change, point each local workspace's browser URL at the right
# host: <subdomain>.localhost in multi-workspace mode.
update_workspace_urls() {
  local port multi slug id sub url
  port="$(env_get TWENTY_PORT 3000)"
  multi="$1"
  load_rows
  for slug in $(local_slugs); do
    url="http://localhost:${port}/"
    if [[ "$multi" == 1 ]]; then
      id="$(row_get "$slug" 6)"
      [[ -n "$id" ]] || continue
      sub="$(printf "SELECT subdomain FROM core.workspace WHERE id = :'id';\n" | twenty_psql -v id="$id" || true)"
      [[ -n "$sub" ]] || continue
      url="http://${sub}.localhost:${port}/"
    fi
    json_safe "$url" || continue
    printf '{"workspace_url":"%s"}' "$url" | addon_cli configure twenty --instance "$slug" > /dev/null \
      || { jl_log "warning: ${slug}: couldn't store ${url}"; continue; }
    jl_log "${slug}: ${url}"
  done
}

cmd_mode() {
  local want="${1:-}"
  case "$want" in
    0 | 1) ;;
    *) jl_die "usage: crm.sh mode 0|1 (0 single-workspace, 1 multi-workspace)" bad_input ;;
  esac
  if [[ "$want" == 0 ]]; then
    local n
    load_rows
    n="$(local_slugs | grep -c . || true)"
    if [[ "$n" -gt 1 ]]; then
      jl_die "the local instance has ${n} workspaces; single-workspace mode allows one" bad_input
    fi
  fi
  upsert_env "$ENV_PATH" TWENTY_MULTIWORKSPACE "$want"
  sync_bool
  jl_log "Set TWENTY_MULTIWORKSPACE=${want}"
  if server_running; then
    docker compose up -d twenty-server twenty-worker >&2
    require_running
    update_workspace_urls "$want"
  else
    jl_log "twenty-server isn't running; the change applies on the next make up"
  fi
}

cmd_ensure() {
  # The Hermes bootstraps mount the store read-only; created here (0700, as
  # addon_store makes them) so Docker doesn't create them root-owned on Linux.
  # Not fatal: on a store Docker already created root-owned, make up goes on
  # and the warning says how to fix it.
  if ! mkdir -p "${STORE}/instances" "${STORE}/secrets" 2>/dev/null; then
    jl_log "warning: couldn't create ${STORE}/instances and ${STORE}/secrets (another user, often root, owns ${STORE}); run sudo chown -R \"\$(id -u):\$(id -g)\" '${STORE}'"
  fi
  if ! chmod 700 "$STORE" "${STORE}/instances" "${STORE}/secrets" 2>/dev/null; then
    jl_log "warning: couldn't set ${STORE}, its instances and its secrets to 0700 (another user, often root, owns one); run sudo chown -R \"\$(id -u):\$(id -g)\" '${STORE}'"
  fi
  sync_bool
  env_true TWENTY_LOCAL_ENABLED || return 0
  local dir
  dir="$(data_dir)"
  # Created here so Docker doesn't create them root-owned on Linux.
  mkdir -p "${dir}/db" "${dir}/storage"
}

for _a in "$@"; do
  # shellcheck disable=SC2034  # read by lib/json-lines.sh
  [[ "$_a" != --json ]] || JL_JSON=1
done

# Commands that print no done line reject --json.
case "${1:-}" in
  add | remove | access | login-link | open | mode | ensure | grant-admin | help | -h | --help)
    [[ "$JL_JSON" != 1 ]] || jl_fail bad_input "" "${1} does not take --json; run crm.sh --help" ;;
esac

case "${1:-}" in
  init) shift; cmd_init "$@" ;;
  add) shift; cmd_add "$@" ;;
  remove) shift; cmd_remove "$@" ;;
  access) shift; cmd_access "$@" ;;
  login-link) shift; cmd_login_link "$@" ;;
  key) shift; cmd_key "$@" ;;
  open) shift; cmd_open "$@" ;;
  mode) shift; cmd_mode "$@" ;;
  ensure) cmd_ensure ;;
  connect) shift; cmd_connect "$@" ;;
  disconnect) shift; cmd_disconnect "$@" ;;
  grant-admin) shift; cmd_grant_admin "$@" ;;
  -h | --help | help) usage ;;
  "") usage >&2; exit 2 ;;
  *) jl_die "unknown command '${1}'; run crm.sh --help" bad_input ;;
esac
