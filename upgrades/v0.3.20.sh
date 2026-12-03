#!/usr/bin/env bash
# v0.3.20: Actual budget sharing, the client gateway's own upstream connection,
# new Hermes overlays, both bootstraps' key file at /bootstrap/profile.env.
# CHANGELOG.md "v0.3.20" has the detail.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

# New and changed overlays (vault prompts on the dashboard socket, tool_search
# keywords, flat-args tool calls), the bootstraps' key file move, and
# dashboard.ws_ping_timeout, which the hermes container writes at start.
reload_hermes

# The gateway now opens its upstream websocket on its own TCP connection. Only
# rebuilt where COMPOSE_PROFILES lists it: naming the service on `up` would
# start it on an install that doesn't run it.
if has_compose_profile client-gateway; then
  rebuild client-gateway
fi

# The launcher learns the `share` field and the loopback fronts.
if enabled ACTUAL_MCP_ENABLED; then
  rebuild actual-mcp-rw
  rebuild actual-mcp-ro
fi

# override_files: the compose files beside docker-compose.yml that this install
# adds, from .env's COMPOSE_FILE and the default override file.
override_files() {
  local list f
  list="$(env_get COMPOSE_FILE)"
  local IFS=':'
  for f in $list; do
    [[ "$f" == docker-compose.yml || "$f" == ./docker-compose.yml ]] && continue
    [[ -f "$f" ]] && printf '%s\n' "$f"
  done
  [[ -f docker-compose.override.yml ]] && printf '%s\n' docker-compose.override.yml
  return 0
}

# Both bootstraps now read their key file at /bootstrap/profile.env. An
# override that still mounts the old paths, or sets BOOTSTRAP_API_ENV, gives
# the bootstraps a file nothing reads.
old=()
while IFS= read -r f; do
  [[ -n "$f" ]] || continue
  if grep -Eq '/bootstrap/(api-server|browser)\.env|BOOTSTRAP_API_ENV' "$f"; then
    case " ${old[*]-} " in *" ${f} "*) ;; *) old+=("$f") ;; esac
  fi
done < <(override_files)
if [[ ${#old[@]} -gt 0 ]]; then
  needs_user bootstrap-key-mount \
    "${old[*]} mounts the bootstrap API key file at /bootstrap/api-server.env or /bootstrap/browser.env, or sets BOOTSTRAP_API_ENV. Both bootstraps now read /bootstrap/profile.env: mount the file there and drop BOOTSTRAP_API_ENV, then run make hermes-reload."
fi
