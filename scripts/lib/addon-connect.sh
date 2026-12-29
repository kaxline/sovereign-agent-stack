# shellcheck shell=bash
# The connection check behind scripts/addon.sh's connect, check and access, and
# the terminal prompts of connect and access. Source it after lib/addon-events.sh; it uses
# addon.sh's cli_checked and env_flags_json.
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
# The counts above zero as a terminal shows them, or empty.
CHECK_SUMMARY=""
# The result's `note`, one sentence for a terminal, or empty.
CHECK_NOTE=""

# say_checked: what run_check found, for a terminal.
say_checked() {
  if [[ "$CHECK_DONE" == 1 ]]; then
    printf 'Connected.%s\n' "${CHECK_NOTE:+ $CHECK_NOTE}" >&2
  else
    echo "Not checked: the add-on's service is off." >&2
  fi
}

# say_includes: what write access would include, when the check counted anything.
say_includes() {
  [[ -z "$CHECK_SUMMARY" ]] || printf 'Write access would include: %s\n' "$CHECK_SUMMARY" >&2
}

# The terminal. Prompts go to stderr and are read from /dev/tty.
# TTY_SAVED holds the settings `stty -g` printed while echo is off.
TTY_SAVED=""
PROMPT_ANSWER=""
# tty_restore: turns echo back on. addon.sh's EXIT trap calls it, which covers
# SIGINT and SIGTERM at a hidden prompt (their traps end in exit).
tty_restore() {
  [[ -n "$TTY_SAVED" ]] || return 0
  stty "$TTY_SAVED" < /dev/tty || true
  TTY_SAVED=""
  printf '\n' >&2
}

# prompt_read HIDDEN PROMPT: asks PROMPT and sets PROMPT_ANSWER to the line,
# trimmed of spaces, tabs, CR and newlines at both ends. With HIDDEN 1 the
# terminal doesn't echo it. EOF (Ctrl-D) ends the run.
prompt_read() {
  local blank=$' \t\r\n' ok=1
  PROMPT_ANSWER=""
  if [[ "$1" == 1 ]]; then
    TTY_SAVED="$(stty -g < /dev/tty)" || ev_fail command_failed "" "could not read the terminal's settings" ""
    # Before the prompt, so nothing typed after it can echo.
    stty -echo < /dev/tty || ev_fail command_failed "" "could not hide the input" ""
  fi
  printf '%s' "$2" >&2
  IFS= read -r PROMPT_ANSWER < /dev/tty || ok=0
  if [[ "$ok" == 0 ]]; then
    [[ -n "$TTY_SAVED" ]] || printf '\n' >&2
    tty_restore
    ev_fail bad_input "" "no more input; nothing was stored" ""
  fi
  tty_restore
  PROMPT_ANSWER="${PROMPT_ANSWER#"${PROMPT_ANSWER%%[!$blank]*}"}"
  PROMPT_ANSWER="${PROMPT_ANSWER%"${PROMPT_ANSWER##*[!$blank]}"}"
}

# The add-on as `addon_cli connect-info` describes it, set by connect_info.
CONNECT_TITLE=""
CONNECT_FLAG=""
CONNECT_HOOK=0
CONNECT_ASK=0
CONNECT_RO=""
CONNECT_RW=""
CONNECT_SKIPPED=""
CONNECT_DOCS=""
# connect_info SID
connect_info() {
  local key value
  cli_checked "" connect-info "$1"
  while IFS=$'\t' read -r key value; do
    case "$key" in
      title) CONNECT_TITLE="$value" ;;
      flag) CONNECT_FLAG="$value" ;;
      hook) CONNECT_HOOK="$value" ;;
      ask) CONNECT_ASK="$value" ;;
      ro) CONNECT_RO="$value" ;;
      rw) CONNECT_RW="$value" ;;
      skipped) CONNECT_SKIPPED="$value" ;;
      docs) CONNECT_DOCS="$value" ;;
    esac
  done <<EOF_INFO
$CLI_OUT
EOF_INFO
}

# connect_answers SID: asks each of `addon_cli prompts`' questions and sets
# PROMPT_LINES to "name=value" lines, without the keys left out, and
# GIVEN_RO and GIVEN_RW. The answers hold secrets: the caller turns xtrace off.
PROMPT_LINES=""
GIVEN_RO=0
GIVEN_RW=0
connect_answers() {
  local questions line name type label options kind hidden prompt
  cli_checked "" prompts "$1"
  questions="$CLI_OUT"
  PROMPT_LINES=""
  GIVEN_RO=0
  GIVEN_RW=0
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    # Split by hand: read would merge the tabs around an empty field.
    name="${line%%$'\t'*}"; line="${line#*$'\t'}"
    type="${line%%$'\t'*}"; line="${line#*$'\t'}"
    label="${line%%$'\t'*}"; line="${line#*$'\t'}"
    options="${line%%$'\t'*}"; kind="${line#*$'\t'}"
    hidden=0
    prompt="$label"
    [[ -z "$options" ]] || prompt="${prompt} (${options//,/, })"
    if [[ "$type" == secret ]]; then
      hidden=1
      if [[ "$kind" == key ]]; then prompt="${prompt} (hidden, Enter to skip)"; else prompt="${prompt} (hidden)"; fi
    fi
    while :; do
      prompt_read "$hidden" "${prompt}: "
      if [[ -z "$PROMPT_ANSWER" ]]; then
        [[ "$kind" != key ]] || break
      elif [[ -z "$options" ]] || [[ "$PROMPT_ANSWER" != *,* && ",${options}," == *",${PROMPT_ANSWER},"* ]]; then
        break
      fi
    done
    [[ -n "$PROMPT_ANSWER" ]] || continue
    [[ "$name" != "$CONNECT_RO" ]] || GIVEN_RO=1
    [[ "$name" != "$CONNECT_RW" ]] || GIVEN_RW=1
    PROMPT_LINES="${PROMPT_LINES}${name}=${PROMPT_ANSWER}"$'\n'
    PROMPT_ANSWER=""
  done <<EOF_QUESTIONS
$questions
EOF_QUESTIONS
}

# ask_access: the write question, after what write access would include when
# the check counted anything. 0 for y or Y only.
ask_access() {
  say_includes
  prompt_read 0 'Let the agent make changes? [y/N] '
  [[ "$PROMPT_ANSWER" == [yY] ]]
}

# probe_exec SID REQUEST PARSED: runs scripts/lib/addon_probe.py on REQUEST in a
# one-off container of the hermes service, which has Hermes' networks and
# certificates and works with Hermes stopped, and writes `addon_cli
# check-result`'s lines to PARSED. Fails unless the check passed. The
# container's stdout then goes to stderr for the step log, except in a
# terminal when the probe named its error, which is shown as a message.
probe_exec() {
  local sid="$1" request="$2" parsed="$3" out code rc=0
  out="$(ev_log probe-out)" || return 1
  docker compose run --rm --no-deps -T \
    -v "${ROOT}/scripts/lib/addon_probe.py:/stack/addon_probe.py:ro" -v "${ADDONS}:/stack/addons:ro" \
    --entrypoint python3 hermes -I /stack/addon_probe.py < "$request" > "$out" || rc=$?
  addon_cli check-result "$sid" "$rc" < "$out" > "$parsed" || return 1
  code="$(sed -n 1p "$parsed")"
  [[ -n "$code" ]] || return 0
  [[ "$EV_JSON" != 1 && "$code" != command_failed ]] || cat "$out" >&2
  return 1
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
  CHECK_SUMMARY=""
  CHECK_NOTE=""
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
  CHECK_SUMMARY="$(sed -n 5p "$parsed")"
  CHECK_NOTE="$(sed -n 6p "$parsed")"
  # shellcheck disable=SC2034 # read by addon.sh
  CHECK_DONE=1
}
