# make doctor's Vikunja checks that need no running container. Sourced by
# scripts/doctor.sh, which runs from the repo root and provides the helpers in
# doctor-kit.sh; scripts/test-todo-doctor.sh runs them against temp files.
# Nothing here prints a token or a password.
# shellcheck shell=bash

# A string field from an instance file, without a JSON parser.
todo_json_get() {
  sed -n "s/.*\"${2}\": *\"\\([^\"]*\\)\".*/\\1/p" "$1" 2>/dev/null | head -1 || true
}

# todo_flag_checks: VIKUNJA_LOCAL_ENABLED against the todo profile and
# VIKUNJA_MCP_ENABLED against todo-mcp, as sync-profiles.sh keeps them.
todo_flag_checks() {
  check_flag_profile VIKUNJA_LOCAL_ENABLED todo
  check_flag_profile VIKUNJA_MCP_ENABLED todo-mcp
  if has_profile todo && ! env_true VIKUNJA_LOCAL_ENABLED; then
    check_flag_set VIKUNJA_LOCAL_ENABLED todo "make ensure-local drops the profile"
  fi
  if has_profile todo-mcp && ! env_true VIKUNJA_MCP_ENABLED; then
    check_flag_set VIKUNJA_MCP_ENABLED todo-mcp "Hermes will not register the Vikunja tools"
  fi
}

# todo_account_checks: instance main in the add-on store (data/addons/vikunja),
# which todo.sh init writes, and the .env variables 0.3.20 and earlier used.
todo_account_checks() {
  local store="${DATA_ROOT}/addons/vikunja" f account name missing=""
  f="${store}/instances/main.json"
  # Without the bundled server, instance main is optional: a remote-only
  # install has none.
  if [[ ! -f "$f" ]] && ! env_true VIKUNJA_LOCAL_ENABLED; then
    :
  elif [[ -f "$f" ]]; then
    account="$(todo_json_get "$f" account)"
    for name in token_ro token_rw account_password; do
      [[ -s "${store}/secrets/main.${name}" ]] || missing="${missing:+$missing, }main.${name}"
    done
    if [[ -z "$account" ]]; then
      warn "instance main has no account — after make up, run make todo-init"
    elif [[ -n "$missing" ]]; then
      warn "instance main (account '${account}') lacks ${missing} in ${store}/secrets — run make todo-init"
    else
      ok "instance main: account '${account}', both tokens and the password are stored"
    fi
    if [[ -s "${store}/proxy/login-map.conf" ]]; then
      ok "vikunja-proxy has a login map for /login-local"
    else
      warn "${store}/proxy/login-map.conf is missing — run make todo-init; /login-local answers 503 until then"
    fi
  else
    warn "no instance main in ${store}/instances — after make up, run make todo-init"
  fi
  local legacy="" k
  for k in VIKUNJA_USERNAME VIKUNJA_PASSWORD VIKUNJA_MCP_TOKEN_RO VIKUNJA_MCP_TOKEN_RW; do
    [[ -z "$(env_get "$k")" ]] || legacy="${legacy:+$legacy, }${k}"
  done
  if [[ -n "$legacy" ]]; then
    warn ".env still has ${legacy} — run ./scripts/todo.sh migrate to move them into instance main"
  fi
}

# The entry for server NAME in a config.yaml: its lines up to the next entry.
todo_entry_block() {
  awk -v want="  ${2}:" '
    $0 == want { on = 1; print; next }
    on && /^  [^ ]/ { exit }
    on && /^[^ ]/ { exit }
    on { print }
  ' "$1"
}

# todo_profile_checks: for each Hermes profile with a config.yaml, every
# todos-* entry must have an Authorization header that references its
# <NAME>_KEY (TODOS_MAIN_KEY for todos-main) and the profile's .env must
# set that key. A leftover pre-0.3.21 `todos` entry warns. Instance main must
# be registered where its token exists. api-server fails when it holds the
# read/write token of any stored instance.
todo_profile_checks() {
  local pair label cfg envfile name keyenv block slug f main_on=0
  local store="${DATA_ROOT}/addons/vikunja"
  if [[ -f "${store}/instances/main.json" ]] && env_true VIKUNJA_MCP_ENABLED; then
    if grep -Eq '"local": *true' "${store}/instances/main.json" && ! env_true VIKUNJA_LOCAL_ENABLED; then
      main_on=0
    else
      main_on=1
    fi
  fi
  for pair in "default:data/hermes/config.yaml:data/hermes/.env" \
    "api-server:data/hermes/profiles/api-server/config.yaml:data/hermes/profiles/api-server/.env" \
    "browser:data/hermes/profiles/browser/config.yaml:data/hermes/profiles/browser/.env"; do
    IFS=':' read -r label cfg envfile <<< "$pair"
    [[ -f "$cfg" ]] || continue
    while IFS= read -r name; do
      [[ -n "$name" ]] || continue
      keyenv="$(printf '%s_KEY' "$name" | tr '[:lower:]' '[:upper:]' | tr -c 'A-Z0-9_\n' '_')"
      block="$(todo_entry_block "$cfg" "$name")"
      if printf '%s\n' "$block" | grep -qF -- "\${${keyenv}}" \
        && grep -qE "^${keyenv}=.+" "$envfile" 2>/dev/null; then
        ok "Hermes ${label} profile registers ${name}"
      else
        warn "Hermes ${label} profile's ${name} entry has no usable key (its header must reference \${${keyenv}} and the profile .env must set it) — run make hermes-reload"
      fi
    done < <(grep -oE '^  todos-[a-z0-9-]+:' "$cfg" | sed 's/^  //; s/:$//')
    if grep -qE '^  todos:' "$cfg"; then
      warn "Hermes ${label} profile still has the pre-0.3.21 todos entry — run make hermes-reload (it becomes todos-main)"
    fi
    if [[ "$main_on" -eq 1 ]] && ! grep -qE '^  todos-main:' "$cfg"; then
      # api-server only gets an entry when instance main has a read-only token.
      if [[ "$label" != api-server || -s "${store}/secrets/main.token_ro" ]]; then
        warn "Hermes ${label} profile has no todos-main entry — run make hermes-reload"
      fi
    fi
  done
  # The read/write token of an instance must not be one api-server holds.
  local rw
  for f in "${store}/instances"/*.json; do
    [[ -f "$f" ]] || continue
    slug="$(basename "$f" .json)"
    [[ -s "${store}/secrets/${slug}.token_rw" ]] || continue
    keyenv="$(printf 'todos-%s_KEY' "$slug" | tr '[:lower:]' '[:upper:]' | tr -c 'A-Z0-9_\n' '_')"
    rw="$(cat "${store}/secrets/${slug}.token_rw")"
    check_api_server_lacks_key "$keyenv" "$rw" \
      "api-server holds todos-${slug}'s read/write token — run make hermes-reload (unattended sessions must stay read-only)"
    rw=""
  done
}
