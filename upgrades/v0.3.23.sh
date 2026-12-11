#!/usr/bin/env bash
# v0.3.23: OpenCode 2.5.1, Hermes Agent v1.0.0 / WebUI 0.52.786. CHANGELOG.md
# "v0.3.23" has the detail.
#
# Backups this hook makes, each skipped when it already exists:
#   data/backups/opencode-before-2.5.1-<date>.tar   opencode_data, opencode stopped
#   data/hermes.bak-<date>-pre-v1.0.0               Hermes home, hermes stopped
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

# pin KEY OLD NEW: a .env line still holding v0.3.22's value moves to NEW. A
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

# --- Hermes Agent v1.0.0, WebUI 0.52.786 ------------------------------------------
# Upstream documents no rollback from v1.0.0 to v0.23.6, so the copy of the
# Hermes home is the rollback. An unset tag meant v0.23.6 before this release
# and means v1.0.0 now.
agent="$(env_get HERMES_AGENT_IMAGE_TAG)"
if [[ -z "$agent" || "$agent" == v0.23.6 ]]; then
  if [[ -d data/hermes ]] && ! compgen -G "data/hermes.bak-*-pre-v1.0.0" > /dev/null; then
    if [[ -n "$PROJECT" ]]; then
      for s in hermes-webui hermes; do stop_service "$s"; done
    fi
    bak="data/hermes.bak-${TODAY}-pre-v1.0.0"
    rm -rf "${bak}.partial"
    if ! cp -Rp data/hermes "${bak}.partial"; then
      rm -rf "${bak}.partial"
      die "couldn't copy data/hermes to ${bak}. Make that copy yourself (sudo cp -Rp data/hermes ${bak} when some files belong to root), then run the upgrade again."
    fi
    mv "${bak}.partial" "$bak"
    echo "backed up data/hermes to ${bak}" >&2
  fi
fi
pin HERMES_AGENT_IMAGE_TAG v0.23.6 v1.0.0
pin HERMES_WEBUI_IMAGE_TAG 0.52.777 0.52.786

# The bootstraps write the new dashboard.sessions and delegation.max_iterations
# pins, so both run again whatever the tag. bitwarden-signin and client-gateway
# are built FROM the agent image; client-gateway only where COMPOSE_PROFILES
# lists it.
reload_hermes
if enabled BITWARDEN_ENABLED; then
  rebuild bitwarden-signin
fi
if has_compose_profile client-gateway; then
  rebuild client-gateway
fi
notice "Hermes Agent is now v1.0.0 and WebUI 0.52.786. Hermes now asks before every tool on a trust: untrusted MCP server, reads included, and refuses gh pr merge, gh api writes, gh release and pushes to main from cron jobs and Kanban workers. Run the verification block in docs/hermes-webui.md."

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

# --- Triage cron jobs: monitor_url -> monitor_script ------------------------------
# Hermes v0.23.6 and later refuse a monitor_url on a private address, so a
# mail-triage or messages-triage job made before this release fails on every
# tick. Re-creating it keeps the user's schedule and delivery target, which
# only they know, so the hook reports it. Reads only each job's name,
# monitor_url and monitor_script; prompts and outputs stay unread.
jobs_json="data/hermes/cron/jobs.json"
if [[ -f "$jobs_json" ]]; then
  # python.sh reads ROOT for the Hermes image's tag and mounts.
  # shellcheck disable=SC2034
  ROOT="$UPGRADE_ROOT"
  # shellcheck source=../scripts/lib/python.sh
  source scripts/lib/python.sh
  if ! stale="$(fast_python - "$jobs_json" << 'PY'
import json, sys
try:
    with open(sys.argv[1]) as f:
        data = json.load(f)
except (OSError, ValueError) as e:
    sys.exit(f"couldn't read {sys.argv[1]}: {e}")
jobs = data.get("jobs", []) if isinstance(data, dict) else data
seen = []
for job in jobs if isinstance(jobs, list) else []:
    if not isinstance(job, dict):
        continue
    name = job.get("name")
    if name in ("mail-triage", "messages-triage") and job.get("monitor_url") \
            and not job.get("monitor_script") and name not in seen:
        seen.append(name)
print("\n".join(seen))
PY
  )"; then
    notice "Couldn't check ${jobs_json} for mail-triage or messages-triage jobs that still use monitor_url. If you have one, run make mail-triage-cron or make messages-triage-cron again with your SCHEDULE and DELIVER."
    stale=""
  fi
  for name in $stale; do
    needs_user "${name}-monitor-script" "The ${name} cron job still checks its watermark with monitor_url, which Hermes v1.0.0 refuses, so it fails on every tick. Replace it with make ${name}-cron SCHEDULE=\"...\" DELIVER=\"...\", giving the schedule and delivery target it had (make ${name}-cron-show lists them; leave either out for the default)."
  done
fi
