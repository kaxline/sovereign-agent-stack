# shellcheck shell=bash
# The body of mail-triage-cron.sh and messages-triage-cron.sh. Source it after
# lib/env.sh, from the repo root, then call:
#
#   triage_cron NAME TOOLSET MCP_HOST DEFAULT_SCHEDULE PROMPT_FILE "$@"
#
# NAME is the job name (mail-triage), TOOLSET its only toolset (mail), and
# MCP_HOST the MCP service whose /watermark the job's monitor script polls
# (mail-mcp). The caller may define these hooks, which run on `create` only
# and see $schedule, $deliver and $prompt_file:
#   triage_cron_gate   before the prompt-file check: the .env flag and the
#                      profile's config
#   triage_cron_notes  after --deliver gets its default: warnings that don't stop
# The caller's usage text is lines 4-6 of its own header.
#
# Every MCP_HOST's /watermark answers 200 with one content-free line that
# changes only when there is new work, and 503 when its index can't be opened.
# The monitor script (hermes_triage_cron.WATERMARK_SCRIPT) exits non-zero on
# anything but 200 and Hermes skips that tick, so an outage costs no model run.

die() { printf '%s-cron: %s\n' "$_tc_name" "$1" >&2; exit 1; }

# triage_watermark_status HOST: the HTTP status hermes gets from
# http://HOST:8000/watermark, or 0 when it gets none. 404 means HOST's image
# predates the route; 503 means the route is there and the index can't be
# opened. Needs hermes running. doctor.sh calls it too.
triage_watermark_status() {
  local code
  code="$(docker compose exec -T hermes python3 -c '
import sys, urllib.error, urllib.request
try:
    print(urllib.request.urlopen(sys.argv[1], timeout=10).status)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print(0)
' "http://${1}:8000/watermark" 2> /dev/null)" || code=0
  printf '%s\n' "${code:-0}"
}

# triage_watermark_check HOST: before `create`, stops when the job's monitor
# could never get a watermark from HOST, and warns when HOST has no index yet.
triage_watermark_check() {
  local host="$1"
  case "$(triage_watermark_status "$host")" in
    200) ;;
    503) printf '%s-cron: %s can'"'"'t open its index yet; Hermes skips each tick until it can\n' "$_tc_name" "$host" >&2 ;;
    404) die "${host} has no /watermark route, so its image is out of date; rebuild it with: docker compose up -d --build ${host}" ;;
    *) die "hermes can't reach http://${host}:8000/watermark; start or rebuild ${host} with: docker compose up -d --build ${host}" ;;
  esac
}
usage() { sed -n '4,6p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

triage_cron() {
  _tc_name="$1"
  local toolset="$2" host="$3"
  schedule="$4"
  prompt_file="$5"
  deliver=""
  shift 5

  [[ $# -ge 1 ]] || usage
  action="$1"; shift
  case "$action" in create|show|remove) ;; *) usage ;; esac
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --schedule) schedule="${2:-}"; shift 2 ;;
      --deliver) deliver="${2:-}"; shift 2 ;;
      --prompt-file) prompt_file="${2:-}"; shift 2 ;;
      *) usage ;;
    esac
  done

  [[ -f .env ]] || die "no .env; run ./scripts/setup.sh first"
  if [[ "$action" == "create" ]]; then
    if declare -F triage_cron_gate >/dev/null; then triage_cron_gate; fi
    [[ -f "$prompt_file" ]] || die "prompt file not found: $prompt_file"
    if [[ -z "$deliver" ]]; then
      if [[ -n "$(env_get SIGNAL_HOME_CHANNEL)" ]]; then deliver="signal"; else deliver="local"; fi
    fi
    if declare -F triage_cron_notes >/dev/null; then triage_cron_notes; fi
  fi
  svc_running hermes || die "hermes isn't running; make up"
  if [[ "$action" == "create" ]]; then triage_watermark_check "$host"; fi

  local request
  request="$(python3 -c '
import json, sys
action, name, toolset, schedule, deliver, prompt_file, watermark_url = sys.argv[1:8]
req = {"action": action, "name": name, "toolsets": [toolset]}
if action == "create":
    req.update(schedule=schedule, deliver=deliver, prompt=open(prompt_file).read(),
               watermark_url=watermark_url)
print(json.dumps(req))
' "$action" "$_tc_name" "$toolset" "$schedule" "$deliver" "$prompt_file" "http://${host}:8000/watermark")"

  docker compose exec -T -u hermes -w /tmp hermes /opt/hermes/.venv/bin/python - "$request" \
    < scripts/lib/hermes_triage_cron.py
  if [[ "$action" == "create" && "$deliver" == "local" ]]; then
    printf '%s-cron: reports stay in Hermes (deliver=local); set SIGNAL_HOME_CHANNEL or pass --deliver to get them sent to you\n' "$_tc_name" >&2
  fi
}
