#!/usr/bin/env bash
# compose_floor and engine_floor in scripts/lib/engine.sh with a fake docker.
# Compose: versions below
# v2.20, between v2.20 and v2.38.2, at and above v2.38.2, a v prefix and a
# -desktop suffix, an unreadable version and compose missing. Engine: below and
# above 25, distribution suffixes, Podman and no answer.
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
case "$1" in
  --version) echo "${FAKE_CLIENT:-Docker version 29.0.0, build x}"; exit 0 ;;
  version) [ -n "${FAKE_ENGINE:-}" ] || exit 1; echo "$FAKE_ENGINE"; exit 0 ;;
esac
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

expect_engine() {  # SERVER RC PRINTED
  local rc=0 out
  out="$(FAKE_ENGINE="$1" engine_floor)" || rc=$?
  [ "$rc" = "$2" ] && [ "$out" = "$3" ] || fail "engine_floor for '$1': rc $rc, printed '$out'; want $2, '$3'"
}
expect_engine "24.0.7 Engine containerd" 1 24.0.7
expect_engine "20.10.24+dfsg1 Engine" 1 20.10.24
expect_engine "25.0.0 Engine" 0 25.0.0
expect_engine "26.1.5-ce Engine" 0 26.1.5
expect_engine "29.10.2 Engine containerd" 0 29.10.2
expect_engine "5.4.0 Podman Engine Conmon" 3 ""
expect_engine "dev Engine" 3 ""
expect_engine "" 3 ""
FAKE_CLIENT="podman version 5.4.0" expect_engine "5.4.0 Engine" 3 ""
echo "ok engine_floor"
