#!/usr/bin/env bash
# Vikunja todo lists (`todo` profile): database registration, account, and the
# two MCP tokens Hermes uses. See docs/todo.md.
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
# shellcheck source=lib/json-lines.sh
source "${ROOT}/scripts/lib/json-lines.sh"
# shellcheck disable=SC2034  # read by lib/json-lines.sh
JL_PREFIX=todo
JL_JSON=0
jl_init
JL_STEP=""

ENV_PATH="${ENV_FILE:-.env}"
SERVICE_FILE="${ROOT}/compose/postgres/services/vikunja.env"
ADDONS="${ADDONS_DIR:-${ROOT}/addons}"
# ASSISTANT_DATA_ROOT from the environment wins over the env file, as it does
# for compose.
DATA_ROOT="$(resolve_data_root_path)"
# The add-on's instance store (scripts/lib/addon_store.py): one
# instances/<slug>.json per Vikunja, secrets in secrets/<slug>.<name>, and
# proxy/login-map.conf for vikunja-proxy's /login-local.
STORE="${DATA_ROOT}/addons/vikunja"
# The bundled server's address on the stack's network, and the instance that
# stands for it.
LOCAL_URL="http://vikunja:3456"
MCP_PATH="/api/v2/mcp"
# Tokens are found again by title, so a re-run replaces them instead of piling up.
TOKEN_TITLE_RW="assistant-hermes-rw"
TOKEN_TITLE_RO="assistant-hermes-ro"
# The variables 0.3.20 and earlier kept the account and tokens in.
LEGACY_KEYS="VIKUNJA_USERNAME VIKUNJA_PASSWORD VIKUNJA_MCP_TOKEN_RO VIKUNJA_MCP_TOKEN_RW"

usage() {
  cat <<'EOF'
Usage: ./scripts/todo.sh <command> [--json]
       ./scripts/todo.sh connect --slug SLUG [--replace] --json   (values on stdin)
       ./scripts/todo.sh disconnect --slug SLUG --json
       ./scripts/todo.sh key create|revoke|list ...   (member keys, below)

Commands:
  prepare     Register Vikunja's schema in the shared Postgres
              (compose/postgres/services/vikunja.env), create the files
              directory and run migrate. setup.sh --todo runs this.
  ensure      prepare, but only when todo is in COMPOSE_PROFILES and quietly.
              make ensure-local (and so make up) runs this.
  init        With the stack up: create the Vikunja account (or adopt the
              only existing one) with a generated password, then mint the MCP
              tokens Hermes uses (read/write for the dashboard and WebUI,
              read-only for the API profile). Stores both and the account in
              the add-on's instance "main" (the bundled server), writes the
              login map vikunja-proxy reads, turns VIKUNJA_MCP_ENABLED on and
              recreates vikunja-proxy so nginx reads the map. With
              VIKUNJA_LOCAL_ENABLED off it does nothing and says so; it
              refuses when instance main is a remote Vikunja. Re-running
              replaces both tokens. Asks nothing.
  migrate     Upgrade from 0.3.20 or earlier: set VIKUNJA_LOCAL_ENABLED from
              VIKUNJA_MCP_ENABLED when it is missing, and move
              VIKUNJA_USERNAME, VIKUNJA_PASSWORD, VIKUNJA_MCP_TOKEN_RO and
              VIKUNJA_MCP_TOKEN_RW from .env into instance "main". Safe to
              repeat; logs what it moved, never the values. prepare and init
              run it.
  connect     addon.sh's hook for adding another Vikunja. Reads one JSON
              object on stdin (url, access, local, token_ro, token_rw), checks
              each token against <url>/api/v2/mcp and its tool list, and
              stores nothing; addon.sh writes the instance. --replace marks a
              connect --force.
  disconnect  addon.sh's hook for removing an instance. For the bundled
              server it notes that the account and its lists stay.
  key create --name NAME --access read|write [--slug S [--owner-stdin]] [--json]
  key revoke --id ID [--slug S [--owner-stdin]] [--json]
  key list --name NAME [--slug S [--owner-stdin]] [--json]
              One person's Vikunja API token, for Boundary. NAME is 1 to 64
              letters, digits, '.', '_' or '-'. create makes a token titled
              member:NAME:ro or member:NAME:rw, with the permissions and expiry
              of Hermes' own tokens for that level. revoke deletes only tokens
              whose title starts with member:, so Hermes' tokens can't be
              revoked through it. list covers tokens titled exactly
              member:NAME:ro or member:NAME:rw. With --json, stdout is one
              done line: {"id","token"} for create, {} for revoke,
              {"keys":[{"id","name"}]} for list. Without it, create prints the
              token alone, list prints "id name" lines and revoke prints
              nothing. A failure is the protocol's error line (docs/todo.md
              names them); progress goes to stderr, and the token never does.
              Slug main (the default) and any other local instance sign in
              with the account stored by init. A remote instance needs
              --owner-stdin with one JSON object {"username","password"} on
              stdin, which keeps the login off every command line and
              environment.
  open        Open the web app, signed in (http://localhost:3456/login-local).

--json (as addon.sh enable runs prepare, init and migrate for the vikunja
add-on): stdout is JSON lines only (docs/extending.md#json-lines). init
reports the steps migrate, account, tokens, store and proxy and ends with a
done line naming the account and the todos-main MCP server. Progress and
warnings go to stderr as "[todo] text" in either mode. connect and disconnect
need --json.

Examples:
  make todo-init
  make todo-open
EOF
}

# JSON lines and stderr text follow docs/extending.md#json-lines. A command's
# result goes to fd 3, the stdout jl_init saved; any other stdout goes to
# stderr (see the end of the file). note is progress (quiet while ensure runs
# prepare), warn is a warning; lib/secret.sh reports a failed write through
# warn.
TODO_QUIET=""
note() { [[ -n "$TODO_QUIET" ]] || jl_log "$1"; }
warn() { jl_log "warning: $1"; }

# step NAME MESSAGE / step_done MESSAGE: setup lines for one stage of init and
# connect; a failure until the next step is reported at NAME.
step() { JL_STEP="$1"; jl_setup "$1" running ",\"message\":$(jl_str "$2")"; }
step_done() { jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "$1")"; JL_STEP=""; }

# One private temp directory per run, removed on exit. Secrets pass between
# this script and Python as files in it, never on argv. Call it in the main
# shell, not in $(...), so the trap and TMP_ROOT belong to the script.
TMP_ROOT=""
tmp_root() {
  [[ -z "$TMP_ROOT" ]] || return 0
  TMP_ROOT="$(umask 077 && mktemp -d)"
  # shellcheck disable=SC2064  # the path is fixed now
  trap "rm -rf '$TMP_ROOT'" EXIT
}
# new_tmpd NAME: a fresh 0700 directory TMP_ROOT/NAME, path in TMPD.
TMPD=""
new_tmpd() {
  tmp_root
  TMPD="${TMP_ROOT}/$1"
  rm -rf "$TMPD"
  (umask 077 && mkdir "$TMPD")
}

# store_py [--mount DIR]... ARGS...: scripts/lib/vikunja_store.py through
# stack_python, with the data root mounted. The caller's VK_ACCOUNT, if set
# as a prefix to this call, reaches it.
store_py() {
  local mounts=(--mount "$DATA_ROOT")
  path_is_inside "$ADDONS" "$ROOT" || mounts+=(--mount "$ADDONS")
  while [[ "${1:-}" == --mount ]]; do
    mounts+=(--mount "$2")
    shift 2
  done
  ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" stack_python "${mounts[@]}" \
    --env ASSISTANT_DATA_ROOT --env ADDONS_DIR --env VK_ACCOUNT \
    -I "${ROOT}/scripts/lib/vikunja_store.py" "$@"
}

# put_secret PATH VALUE: lib/secret.sh's write_secret_value; a failure ends the
# run with an error line.
put_secret() {
  write_secret_value "$1" "$2" warn || jl_die "couldn't write ${1##*/}"
}

cmd_prepare() {
  if [[ ! -f "$SERVICE_FILE" ]]; then
    ./scripts/db.sh service-add vikunja
  fi
  # db-provision reads DB_SERVICE_PASSWORD; Vikunja reads its own variable
  # name from the same env_file, so mirror the password under that name.
  if ! grep -q '^VIKUNJA_DATABASE_PASSWORD=' "$SERVICE_FILE"; then
    local password
    password="$(grep -E '^DB_SERVICE_PASSWORD=' "$SERVICE_FILE" | head -1 | cut -d= -f2-)"
    [[ -n "$password" ]] || jl_die "${SERVICE_FILE#"${ROOT}"/} has no DB_SERVICE_PASSWORD" missing_settings
    printf 'VIKUNJA_DATABASE_PASSWORD=%s\n' "$password" >> "$SERVICE_FILE"
    note "Added VIKUNJA_DATABASE_PASSWORD to ${SERVICE_FILE#"${ROOT}"/}"
  fi
  local files_dir
  files_dir="$(resolve_data_root_path "$(env_get VIKUNJA_FILES_DIR ./data/vikunja/files)")"
  mkdir -p "$files_dir"
  # vikunja-proxy mounts this read-only; create it so Docker does not.
  mkdir -p "${STORE}/proxy"
  note "Vikunja attachments: ${files_dir}"
  cmd_migrate
}

cmd_open() {
  local url
  url="http://localhost:$(env_get VIKUNJA_PORT 3456)/login-local"
  if command -v open >/dev/null 2>&1; then
    open "$url"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1
  else
    printf '%s\n' "$url" >&3
  fi
}

cmd_ensure() {
  # The local flag counts too: make up adds the todo profile from it later,
  # and prepare must create the proxy directory before Docker creates it as root.
  if ! has_compose_profile todo && ! env_true VIKUNJA_LOCAL_ENABLED; then return 0; fi
  TODO_QUIET=1
  cmd_prepare >/dev/null
}

# Reads the lines vikunja_store.py prints (name<TAB>value) for the callers
# that only need to log its warnings.
log_store_lines() {
  local name value
  while IFS="$(printf '\t')" read -r name value; do
    if [[ "$name" == warn ]]; then warn "$value"; fi
  done <<EOF
$1
EOF
  return 0
}

# reload_proxy [force]: make vikunja-proxy read the login map again. nginx
# loads it at start, so a map written under a running proxy needs a reload.
# Without "force" a proxy that isn't running is left alone (it reads the map
# when it starts). With "force" the container is recreated, or created if it
# doesn't exist yet.
reload_proxy() {
  if [[ "${1:-}" == force ]]; then
    docker compose up -d --no-deps --force-recreate vikunja-proxy >/dev/null 2>&1 \
      || warn "could not recreate vikunja-proxy; run make up"
  elif svc_running vikunja-proxy; then
    docker compose exec -T vikunja-proxy nginx -s reload >/dev/null 2>&1 \
      || warn "could not reload vikunja-proxy; run make up"
  fi
  return 0
}

# Upgrade from 0.3.20 and earlier. Idempotent: each step checks what is left
# to do. See docs/todo.md.
cmd_migrate() {
  # VIKUNJA_LOCAL_ENABLED is new in 0.3.21 and starts the bundled server. Until
  # now VIKUNJA_MCP_ENABLED did both, so it keeps its value.
  if [[ -f "$ENV_PATH" ]] && ! grep -q '^VIKUNJA_LOCAL_ENABLED=' "$ENV_PATH"; then
    local flag=0
    if env_true VIKUNJA_MCP_ENABLED; then flag=1; fi
    upsert_env "$ENV_PATH" VIKUNJA_LOCAL_ENABLED "$flag"
    note "Set VIKUNJA_LOCAL_ENABLED=${flag} (from VIKUNJA_MCP_ENABLED)"
  fi

  local key have_all=1 present=()
  for key in $LEGACY_KEYS; do
    if [[ -n "$(env_get "$key")" ]]; then present+=("$key"); else have_all=0; fi
  done
  # main counts as stored only when it is the bundled server with both tokens
  # and the password in place: apply_instance writes the JSON before the
  # secrets, and main may be a remote instance someone connected.
  local main_file=0 main_stored=0 map_written=0
  if [[ -f "${STORE}/instances/main.json" ]]; then main_file=1; fi

  if [[ "$main_file" == 0 && "$have_all" == 1 ]]; then
    local username
    username="$(env_get VIKUNJA_USERNAME)"
    new_tmpd migrate
    put_secret "${TMPD}/account_password" "$(env_get VIKUNJA_PASSWORD)"
    put_secret "${TMPD}/token_ro" "$(env_get VIKUNJA_MCP_TOKEN_RO)"
    put_secret "${TMPD}/token_rw" "$(env_get VIKUNJA_MCP_TOKEN_RW)"
    local out
    out="$(VK_ACCOUNT="$username" store_py --mount "$TMPD" write-main "$TMPD")" \
      || jl_die "could not write instance main to ${STORE}"
    log_store_lines "$out"
    note "Moved the account and both tokens from .env into instance main"
    map_written=1
  fi
  if [[ -f "${STORE}/instances/main.json" ]] && store_py main-complete; then main_stored=1; fi
  if [[ "$main_stored" == 0 && "${#present[@]}" -gt 0 ]]; then
    warn "Instance main isn't the complete bundled server (local, both tokens, account password); keeping ${present[*]} in .env. Run ./scripts/todo.sh init to finish it."
  fi

  if [[ "$main_stored" == 1 ]]; then
    for key in ${present[@]+"${present[@]}"}; do
      remove_env "$ENV_PATH" "$key"
      note "Removed ${key} from .env"
    done
    # The login map is rebuilt from main when it is missing.
    if [[ ! -f "${STORE}/proxy/login-map.conf" ]]; then
      log_store_lines "$(store_py write-map)" || true
      map_written=1
    fi
  fi
  # A running proxy loaded its map before this one was written.
  if [[ "$map_written" == 1 ]]; then reload_proxy; fi
}

require_running() {
  docker info >/dev/null 2>&1 || jl_die "Docker daemon is not running" server_unreachable
  if ! svc_running vikunja; then
    jl_die "vikunja is not running — add todo to COMPOSE_PROFILES (./scripts/setup.sh --todo) and make up" server_unreachable
  fi
}

vikunja_cli() {
  docker compose exec -T vikunja /app/vikunja/vikunja "$@"
}

# "<id> <username>" per account, from the CLI's table output.
list_users() {
  vikunja_cli user list 2>/dev/null | awk -F'│' 'NF > 3 {
    id = $2; name = $3; gsub(/ /, "", id); gsub(/ /, "", name)
    if (id ~ /^[0-9]+$/) print id, name
  }'
}

# HTTP status of a login attempt. The body goes over stdin, not argv.
login_status() {
  printf '{"username":"%s","password":"%s"}' "$2" "$3" \
    | curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
      --data-binary @- "$1/api/v1/login"
}

# save_account USER PASSWORD: put a new password in instance main at once (no
# tokens yet; they are optional settings), so a later failure doesn't lose it.
save_account() {
  local out
  put_secret "${TMPD}/account_password" "$2"
  out="$(VK_ACCOUNT="$1" store_py --mount "$TMPD" write-main "$TMPD")" \
    || jl_die "could not write instance main to ${STORE}"
  log_store_lines "$out"
}

cmd_init() {
  step migrate "moving 0.3.20 settings into instance main"
  cmd_migrate
  step_done "legacy settings checked"
  # Instance main is the bundled server's. A remote Vikunja stored under that
  # name would be overwritten by the account and tokens init writes.
  local main_info
  main_info="$(store_py instance-info main)" || jl_die "couldn't read the Vikunja add-on's store"
  if printf '%s\n' "$main_info" | grep -qx "$(printf 'local\t0')"; then
    jl_die "instance main holds a remote Vikunja, but main is the bundled server's name; connect that one under another name (addon.sh connect), or disconnect it first" bad_input
  fi
  if ! env_true VIKUNJA_LOCAL_ENABLED; then
    note "The bundled Vikunja is off (VIKUNJA_LOCAL_ENABLED=0), so there is no account or token to set up. Turn it on with ./scripts/setup.sh --todo or addon.sh enable vikunja, then run make todo-init."
    jl_done "\"message\":\"bundled server off\",\"mcp\":[]"
    return 0
  fi
  require_running
  step account "setting up the Vikunja account"
  local base
  base="http://127.0.0.1:$(env_get VIKUNJA_PORT 3456)"

  # The stack owns this account's password: generated, kept in instance main,
  # and used by /login-local so nobody has to remember it. The account is
  # read from main first, then from .env for an install whose migrate could
  # not move it. See docs/todo.md.
  local username="" password="" name value
  new_tmpd init
  while IFS="$(printf '\t')" read -r name value; do
    if [[ "$name" == account && "$value" != - ]]; then username="$value"; fi
  done <<EOF
$(store_py --mount "$TMPD" show-main "$TMPD")
EOF
  if [[ -n "$username" ]]; then
    if [[ -f "${TMPD}/account_password" ]]; then password="$(cat "${TMPD}/account_password")"; fi
  else
    username="$(env_get VIKUNJA_USERNAME)"
    password="$(env_get VIKUNJA_PASSWORD)"
  fi

  local users count
  users="$(list_users)"
  count="$(printf '%s' "$users" | grep -c . || true)"
  if [[ -z "$username" ]]; then
    if [[ "$count" -eq 1 ]]; then
      username="${users#* }"
      note "Adopting the existing Vikunja account '${username}'"
    elif [[ "$count" -eq 0 ]]; then
      username="$(id -un | tr -c 'A-Za-z0-9._\n-' '_')"
    else
      jl_die "Vikunja has ${count} accounts; set VIKUNJA_USERNAME in .env to the one Hermes and /login-local should use" missing_settings
    fi
  fi
  [[ "$username" =~ ^[A-Za-z0-9._-]+$ ]] || jl_die "the Vikunja account name may use letters, digits, '.', '_' and '-'" bad_input

  # vikunja-proxy's login map takes a generated (hex) password only.
  local user_id hex_re='^[0-9a-f]+$'
  user_id="$(printf '%s\n' "$users" | awk -v u="$username" '$2 == u { print $1 }')"
  if [[ -z "$user_id" ]]; then
    [[ "$password" =~ $hex_re ]] || password="$(random_value hex 24)"
    note "Creating Vikunja account '${username}'"
    vikunja_cli user create -u "$username" -e "${username}@localhost.localdomain" -p "$password" >/dev/null \
      || jl_die "vikunja user create failed (docker compose logs vikunja)"
    save_account "$username" "$password"
  elif [[ ! "$password" =~ $hex_re || "$(login_status "$base" "$username" "$password")" != 200 ]]; then
    # An account made by hand (or a stale password): give it a managed one.
    local odd_password=0
    if [[ -n "$password" && ! "$password" =~ $hex_re ]]; then odd_password=1; fi
    password="$(random_value hex 24)"
    if [[ "$odd_password" == 1 ]]; then
      note "The password stored for '${username}' isn't the generated hex form the login map needs; setting a new one (kept in instance main)"
    else
      note "Setting a generated password on '${username}' (kept in instance main)"
    fi
    vikunja_cli user reset-password "$user_id" --direct -p "$password" >/dev/null \
      || jl_die "vikunja user reset-password failed (docker compose logs vikunja)"
    save_account "$username" "$password"
  else
    note "Using Vikunja account '${username}'"
  fi
  step_done "account '${username}' is ready"

  # Log in, then mint the tokens. Python keeps the password and the tokens off
  # argv and out of the shell's output: they pass as files in TMPD. It runs in
  # the Hermes image on Vikunja's network, so the host needs no python3.
  step tokens "minting the MCP tokens"
  local out api="http://vikunja-proxy:8080" netopt=(--network-of vikunja-proxy)
  if [[ "${STACK_PYTHON:-}" == host ]]; then api="$base"; netopt=(); fi
  out="$(VK_BASE="$api" VK_USER="$username" VK_PASS="$password" VK_OUT="$TMPD" \
    VK_TITLE_RW="$TOKEN_TITLE_RW" VK_TITLE_RO="$TOKEN_TITLE_RO" \
    stack_python ${netopt[@]+"${netopt[@]}"} --mount "$TMPD" --env VK_BASE --env VK_USER --env VK_PASS \
      --env VK_OUT --env VK_TITLE_RW --env VK_TITLE_RO -I "${ROOT}/scripts/lib/vikunja_tokens.py")" \
    || jl_die "token setup failed"
  local line
  while IFS= read -r line; do
    case "$line" in
      LOG\ *) note "${line#LOG }" ;;
    esac
  done <<EOF
$out
EOF
  step_done "both tokens minted"

  step store "storing the account and tokens in instance main"
  put_secret "${TMPD}/account_password" "$password"
  out="$(VK_ACCOUNT="$username" store_py --mount "$TMPD" write-main "$TMPD")" \
    || jl_die "could not write instance main to ${STORE}"
  log_store_lines "$out"
  note "Stored the account and both tokens in instance main (${STORE#"${ROOT}"/})"

  # Anything migrate left behind (a partial set) is dead now.
  local key
  for key in $LEGACY_KEYS; do
    if grep -q "^${key}=" "$ENV_PATH" 2>/dev/null; then
      remove_env "$ENV_PATH" "$key"
      note "Removed ${key} from .env"
    fi
  done
  upsert_env "$ENV_PATH" VIKUNJA_MCP_ENABLED 1
  step_done "instance main holds the account and both tokens"
  step proxy "recreating vikunja-proxy to read the login map"
  # nginx reads the login map when it starts, and an unchanged config doesn't
  # recreate the container, so recreate it to pick the map up for /login-local.
  reload_proxy force
  step_done "vikunja-proxy reads the login map"
  # addon.sh reloads Hermes itself.
  if [[ "$JL_JSON" != 1 ]]; then
    jl_log "Open your todo lists (signed in): make todo-open, or http://localhost:$(env_get VIKUNJA_PORT 3456)/login-local"
    jl_log "Register the tokens with Hermes (about two minutes): make hermes-reload"
  fi
  jl_done "\"account\":$(jl_value "$username"),\"mcp\":[\"todos-main\"]"
}

# addon.sh's connect hook. Checks the values on stdin and each token against
# <url>/api/v2/mcp; stores nothing (addon.sh writes the instance after this
# passes).
cmd_connect() {
  local slug="" json=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --json) json=1; shift ;;
      # addon.sh connect --force: the hook checks the new values as for a
      # new instance, and addon.sh replaces the stored one.
      --replace) shift ;;
      *) jl_die "unknown option for connect: $1" bad_input ;;
    esac
  done
  [[ -n "$json" ]] || jl_die "connect is addon.sh's hook: todo.sh connect --slug S --json, values on stdin" bad_input
  valid_slug "$slug" || jl_fail bad_slug "" "slug '${slug}' must use lowercase letters, digits and hyphens, a letter first"

  new_tmpd connect
  local parsed
  parsed="$(store_py --mount "$TMPD" connect-values "$TMPD")" \
    || jl_fail bad_input "" "couldn't read the values on stdin"
  local name value url="" access="" local_="" has_ro="" has_rw="" write_tools=""
  while IFS="$(printf '\t')" read -r name value; do
    case "$name" in
      error) jl_fail bad_input "" "$value" ;;
      url) url="$value" ;;
      access) access="$value" ;;
      local) local_="$value" ;;
      has_ro) has_ro="$value" ;;
      has_rw) has_rw="$value" ;;
      write_tools) write_tools="$value" ;;
    esac
  done <<EOF
$parsed
EOF
  [[ "$url" != - && -n "$url" ]] || jl_fail bad_input "" "url must be an http(s) URL"
  [[ "$access" != - && -n "$access" ]] || jl_fail bad_input "" "access must be read or write"
  [[ "$local_" != bad ]] || jl_fail bad_input "" "local must be true or false"
  [[ "$local_" == 1 ]] || local_=0
  if [[ "$slug" == main && "$local_" != 1 ]]; then
    jl_fail bad_input "" "main is the bundled server's instance; pick another name for a remote Vikunja"
  fi

  url="$(jl_norm_url "$url" "$MCP_PATH")"
  local is_local_url=0
  if [[ "$url" == "$LOCAL_URL" ]]; then is_local_url=1; fi
  if [[ "$local_" == 1 && "$is_local_url" == 0 ]]; then
    jl_fail local_mismatch "" "local is true, but the URL isn't ${LOCAL_URL}"
  fi
  if [[ "$local_" == 0 && "$is_local_url" == 1 ]]; then
    jl_fail local_mismatch "" "${LOCAL_URL} is the bundled server; send local: true"
  fi
  if [[ "$local_" == 1 ]] && ! env_true VIKUNJA_LOCAL_ENABLED; then
    jl_fail local_off "" "the bundled server is off (VIKUNJA_LOCAL_ENABLED=0)"
  fi
  if [[ "$access" == write && "$has_rw" != 1 ]]; then
    jl_fail missing_token "" "write access needs token_rw"
  fi
  if [[ "$access" == read && "$has_ro" != 1 ]]; then
    jl_fail missing_token "" "read access needs token_ro"
  fi

  # The host reaches the bundled server on vikunja-proxy's published port.
  local check="$url"
  if [[ "$local_" == 1 ]]; then check="http://127.0.0.1:$(env_get VIKUNJA_PORT 3456)"; fi
  local kind code
  for kind in token_rw token_ro; do
    [[ -f "${TMPD}/${kind}" ]] || continue
    JL_STEP="check-${kind//_/-}"
    jl_setup "$JL_STEP" running ",\"message\":$(jl_str "${kind}: checking")"
    code="$(mcp_status "$check" "${TMPD}/${kind}" "$MCP_PATH")"
    case "$code" in
      200) jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "${kind}: Vikunja accepts it")" ;;
      401) jl_fail login_refused "$JL_STEP" "Vikunja rejects ${kind} (HTTP 401)" ;;
      404|405) jl_fail no_mcp "$JL_STEP" "${url}${MCP_PATH} answered HTTP ${code}; Vikunja's MCP server needs 2.7.0 or later" ;;
      timeout) jl_fail timeout "$JL_STEP" "no answer from ${url}${MCP_PATH} within ${MCP_PROBE_TIMEOUT} seconds" ;;
      000) jl_fail server_unreachable "$JL_STEP" "no answer from ${url}${MCP_PATH}; check the URL" ;;
      *) jl_fail server_unreachable "$JL_STEP" "${url}${MCP_PATH} answered HTTP ${code} for ${kind}" ;;
    esac
  done

  # A read-only token must not list write tools, and a read-write one must
  # list them: swapped tokens would otherwise give the agent the wrong access.
  # shellcheck disable=SC2086  # one argument per tool name
  set -- $write_tools
  local listed rest
  if [[ -f "${TMPD}/token_ro" && $# -gt 0 ]]; then
    JL_STEP="check-tools-ro"
    jl_setup "$JL_STEP" running ",\"message\":$(jl_str "checking what token_ro can call")"
    listed="$(tools_listed "$check" "${TMPD}/token_ro" "$MCP_PATH" "$@")"
    case "$listed" in
      ok\ *)
        rest="${listed#ok }"
        if [[ "$rest" == *" "* ]]; then rest="${rest#* }"; else rest=""; fi
        [[ -z "$rest" ]] || jl_fail ro_can_write "$JL_STEP" "token_ro lists write tools (${rest}); give it read-only permissions in Vikunja"
        jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "token_ro lists no write tool")"
        ;;
      *) jl_fail no_mcp "$JL_STEP" "couldn't read token_ro's tool list from ${url}${MCP_PATH} (${listed#unknown })" ;;
    esac
  fi
  if [[ -f "${TMPD}/token_rw" && $# -gt 0 ]]; then
    JL_STEP="check-tools-rw"
    jl_setup "$JL_STEP" running ",\"message\":$(jl_str "checking what token_rw can call")"
    listed="$(tools_listed "$check" "${TMPD}/token_rw" "$MCP_PATH" "$@")"
    case "$listed" in
      ok\ *)
        rest="${listed#ok }"
        if [[ "$rest" == *" "* ]]; then rest="${rest#* }"; else rest=""; fi
        [[ -n "$rest" ]] || jl_fail rw_cant_write "$JL_STEP" "token_rw lists none of Vikunja's write tools; it needs write permissions"
        jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "token_rw can call the write tools")"
        ;;
      *) jl_fail no_mcp "$JL_STEP" "couldn't read token_rw's tool list from ${url}${MCP_PATH} (${listed#unknown })" ;;
    esac
  fi
  JL_STEP=""
  jl_done "\"account\":$(jl_value "$slug"),\"mcp\":[$(jl_value "todos-${slug}")]"
}

# addon.sh's disconnect hook. addon.sh removes the instance files afterwards;
# for the bundled server the note says the account stays in Vikunja.
cmd_disconnect() {
  local slug="" json=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --json) json=1; shift ;;
      *) jl_die "unknown option for disconnect: $1" bad_input ;;
    esac
  done
  [[ -n "$json" ]] || jl_die "disconnect is addon.sh's hook: todo.sh disconnect --slug S --json" bad_input
  valid_slug "$slug" || jl_fail bad_slug "" "slug '${slug}' must use lowercase letters, digits and hyphens, a letter first"
  # Read straight from the file (addon_store writes json.dumps(indent=2)), so
  # an unreadable store can't fail the hook.
  if grep -Eq '"local": *true' "${STORE}/instances/${slug}.json" 2>/dev/null; then
    jl_done "\"account\":$(jl_value "$slug"),\"message\":$(jl_str "The account and its lists stay on the bundled Vikunja; delete them there if you're done with them")"
  else
    jl_done "\"account\":$(jl_value "$slug")"
  fi
}

# key_finish ACTION JSON RC OUT: ends a key command from vikunja_keys.py's
# stdout. On success OUT is "id<TAB>token" for create, "id<TAB>name" lines for
# list and empty for revoke; on failure one "CODE<TAB>message" line (anything
# else is command_failed).
key_finish() {
  local action="$1" json="$2" rc="$3" out="$4" line code msg id token name list="" sep=""
  if [[ "$rc" != 0 ]]; then
    line="${out%%$'\n'*}"
    code=command_failed
    msg="vikunja_keys.py ${action} failed (exit ${rc})"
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
      while IFS=$'\t' read -r id name; do
        [[ -n "$id" ]] || continue
        if [[ "$json" == 1 ]]; then
          list="${list}${sep}{\"id\":$(jl_value "$id"),\"name\":$(jl_value "$name")}"
          sep=,
        else
          printf '%s %s\n' "$id" "$name" >&3
        fi
      done <<< "$out"
      jl_done "\"keys\":[${list}]" ;;
  esac
}

# One person's API token on a Vikunja, run by Boundary. The result goes to fd
# 3: with --json one done line, without it the token (create) or "id name"
# lines (list). A failure is the protocol's error line (docs/todo.md lists the
# names). The work is in lib/vikunja_keys.py.
cmd_key() {
  local action="${1:-}" name="" access="" id="" slug="main" owner_stdin="" login="" json=0
  [[ $# -eq 0 ]] || shift
  case "$action" in
    create | revoke | list) ;;
    *) jl_die "usage: todo.sh key create|revoke|list (todo.sh --help)" bad_input ;;
  esac
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --name) jl_need_value "$@"; name="$2"; shift 2 ;;
      --access) jl_need_value "$@"; access="$2"; shift 2 ;;
      --id) jl_need_value "$@"; id="$2"; shift 2 ;;
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --owner-stdin) owner_stdin=1; shift ;;
      --json) json=1; shift ;;
      *) jl_die "unknown option for key ${action}: $1" bad_input ;;
    esac
  done
  valid_slug "$slug" || jl_die "--slug must use lowercase letters, digits and hyphens" bad_slug
  local args=("$action" --slug "$slug")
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
    # Read with the builtin, before anything else can consume stdin. The login
    # then travels only through this shell's memory and a pipe to Python: no
    # argv, no environment, no container env.
    IFS= read -r -d '' login || true
    [[ -n "${login//[[:space:]]/}" ]] || jl_die "--owner-stdin needs {\"username\", \"password\"} on stdin; stdin is empty" bad_input
    args+=(--owner-stdin)
  fi

  local info is_local=0 line_name line_value found=""
  info="$(store_py instance-info "$slug")" || jl_die "couldn't read the Vikunja add-on's store"
  while IFS="$(printf '\t')" read -r line_name line_value; do
    case "$line_name" in
      local) found=1; is_local="$line_value" ;;
    esac
  done <<EOF
$info
EOF
  [[ -n "$found" ]] || jl_die "no Vikunja instance '${slug}'" not_found
  local base opts=()
  if [[ "$is_local" == 1 ]]; then
    [[ -z "$owner_stdin" ]] || jl_die "instance '${slug}' is the bundled server and signs in with its stored account; drop --owner-stdin" bad_input
    env_true VIKUNJA_LOCAL_ENABLED || jl_fail local_off "" "the bundled server is off (VIKUNJA_LOCAL_ENABLED=0)"
    docker info >/dev/null 2>&1 || jl_fail local_off "" "Docker isn't running"
    svc_running vikunja-proxy || jl_fail local_off "" "the bundled Vikunja isn't running; make up"
    # As cmd_init reaches it: through vikunja-proxy on the stack's network, or
    # on its published port when Python runs on the host.
    base="http://vikunja-proxy:8080"
    opts=(--network-of vikunja-proxy)
    if [[ "${STACK_PYTHON:-}" == host ]]; then
      base="http://127.0.0.1:$(env_get VIKUNJA_PORT 3456)"
      opts=()
    fi
  else
    [[ -n "$owner_stdin" ]] || jl_die "instance '${slug}' is a remote Vikunja; pass --owner-stdin with {\"username\", \"password\"} on stdin" bad_input
    local value=""
    while IFS="$(printf '\t')" read -r line_name line_value; do
      if [[ "$line_name" == url ]]; then value="$line_value"; fi
    done <<EOF
$info
EOF
    [[ -n "$value" && "$value" != - ]] || jl_die "instance '${slug}' has no URL"
    # addon.sh stores the URL as connect received it, which may end in a
    # slash or /api/v2/mcp.
    base="$(jl_norm_url "$value" "$MCP_PATH")"
  fi

  local out rc=0
  opts+=(--mount "$DATA_ROOT" --env ASSISTANT_DATA_ROOT --env ADDONS_DIR --env VK_BASE)
  path_is_inside "$ADDONS" "$ROOT" || opts+=(--mount "$ADDONS")
  # printf is a builtin: the pipe's writer is a subshell, not a new program.
  # The helper's answer is captured; only the protocol line reaches stdout.
  if [[ -n "$owner_stdin" ]]; then
    out="$(printf '%s' "$login" | VK_BASE="$base" ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" \
      stack_python "${opts[@]}" -I "${ROOT}/scripts/lib/vikunja_keys.py" "${args[@]}")" || rc=$?
  else
    out="$(VK_BASE="$base" ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" \
      stack_python "${opts[@]}" -I "${ROOT}/scripts/lib/vikunja_keys.py" "${args[@]}" </dev/null)" || rc=$?
  fi
  key_finish "$action" "$json" "$rc" "$out"
}

cmd="${1:-}"
[[ $# -eq 0 ]] || shift
case "$cmd" in
  -h|--help) usage; exit 0 ;;
  "") usage >&2; exit 2 ;;
esac
for a in "$@"; do
  # shellcheck disable=SC2034  # read by lib/json-lines.sh
  [[ "$a" != --json ]] || JL_JSON=1
done
case "$cmd" in
  open | ensure)
    [[ "$JL_JSON" != 1 ]] || jl_fail bad_input "" "${cmd} does not take --json; run todo.sh --help" ;;
esac
# Results go to fd 3, the stdout jl_init saved; stray stdout becomes stderr.
exec 1>&2
case "$cmd" in
  key) cmd_key "$@"; exit ;;
  connect) cmd_connect "$@"; exit ;;
  disconnect) cmd_disconnect "$@"; exit ;;
esac
case "${1:-}" in
  --json|"") ;;
  *) jl_die "unknown option '${1}'; run todo.sh --help" bad_input ;;
esac
case "$cmd" in
  prepare) cmd_prepare; jl_done "" ;;
  open) cmd_open ;;
  ensure) cmd_ensure ;;
  init) cmd_init ;;
  migrate) cmd_migrate; jl_done "" ;;
  *) jl_die "unknown command '${cmd}'; run todo.sh --help" bad_input ;;
esac
