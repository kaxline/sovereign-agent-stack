#!/bin/sh
# The grep patterns below match compose's literal ${...} text, so single quotes are intended.
# shellcheck disable=SC2016
# Shape of the crm profile (local Twenty) in docker-compose.yml, and the flag
# that turns it on. See docs/crm.md.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
compose="$(mktemp)"
trap 'rm -f "$compose"' EXIT
compose_cat "$ROOT" > "$compose"

# One service's block, from its name to the next top-level service.
block() {
  awk -v name="  $1:" '
    $0 == name { on = 1; print; next }
    on && /^  [a-z0-9_-]+:$/ { exit }
    on && /^[a-z]/ { exit }
    on { print }
  ' "$compose"
}

for svc in twenty-server twenty-worker twenty-db twenty-redis; do
  b="$(block "$svc")"
  [ -n "$b" ] || fail "${svc} is missing"
  printf '%s\n' "$b" | grep -q 'profiles: \["crm"\]' || fail "${svc} must be in the crm profile only"
done

block twenty-server | grep -qF -- '- "127.0.0.1:${TWENTY_PORT:-3000}:3000"' \
  || fail "twenty-server publishes 127.0.0.1:\${TWENTY_PORT:-3000}:3000"
for svc in twenty-worker twenty-db twenty-redis; do
  if block "$svc" | grep -q '^    ports:'; then fail "${svc} must not publish a port"; fi
done

block twenty-worker | grep -qF 'DISABLE_DB_MIGRATIONS=true' || fail "worker must not run migrations"
block twenty-worker | grep -qF 'command: ["yarn", "worker:prod"]' || fail "worker runs yarn worker:prod"

[ "$(grep -cF -- '- TELEMETRY_ENABLED=false' "$compose")" = 2 ] \
  || fail "server and worker both set TELEMETRY_ENABLED=false"
[ "$(grep -cF -- '- IS_MULTIWORKSPACE_ENABLED=${TWENTY_MULTIWORKSPACE_BOOL:-false}' "$compose")" = 2 ] \
  || fail "server and worker both take IS_MULTIWORKSPACE_ENABLED from TWENTY_MULTIWORKSPACE_BOOL"

for svc in twenty-db twenty-redis; do
  block "$svc" | grep -qF 'networks: [crm]' || fail "${svc} is on the crm network only"
done
sed -n '/^networks:/,/^volumes:/p' "$compose" | grep -q '^  crm:' || fail "crm network is declared"

# Both flags reaching the bootstraps, and their sync-profiles rows, are checked
# for every add-on in test-addon-manifests.py. One line each in
# hermes-api-bootstrap, which hermes-browser-bootstrap extends.
[ "$(grep -cF -- '- ${ASSISTANT_DATA_ROOT:-./data}/addons/twenty:/bootstrap/addon-data/twenty:ro' "$compose")" = 1 ] \
  || fail "hermes-api-bootstrap (and so both bootstraps) mounts the Twenty instance store read-only"
[ "$(grep -cF -- '- ADDON_DATA_DIR=/bootstrap/addon-data' "$compose")" = 1 ] \
  || fail "hermes-api-bootstrap (and so both bootstraps) receives ADDON_DATA_DIR"
if grep -qF -- '/bootstrap/twenty-workspaces' "$compose"; then fail "no service mounts the old workspace files"; fi

# setup.sh: --crm turns both flags on; the secrets are generated for every
# install so enabling crm later needs no extra step, and never replaced.
setup="${ROOT}/scripts/setup.sh"
grep -qE '^    --crm\) SETUP_CRM=1; shift ;;$' "$setup" || fail "setup.sh accepts --crm"
grep -qF 'set_env_if_placeholder .env TWENTY_ENCRYPTION_KEY "$(random_value base64 32)"' "$setup" \
  || fail "setup.sh generates TWENTY_ENCRYPTION_KEY once"
grep -qF 'set_env_if_placeholder .env TWENTY_DB_PASSWORD "$(rand_hex 32)"' "$setup" \
  || fail "setup.sh generates a hex TWENTY_DB_PASSWORD once"
# The add-on flags come from the manifest table, written by setup_addon_flag_defaults.
grep -qF 'setup_addon_flag_defaults .env' "$setup" || fail "setup.sh writes the add-on flag defaults"
table="$(bash "${ROOT}/scripts/sync-profiles.sh" --addon-table)"
for k in TWENTY_LOCAL_ENABLED TWENTY_MCP_ENABLED; do
  printf '%s\n' "$table" | grep -qE "^${k} [a-z-]+ 0$" || fail "setup.sh seeds ${k}=0 (seed 0 in the add-on table)"
done
grep -qF "set_env_if_missing .env TWENTY_MULTIWORKSPACE 0" "$setup" || fail "setup.sh seeds TWENTY_MULTIWORKSPACE=0"
grep -qF 'sync_twenty_multiworkspace_bool' "$setup" || fail "setup.sh derives TWENTY_MULTIWORKSPACE_BOOL"
# setup.sh and crm.sh's sync_bool agree on every truthy spelling env_true accepts.
mw_tmp="$(mktemp -d)"
sed -n '/^sync_twenty_multiworkspace_bool() {/,/^}/p' "$setup" > "$mw_tmp/fn.sh"
for pair in "on:true" "True:true" " yes :true" "1:true" "0:false" "off:false" ":false"; do
  printf 'TWENTY_MULTIWORKSPACE=%s\n' "${pair%%:*}" > "$mw_tmp/.env"
  got="$(cd "$mw_tmp" && bash -c 'set -euo pipefail; source "$1/scripts/lib/env.sh"; source fn.sh
    sync_twenty_multiworkspace_bool; env_get_file .env TWENTY_MULTIWORKSPACE_BOOL' _ "$ROOT")"
  [ "$got" = "${pair#*:}" ] || fail "setup.sh: TWENTY_MULTIWORKSPACE='${pair%%:*}' gives ${got}, want ${pair#*:}"
done
rm -rf "$mw_tmp"
for k in TWENTY_LOCAL_ENABLED TWENTY_MCP_ENABLED TWENTY_MULTIWORKSPACE TWENTY_PORT TWENTY_IMAGE TWENTY_DATA_DIR TWENTY_ENCRYPTION_KEY TWENTY_DB_PASSWORD; do
  grep -qE "^#? ?${k}=" "${ROOT}/.env.example" || fail ".env.example documents ${k}"
done

# Workspace files left from before 0.3.13 hold keys and stay out of git.
git -C "$ROOT" check-ignore -q compose/twenty/workspaces/main.env \
  || fail "compose/twenty/workspaces/main.env must be gitignored"

printf 'OK Twenty compose profile\n'
