# make doctor's Actual Budget block. Sourced by scripts/doctor.sh, which
# runs from the repo root and provides the helpers in doctor-kit.sh;
# scripts/test-actual-doctor.sh sources doctor-kit.sh and runs it against stubs.
# shellcheck shell=bash

# The write tools named in the add-on manifest (mcp.writeTools), one per
# line. jl_get, not jq or python3: the host may have neither.
actual_write_tools() {
  jl_line_get "$(jl_get "${ROOT}/addons/actual/addon.json" mcp)" writeTools \
    | grep -o '"[A-Za-z0-9_-]*"' | tr -d '"' || true
}

# An MCP tools/list from inside the hermes container (it shares the budget
# network with the MCP servers, which publish no port). Prints the answer.
actual_tools_list() {
  docker compose exec -T hermes sh -s "$1" 2>/dev/null <<'SH'
u="$1"
h="$(mktemp)"
accept='Accept: application/json, text/event-stream'
curl -s -m 15 -D "$h" -o /dev/null -H 'Content-Type: application/json' -H "$accept" -X POST "$u" \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"doctor","version":"0"}}}' \
  || { rm -f "$h"; exit 7; }
sid="$(grep -i '^mcp-session-id:' "$h" | head -1 | cut -d: -f2- | tr -d ' \r')"
rm -f "$h"
if [ -n "$sid" ]; then
  set -- -H "mcp-session-id: $sid"
else
  set --
fi
curl -s -m 15 -o /dev/null -H 'Content-Type: application/json' -H "$accept" "$@" -X POST "$u" \
  --data '{"jsonrpc":"2.0","method":"notifications/initialized"}'
curl -s -m 15 -H 'Content-Type: application/json' -H "$accept" "$@" -X POST "$u" \
  --data '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
SH
}

# Whether any connected budget (<data root>/addons/actual/instances/*.json)
# exists that the MCP containers serve: a shared budget (one holding
# "endpoint", from addon.sh connect --endpoint) has no secret they read.
actual_has_rows() {
  local f
  validate_data_root_path "$DATA_ROOT" 2>/dev/null || return 1
  for f in "${DATA_ROOT}/addons/actual/instances/"*.json; do
    [[ -e "$f" ]] || continue
    instance_is_shared "$f" || return 0
  done
  return 1
}

doctor_actual() {
  local local_on=0 mcp_on=0
  env_true ACTUAL_MCP_ENABLED && mcp_on=1
  [[ "$mcp_on" -eq 1 ]] || has_shared_instances actual || return 0
  env_true ACTUAL_LOCAL_ENABLED && local_on=1
  echo
  echo "--- Budget (Actual) ---"

  check_shared_instances actual budget- endpoint_rw
  [[ "$mcp_on" -eq 1 ]] || return 0

  check_flag_profile ACTUAL_MCP_ENABLED budget
  [[ "$local_on" -eq 0 ]] || check_flag_profile ACTUAL_LOCAL_ENABLED budget-local
  if env_true ACTUAL_HOST_PORTS_ENABLED; then actual_share_checks; fi
  if [[ "$(uname -s)" == Linux && "$(id -u)" != 1000 ]] && actual_has_rows; then
    bad "on Linux the MCP containers read the connected budgets' secret files as uid 1000 (the image's node user), and this host runs as uid $(id -u); at mode 600 they can't open them"
  fi

  docker info >/dev/null 2>&1 || return 0
  actual_services
  actual_budget_rows
}

# The host ports other stacks and host clients reach the budgets at: their
# compose profile, and the bearer token each front requires.
actual_share_checks() {
  local level
  check_flag_profile ACTUAL_HOST_PORTS_ENABLED budget-share
  for level in ro rw; do
    if [[ -s "${DATA_ROOT}/addons/actual/share/${level}.token" ]]; then
      ok "actual-mcp-${level}-share has its token"
    else
      bad "${DATA_ROOT}/addons/actual/share/${level}.token is missing or empty, so actual-mcp-${level}-share can't serve — run scripts/budget.sh prepare"
    fi
  done
}

# The containers' health.
actual_services() {
  local svc services="actual-mcp-rw actual-mcp-ro"
  [[ "$local_on" -eq 1 ]] && services="actual-server ${services}"
  env_true ACTUAL_HOST_PORTS_ENABLED && services="${services} actual-mcp-ro-share actual-mcp-rw-share"
  for svc in $services; do
    check_service_health "$svc"
  done
}

# The connected budgets (addons/actual/instances/*.json): one line each from
# budget.sh status, which re-checks the stored credential, then, for each
# budget in state ok, tools/list on its /<slug>/mcp path: actual-mcp-ro must
# list no write tool, and actual-mcp-rw must answer for a budget with access
# write. The done line carries the rows as "instances"; an error line (no data
# root, say) prints nothing; no rows is the normal case.
actual_budget_rows() {
  local lines line slug state access good=""
  lines="$("${ROOT}/scripts/budget.sh" status --json 2>/dev/null || true)"
  # The done line's rows, one object per line: their "},{" separators
  # become line breaks.
  lines="$(printf '%s\n' "$lines" | grep '^{"phase":"done",' | tail -1 || true)"
  lines="$(jl_line_get "$lines" instances)"
  lines="${lines#"["}"
  lines="$(printf '%s\n' "${lines%"]"}" | sed 's/},{/}\
{/g')"
  while IFS= read -r line; do
    case "$line" in
      '{"slug"'*) ;;
      *) continue ;;
    esac
    slug="$(jl_line_get "$line" slug)"
    state="$(jl_line_get "$line" state)"
    access="$(jl_line_get "$line" access)"
    case "$state" in
      ok)
        ok "budget-${slug}: ok"
        good="${good} ${slug}:${access}" ;;
      timeout | server_unreachable)
        warn "budget-${slug}: ${state} - check that its Actual server is running and reachable" ;;
      server_off)
        warn "budget-${slug}: server_off - the local Actual server is off; turn it back on with: echo '{\"local\": true}' | scripts/addon.sh configure actual, then scripts/addon.sh enable actual (add --reinit if the add-on was first enabled with the local server off)" ;;
      *)
        warn "budget-${slug}: ${state} - reconnect it: make budget-disconnect SLUG=${slug}, then make budget-connect, or in Boundary" ;;
    esac
  done <<EOF_ROWS
${lines}
EOF_ROWS

  [[ -n "$good" ]] || return 0
  if ! svc_running hermes; then
    warn "hermes not running — the MCP tools/list checks need it"
    return 0
  fi
  local item writes
  writes="$(actual_write_tools)"
  for item in $good; do
    slug="${item%%:*}"
    access="${item#*:}"
    actual_row_tools actual-mcp-ro "$slug" "$writes"
    if [[ "$access" == write ]]; then
      actual_row_tools actual-mcp-rw "$slug" "$writes"
    fi
  done
}

# actual_row_tools SERVICE SLUG WRITES: tools/list on SERVICE's /SLUG/mcp.
# The read-only service must list none of WRITES.
actual_row_tools() {
  local svc="$1" slug="$2" writes="$3" resp names n w found=""
  svc_running "$svc" || return 0
  resp="$(actual_tools_list "http://${svc}:3000/${slug}/mcp" || true)"
  names="$(printf '%s' "$resp" | grep -o '"name":"[^"]*"' | cut -d'"' -f4 | sort -u || true)"
  n="$(printf '%s' "$names" | grep -c . || true)"
  if [[ "$n" -eq 0 ]]; then
    bad "budget-${slug} on ${svc} gave no tools on tools/list — docker compose logs ${svc}"
    return 0
  fi
  if [[ "$svc" == actual-mcp-rw ]]; then
    ok "budget-${slug} on actual-mcp-rw answers tools/list (${n} tools)"
    return 0
  fi
  for w in $writes; do
    printf '%s\n' "$names" | grep -qxF -- "$w" && found="${found} ${w}"
  done
  if [[ -n "$found" ]]; then
    bad "budget-${slug} on actual-mcp-ro lists write tools:${found} — it must run without --enable-write"
  else
    ok "budget-${slug} on actual-mcp-ro lists ${n} tools and none of the $(printf '%s\n' "$writes" | grep -c .) write tools"
  fi
}
