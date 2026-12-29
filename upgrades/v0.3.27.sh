#!/usr/bin/env bash
# v0.3.27: Hermes Agent v1.1.2 / WebUI 0.52.797. CHANGELOG.md "v0.3.27" has
# the detail.
#
# Backup this hook makes, skipped when it already exists:
#   data/hermes.bak-<date>-pre-v1.1.2   Hermes home, hermes stopped
# A backup that fails stops the upgrade before anything migrates.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$UPGRADE_ROOT"

# shellcheck disable=SC2034  # read by lib.sh's service helpers
PROJECT="$(compose_project)"

# v1.1.2 moves config.yaml to version 61 and changes tables and triggers in the
# session database, so the copy of the Hermes home is the rollback. An unset
# tag meant v1.0.0 before this release and means v1.1.2 now.
agent="$(env_get HERMES_AGENT_IMAGE_TAG)"
if [[ -z "$agent" || "$agent" == v1.0.0 ]]; then
  backup_hermes_home v1.1.2
fi
pin HERMES_AGENT_IMAGE_TAG v1.0.0 v1.1.2
pin HERMES_WEBUI_IMAGE_TAG 0.52.786 0.52.797

# bitwarden-signin and client-gateway are built FROM the agent image.
if enabled BITWARDEN_ENABLED; then
  rebuild bitwarden-signin
fi
rebuild_for_profiles client-gateway:client-gateway
reload_hermes

notice "Hermes Agent is now v1.1.2 and WebUI 0.52.797. Hermes now applies its script approval to browser_exec. Cron jobs and other turns with nobody to answer are refused it, so a scheduled job that uses the browser stops working; CHANGELOG.md v0.3.27 has the setting that allows it and what that opens up."
