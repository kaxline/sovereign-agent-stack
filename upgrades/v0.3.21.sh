#!/usr/bin/env bash
# v0.3.21: Vikunja list stores as add-on instances (the bundled one is instance
# main, served to Hermes as todos-main), shared Actual budgets by endpoint, the
# host script protocol. CHANGELOG.md "v0.3.21" has the detail.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
# shellcheck disable=SC2034  # data-root.sh resolves relative paths against it
ROOT="$UPGRADE_ROOT"
# shellcheck source=../scripts/lib/data-root.sh
source "${UPGRADE_ROOT}/scripts/lib/data-root.sh"
cd "$UPGRADE_ROOT"

# The bootstraps register one todos-<slug> server per Vikunja instance and
# read the new add-on store mount; the kanban guards and tool_search keywords
# overlays changed.
reload_hermes

# The launcher passes over endpoint rows (budgets another stack shares).
if enabled ACTUAL_MCP_ENABLED; then
  rebuild actual-mcp-rw
  rebuild actual-mcp-ro
fi

# One config reader and one ConfigError for the indexer and the drafts helper.
# Both services run the email-imap image.
if enabled EMAIL_ENABLED; then
  rebuild email-indexer
fi
if enabled EMAIL_DRAFTS_ENABLED; then
  rebuild email-outbox
fi

# todo.sh migrate (up.sh runs it before the start) moves the account and both
# tokens from .env into instance main only when .env holds all four. With some
# but not all of them it keeps them, and Hermes keeps the old todos server.
legacy=(VIKUNJA_USERNAME VIKUNJA_PASSWORD VIKUNJA_MCP_TOKEN_RO VIKUNJA_MCP_TOKEN_RW)
store="$(resolve_data_root_path)/addons/vikunja"
present=() missing=()
for key in "${legacy[@]}"; do
  if [[ -n "$(env_get "$key")" ]]; then present+=("$key"); else missing+=("$key"); fi
done
if [[ ! -f "${store}/instances/main.json" && ${#present[@]} -gt 0 && ${#missing[@]} -gt 0 ]]; then
  needs_user vikunja-main \
    "Vikunja's account and tokens move from .env into instance main, but .env has no ${missing[*]}, so they stay in .env and Hermes keeps the old todos server. Run ./scripts/todo.sh init, then make hermes-reload."
fi

if [[ ${#present[@]} -gt 0 || -f "${store}/instances/main.json" ]]; then
  notice "Hermes' Vikunja server is now todos-main, so its tools are mcp__todos_main__* (were mcp__todos__*). Cron jobs, skills and prompts that name the old tools need the new names."
fi

# The bootstraps and vikunja-proxy no longer read these variables; an override
# that sets them expects something that no longer happens.
old=()
while IFS= read -r f; do
  [[ -n "$f" ]] || continue
  if grep -Eq 'VIKUNJA_(USERNAME|PASSWORD|MCP_TOKEN_RO|MCP_TOKEN_RW|MCP_URL)' "$f"; then
    case " ${old[*]-} " in *" ${f} "*) ;; *) old+=("$f") ;; esac
  fi
done < <(override_files)
if [[ ${#old[@]} -gt 0 ]]; then
  needs_user vikunja-env-override \
    "${old[*]} sets VIKUNJA_USERNAME, VIKUNJA_PASSWORD, VIKUNJA_MCP_URL or a VIKUNJA_MCP_TOKEN, which the stack no longer reads: the account and tokens are in instance main under ${store}. Remove them. If the file replaces the bootstrap services' or vikunja-proxy's volumes, add the mounts CHANGELOG.md v0.3.21 lists, then run make hermes-reload."
fi
