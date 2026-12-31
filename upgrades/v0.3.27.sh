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

# python.sh reads ROOT for the Hermes image's tag and mounts.
# shellcheck disable=SC2034
ROOT="$UPGRADE_ROOT"
# shellcheck source=../scripts/lib/python.sh
source scripts/lib/python.sh

# --- OpenCode's providers -----------------------------------------------------------
# Compose now allows OpenCode only the "local" provider unless .env says
# otherwise. An install whose config uses others keeps them: this writes the
# ids it uses to .env.
opencode_cfg=opencode/opencode.local.json
if [[ -f "$opencode_cfg" && -z "$(env_get OPENCODE_CONFIG_CONTENT)" ]]; then
  if content="$(fast_python - "$opencode_cfg" << 'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as f:
    cfg = json.load(f)
ids = set(cfg.get("provider") or {})
for key in ("model", "small_model"):
    provider, sep, _ = str(cfg.get(key) or "").partition("/")
    if sep:
        ids.add(provider)
ids -= set(cfg.get("disabled_providers") or [])
if ids - {"local"}:
    print(json.dumps({"enabled_providers": sorted(ids)}, separators=(",", ":")))
PY
  )"; then
    if [[ -n "$content" ]]; then
      upsert_env .env OPENCODE_CONFIG_CONTENT "$content"
      notice "OpenCode may now use only the providers named in .env. Wrote the ones in opencode.local.json: OPENCODE_CONFIG_CONTENT=${content} (docs/opencode.md, Model providers)."
    fi
  else
    notice "Couldn't read ${opencode_cfg}. OpenCode may now use only the provider \"local\"; name any others in OPENCODE_CONFIG_CONTENT in .env (docs/opencode.md, Model providers)."
  fi
fi

# --- Cron jobs with their own tool list ---------------------------------------------
# A job whose enabled_toolsets names no MCP server used to get every server on
# its profile and now gets the ones the cron fence allows. Names the jobs that
# lose servers; reads job names and tool lists, never prompts.
has_cron_jobs=0
# shellcheck disable=SC2329  # hermes_each_live_profile calls it
note_cron_jobs() {
  if [[ -f "$2/cron/jobs.json" ]]; then has_cron_jobs=1; fi
}
note_cron_jobs default data/hermes
hermes_each_live_profile data/hermes note_cron_jobs
if [[ "$has_cron_jobs" == 1 ]]; then
  if own_lists="$(fast_python scripts/check-mail-cron.py --own-lists --hermes-home data/hermes < /dev/null)"; then
    while IFS= read -r line; do
      [[ -z "$line" ]] || notice "This cron job's own tool list names no MCP server, so it no longer gets the fenced ones on its profile. If it needs one, add every server it uses to its enabled_toolsets (docs/cron-fence.md). ${line}"
    done <<< "$own_lists"
  else
    notice "Couldn't check your cron jobs. One whose own enabled_toolsets names no MCP server no longer gets mail, calendars, homes or other fenced servers; name the servers it needs (docs/cron-fence.md)."
  fi
fi

notice "Hermes Agent is now v1.1.2 and WebUI 0.52.797. Hermes now asks for approval of browser_exec scripts, and refuses them in turns with nobody to answer: Kanban workers, and a cron job whose own enabled_toolsets names the browser. CHANGELOG.md v0.3.27 has the settings."
