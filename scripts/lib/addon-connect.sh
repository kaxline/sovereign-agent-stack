# shellcheck shell=bash
# The connection check behind scripts/addon.sh's connect and check. Source it
# after lib/addon-events.sh; it uses addon.sh's cli_checked and env_flags_json.
#
# bash 3.2 compatible.

# The result of the last run_check. CHECK_APPLIES is 0 for an add-on with
# nothing to check (no mcp.instances entry, or a connect hook). CHECK_DONE is 1
# once the probe passed; with CHECK_APPLIES 1 and CHECK_DONE 0 the add-on's own
# service is off and nothing was checked. CHECK_RESULT (an object) and
# CHECK_INCLUDES (the writeIncludes array) are JSON, empty when there is none.
CHECK_APPLIES=0
CHECK_DONE=0
CHECK_RESULT=""
CHECK_INCLUDES=""

# probe_exec SID REQUEST PARSED: runs scripts/lib/addon_probe.py on REQUEST in a
# one-off container of the hermes service, which has Hermes' networks and
# certificates and works with Hermes stopped, and writes `addon_cli
# check-result`'s lines to PARSED. Fails unless the check passed, with what the
# container printed on stderr, for the step log.
probe_exec() {
  local sid="$1" request="$2" parsed="$3" out rc=0
  out="$(ev_log probe-out)" || return 1
  docker compose run --rm --no-deps -T \
    -v "${ROOT}/scripts/lib/addon_probe.py:/stack/addon_probe.py:ro" -v "${ADDONS}:/stack/addons:ro" \
    --entrypoint python3 hermes -I /stack/addon_probe.py < "$request" > "$out" || rc=$?
  addon_cli check-result "$sid" "$rc" < "$out" > "$parsed" || return 1
  [[ -z "$(sed -n 1p "$parsed")" ]] || { cat "$out" >&2; return 1; }
}

# run_check SID SLUG [--stored]: checks the instance values in $STAGED, or with
# --stored the stored instance, as step check, and sets the CHECK_ variables.
# A failed check ends the run through ev_fail.
run_check() {
  local sid="$1" slug="$2" stored="${3:-}" in="${STAGED:-}" request parsed code msg rc=0
  CHECK_APPLIES=1
  CHECK_DONE=0
  CHECK_RESULT=""
  CHECK_INCLUDES=""
  [[ -z "$stored" ]] || in=""
  CLI_IN="$in" cli_checked check check-request "$sid" "$slug" ${stored:+--stored} --flags "$(env_flags_json)"
  case "$CLI_OUT" in
    none) CHECK_APPLIES=0; return 0 ;;
    "") return 0 ;;
  esac
  # mktemp makes it 0600, in the 0700 EV_TMP. printf is a builtin, so the keys
  # reach no argv.
  request="$(ev_log request)"
  printf '%s\n' "$CLI_OUT" > "$request"
  CLI_OUT=""
  parsed="$(ev_log parsed)"
  run_step check "" probe_exec "$sid" "$request" "$parsed" || rc=$?
  rm -f "$request"
  if [[ "$rc" != 0 ]]; then
    code="$(sed -n 1p "$parsed")"
    msg="$(sed -n 2p "$parsed")"
    [[ -n "$code" ]] || { code=command_failed; msg="the connection check could not run"; }
    ev_fail "$code" check "$msg" "$EV_LAST_LOG"
  fi
  # shellcheck disable=SC2034 # read by addon.sh
  CHECK_RESULT="$(sed -n 3p "$parsed")"
  # shellcheck disable=SC2034 # read by addon.sh
  CHECK_INCLUDES="$(sed -n 4p "$parsed")"
  # shellcheck disable=SC2034 # read by addon.sh
  CHECK_DONE=1
}
