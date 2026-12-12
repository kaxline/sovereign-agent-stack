#!/usr/bin/env bash
# scripts/hermes-upgrade.sh on a synthetic stack: the usage text, the refused
# tag that leaves .env alone, both tag lines set or added, the commands it
# runs in order, and the bitwarden-signin rebuild for each BITWARDEN_ENABLED
# value, and the client-gateway rebuild when COMPOSE_PROFILES lists it. docker
# and make are stubs that record their arguments.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

stack="${tmp}/stack"
mkdir -p "${stack}/scripts/lib" "${stack}/bin"
cp "${ROOT}/scripts/hermes-upgrade.sh" "${ROOT}/scripts/check-hermes-standalone.sh" "${stack}/scripts/"
cp "${ROOT}/scripts/lib/env.sh" "${stack}/scripts/lib/"
# docker: records each call; `docker run` (the standalone probe) fails when
# stub/no-standalone exists.
# shellcheck disable=SC2016  # expanded by the stubs
printf '#!/bin/sh\nd="$(dirname "$0")/.."\necho "docker $*" >> "$d/calls"\n[ "$1" = run ] && [ -e "$d/stub-no-standalone" ] && exit 1\nexit 0\n' \
  > "${stack}/bin/docker"
# shellcheck disable=SC2016
printf '#!/bin/sh\necho "make $*" >> "$(dirname "$0")/../calls"\n' > "${stack}/bin/make"
chmod +x "${stack}/bin/docker" "${stack}/bin/make"

run() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/hermes-upgrade.sh "$@"); }
reset() { rm -f "${stack}/calls" "${stack}/stub-no-standalone"; printf '%s\n' "$@" > "${stack}/.env"; }

# --- usage -------------------------------------------------------------------
reset 'HERMES_AGENT_IMAGE_TAG=v0.23.1'
if out="$(run v0.23.2 2>&1)"; then fail "one tag accepted: $out"; fi
printf '%s\n' "$out" | grep -q '^Usage: make hermes-upgrade' || fail "no usage: $out"
printf '%s\n' "$out" | grep -qx 'HERMES_AGENT_IMAGE_TAG=v0.23.1' || fail "usage lacks the agent pin: $out"
printf '%s\n' "$out" | grep -qx 'HERMES_WEBUI_IMAGE_TAG=' || fail "usage lacks the webui line: $out"
[ ! -e "${stack}/calls" ] || fail "usage ran commands: $(cat "${stack}/calls")"
run --help | grep -q 'Upgrade Hermes and its WebUI together' || fail "--help"

# --- refused tag: .env unchanged ----------------------------------------------
reset 'HERMES_AGENT_IMAGE_TAG=v0.23.1' 'HERMES_WEBUI_IMAGE_TAG=0.52.544' 'HERMES_GATEWAY_TOPOLOGY=standalone'
: > "${stack}/stub-no-standalone"
before="$(cat "${stack}/.env")"
if out="$(run v0.24.0 0.53.0 2>&1)"; then fail "tag without gateway.standalone accepted: $out"; fi
[ "$(cat "${stack}/.env")" = "$before" ] || fail "refused upgrade changed .env: $(cat "${stack}/.env")"
grep -q 'compose pull' "${stack}/calls" && fail "refused upgrade pulled"

# --- both lines replaced, the rest kept, commands in order --------------------
reset 'A=1' 'HERMES_AGENT_IMAGE_TAG=v0.23.1' 'HERMES_WEBUI_IMAGE_TAG="0.52.544"' 'BITWARDEN_ENABLED=0'
out="$(run v0.23.2 0.52.702)" || fail "upgrade failed: $out"
[ "$(cat "${stack}/.env")" = "$(printf '%s\n' 'A=1' 'HERMES_AGENT_IMAGE_TAG=v0.23.2' \
  'HERMES_WEBUI_IMAGE_TAG=0.52.702' 'BITWARDEN_ENABLED=0')" ] || fail ".env: $(cat "${stack}/.env")"
printf '%s\n' "$out" | grep -qx 'HERMES_WEBUI_IMAGE_TAG=0.52.702' || fail "new pins not printed: $out"
want="$(printf '%s\n' 'docker image inspect nousresearch/hermes-agent:v0.23.2' \
  'docker run --rm --entrypoint /opt/hermes/.venv/bin/python nousresearch/hermes-agent:v0.23.2 -c import sys; sys.path.insert(0, "/opt/hermes"); from hermes_cli.profiles import profile_is_standalone' \
  'docker compose pull hermes hermes-webui' 'make hermes-reload' 'docker compose up -d hermes-webui')"
[ "$(cat "${stack}/calls")" = "$want" ] || fail "calls: $(cat "${stack}/calls")"

# --- missing lines are added; truthy BITWARDEN_ENABLED values rebuild ----------
for bw in 1 true YES on; do
  reset 'HERMES_GATEWAY_TOPOLOGY=multiplex' "BITWARDEN_ENABLED=${bw}"
  run v0.23.2 0.52.702 > /dev/null || fail "upgrade failed with BITWARDEN_ENABLED=${bw}"
  grep -qx 'HERMES_AGENT_IMAGE_TAG=v0.23.2' "${stack}/.env" || fail "agent line not added: $(cat "${stack}/.env")"
  grep -qx 'HERMES_WEBUI_IMAGE_TAG=0.52.702' "${stack}/.env" || fail "webui line not added: $(cat "${stack}/.env")"
  [ "$(tail -1 "${stack}/calls")" = 'docker compose --profile core --profile bitwarden up -d --no-deps --build bitwarden-signin' ] \
    || fail "no bitwarden-signin rebuild for BITWARDEN_ENABLED=${bw}: $(cat "${stack}/calls")"
done
reset 'HERMES_GATEWAY_TOPOLOGY=multiplex'
run v0.23.2 0.52.702 > /dev/null || fail "upgrade failed without BITWARDEN_ENABLED"
grep -q bitwarden "${stack}/calls" && fail "rebuilt bitwarden-signin with BITWARDEN_ENABLED unset"
grep -q client-gateway "${stack}/calls" && fail "rebuilt client-gateway without its profile"

# --- client-gateway profile: rebuilt after bitwarden-signin --------------------
reset 'COMPOSE_PROFILES=core, client-gateway' 'BITWARDEN_ENABLED=1'
run v0.23.2 0.52.702 > /dev/null || fail "upgrade failed with the client-gateway profile"
[ "$(tail -2 "${stack}/calls")" = "$(printf '%s\n' \
  'docker compose --profile core --profile bitwarden up -d --no-deps --build bitwarden-signin' \
  'docker compose --profile core --profile client-gateway up -d --no-deps --build client-gateway')" ] \
  || fail "no client-gateway rebuild after bitwarden-signin: $(cat "${stack}/calls")"

echo "OK hermes-upgrade.sh"
