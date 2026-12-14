#!/usr/bin/env bash
# compose_floor in scripts/lib/engine.sh with a fake docker: versions below
# v2.20, between v2.20 and v2.38.2, at and above v2.38.2, a v prefix and a
# -desktop suffix, an unreadable version and compose missing.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# shellcheck source=lib/engine.sh
. "${ROOT}/scripts/lib/engine.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "${tmp}/bin"
# Prints $FAKE_COMPOSE for `docker compose version --short`; fails when unset.
cat > "${tmp}/bin/docker" << 'STUB'
#!/bin/sh
[ "$1 $2 $3" = "compose version --short" ] && [ -n "${FAKE_COMPOSE+x}" ] || exit 1
echo "$FAKE_COMPOSE"
STUB
chmod +x "${tmp}/bin/docker"
PATH="${tmp}/bin:${PATH}"

expect() {  # VERSION RC PRINTED
  local rc=0 out
  if [ "$1" = "-" ]; then unset FAKE_COMPOSE; else export FAKE_COMPOSE="$1"; fi
  out="$(compose_floor)" || rc=$?
  [ "$rc" = "$2" ] && [ "$out" = "$3" ] || fail "compose_floor for '$1': rc $rc, printed '$out'; want $2, '$3'"
}

expect 2.19.1 1 2.19.1
expect 1.29.2 1 1.29.2
expect 2.20.0 2 2.20.0
expect 2.38.1 2 2.38.1
expect v2.29.7-desktop.1 2 2.29.7
expect 2.38.2 0 2.38.2
expect 2.40.0 0 2.40.0
expect 5.8.1 0 5.8.1
expect 2.39 0 2.39
expect garbage 3 garbage
expect - 3 ""
echo "ok compose_floor"
