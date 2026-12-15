#!/usr/bin/env bash
# v0.3.24: compose split into addons/<id>/compose.yml, hardened services,
# client gateway queue and lifetime changes, email-alias add-on, cleanup of
# settings nothing reads. CHANGELOG.md "v0.3.24" has the detail.
#
# Makes no backups: nothing in this release converts data.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

# --- Images whose build context changed ---------------------------------------
# Each PROFILE:SERVICE pair is rebuilt when COMPOSE_PROFILES lists PROFILE.
# opencode-mcp now runs as nobody (USER in its Dockerfile); the hardened
# services that pull their image only need the recreate up.sh does anyway.
for pair in \
  client-gateway:client-gateway \
  web-browser:web-browser \
  bitwarden:bitwarden-broker \
  bitwarden:bitwarden-signin \
  coding:opencode \
  coding:opencode-mcp \
  rag:lightrag-mcp \
  mail:mail-mcp \
  email:email-indexer \
  email:email-mcp \
  email-drafts:email-outbox \
  messages:messages-mcp; do
  if has_compose_profile "${pair%%:*}"; then rebuild "${pair#*:}"; fi
done

# Overlays, the profile rule and the Buzz proxy's s6 service are new or
# changed mounts on hermes and the bootstraps.
reload_hermes

# --- .env lines nothing reads any more ------------------------------------------
# Hermes v1.0.0 ignored the per-server connect timeouts; compose no longer
# passes them. LLM_CONNECT_TIMEOUT stays.
dropped=()
for key in LIGHTRAG CALDAV TWENTY OPENCODE SQL VIKUNJA MAIL MAIL_DRAFTS GPTR MESSAGES; do
  key="${key}_MCP_CONNECT_TIMEOUT"
  if grep -q "^${key}=" .env 2> /dev/null; then
    remove_env .env "$key"
    dropped+=("$key")
  fi
done
if [[ "${#dropped[@]}" -gt 0 ]]; then
  echo "removed ${dropped[*]} from .env" >&2
fi

# The two Hermes profiles are always browser and api-server now. A renamed
# profile's sessions and settings stay in its old folder, which the stack no
# longer uses, so only the user can move them.
for pair in HERMES_BROWSER_PROFILE_NAME:browser HERMES_API_PROFILE_NAME:api-server; do
  key="${pair%%:*}" want="${pair#*:}"
  cur="$(env_get "$key")"
  grep -q "^${key}=" .env 2> /dev/null || continue
  remove_env .env "$key"
  echo "removed ${key} from .env" >&2
  if [[ -n "$cur" && "$cur" != "$want" ]]; then
    needs_user "profile-name-${want}" "${key}=${cur} is gone from .env: the stack now always uses the Hermes profile ${want}. Its sessions and settings are still in data/hermes/profiles/${cur}, which the stack no longer uses. Copy what you need into data/hermes/profiles/${want} with the stack stopped, or leave it."
  fi
done

# n8n's SEARXNG_URL is fixed in compose; the .env line did nothing.
if [[ "$(env_get SEARXNG_URL)" == "http://searxng:8080" ]]; then
  remove_env .env SEARXNG_URL
  echo "removed SEARXNG_URL from .env" >&2
fi

# LIGHTRAG_BASE_IMAGE was the v0.2.0 name for LIGHTRAG_IMAGE and is no longer
# read.
base="$(env_get LIGHTRAG_BASE_IMAGE)"
if grep -q '^LIGHTRAG_BASE_IMAGE=' .env 2> /dev/null; then
  if [[ -n "$base" && -z "$(env_get LIGHTRAG_IMAGE)" ]]; then
    upsert_env .env LIGHTRAG_IMAGE "$base"
    echo "LIGHTRAG_BASE_IMAGE renamed to LIGHTRAG_IMAGE in .env" >&2
  elif [[ -n "$base" && "$base" != "$(env_get LIGHTRAG_IMAGE)" ]]; then
    notice "LIGHTRAG_BASE_IMAGE=${base} is gone from .env; LIGHTRAG_IMAGE=$(env_get LIGHTRAG_IMAGE) sets the LightRAG image."
  fi
  remove_env .env LIGHTRAG_BASE_IMAGE
fi

# --- Twenty keys under their pre-0.3.13 name --------------------------------------
# The bootstrap used to remove TWENTY_<SLUG>_KEY from the Hermes profile .env
# files. The hook removes one only where CRM_<SLUG>_KEY, its current name, is
# in the same file, so a key that was never moved stays.
while IFS= read -r f; do
  [[ -n "$f" ]] || continue
  while IFS= read -r key; do
    [[ -n "$key" ]] || continue
    if grep -q "^CRM_${key#TWENTY_}=" "$f"; then
      remove_env "$f" "$key"
      echo "removed ${key} from ${f#"${UPGRADE_ROOT}"/}" >&2
    fi
  done < <(sed -n 's/^\(TWENTY_[A-Z0-9_]*_KEY\)=.*/\1/p' "$f")
done < <(hermes_env_files)

# --- Things the hook can't change ---------------------------------------------------
agent="$(env_get HERMES_AGENT_IMAGE_TAG)"
case "$agent" in
  v0.23.*)
    notice "HERMES_AGENT_IMAGE_TAG=${agent} in .env is kept, but this release no longer remaps the hermes user before Hermes' own setup, so a new hermes container on ${agent} can fail its first start on Docker Desktop. Move to v1.0.0."
    ;;
esac

# Overrides that replace hermes' or a bootstrap's volumes miss the new
# /bootstrap mounts (addonspec, hermes_profiles.sh and .py, mcp_read_tools.py,
# cron_fence.py, instance_reconcile.py).
while IFS= read -r f; do
  [[ -n "$f" ]] || continue
  if grep -Eq '^  (hermes|hermes-api-bootstrap|hermes-browser-bootstrap):' "$f" \
    && grep -q 'volumes' "$f"; then
    notice "${f} sets volumes on hermes or a Hermes bootstrap. If it replaces their mounts rather than adding to them, add this release's new ones from docker-compose.yml: scripts/lib/addonspec, scripts/lib/hermes_profiles.sh and hermes_profiles.py, compose/hermes/mcp_read_tools.py, and on the two bootstraps compose/hermes/cron_fence.py and instance_reconcile.py."
  fi
done < <(override_files)
