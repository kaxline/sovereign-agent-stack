#!/usr/bin/env bash
# v0.3.22: Hermes Agent v0.23.6 / WebUI 0.52.777, image pin bumps, and the
# browser and Bitwarden broker images move to Debian trixie. CHANGELOG.md
# "v0.3.22" has the detail.
#
# Backups this hook makes, each skipped when it already exists:
#   data/hermes.bak-<date>-pre-v0.23.6           Hermes home, hermes stopped
#   data/backups/n8n-before-2.50.8-<date>.tar    n8n_storage, n8n stopped
#   <data root>/rag_storage.bak-<date>-pre-v1.5.8  LightRAG storage, lightrag stopped
#   <TWENTY_DATA_DIR>/backups/twenty-before-v2.71.0-<date>.sql   pg_dump
# A backup that fails stops the upgrade before anything migrates.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
ROOT="$UPGRADE_ROOT"
# shellcheck source=../scripts/lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"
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

stop_service() {
  local ids
  ids="$(service_ids "$1" running)"
  [[ -z "$ids" ]] && return 0
  # shellcheck disable=SC2086  # one id per word
  docker stop $ids > /dev/null || die "couldn't stop $1 for its backup"
  echo "stopped $1 for its backup" >&2
}

# --- Hermes Agent v0.23.6, WebUI 0.52.777 ---------------------------------------
# v0.23.3 moved conversation storage behind a storage interface, and the store
# migrates on first start, forward only. An unset tag meant v0.23.2 before this
# release and means v0.23.6 now.
agent="$(env_get HERMES_AGENT_IMAGE_TAG)"
if [[ -z "$agent" || "$agent" == v0.23.2 ]]; then
  if [[ -d data/hermes ]] && ! compgen -G "data/hermes.bak-*-pre-v0.23.6" > /dev/null; then
    if [[ -n "$PROJECT" ]]; then
      for s in hermes-webui hermes; do stop_service "$s"; done
    fi
    bak="data/hermes.bak-${TODAY}-pre-v0.23.6"
    rm -rf "${bak}.partial"
    if ! cp -Rp data/hermes "${bak}.partial"; then
      rm -rf "${bak}.partial"
      die "couldn't copy data/hermes to ${bak}. Make that copy yourself (sudo cp -Rp data/hermes ${bak} when some files belong to root), then run the upgrade again."
    fi
    mv "${bak}.partial" "$bak"
    echo "backed up data/hermes to ${bak}" >&2
  fi
fi
pin HERMES_AGENT_IMAGE_TAG v0.23.2 v0.23.6
pin HERMES_WEBUI_IMAGE_TAG 0.52.702 0.52.777

# The overlays changed for v0.23.6's module moves, so both bootstraps run again
# whatever the tag. bitwarden-signin and client-gateway are built FROM the agent
# image; client-gateway only where COMPOSE_PROFILES lists it.
reload_hermes
if enabled BITWARDEN_ENABLED; then
  rebuild bitwarden-signin
fi
if has_compose_profile client-gateway; then
  rebuild client-gateway
fi
notice "Hermes Agent is now v0.23.6 and WebUI 0.52.777. Run the verification block in docs/hermes-webui.md: the tool filters and skills.external_dirs are what silently regress."

# --- LightRAG v1.5.8 --------------------------------------------------------------
# The first v1.5.8 start writes rag_storage/config_storage_anchor.json and each
# workspace's embedding baselines, and upstream asks for a backup first. No
# anchor means v1.5.8 hasn't run on this storage yet.
rag="$(resolve_data_root_path)/rag_storage"
if [[ -d "$rag" && ! -e "${rag}/config_storage_anchor.json" ]] \
  && [[ -n "$(find "$rag" -mindepth 2 -type f -print -quit 2> /dev/null)" ]] \
  && ! compgen -G "${rag}.bak-*-pre-v1.5.8" > /dev/null; then
  if [[ -n "$PROJECT" ]]; then
    for s in lightrag-mcp lightrag; do stop_service "$s"; done
  fi
  bak="${rag}.bak-${TODAY}-pre-v1.5.8"
  rm -rf "${bak}.partial"
  if ! cp -Rp "$rag" "${bak}.partial"; then
    rm -rf "${bak}.partial"
    die "couldn't copy ${rag} to ${bak}. Make that copy yourself, then run the upgrade again."
  fi
  mv "${bak}.partial" "$bak"
  echo "backed up ${rag} to ${bak}" >&2
fi
pin LIGHTRAG_IMAGE ghcr.io/hkuds/lightrag:v1.5.7 ghcr.io/hkuds/lightrag:v1.5.8
# v1.5.8 shows its WebUI only to accounts once LIGHTRAG_API_KEY is set.
# setup.sh, which runs before this hook, generated LIGHTRAG_WEBUI_PASSWORD.
if has_compose_profile rag; then
  notice "LightRAG is now v1.5.8. Its WebUI asks you to sign in: user admin, password LIGHTRAG_WEBUI_PASSWORD from .env."
fi

# --- image pins ------------------------------------------------------------------
pin N8N_IMAGE n8nio/n8n:2.48.7 n8nio/n8n:2.50.8
pin OLLAMA_IMAGE ollama/ollama:0.40.17 ollama/ollama:0.40.21
pin MCP_SEARXNG_IMAGE isokoliuk/mcp-searxng:2.11.0 isokoliuk/mcp-searxng:2.13.0
pin SEARXNG_IMAGE docker.io/searxng/searxng:2026.10.24-ef0ec03da docker.io/searxng/searxng:2026.12.6-410179429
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

# --- Twenty v2.60.3 -> v2.71.0 -------------------------------------------------
# twenty-server migrates its database on start, forward only. Dump it first,
# as v0.3.18 did. The read-only role's per-object permissions carry over (the
# objects v2.66 renamed keep their ids), so no crm-init step.
pin TWENTY_IMAGE twentycrm/twenty:v2.60.3 twentycrm/twenty:v2.71.0

if enabled TWENTY_LOCAL_ENABLED; then
  [[ -n "$PROJECT" ]] \
    || die "the local Twenty instance is on, and backing up its database before v2.71.0 migrates it needs docker compose"
  tw_new="$(env_get TWENTY_IMAGE twentycrm/twenty:v2.71.0)"
  tw_dir="$(expand_user_path "$(env_get TWENTY_DATA_DIR ./data/twenty)")"
  if [[ "$(service_image twenty-server)" == "$tw_new" ]]; then
    echo "twenty-server already runs ${tw_new}; no dump" >&2
  elif compgen -G "${tw_dir}/backups/twenty-before-v2.71.0-*.sql" > /dev/null; then
    echo "a dump from before v2.71.0 is already in ${tw_dir}/backups" >&2
  else
    if [[ -z "$(service_ids twenty-db running)" ]]; then
      echo "starting twenty-db for the dump" >&2
      compose_with_profile crm up -d --wait twenty-db >&2 \
        || die "couldn't start twenty-db to dump it before v2.71.0"
    fi
    mkdir -p "${tw_dir}/backups"
    out="${tw_dir}/backups/twenty-before-v2.71.0-${TODAY}.sql"
    if ! (umask 077 && compose_with_profile crm exec -T twenty-db \
      pg_dump -U twenty twenty > "${out}.partial") || [[ ! -s "${out}.partial" ]]; then
      rm -f "${out}.partial"
      die "pg_dump of twenty-db failed; Twenty would migrate its database with no way back, so the upgrade stops here"
    fi
    mv "${out}.partial" "$out"
    echo "dumped Twenty's database to ${out}" >&2
    notice "Twenty's database from before v2.71.0 is in ${out}. A restore also needs TWENTY_ENCRYPTION_KEY and TWENTY_DB_PASSWORD from .env; keep them with it."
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
