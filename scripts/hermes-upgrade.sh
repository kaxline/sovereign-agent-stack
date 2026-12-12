#!/usr/bin/env bash
# Upgrade Hermes and its WebUI together. The WebUI reads the agent's on-disk
# state layout and is only tested against a matching agent, so bumping one
# alone is the failure mode this script exists to prevent; pass both tags.
#
#   scripts/hermes-upgrade.sh <agent-tag> <webui-tag>
#   make hermes-upgrade AGENT=v0.23.6 WEBUI=0.52.777
#
# Refuses an agent tag that dropped gateway.standalone while the stack still
# pins it (scripts/check-hermes-standalone.sh). Then it sets
# HERMES_AGENT_IMAGE_TAG and HERMES_WEBUI_IMAGE_TAG in .env, adding either
# line when it is missing, pulls both images, re-runs both profile bootstraps
# (`make hermes-reload`, since a new agent may add config keys the running
# profiles lack) and recreates hermes-webui. It rebuilds the services built
# FROM the agent image: bitwarden-signin with BITWARDEN_ENABLED on, and
# client-gateway when COMPOSE_PROFILES lists client-gateway.
#
# bash 3.2 compatible.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "$ROOT/scripts/lib/env.sh"

pinned() {
  echo "HERMES_AGENT_IMAGE_TAG=$(env_get HERMES_AGENT_IMAGE_TAG)"
  echo "HERMES_WEBUI_IMAGE_TAG=$(env_get HERMES_WEBUI_IMAGE_TAG)"
}

case "${1:-}" in
  -h | --help) script_help "$0"; exit 0 ;;
esac

agent="${1:-}"
webui="${2:-}"
if [[ -z "$agent" || -z "$webui" ]]; then
  echo "Usage: make hermes-upgrade AGENT=<agent-tag> WEBUI=<webui-tag>"
  echo "  agent tags: https://hub.docker.com/r/nousresearch/hermes-agent/tags"
  echo "  webui tags: https://github.com/nesquena/hermes-webui/releases (drop the leading v)"
  echo
  echo "Currently pinned (empty means the compose default):"
  pinned
  exit 1
fi

./scripts/check-hermes-standalone.sh "$agent"
upsert_env .env HERMES_AGENT_IMAGE_TAG "$agent"
upsert_env .env HERMES_WEBUI_IMAGE_TAG "$webui"
pinned
docker compose pull hermes hermes-webui
"${MAKE:-make}" hermes-reload
docker compose up -d hermes-webui
# bitwarden-signin is built FROM the agent image, so the new tag needs a
# rebuild or its Chromium stops matching the agent's.
if env_true BITWARDEN_ENABLED; then
  docker compose --profile core --profile bitwarden up -d --no-deps --build bitwarden-signin
fi
# client-gateway is built FROM the agent image too and imports its libraries.
if has_compose_profile client-gateway; then
  compose_with_profile client-gateway up -d --no-deps --build client-gateway
fi
echo
echo "Upgraded. Now run the verification block in docs/hermes-webui.md:"
echo "the tool filters and skills.external_dirs are what silently regress."
