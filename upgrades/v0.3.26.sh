#!/usr/bin/env bash
# v0.3.26: web-browser file and download refusals, bootstrap skip and profile
# ownership fixes, mail, coding task and alias fixes. CHANGELOG.md "v0.3.26"
# has the detail.
#
# Makes no backups: nothing in this release converts data.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

# --- Images whose behaviour changed ---------------------------------------------
# vikunja-proxy pulls its image, and its new environment variable makes compose
# recreate it.
rebuild_for_profiles \
  web-browser:web-browser \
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
