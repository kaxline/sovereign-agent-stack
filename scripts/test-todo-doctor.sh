#!/usr/bin/env bash
# make doctor's Vikunja checks (scripts/lib/doctor-todo.sh) against temp
# files: an instance store holding main, and profile files laid out as the
# bootstrap writes them (mcp_servers.todos-main with an Authorization header
# that references ${TODOS_MAIN_KEY}, and TODOS_MAIN_KEY in the profile's .env).
# The tokens and the password are fake and must not show in any output.
#
#   bash scripts/test-todo-doctor.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
work="$tmp/work"
h="$work/data/hermes"
store="$work/data/addons/vikunja"
mkdir -p "$h/profiles/api-server" "$h/profiles/browser" "$store/instances" "$store/secrets" "$store/proxy"

cat > "$tmp/harness.sh" <<'SH'
set -euo pipefail
# shellcheck source=lib/doctor-kit.sh
source "${ROOT}/scripts/lib/doctor-kit.sh"
# shellcheck source=lib/doctor-todo.sh
source "${ROOT}/scripts/lib/doctor-todo.sh"
for check in "$@"; do "$check"; done
SH

out="$tmp/out"
# doctor CHECK...: run the named checks in $work with ASSISTANT_DATA_ROOT set.
doctor() {
  (cd "$work" && ROOT="$ROOT" ASSISTANT_DATA_ROOT="$work/data" bash "$tmp/harness.sh" "$@") > "$out" 2>&1 \
    || fail "the checks exited non-zero ($(cat "$out"))"
  if grep -qE 'tok-(rw|ro)|pw-SECRET' "$out"; then fail "a secret reached the output ($(cat "$out"))"; fi
}
has() { grep -qF -- "$2" "$out" || fail "$1 (output: $(cat "$out"))"; }
hasnt() { if grep -qF -- "$2" "$out"; then fail "$1 (output: $(cat "$out"))"; fi; }

env_file() { printf '%s\n' "$@" > "$work/.env"; }

# Instance main as todo.sh init writes it.
printf '{\n  "url": "http://vikunja:3456",\n  "local": true,\n  "access": "write",\n  "account": "keith"\n}\n' \
  > "$store/instances/main.json"
printf 'tok-rw' > "$store/secrets/main.token_rw"
printf 'tok-ro' > "$store/secrets/main.token_ro"
printf 'pw-SECRET' > "$store/secrets/main.account_password"
printf '%s\n' "\"\" '{}';" > "$store/proxy/login-map.conf"

config() { # DIR: a config.yaml as the bootstrap writes it
  cat > "$1/config.yaml" <<'YAML'
mcp_servers:
  todos-main:
    url: http://vikunja:3456/api/v2/mcp
    timeout: 60
    connect_timeout: 30
    headers:
      Authorization: Bearer ${TODOS_MAIN_KEY}
tools: {}
YAML
}
for d in "$h" "$h/profiles/api-server" "$h/profiles/browser"; do config "$d"; done
printf 'TODOS_MAIN_KEY=tok-rw\n' > "$h/.env"
printf 'TODOS_MAIN_KEY=tok-ro\n' > "$h/profiles/api-server/.env"
printf 'TODOS_MAIN_KEY=tok-rw\n' > "$h/profiles/browser/.env"
env_file COMPOSE_PROFILES=todo,todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1

doctor todo_flag_checks todo_account_checks todo_profile_checks
for p in default api-server browser; do
  has "a bootstrapped ${p} profile passes" "OK  Hermes ${p} profile registers todos-main"
done
has "the account line" "OK  instance main: account 'keith', both tokens and the password are stored"
has "the login map line" "OK  vikunja-proxy has a login map for /login-local"
has "the local flag matches its profile" "OK  COMPOSE_PROFILES includes todo"
has "the MCP flag matches its profile" "OK  COMPOSE_PROFILES includes todo-mcp"
hasnt "a bootstrapped install has no warnings" "WARN"
hasnt "a bootstrapped install has no failures" "FAIL"
ok "a bootstrapped install passes every check"

# --- flags and profiles ------------------------------------------------------
env_file COMPOSE_PROFILES=todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1
doctor todo_flag_checks
has "the local flag without its profile fails" "FAIL VIKUNJA_LOCAL_ENABLED=1 but 'todo' not in COMPOSE_PROFILES"
env_file COMPOSE_PROFILES=todo VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1
doctor todo_flag_checks
has "the MCP flag without todo-mcp fails" "FAIL VIKUNJA_MCP_ENABLED=1 but 'todo-mcp' not in COMPOSE_PROFILES"
env_file COMPOSE_PROFILES=todo,todo-mcp VIKUNJA_MCP_ENABLED=0 VIKUNJA_LOCAL_ENABLED=0
doctor todo_flag_checks
has "the todo profile without its flag warns" "WARN todo profile on but VIKUNJA_LOCAL_ENABLED is not 1"
has "todo-mcp without its flag warns" "WARN todo-mcp profile on but VIKUNJA_MCP_ENABLED is not 1"
env_file COMPOSE_PROFILES= VIKUNJA_MCP_ENABLED=0 VIKUNJA_LOCAL_ENABLED=0
doctor todo_flag_checks
hasnt "both off prints nothing" "OK"
ok "the two flags are checked against their profiles"

# --- account -----------------------------------------------------------------
env_file COMPOSE_PROFILES=todo,todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1
rm "$store/secrets/main.token_rw"
doctor todo_account_checks
has "a missing token warns and names it" "lacks main.token_rw"
printf 'tok-rw' > "$store/secrets/main.token_rw"

mv "$store/proxy/login-map.conf" "$tmp/login-map.conf"
doctor todo_account_checks
has "a missing login map warns" "login-map.conf is missing"
mv "$tmp/login-map.conf" "$store/proxy/login-map.conf"

mv "$store/instances/main.json" "$tmp/main.json"
doctor todo_account_checks
has "no instance main warns" "WARN no instance main"
mv "$tmp/main.json" "$store/instances/main.json"

# A remote-only install has no instance main and needs none.
env_file COMPOSE_PROFILES=todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=0
mv "$store/instances/main.json" "$tmp/main.json"
doctor todo_account_checks
hasnt "no main without the bundled server is fine" "WARN"
env_file COMPOSE_PROFILES=todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=0 VIKUNJA_PASSWORD=pw-SECRET
doctor todo_account_checks
has "the legacy .env warning stays" ".env still has VIKUNJA_PASSWORD"
mv "$tmp/main.json" "$store/instances/main.json"

env_file COMPOSE_PROFILES=todo,todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1 \
  VIKUNJA_USERNAME=keith VIKUNJA_PASSWORD=pw-SECRET VIKUNJA_MCP_TOKEN_RW=tok-rw
doctor todo_account_checks
has "legacy .env variables warn" ".env still has VIKUNJA_USERNAME, VIKUNJA_PASSWORD, VIKUNJA_MCP_TOKEN_RW"
has "the warning points at migrate" "todo.sh migrate"
ok "the account check reads instance main and flags legacy .env variables"

# --- profiles ----------------------------------------------------------------
env_file COMPOSE_PROFILES=todo,todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1

printf 'TODOS_MAIN_KEY=tok-rw\n' > "$h/profiles/api-server/.env"
doctor todo_profile_checks
has "api-server holding the read/write token fails" "FAIL api-server holds todos-main's read/write token"
ok "api-server holding the read/write token fails"

# The token stays off every command line: shims log the argv of grep and awk.
shims="$tmp/shims"
mkdir -p "$shims"
for tool in grep awk; do
  printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "%s/argv"\nexec %s "$@"\n' "$tmp" "$(command -v "$tool")" > "$shims/$tool"
  chmod +x "$shims/$tool"
done
PATH="$shims:$PATH" doctor todo_profile_checks
has "the shimmed run still fails" "FAIL api-server holds todos-main's read/write token"
[[ -s "$tmp/argv" ]] || fail "the shims logged nothing"
if grep -qF tok-rw "$tmp/argv"; then fail "the read/write token reached argv: $(cat "$tmp/argv")"; fi
ok "the read/write token never reaches argv"

printf 'TODOS_MAIN_KEY=\n' > "$h/profiles/api-server/.env"
doctor todo_profile_checks
has "an empty key warns" "WARN Hermes api-server profile's todos-main entry has no usable key"
ok "an empty TODOS_MAIN_KEY warns"

printf 'TODOS_MAIN_KEY=tok-ro\n' > "$h/profiles/api-server/.env"
printf 'OTHER_KEY=x\n' > "$h/profiles/browser/.env"
doctor todo_profile_checks
has "a key the profile lacks warns" "WARN Hermes browser profile's todos-main entry has no usable key"

# A header that references another key is not enough, even when that key is set.
# shellcheck disable=SC2016 # the literal reference, not an expansion
sed -i.bak 's/\${TODOS_MAIN_KEY}/${TODOS_KEY}/' "$h/profiles/browser/config.yaml"
rm -f "$h/profiles/browser/config.yaml.bak"
printf 'TODOS_KEY=tok-rw\nTODOS_MAIN_KEY=tok-rw\n' > "$h/profiles/browser/.env"
doctor todo_profile_checks
has "a header referencing the wrong key warns" "WARN Hermes browser profile's todos-main entry has no usable key"
config "$h/profiles/browser"
printf 'TODOS_MAIN_KEY=tok-rw\n' > "$h/profiles/browser/.env"

# The pre-0.3.21 entry warns; its todos-main sibling still passes.
cat >> "$h/config.yaml" <<'YAML'
  todos:
    url: http://vikunja:3456/api/v2/mcp
    headers:
      Authorization: Bearer ${TODOS_KEY}
YAML
doctor todo_profile_checks
has "a leftover todos entry warns" "WARN Hermes default profile still has the pre-0.3.21 todos entry"
has "todos-main on the same profile still passes" "OK  Hermes default profile registers todos-main"
config "$h"

# A second instance with its own key.
printf '{"url": "https://todos.example.com", "local": false, "access": "read"}\n' > "$store/instances/team.json"
printf 'tok-ro-team' > "$store/secrets/team.token_ro"
cat >> "$h/profiles/api-server/config.yaml" <<'YAML'
  todos-team:
    url: https://todos.example.com/api/v2/mcp
    headers:
      Authorization: Bearer ${TODOS_TEAM_KEY}
YAML
printf 'TODOS_TEAM_KEY=tok-ro-team\n' >> "$h/profiles/api-server/.env"
doctor todo_profile_checks
has "a second instance passes with its own key" "OK  Hermes api-server profile registers todos-team"
rm "$store/instances/team.json" "$store/secrets/team.token_ro"
config "$h/profiles/api-server"
printf 'TODOS_MAIN_KEY=tok-ro\n' > "$h/profiles/api-server/.env"

# Instance main exists and the MCP flag is on, but a profile lacks the entry.
printf 'mcp_servers: {}\n' > "$h/profiles/browser/config.yaml"
doctor todo_profile_checks
has "a profile without todos-main warns" "WARN Hermes browser profile has no todos-main entry"
rm "$store/secrets/main.token_ro"
printf 'mcp_servers: {}\n' > "$h/profiles/api-server/config.yaml"
doctor todo_profile_checks
hasnt "api-server needs no entry without a read-only token" "Hermes api-server profile has no todos-main entry"

printf 'tok-ro' > "$store/secrets/main.token_ro"
for d in "$h" "$h/profiles/api-server" "$h/profiles/browser"; do config "$d"; done

# Every stored instance is checked, not only main; one another stack shares
# also with the add-on off.
printf '{"url": "https://todos.example.com", "local": false, "access": "write"}\n' > "$store/instances/team.json"
doctor todo_profile_checks
has "a remote instance without its token fails" "FAIL todos-team: key token_rw is missing"
printf 'tok-rw-team' > "$store/secrets/team.token_rw"
doctor todo_profile_checks
has "a remote instance no profile registers warns" "WARN Hermes default profile has no todos-team entry"
hasnt "api-server needs none without a read-only token" "Hermes api-server profile has no todos-team entry"
rm "$store/instances/team.json" "$store/secrets/team.token_rw"
printf '{"endpoint": "http://host.docker.internal:45123", "access": "write"}\n' > "$store/instances/lent.json"
printf 'tok-ro-lent' > "$store/secrets/lent.token_ro"
printf 'tok-rw-lent' > "$store/secrets/lent.token_rw"
printf 'TODOS_MAIN_KEY=tok-ro\nTODOS_LENT_KEY=tok-rw-lent\n' > "$h/profiles/api-server/.env"
env_file COMPOSE_PROFILES= VIKUNJA_MCP_ENABLED=0 VIKUNJA_LOCAL_ENABLED=0
doctor todo_profile_checks
has "a shared instance is named" "OK  todos-lent: shared instance at http://host.docker.internal:45123, access write"
has "a shared instance is checked with the add-on off" "WARN Hermes browser profile has no todos-lent entry"
[[ "$(grep -c "FAIL api-server holds todos-lent's read/write key" "$out")" == 1 ]] || fail "one line for a shared rw key ($(cat "$out"))"
rm "$store/instances/lent.json" "$store/secrets"/lent.*
printf 'TODOS_MAIN_KEY=tok-ro\n' > "$h/profiles/api-server/.env"
env_file COMPOSE_PROFILES=todo,todo-mcp VIKUNJA_MCP_ENABLED=1 VIKUNJA_LOCAL_ENABLED=1
ok "stored and shared instances are checked against the plan"

rm "$h/profiles/browser/config.yaml"
doctor todo_profile_checks
hasnt "a profile without config.yaml is skipped" "browser"
ok "the profile checks cover each todos-* entry"

printf 'OK doctor Vikunja checks\n'
