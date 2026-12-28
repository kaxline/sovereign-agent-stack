#!/usr/bin/env bash
# scripts/lib/doctor-addon.sh: doctor_addon_basics reads an add-on's flag,
# profile and services from its manifest, against a fake docker and a stubbed
# doctor_py.
#
#   bash scripts/test-doctor-addon.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"

# shellcheck source=lib/doctor-kit.sh
source "${ROOT}/scripts/lib/doctor-kit.sh"
# shellcheck source=lib/doctor-addon.sh
source "${ROOT}/scripts/lib/doctor-addon.sh"

mkdir bin
cat > bin/docker <<'SH'
#!/bin/sh
case "$*" in
  "info") ;;
  "compose ps --status running --services") printf 'caldav-mcp\n' ;;
  *) exit 1 ;;
esac
SH
chmod +x bin/docker
PATH="${tmp}/bin:$PATH"

printf "CALDAV_MCP_ENABLED=1\nCOMPOSE_PROFILES=core,calendar\n" > .env

# shellcheck disable=SC2329  # called by doctor_addon_basics
doctor_py() { python3 "$@"; }
out="$(doctor_addon_basics caldav "Hermes will skip CalDAV MCP registration")"
want="$(printf '%s\n' '  OK  COMPOSE_PROFILES includes calendar' '  OK  CALDAV_MCP_ENABLED=1' '  OK  caldav-mcp container is running')"
[ "$out" = "$want" ] || fail "with python: $out"

# An add-on with two services, one of them down.
printf "SQL_MCP_ENABLED=1\nCOMPOSE_PROFILES=core,db\n" > .env
out="$(doctor_addon_basics sql "no SQL tools")"
case "$out" in
  *" WARN sql-mcp-ro not running — make up with db in COMPOSE_PROFILES"*" WARN sql-mcp-rw not running"*) ;;
  *) fail "sql services: $out" ;;
esac

# An add-on with no services (a gateway add-on): no service lines and no warning.
printf "HERMES_BUZZ_ENABLED=1\nCOMPOSE_PROFILES=core,buzz\n" > .env
out="$(doctor_addon_basics buzz "no Buzz platform")"
case "$out" in
  *WARN*|*"container is running"*) fail "buzz has no services: $out" ;;
esac

printf "CALDAV_MCP_ENABLED=1\nCOMPOSE_PROFILES=core,calendar\n" > .env
# No python: the flag and profile lines stay, the service line says why it is missing.
# shellcheck disable=SC2329  # called by doctor_addon_basics
doctor_py() { return 1; }
rc=0
out="$(doctor_addon_basics caldav "Hermes will skip CalDAV MCP registration")" || rc=$?
want="$(printf '%s\n' '  OK  COMPOSE_PROFILES includes calendar' '  OK  CALDAV_MCP_ENABLED=1' " WARN can't list caldav's services without python3 or the Hermes image")"
[ "$out" = "$want" ] || fail "without python: $out"
[ "$rc" -eq 0 ] || fail "without python: exit $rc"

# A flag off with the profile on, and docker down: no service lines.
cat > bin/docker <<'SH'
#!/bin/sh
exit 1
SH
printf "CALDAV_MCP_ENABLED=0\nCOMPOSE_PROFILES=core,calendar\n" > .env
out="$(doctor_addon_basics caldav "note")"
want="$(printf '%s\n' '  OK  COMPOSE_PROFILES includes calendar' ' WARN calendar profile on but CALDAV_MCP_ENABLED is not 1 — note')"
[ "$out" = "$want" ] || fail "flag off: $out"

# Flag off, profile off, docker answering: the add-on is off, no output.
cat > bin/docker <<'SH'
#!/bin/sh
case "$*" in
  "info") ;;
  "compose ps --status running --services") printf 'postgres-db\n' ;;
  *) exit 1 ;;
esac
SH
printf "COMPOSE_PROFILES=core,todo\n" > .env
doctor_py() { python3 "$@"; }
out="$(doctor_addon_basics sql "no SQL tools")"
[ -z "$out" ] || fail "add-on off: $out"

echo "doctor-addon checks passed"
