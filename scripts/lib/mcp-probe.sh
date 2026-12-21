# The Twenty MCP probe shared by scripts/crm.sh (add, connect) and make
# doctor (scripts/lib/doctor-twenty.sh), and by scripts/todo.sh connect.
# scripts/budget.sh uses only curl_cert_reason. Each
# takes a base URL, probes <url><path> and reads the key from a file. The path
# is optional and defaults to Twenty's /mcp?mode=meta as Hermes registers it;
# Vikunja passes /api/v2/mcp.
# The key goes to curl in a 0600 header file, never argv, so ps never shows
# it. Call each function in $(...): the EXIT trap that removes its temp files
# belongs to that subshell.
#
# Needs ROOT (the repo root). Python runs through stack_python, so the host
# needs no python3; STACK_PYTHON=host picks the host's, as doctor does when
# it has one.
# shellcheck shell=bash

# shellcheck source=lib/python.sh
declare -F stack_python > /dev/null || source "$(dirname "${BASH_SOURCE[0]}")/python.sh"

# Seconds curl waits for each request. crm.sh's timeout message names it.
MCP_PROBE_TIMEOUT=20

# The tools Hermes reaches records through. Since Twenty 2.56 bare /mcp lists
# every record tool instead; ?mode=meta (what Hermes registers) lists these.
CATALOG_TOOLS="get_tool_catalog learn_tools execute_tool"

# mcp_probe_post URL KEYFILE OUT DATA [PATH]: POST DATA to URL+PATH (default
# /mcp?mode=meta) with the key's header file, the body to OUT. Prints the HTTP
# status; returns curl's exit status. curl's error text goes to stderr.
mcp_probe_post() {
  local hdr rc=0
  hdr="$(umask 077 && mktemp)"
  # shellcheck disable=SC2064  # the path is fixed now
  trap "rm -f '$hdr'" EXIT
  printf 'Authorization: Bearer %s\nContent-Type: application/json\nAccept: application/json, text/event-stream\n' "$(cat "$2")" > "$hdr"
  curl -sS -o "$3" -m "$MCP_PROBE_TIMEOUT" -w '%{http_code}' -H @"$hdr" -X POST "${1}${5:-/mcp?mode=meta}" \
    --data "$4" || rc=$?
  rm -f "$hdr"
  return "$rc"
}

# curl_cert_reason RC ERRFILE: when curl's exit status RC is a server
# certificate that didn't verify (60, or 51 for a name mismatch on older
# curls), prints curl's reason from ERRFILE and returns 0; else returns 1.
# Exit 35 is any failed TLS handshake, so it stays a connection failure.
curl_cert_reason() {
  local why=""
  case "$1" in 51 | 60) ;; *) return 1 ;; esac
  [[ -f "$2" ]] && why="$(sed -n '1s/^curl: ([0-9]*) //p' "$2")"
  printf '%s' "${why:-curl exit $1}"
}

# mcp_status URL KEYFILE [PATH]: HTTP status of an MCP initialize with the
# key, "timeout" when curl gave up (exit 28), or "certificate REASON" when
# the server's certificate didn't verify (curl_cert_reason).
mcp_status() {
  local code err why rc=0
  err="$(mktemp)"
  # shellcheck disable=SC2064  # the path is fixed now
  trap "rm -f '$err'" EXIT
  code="$(mcp_probe_post "$1" "$2" /dev/null \
    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"stack-mcp-probe","version":"0"}}}' "${3:-}" 2> "$err")" || rc=$?
  if [[ "$rc" -eq 28 ]]; then
    printf 'timeout'
  elif why="$(curl_cert_reason "$rc" "$err")"; then
    printf 'certificate %s' "$why"
  else
    printf '%s' "${code:-000}"
  fi
  rm -f "$err"
}

# mcp_tools_summary URL KEYFILE PATH [TOOL...]: tools/list with the key, as
# the tab-separated lines scripts/lib/mcp_tools_list.py prints (count, and
# missing: which of the TOOLs the server doesn't list), or one
# "error<TAB>reason" line when there is no readable list.
mcp_tools_summary() {
  local dir code rc=0 url="$1" key="$2" path="$3"
  shift 3
  dir="$(umask 077 && mktemp -d)"
  # shellcheck disable=SC2064  # the path is fixed now
  trap "rm -rf '$dir'" EXIT
  code="$(mcp_probe_post "$url" "$key" "${dir}/body" '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' "$path" 2> /dev/null)" || rc=$?
  if [[ "$rc" -ne 0 || "$code" != 200 ]]; then
    printf 'error\ttools/list answered HTTP %s\n' "${code:-000}"
    return 0
  fi
  stack_python --mount "$dir" -I "${ROOT}/scripts/lib/mcp_tools_list.py" "${dir}/body" "$@" 2>/dev/null \
    || printf 'error\tcould not read the tools/list answer\n'
}

# catalog_check URL KEYFILE [PATH]: tools/list with the key, as one line:
#   ok <count>                  every catalog tool is listed
#   missing <count> <tools...>  the server lists tools but not those
#   unknown <reason>            no readable tool list (left to the caller)
catalog_check() {
  local name value count="" missing="" err=""
  # shellcheck disable=SC2086  # one argument per tool name
  while IFS="$(printf '\t')" read -r name value; do
    case "$name" in
      count) count="$value" ;;
      missing) missing="$value" ;;
      error) err="$value" ;;
    esac
  done <<EOF
$(mcp_tools_summary "$1" "$2" "${3:-/mcp?mode=meta}" $CATALOG_TOOLS)
EOF
  if [[ -z "$count" ]]; then
    printf 'unknown %s' "${err:-no tool list in the answer}"
  elif [[ -n "$missing" ]]; then
    printf 'missing %s %s' "$count" "$missing"
  else
    printf 'ok %s' "$count"
  fi
}

# tools_listed URL KEYFILE PATH TOOL...: which of the TOOLs the server lists,
# as one line:
#   ok <count> <listed tools...>   (the list after the count may be empty)
#   unknown <reason>               no readable tool list
tools_listed() {
  local url="$1" key="$2" path="$3" name value count="" missing="" err="" listed="" t
  shift 3
  while IFS="$(printf '\t')" read -r name value; do
    case "$name" in
      count) count="$value" ;;
      missing) missing="$value" ;;
      error) err="$value" ;;
    esac
  done <<EOF
$(mcp_tools_summary "$url" "$key" "$path" "$@")
EOF
  if [[ -z "$count" ]]; then
    printf 'unknown %s' "${err:-no tool list in the answer}"
    return 0
  fi
  for t in "$@"; do
    case " ${missing} " in
      *" ${t} "*) ;;
      *) listed="${listed} ${t}" ;;
    esac
  done
  printf 'ok %s%s' "$count" "$listed"
}
