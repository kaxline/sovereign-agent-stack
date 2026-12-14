#!/usr/bin/env bash
# Tests for scripts/sync-profiles.sh against scratch .env files.
#   scripts/test-sync-profiles.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "${tmp}/scripts/lib"
cp "${ROOT}/scripts/sync-profiles.sh" "${tmp}/scripts/"
cp "${ROOT}/scripts/lib/env.sh" "${tmp}/scripts/lib/"
cp -R "${ROOT}/addons" "${tmp}/addons"

fail=0
get() { grep -E "^$1=" "${tmp}/.env" | head -1 | cut -d= -f2- || true; }
sync() { "${tmp}/scripts/sync-profiles.sh" > "${tmp}/out" 2>&1; }
expect() {
  local label="$1" key="$2" want="$3" got
  got="$(get "$key")"
  if [[ "$got" == "$want" ]]; then
    echo "ok: ${label}"
  else
    echo "FAIL: ${label}: ${key}=${got}, want ${want}"
    sed 's/^/    /' "${tmp}/out"
    fail=1
  fi
}

# A flag set to 1 adds its profile and records it as managed.
keys='NEO4J_PASSWORD=pw\nLIGHTRAG_API_KEY=lr\n'
printf "COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=1\nMAIL_MCP_ENABLED=0\n%b" "$keys" > "${tmp}/.env"
sync
expect "flag on adds profile" COMPOSE_PROFILES core,rag
expect "flag on marks profile managed" COMPOSE_PROFILES_MANAGED rag

# env_truthy's spellings: any case, ends trimmed (quotes come off in env_get).
for v in on True '" 1 "'; do
  printf "COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=%s\n%b" "$v" "$keys" > "${tmp}/.env"
  sync
  expect "flag ${v} adds profile" COMPOSE_PROFILES core,rag
done
# A quote at one end only is part of the value, as env_get reads it: "1 is off.
for v in '"1' "1'"; do
  printf "COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=%s\n%b" "$v" "$keys" > "${tmp}/.env"
  sync
  expect "flag ${v} adds no profile" COMPOSE_PROFILES core
done
printf "COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=1\nMAIL_MCP_ENABLED=0\n%b" "$keys" > "${tmp}/.env"
sync

# Turning it off removes the profile it manages.
sed -i.bak 's/^LIGHTRAG_MCP_ENABLED=1/LIGHTRAG_MCP_ENABLED=0/' "${tmp}/.env"
sync
expect "flag off removes managed profile" COMPOSE_PROFILES core
expect "flag off drops managed entry" COMPOSE_PROFILES_MANAGED ""

# A profile added by hand with its flag at 0 keeps running, with a warning.
# The todo profile is gated by VIKUNJA_LOCAL_ENABLED, todo-mcp by VIKUNJA_MCP_ENABLED.
printf 'COMPOSE_PROFILES=core,todo\nVIKUNJA_LOCAL_ENABLED=0\n' > "${tmp}/.env"
sync
expect "hand-added profile with flag off is kept" COMPOSE_PROFILES core,todo
if grep -q "'todo' is in COMPOSE_PROFILES but VIKUNJA_LOCAL_ENABLED is not 1" "${tmp}/out"; then
  echo "ok: hand-added profile with flag off warns"
else
  echo "FAIL: hand-added profile with flag off warns"
  fail=1
fi
printf 'COMPOSE_PROFILES=core,todo-mcp\nVIKUNJA_MCP_ENABLED=0\n' > "${tmp}/.env"
sync
expect "hand-added todo-mcp with flag off is kept" COMPOSE_PROFILES core,todo-mcp
if grep -q "'todo-mcp' is in COMPOSE_PROFILES but VIKUNJA_MCP_ENABLED is not 1" "${tmp}/out"; then
  echo "ok: hand-added todo-mcp with flag off warns"
else
  echo "FAIL: hand-added todo-mcp with flag off warns"
  fail=1
fi

# An existing flag with its profile already on is adopted, so 0 later removes it.
printf 'COMPOSE_PROFILES=core,mail\nMAIL_MCP_ENABLED=1\n' > "${tmp}/.env"
sync
expect "existing pair is adopted" COMPOSE_PROFILES_MANAGED mail
expect "existing pair keeps profile" COMPOSE_PROFILES core,mail

# A missing newer flag is seeded from the profile, so nothing stops or starts.
printf 'COMPOSE_PROFILES=core,automation\n' > "${tmp}/.env"
sync
expect "missing AUTOMATION_ENABLED seeded on" AUTOMATION_ENABLED 1
expect "missing OLLAMA_ENABLED seeded off" OLLAMA_ENABLED 0
expect "seeding leaves profiles as they were" COMPOSE_PROFILES core,automation

# A missing older flag leaves its profile alone.
printf "COMPOSE_PROFILES=core,rag\n%b" "$keys" > "${tmp}/.env"
sync
expect "missing LIGHTRAG_MCP_ENABLED leaves rag" COMPOSE_PROFILES core,rag
expect "missing older flag is not written" LIGHTRAG_MCP_ENABLED ""

# NEO4J_ENABLED adds neo4j on its own and needs only the Neo4j password.
printf 'COMPOSE_PROFILES=core\nNEO4J_ENABLED=1\nNEO4J_PASSWORD=pw\n' > "${tmp}/.env"
sync
expect "neo4j flag adds neo4j alone" COMPOSE_PROFILES core,neo4j

# ACTUAL_LOCAL_ENABLED adds the local Actual server's profile.
printf 'COMPOSE_PROFILES=core\nACTUAL_LOCAL_ENABLED=1\n' > "${tmp}/.env"
sync
expect "actual local flag adds budget-local" COMPOSE_PROFILES core,budget-local
expect "actual local flag marks budget-local managed" COMPOSE_PROFILES_MANAGED budget-local

# rag without its keys stops before COMPOSE_PROFILES changes.
printf 'COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=1\n' > "${tmp}/.env"
if sync; then
  echo "FAIL: rag without keys fails"
  fail=1
elif grep -q "NEO4J_PASSWORD LIGHTRAG_API_KEY not set" "${tmp}/out"; then
  echo "ok: rag without keys fails and names both"
else
  echo "FAIL: rag without keys names both"
  sed 's/^/    /' "${tmp}/out"
  fail=1
fi
expect "rag without keys leaves profiles" COMPOSE_PROFILES core

# neo4j added by hand without a password fails too.
printf 'COMPOSE_PROFILES=core,neo4j\nLIGHTRAG_API_KEY=lr\n' > "${tmp}/.env"
if sync; then
  echo "FAIL: hand-added neo4j without password fails"
  fail=1
elif grep -q "but NEO4J_PASSWORD not set" "${tmp}/out"; then
  echo "ok: hand-added neo4j without password fails"
else
  echo "FAIL: hand-added neo4j without password names the key"
  sed 's/^/    /' "${tmp}/out"
  fail=1
fi

# Profiles without a flag are untouched, and order is kept.
printf 'COMPOSE_PROFILES=signal,core,legacy-overlay,custom\nOPENCODE_MCP_ENABLED=yes\n' > "${tmp}/.env"
sync
expect "unflagged profiles kept in order" COMPOSE_PROFILES signal,core,legacy-overlay,custom,coding

# Spaces and empty items are cleaned.
printf 'COMPOSE_PROFILES=core, ,\n' > "${tmp}/.env"
sync
expect "spaces and empty items cleaned" COMPOSE_PROFILES core

# A second run over a synced .env changes nothing.
printf "COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=1\nSEARCH_GATE_ENABLED=1\n%b" "$keys" > "${tmp}/.env"
sync
cp "${tmp}/.env" "${tmp}/.env.first"
sync
if cmp -s "${tmp}/.env" "${tmp}/.env.first" && [[ ! -s "${tmp}/out" ]]; then
  echo "ok: second run is a no-op"
else
  echo "FAIL: second run is a no-op"
  diff "${tmp}/.env.first" "${tmp}/.env" || true
  fail=1
fi

# --list runs and does not write.
"${tmp}/scripts/sync-profiles.sh" --list > "${tmp}/out" 2>&1
if cmp -s "${tmp}/.env" "${tmp}/.env.first" && grep -q '^LIGHTRAG_MCP_ENABLED *rag *on$' "${tmp}/out"; then
  echo "ok: --list reports without writing"
else
  echo "FAIL: --list reports without writing"
  cat "${tmp}/out"
  fail=1
fi

# Built-in add-on rows come from addons/*/addon.json. GPTR seeds from its
# profile like the rows in SERVICES_CORE.
printf 'COMPOSE_PROFILES=core,research\n' > "${tmp}/.env"
sync
expect "manifest row seeds its flag from a running profile" GPTR_MCP_ENABLED 1
expect "manifest row marks its profile managed" COMPOSE_PROFILES_MANAGED research
sed -i.bak 's/^GPTR_MCP_ENABLED=1/GPTR_MCP_ENABLED=0/' "${tmp}/.env"
sync
expect "manifest row removes its profile when off" COMPOSE_PROFILES core

# Bitwarden's row comes from addons/bitwarden/addon.json with seed false: a
# missing flag stays unwritten, and BITWARDEN_ENABLED=1 turns on the broker's
# profile. BITWARDEN_LOCAL_ENABLED (vault) is the manifest's gate, so its row
# follows the builtin row and works without BITWARDEN_ENABLED.
# Capture first: under pipefail, grep -q exiting on the match can SIGPIPE the
# table writer and fail the pipeline on a loaded machine.
table="$("${tmp}/scripts/sync-profiles.sh" --table)"
if grep -qx 'BITWARDEN_ENABLED bitwarden 0' <<<"$table"; then
  echo "ok: table has the BITWARDEN_ENABLED bitwarden 0 row"
else
  echo "FAIL: table has the BITWARDEN_ENABLED bitwarden 0 row"
  printf '%s\n' "$table" | sed 's/^/    /'
  fail=1
fi
printf 'COMPOSE_PROFILES=core\n' > "${tmp}/.env"
sync
expect "missing BITWARDEN_ENABLED is not written" BITWARDEN_ENABLED ""
expect "missing BITWARDEN_ENABLED leaves profiles alone" COMPOSE_PROFILES core
printf 'COMPOSE_PROFILES=core\nBITWARDEN_ENABLED=1\nBITWARDEN_LOCAL_ENABLED=1\n' > "${tmp}/.env"
sync
expect "BITWARDEN_ENABLED=1 and BITWARDEN_LOCAL_ENABLED=1 add bitwarden and vault" COMPOSE_PROFILES core,bitwarden,vault
sed -i.bak 's/^BITWARDEN_ENABLED=1/BITWARDEN_ENABLED=0/' "${tmp}/.env"
sync
expect "BITWARDEN_ENABLED=0 removes bitwarden only" COMPOSE_PROFILES core,vault

# A flag in both SERVICES_CORE and a manifest is refused.
mkdir -p "${tmp}/addons/dup"
sed 's/GPTR_MCP_ENABLED/OLLAMA_ENABLED/' "${ROOT}/addons/gptr/addon.json" > "${tmp}/addons/dup/addon.json"
if ! sync && grep -q "flag listed twice.*OLLAMA_ENABLED" "${tmp}/out"; then
  echo "ok: duplicate flag is refused"
else
  echo "FAIL: duplicate flag is refused"
  cat "${tmp}/out"
  fail=1
fi
# So is a manifest whose builtin block can't be read without python3.
python_free_json='{"builtin": {"flag": "X_ENABLED", "profile": "x", "seed": true}}'
printf '%s\n' "$python_free_json" > "${tmp}/addons/dup/addon.json"
if ! sync && grep -q "no readable builtin block" "${tmp}/out"; then
  echo "ok: non-canonical manifest is refused"
else
  echo "FAIL: non-canonical manifest is refused"
  cat "${tmp}/out"
  fail=1
fi
rm -rf "${tmp}/addons/dup"

# An unknown argument exits 2 with the usage and leaves .env alone; --help
# prints the usage and exits 0.
printf 'COMPOSE_PROFILES=core\nLIGHTRAG_MCP_ENABLED=1\n%b' "$keys" > "${tmp}/.env"
cp "${tmp}/.env" "${tmp}/.env.before"
rc=0
"${tmp}/scripts/sync-profiles.sh" --tabel > "${tmp}/out" 2>&1 || rc=$?
if [[ "$rc" == 2 ]] && cmp -s "${tmp}/.env" "${tmp}/.env.before" &&
  grep -q -- "--addon-table" "${tmp}/out"; then
  echo "ok: unknown argument is refused"
else
  echo "FAIL: unknown argument is refused (exit ${rc})"
  cat "${tmp}/out"
  fail=1
fi
rc=0
"${tmp}/scripts/sync-profiles.sh" --list extra > "${tmp}/out" 2>&1 || rc=$?
if [[ "$rc" == 2 ]]; then
  echo "ok: extra argument is refused"
else
  echo "FAIL: extra argument is refused (exit ${rc})"
  fail=1
fi
if "${tmp}/scripts/sync-profiles.sh" --help > "${tmp}/out" 2>&1 && grep -q -- "--list" "${tmp}/out" &&
  cmp -s "${tmp}/.env" "${tmp}/.env.before"; then
  echo "ok: --help prints usage"
else
  echo "FAIL: --help prints usage"
  cat "${tmp}/out"
  fail=1
fi

exit "$fail"
