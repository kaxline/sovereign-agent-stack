#!/usr/bin/env bash
# v0.3.25: vault.sh save-login, one code-box rule for the broker and signer,
# client gateway extensions, the opencode-mcp continue fix. CHANGELOG.md
# "v0.3.25" has the detail.
#
# Makes no backups: nothing in this release converts data.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

# --- Images whose behaviour changed ---------------------------------------------
# Each PROFILE:SERVICE pair is rebuilt when COMPOSE_PROFILES lists PROFILE.
# compose/email-imap changed only the name of an internal function, so its
# services keep their image. detector-mcp shares detector's image but runs
# mcp_server.py, which did not change.
for pair in \
  client-gateway:client-gateway \
  bitwarden:bitwarden-broker \
  bitwarden:bitwarden-signin \
  coding:opencode-mcp \
  detector:detector; do
  if has_compose_profile "${pair%%:*}"; then rebuild "${pair#*:}"; fi
done

# The create_login, vault prompt and eval trace overlays changed. Hermes
# applies overlays when its container is created, and nothing else in this
# release makes compose recreate it.
reload_hermes
