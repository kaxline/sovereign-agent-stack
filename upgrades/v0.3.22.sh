#!/usr/bin/env bash
# v0.3.22: image pin bumps, and the browser and Bitwarden broker images move to
# Debian trixie. CHANGELOG.md "v0.3.22" has the detail.
#
# Backup this hook makes, skipped when it already exists:
#   data/backups/n8n-before-2.50.8-<date>.tar    n8n_storage, n8n stopped
# A backup that fails stops the upgrade before anything migrates.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

TODAY="$(date +%F)"

die() { printf 'error: %s\n' "$1" >&2; exit 1; }

# pin KEY OLD NEW: a .env line still holding v0.3.21's value moves to NEW. A
# value of the user's own stays, with a notice.
pin() {
  local cur
  cur="$(env_get "$1")"
  if [[ "$cur" == "$2" ]]; then
    upsert_env .env "$1" "$3"
    echo "${1}: ${2} -> ${3} in .env" >&2
  elif [[ -n "$cur" && "$cur" != "$3" ]]; then
    notice "${1}=${cur} in .env is kept; this release ships ${3}."
  fi
}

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

# --- image pins ------------------------------------------------------------------
pin N8N_IMAGE n8nio/n8n:2.48.7 n8nio/n8n:2.50.8
pin OLLAMA_IMAGE ollama/ollama:0.40.17 ollama/ollama:0.40.21
pin MCP_SEARXNG_IMAGE isokoliuk/mcp-searxng:2.11.0 isokoliuk/mcp-searxng:2.13.0
pin VIKUNJA_PROXY_IMAGE nginx:1.30.7-alpine nginx:1.30.8-alpine
pin VAULTWARDEN_TLS_IMAGE nginx:1.30.7-alpine nginx:1.30.8-alpine
pin ACTUAL_SERVER_IMAGE \
  actualbudget/actual-server:26.11.0@sha256:06cf186569cf58d93e12659ff1a517b65b5b0ebee7050a3991d4bd8a1d398da6 \
  actualbudget/actual-server:26.12.0@sha256:8d54b6672b0f006b24280899baa16feb84f68b4e79b14040aaaed4227ebe3316
pin BUZZ_CLI_VERSION 0.5.20 0.5.30

# n8n migrates its database on first start, forward only. Back up its volume
# when the image is about to change.
if enabled AUTOMATION_ENABLED && [[ -n "$PROJECT" ]]; then
  n8n_new="$(env_get N8N_IMAGE n8nio/n8n:2.50.8)"
  n8n_vol="$(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT}" \
    --filter "label=com.docker.compose.volume=n8n_storage" 2> /dev/null | head -1 || true)"
  if [[ -n "$n8n_vol" && "$(service_image n8n)" != "$n8n_new" ]] \
    && ! compgen -G "data/backups/n8n-before-2.50.8-*.tar" > /dev/null; then
    ids="$(service_ids n8n running)"
    if [[ -n "$ids" ]]; then
      # shellcheck disable=SC2086  # one id per word
      docker stop $ids > /dev/null || die "couldn't stop n8n for its backup"
      echo "stopped n8n for its backup" >&2
    fi
    mkdir -p data/backups
    out="data/backups/n8n-before-2.50.8-${TODAY}.tar"
    # tar in place of n8n's entrypoint: n8n itself doesn't start, so nothing
    # migrates.
    if ! compose_with_profile automation run --rm --no-deps -T --entrypoint tar n8n \
      -C /home/node -cf - .n8n > "${out}.partial"; then
      rm -f "${out}.partial"
      die "couldn't back up n8n's data (volume ${n8n_vol}) to ${out}"
    fi
    mv "${out}.partial" "$out"
    echo "backed up n8n's data to ${out}" >&2
  fi
fi

# Rebuilt on Debian trixie: the broker (bitwarden-setup uses the same image),
# now with Bitwarden CLI 2026.11.1, and the browser, whose Chromium follows the
# base image (150 on bookworm, 156 on trixie).
if enabled BITWARDEN_ENABLED; then
  rebuild bitwarden-broker
fi
if enabled WEB_BROWSER_ENABLED; then
  rebuild web-browser
fi

# actual-mcp moves to @actual-app/api 26.12.0 with the server.
if enabled ACTUAL_MCP_ENABLED; then
  rebuild actual-mcp-rw
  rebuild actual-mcp-ro
fi

if enabled HERMES_BUZZ_ENABLED && [[ "$(env_get BUZZ_CLI_VERSION 0.5.30)" == 0.5.30 ]]; then
  notice "Buzz CLI 0.5.30 is the new default. Run make buzz-cli-install to replace the installed binary."
fi
