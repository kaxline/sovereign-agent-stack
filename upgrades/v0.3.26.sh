#!/usr/bin/env bash
# v0.3.26: web-browser file and download refusals, bootstrap skip and profile
# ownership fixes, mail, coding task and alias fixes, and image pin bumps.
# CHANGELOG.md "v0.3.26" has the detail.
#
# Backups this hook makes, each skipped when it already exists:
#   data/backups/n8n-before-2.50.21-<date>.tar          n8n_storage, n8n stopped
#   data/backups/vikunja-before-2.9.1-<date>.sql        pg_dump of its schema
#   data/backups/vaultwarden-before-1.38.0-<date>.tar   /data, vaultwarden stopped
#   <TWENTY_DATA_DIR>/backups/twenty-before-v2.75.3-<date>.sql   pg_dump
# A backup that fails stops the upgrade before anything migrates.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
ROOT="$UPGRADE_ROOT"
# shellcheck source=../scripts/lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"
cd "$UPGRADE_ROOT"
# shellcheck disable=SC2034  # read by lib.sh's service helpers
PROJECT="$(compose_project)"

# --- image pins ------------------------------------------------------------------
pin N8N_IMAGE n8nio/n8n:2.50.8 n8nio/n8n:2.50.21
pin MCP_SEARXNG_IMAGE isokoliuk/mcp-searxng:2.13.0 isokoliuk/mcp-searxng:2.15.1
pin SQL_MCP_IMAGE crystaldba/postgres-mcp:0.3.0 crystaldba/postgres-mcp:0.4.0
pin TWENTY_IMAGE twentycrm/twenty:v2.71.0 twentycrm/twenty:v2.75.3
pin VIKUNJA_IMAGE vikunja/vikunja:2.8.0 vikunja/vikunja:2.9.1
pin VIKUNJA_PROXY_IMAGE nginx:1.30.8-alpine nginx:1.30.9-alpine
pin VAULTWARDEN_TLS_IMAGE nginx:1.30.8-alpine nginx:1.30.9-alpine

backup_n8n 2.50.21 n8nio/n8n:2.50.21
backup_twenty v2.75.3 twentycrm/twenty:v2.75.3
backup_vikunja 2.9.1 vikunja/vikunja:2.9.1
backup_vaultwarden 1.38.0 vaultwarden/server:1.38.0

# --- Images whose behaviour changed ---------------------------------------------
# vikunja-proxy pulls its image, and its new environment variable makes compose
# recreate it. bitwarden-broker (bitwarden-setup uses the same image) and
# web-browser also move to a newer Debian base, the broker with Bitwarden CLI
# 2026.11.2.
rebuild_for_profiles \
  web-browser:web-browser \
  bitwarden:bitwarden-broker \
  coding:opencode-mcp \
  email:email-indexer \
  email:email-mcp \
  email-drafts:email-outbox \
  mail:mail-mcp \
  email-alias:alias-mcp

# The bootstrap, 007-profile-ownership and the fabricated-result overlay
# changed. Hermes applies them when its container is created, and nothing else
# in this release makes compose recreate it.
reload_hermes

# --- n8n's own copy of the starter workflows --------------------------------------
if has_compose_profile automation; then
  notice "The n8n starter workflows Search and Query and LightRAG Query failed on quotes and newlines. n8n keeps its own copy: make n8n-reimport WORKFLOWS=1 replaces it with the fixed ones, and overwrites your edits to the starter workflows."
fi
