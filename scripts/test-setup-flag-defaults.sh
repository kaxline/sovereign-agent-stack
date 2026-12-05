#!/bin/bash
# setup.sh writes a missing add-on flag as 0 from the manifest table
# (sync-profiles.sh --addon-table), and never writes a seed-1 flag (research,
# automation) as 0: sync-profiles.sh would turn that profile off.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# shellcheck source=lib/env.sh
. "${ROOT}/scripts/lib/env.sh"

log() { :; }
load_fns "${ROOT}/scripts/setup.sh" set_env_if_missing setup_addon_flag_defaults

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$ROOT"

table="$("${ROOT}/scripts/sync-profiles.sh" --addon-table)"
zero_flags="$(printf '%s\n' "$table" | awk '$3 == 0 { print $1 }')"
[ -n "$zero_flags" ] || fail "table has no seed-0 rows"

# Empty .env: every seed-0 flag is written as 0, seed-1 flags are left out.
: >"${tmp}/empty.env"
setup_addon_flag_defaults "${tmp}/empty.env"
for flag in $zero_flags; do
  [ "$(grep -c "^${flag}=0\$" "${tmp}/empty.env")" = 1 ] || fail "$flag not written as 0"
done
for flag in GPTR_MCP_ENABLED AUTOMATION_ENABLED; do
  ! grep -q "^${flag}=" "${tmp}/empty.env" || fail "$flag (seed 1) was written"
done

# An existing value is kept, and a second run changes nothing.
printf 'CALDAV_MCP_ENABLED=1\n' >"${tmp}/kept.env"
setup_addon_flag_defaults "${tmp}/kept.env"
[ "$(grep -c '^CALDAV_MCP_ENABLED=' "${tmp}/kept.env")" = 1 ] || fail "CALDAV_MCP_ENABLED duplicated"
grep -q '^CALDAV_MCP_ENABLED=1$' "${tmp}/kept.env" || fail "CALDAV_MCP_ENABLED=1 not kept"
cp "${tmp}/kept.env" "${tmp}/kept.again"
setup_addon_flag_defaults "${tmp}/kept.env"
cmp -s "${tmp}/kept.env" "${tmp}/kept.again" || fail "second run changed the file"

# setup.sh's order: the Vikunja line first, so an install that had only the
# MCP flag on keeps its bundled server on.
printf 'VIKUNJA_MCP_ENABLED=1\n' >"${tmp}/vik.env"
set_env_if_missing "${tmp}/vik.env" VIKUNJA_LOCAL_ENABLED "$(env_get_file "${tmp}/vik.env" VIKUNJA_MCP_ENABLED 0)"
setup_addon_flag_defaults "${tmp}/vik.env"
grep -q '^VIKUNJA_LOCAL_ENABLED=1$' "${tmp}/vik.env" || fail "VIKUNJA_LOCAL_ENABLED not 1"
grep -q '^VIKUNJA_MCP_ENABLED=1$' "${tmp}/vik.env" || fail "VIKUNJA_MCP_ENABLED changed"

echo "PASS test-setup-flag-defaults"
