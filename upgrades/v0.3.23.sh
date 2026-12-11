#!/usr/bin/env bash
# v0.3.23: OpenCode 2.5.1. CHANGELOG.md "v0.3.23" has the detail.
#
# Backups this hook makes, each skipped when it already exists:
#   data/backups/opencode-before-2.5.1-<date>.tar   opencode_data, opencode stopped
# A backup that fails stops the upgrade before anything migrates.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

TODAY="$(date +%F)"

die() { printf 'error: %s\n' "$1" >&2; exit 1; }

PROJECT=""
if command -v docker > /dev/null 2>&1; then
  PROJECT="$(docker compose config 2> /dev/null | sed -n 's/^name: *//p' | head -1 || true)"
fi

# service_ids SERVICE [running]: container ids of SERVICE in this project.
service_ids() {
  local args=(-q --filter "label=com.docker.compose.project=${PROJECT}"
    --filter "label=com.docker.compose.service=$1")
  if [[ "${2:-}" == running ]]; then args+=(--filter status=running); else args+=(-a); fi
  docker ps "${args[@]}" 2> /dev/null || true
}

# service_image SERVICE: the image SERVICE's container was made from, if any.
service_image() {
  local id
  id="$(service_ids "$1" | head -1)"
  [[ -n "$id" ]] || return 0
  docker inspect --format '{{.Config.Image}}' "$id" 2> /dev/null || true
}

stop_service() {
  local ids
  ids="$(service_ids "$1" running)"
  [[ -z "$ids" ]] && return 0
  # shellcheck disable=SC2086  # one id per word
  docker stop $ids > /dev/null || die "couldn't stop $1 for its backup"
  echo "stopped $1 for its backup" >&2
}

# --- OpenCode 1.19.6 -> 2.5.1 ----------------------------------------------------
# On its first start 2.x clears the event table in opencode.db and rewrites
# every session as a 2.x row, in the background and forward only. Back up the
# data volume while the container still runs a 1.x image. opencode runs
# whenever COMPOSE_PROFILES lists coding (OPENCODE_MCP_ENABLED adds it). The
# 1.x and 2.x images share the local tag, so the version comes from the image
# the container was made from, by id.
opencode_on=0
if enabled OPENCODE_MCP_ENABLED || has_compose_profile coding; then opencode_on=1; fi
if [[ "$opencode_on" == 1 ]] && command -v docker > /dev/null 2>&1; then
  [[ -n "$PROJECT" ]] \
    || die "OpenCode is on, and backing up its data before 2.5.1 converts it needs docker compose config to work"
  oc_vol="$(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT}" \
    --filter "label=com.docker.compose.volume=opencode_data" 2> /dev/null | head -1 || true)"
  if [[ -n "$oc_vol" ]] && ! compgen -G "data/backups/opencode-before-2.5.1-*.tar" > /dev/null; then
    oc_ver=""
    oc_id="$(service_ids opencode | head -1)"
    if [[ -n "$oc_id" ]]; then
      oc_img="$(docker inspect --format '{{.Image}}' "$oc_id" 2> /dev/null || true)"
      if [[ -n "$oc_img" ]]; then
        oc_ver="$(docker run --rm --entrypoint opencode "$oc_img" --version 2> /dev/null || true)"
      fi
    fi
    case "$oc_ver" in
      v2.* | 2.* | *" v2."*) echo "opencode already runs ${oc_ver}; no backup" >&2 ;;
      *)
        for s in opencode-mcp opencode; do stop_service "$s"; done
        mkdir -p data/backups
        out="data/backups/opencode-before-2.5.1-${TODAY}.tar"
        # tar in place of OpenCode's entrypoint: OpenCode itself doesn't
        # start, so nothing migrates. The volume's mount point always exists.
        if ! compose_with_profile coding run --rm --no-deps -T --entrypoint tar opencode \
          -C /home/opencode/.local/share/opencode -cf - . > "${out}.partial"; then
          rm -f "${out}.partial"
          die "couldn't back up OpenCode's data (volume ${oc_vol}) to ${out}"
        fi
        mv "${out}.partial" "$out"
        echo "backed up OpenCode's data to ${out}" >&2
        notice "OpenCode's sessions from before 2.5.1 are in ${out}. OpenCode 2 converts them in the background on its first start; GET /api/experimental/migration/v1 on the OpenCode port shows progress."
        ;;
    esac
  fi
fi
if [[ "$opencode_on" == 1 ]]; then
  rebuild opencode
  if enabled OPENCODE_MCP_ENABLED; then rebuild opencode-mcp; fi
  notice "OpenCode is now 2.5.1, with a new web UI on OPENCODE_PORT (sign in as opencode with OPENCODE_SERVER_PASSWORD). A coding task that starts subagents now counts as running until they have finished and OpenCode has answered their results."
fi
# 2.x always uses the username opencode.
oc_user="$(env_get OPENCODE_SERVER_USERNAME)"
if [[ -n "$oc_user" ]]; then
  remove_env .env OPENCODE_SERVER_USERNAME
  echo "removed OPENCODE_SERVER_USERNAME from .env" >&2
  if [[ "$oc_user" != opencode ]]; then
    notice "OPENCODE_SERVER_USERNAME=${oc_user} is gone from .env: OpenCode 2 always uses the username opencode. Change any client that signs in as ${oc_user}."
  fi
fi
# gptr-mcp gains a streamable HTTP endpoint (/mcp) for OpenCode, which has no
# SSE client; setup.sh moved opencode.local.json's gptr entry to it.
if enabled GPTR_MCP_ENABLED; then
  rebuild gptr-mcp
fi
