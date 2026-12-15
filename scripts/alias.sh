#!/usr/bin/env bash
# shellcheck source-path=SCRIPTDIR
# Email aliases (email-alias add-on): addon.sh's connect hooks and the client
# commands. See docs/email-aliases.md.
#
#   scripts/alias.sh connect --slug S [--replace] --json     check an account (values on stdin)
#   scripts/alias.sh disconnect --slug S --json              nothing to remove; aliases stay
#   scripts/alias.sh list --slug S --json                    the aliases the stack made
#   scripts/alias.sh disable|enable|delete --slug S --id ID --json
#
# Every command needs --json and prints JSON lines (docs/extending.md#json-lines).
# connect reads one JSON object (service, url, api_key, domain, extra_mailbox)
# on stdin, checks the key and the extra mailbox against the service, and
# stores nothing; addon.sh writes the instance. The others read the account
# from the add-on's store under the data root. disable, enable and delete act
# only on aliases the stack made. The key never reaches argv or output.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"
# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/json-lines.sh
source "${ROOT}/scripts/lib/json-lines.sh"
# shellcheck disable=SC2034  # read by lib/json-lines.sh
JL_PREFIX="alias"
JL_JSON=0
jl_init

CLI="${ROOT}/compose/alias-mcp/alias_cli.py"

usage() {
  # The usage is the header's indented command lines.
  awk 'NR > 1 && !/^#/ { exit } /^#   / { sub(/^# */, ""); print }' "${BASH_SOURCE[0]}" >&2
}

# run_cli ARGS...: runs alias_cli.py (stdin passed through), prints its one
# protocol line on fd 3, and exits with the error's status when it failed.
run_cli() {
  local out name msg
  out="$(fast_python "$@")" || jl_die "python3 is needed (on the host or in the pinned Hermes image)"
  out="$(printf '%s\n' "$out" | tail -1)"
  case "$out" in
    '{"phase":"done"'*) jl_emit "$out" ;;
    '{"phase":"error","error":"'*)
      jl_emit "$out"
      name="${out#'{"phase":"error","error":"'}"
      name="${name%%\"*}"
      msg="${out#*'"message":"'}"
      msg="${msg%%'","logTail"'*}"
      jl_log "ERROR: ${msg}"
      exit "$(jl_exit_code "$name")"
      ;;
    *) jl_die "alias_cli.py gave no result" ;;
  esac
}

cmd="${1:-}"
[[ $# -eq 0 ]] || shift
case "$cmd" in
  -h | --help) usage; exit 0 ;;
  connect | disconnect | list | disable | enable | delete) ;;
  *) usage; exit 2 ;;
esac
jl_scan_json "$@"
# Results go to fd 3, the stdout jl_init saved; stray stdout becomes stderr.
exec 1>&2

slug="" id="" json=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
    --id) jl_need_value "$@"; id="$2"; shift 2 ;;
    --json) json=1; shift ;;
    # addon.sh connect --force: checked as a new account; addon.sh replaces it.
    --replace) [[ "$cmd" == connect ]] || jl_fail bad_input "" "--replace is for connect"; shift ;;
    *) jl_fail bad_input "" "unknown option '$1'; run alias.sh --help" ;;
  esac
done
[[ -n "$json" ]] || jl_fail bad_input "" "${cmd} needs --json; run alias.sh --help"
jl_need_slug "$slug"

case "$cmd" in
  connect)
    jl_setup check running ",\"message\":$(jl_str "checking the account with the alias service")"
    run_cli -I "$CLI" connect --slug "$slug"
    ;;
  disconnect)
    jl_done "\"account\":$(jl_value "$slug"),\"message\":\"Aliases stay on the service\""
    ;;
  *)
    [[ "$cmd" == list || -n "$id" ]] || jl_fail bad_input "" "${cmd} needs --id"
    STORE="$(resolve_data_root_path)/addons/email-alias"
    args=("$cmd" --store "$STORE" --slug "$slug")
    [[ -z "$id" ]] || args+=(--id "$id")
    run_cli --mount "$STORE" -I "$CLI" "${args[@]}" < /dev/null
    ;;
esac
