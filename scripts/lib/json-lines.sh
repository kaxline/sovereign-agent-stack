# shellcheck shell=bash
# The protocol of every host script but addon.sh and install.sh (which carries
# its own copy, since it runs without the stack): env.sh, backup.sh,
# upgrade.sh, sessions.sh, credentials.sh, coding-root.sh, budget.sh, crm.sh,
# todo.sh, vault.sh. docs/extending.md "JSON lines" is the contract.
#
#   {"phase":"setup","step":S,"status":"running"|"done"[,...]}
#   {"phase":"done",...}
#   {"phase":"error","error":CODE,"step":S|null,"message":M,"logTail":[...][,...]}
#
# Source it, set JL_JSON=1 for JSON mode, set JL_PREFIX to the script's
# stderr prefix and call jl_init once: it saves stdout as fd 3, so a line
# printed inside $(...) still reaches the caller, and installs the EXIT trap
# that ends a failed JSON run with an error line (see _jl_exit). jl_exit_code
# maps an error name to the exit status.
#
# bash 3.2 compatible.

JL_JSON="${JL_JSON:-0}"
JL_PREFIX="${JL_PREFIX:-}"

_JL_ENDED=0
_JL_ON_EXIT=""

jl_init() {
  exec 3>&1
  # A marker left by an earlier process with this PID, whose own EXIT trap
  # replaced _jl_exit, would hide this run's error line.
  rm -f "$(_jl_end_mark)"
  trap '_jl_exit "$?" "$BASH_COMMAND"' EXIT
}

# jl_on_exit COMMAND: COMMAND runs (through eval, in a subshell) when the
# script exits. Scripts register their cleanups here: a trap of their own on
# EXIT would replace _jl_exit.
jl_on_exit() {
  _JL_ON_EXIT="${_JL_ON_EXIT}${1}
"
}

# _jl_end_mark: the file a subshell leaves when it prints the done or error
# line, since _JL_ENDED set there doesn't reach the script. $$ is the
# script's PID in its subshells too.
_jl_end_mark() { printf '%s/jl-ended.%s' "${TMPDIR:-/tmp}" "$$"; }

# _jl_ended: records that the done or error line was printed.
_jl_ended() {
  _JL_ENDED=1
  [[ "${BASH_SUBSHELL:-0}" == 0 ]] || (set -C && : > "$(_jl_end_mark)") 2> /dev/null || true
}

# _jl_exit STATUS COMMAND: the EXIT trap. Runs the jl_on_exit commands. Then,
# in JSON mode, a run that exits non-zero without a done or error line (a
# command under set -e that nothing wrapped in jl_die, say) gets one
# command_failed line naming the command by its source text, so no variable
# value reaches it. The exit status is kept.
_jl_exit() {
  local rc="$1" cmd="$2" c mark msg
  while IFS= read -r c; do
    [[ -z "$c" ]] || (eval "$c") || true
  done <<< "$_JL_ON_EXIT"
  mark="$(_jl_end_mark)"
  if [[ -e "$mark" ]]; then
    _JL_ENDED=1
    rm -f "$mark"
  fi
  if [[ "$rc" != 0 && "$JL_JSON" == 1 && "$_JL_ENDED" == 0 ]]; then
    case "$cmd" in
      exit | "exit "*) msg="exited with status ${rc}" ;;
      *) msg="failed with status ${rc}: ${cmd}" ;;
    esac
    _jl_error command_failed "${JL_STEP:-}" "$msg" "" ""
  fi
  return "$rc"
}

# jl_scan_json ARGS...: JL_JSON=1 when --json is among ARGS. Call it once
# before dispatch; per-command parsers then accept --json without setting it.
jl_scan_json() {
  local a
  for a in "$@"; do
    [[ "$a" != --json ]] || JL_JSON=1
  done
  return 0
}

# jl_reject_json SCRIPT CMD NAME...: bad_input in JSON mode when CMD is one of
# the NAMEs, the commands that print no done line. SCRIPT names the --help to
# point at.
jl_reject_json() {
  local script="$1" cmd="$2" n
  shift 2
  [[ "$JL_JSON" == 1 ]] || return 0
  for n in "$@"; do
    [[ "$cmd" != "$n" ]] || jl_fail bad_input "" "${cmd} does not take --json; run ${script} --help"
  done
  return 0
}

# jl_need_slug SLUG: bad_slug for the step in JL_STEP unless SLUG passes
# valid_slug (source lib/env.sh first), with the rule ENV_SLUG_RE holds.
jl_need_slug() {
  valid_slug "$1" && return 0
  local what="--slug"
  [[ -z "$1" ]] || what="slug '$1'"
  jl_fail bad_slug "${JL_STEP:-}" "${what} must be a lowercase letter followed by at most 30 of a-z, 0-9 and -"
}

# _jl_clean TEXT CUT: TEXT with tab as a space, other control characters and
# invalid UTF-8 dropped, backslash and quote escaped, no surrounding quotes.
# CUT=1 cuts to 500 bytes first, without leaving half a UTF-8 character.
_jl_clean() {
  local s
  s="$(printf '%s' "$1" | LC_ALL=C tr '\t' ' ' | LC_ALL=C tr -d '\000-\010\012-\037\177')"
  if [[ "$2" == 1 ]]; then
    s="$(printf '%s' "$s" | LC_ALL=C cut -b1-500 | { iconv -c -f UTF-8 -t UTF-8 2> /dev/null || cat; })"
  else
    s="$(printf '%s' "$s" | { iconv -c -f UTF-8 -t UTF-8 2> /dev/null || cat; })"
  fi
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '%s' "$s"
}

# jl_str TEXT: TEXT as a JSON string for a message, cut to 500 bytes.
jl_str() { printf '"%s"' "$(_jl_clean "$1" 1)"; }

# jl_value TEXT: jl_str's cleaning and quoting for a data value, not cut.
jl_value() { printf '"%s"' "$(_jl_clean "$1" 0)"; }

# jl_str_or_null TEXT: jl_str, or null for an empty TEXT.
jl_str_or_null() { if [[ -n "$1" ]]; then jl_str "$1"; else printf 'null'; fi; }

# jl_escape TEXT: TEXT for inside a JSON string, backslash and quote escaped.
# Control characters are left as they are, so JSON holding one doesn't parse;
# crm.sh relies on that for addon.sh to refuse the value.
jl_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '%s' "$s"
}

# jl_escape_exact TEXT: TEXT for inside a JSON string with every character
# kept, for secrets: control characters also become \t, \n, \r or \uXXXX.
jl_escape_exact() {
  local s="$1" i c
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  if [[ "$s" == *[[:cntrl:]]* ]]; then
    for ((i = 1; i < 32; i++)); do
      # shellcheck disable=SC2059
      printf -v c "\\$(printf '%03o' "$i")"
      case "$i" in
        9) s="${s//"$c"/\\t}" ;;
        10) s="${s//"$c"/\\n}" ;;
        13) s="${s//"$c"/\\r}" ;;
        *) s="${s//"$c"/$(printf '\\u%04x' "$i")}" ;;
      esac
    done
  fi
  printf '%s' "$s"
}

# jl_tail FILE: up to 20 last lines of FILE as a JSON array.
jl_tail() {
  local line out="" first=1
  [[ -n "${1:-}" && -s "${1:-}" ]] || { printf '[]'; return; }
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$first" == 1 ]] || out="${out},"
    first=0
    out="${out}$(jl_str "$line")"
  done < <(tail -20 "$1")
  printf '[%s]' "$out"
}

# jl_emit LINE: LINE on fd 3 in JSON mode. A done or error line is recorded,
# so the EXIT trap adds none.
jl_emit() {
  [[ "$JL_JSON" == 1 ]] || return 0
  printf '%s\n' "$1" >&3
  case "$1" in '{"phase":"done"'* | '{"phase":"error"'*) _jl_ended ;; esac
  return 0
}

# jl_setup STEP STATUS [EXTRA]: EXTRA is more members, starting with a comma.
jl_setup() { jl_emit "{\"phase\":\"setup\",\"step\":$(jl_str "$1"),\"status\":\"$2\"${3:-}}"; }

# jl_done MEMBERS: MEMBERS without braces, e.g. "\"key\":\"X\"".
jl_done() { jl_emit "{\"phase\":\"done\"${1:+,$1}}"; }

# jl_exit_code CODE: the exit status for an error name.
jl_exit_code() {
  case "$1" in
    bad_input | bad_slug | exists | not_found | not_allowed | use_addon_sh) echo 2 ;;
    missing_settings) echo 3 ;;
    busy | compose_failed) echo 1 ;;
    *) echo 4 ;;
  esac
}

# jl_log MESSAGE: progress or log text on stderr as `[PREFIX] MESSAGE`.
jl_log() { printf '[%s] %s\n' "$JL_PREFIX" "$1" >&2; }

# jl_fail CODE STEP MESSAGE [LOGFILE] [EXTRA]: prints the error line (JSON
# mode) and `[PREFIX] ERROR: MESSAGE` on stderr (`error: MESSAGE` without a
# prefix), and exits with CODE's status.
jl_fail() {
  _jl_error "$1" "$2" "$3" "${4:-}" "${5:-}"
  exit "$(jl_exit_code "$1")"
}

# _jl_error CODE STEP MESSAGE LOGFILE EXTRA: jl_fail's output, without the exit.
_jl_error() {
  jl_emit "{\"phase\":\"error\",\"error\":\"$1\",\"step\":$(jl_str_or_null "$2"),\"message\":$(jl_str "$3"),\"logTail\":$(jl_tail "$4")$5}"
  if [[ -n "$JL_PREFIX" ]]; then
    printf '[%s] ERROR: %s\n' "$JL_PREFIX" "$3" >&2
  else
    printf 'error: %s\n' "$3" >&2
  fi
}

# jl_die MESSAGE [CODE]: jl_fail for the step in JL_STEP, command_failed by
# default.
jl_die() { jl_fail "${2:-command_failed}" "${JL_STEP:-}" "$1"; }

# jl_need_value OPTION [VALUE...]: bad_input unless an option that takes a value
# has one. Call it as `jl_need_value "$@"` before reading $2.
jl_need_value() { [[ $# -ge 2 ]] || jl_fail bad_input "" "$1 needs a value"; }

# jl_read_input KEY...: reads one JSON object from stdin through stack_python
# (source lib/python.sh first) and sets in_KEY for each KEY, empty when absent
# or not a string. Anything else on stdin is a bad_input error.
jl_read_input() {
  local k out
  for k in "$@"; do
    [[ "$k" =~ ^[A-Za-z0-9_]+$ ]] || jl_fail bad_input "" "jl_read_input: bad key ${k}"
  done
  out="$(stack_python -c '
import json, shlex, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if not isinstance(d, dict):
    sys.exit(1)
for k in sys.argv[1:]:
    v = d.get(k)
    print("in_%s=%s" % (k, shlex.quote(v if isinstance(v, str) else "")))
' "$@" 2> /dev/null)" || jl_fail bad_input "" "stdin is not a JSON object"
  eval "$out"
}

# jl_get FILE KEY: KEY's value in FILE, one JSON object in any layout
# (json.dumps(indent=2) files: instance files, manifests, compose config).
# jl_line_get TEXT KEY: the same for TEXT, such as a compact JSON line.
# Only the object's own keys count, not keys of nested objects; the first of
# a repeated key wins. A string value prints as its contents with escapes
# kept (\" stays \"), so it can go back between quotes as JSON; any other
# value prints as written, a nested object or array included. Prints nothing
# for a missing key, a missing file or text that isn't a JSON object up to
# the key, and returns 0 then too, so `v="$(jl_get ...)"` is safe under set -e.
# With --json first, every value prints as written, a string with its quotes,
# to tell "true" from true or "" from a missing key.
# KEY is letters, digits, _, - and . only. sed and jq aren't used: no jq on
# the host, and sed patterns differ in what whitespace and escapes they take.
jl_get() {
  local as=""
  [[ "$1" != --json ]] || { as=json; shift; }
  _jl_key_ok "$2" || return 2
  [[ -r "$1" ]] || return 0
  _jl_scan "$2" "$as" < "$1"
}

jl_line_get() {
  local as=""
  [[ "$1" != --json ]] || { as=json; shift; }
  _jl_key_ok "$2" || return 2
  printf '%s' "$1" | _jl_scan "$2" "$as"
}

# In a variable because bash 3.2 parses some unquoted regexes in [[ =~ ]]
# differently.
_JL_KEY_RE='^[A-Za-z0-9_.-]+$'
_jl_key_ok() {
  [[ "$1" =~ $_JL_KEY_RE ]] && return 0
  printf 'jl_get: bad key %s\n' "$1" >&2
  return 1
}

# _jl_scan KEY [json]: jl_get's scanner over stdin. RS is \001, which JSON
# text can't hold, so the whole input is one record.
_jl_scan() {
  awk -v key="$1" -v as="${2:-}" '
    BEGIN { RS = "\001" }
    NR == 1 { s = $0 }
    function ws() { while (i <= n && index(" \t\r\n", substr(s, i, 1))) i++ }
    function str(  st, c) {
      st = ++i
      while (i <= n) {
        c = substr(s, i, 1)
        if (c == "\\") i += 2
        else if (c == "\"") { i++; return substr(s, st, i - 1 - st) }
        else i++
      }
      bad = 1
      return ""
    }
    function skip(  c, d) {
      c = substr(s, i, 1)
      if (c == "\"") { str(); return }
      if (c == "{" || c == "[") {
        d = 0
        while (i <= n) {
          c = substr(s, i, 1)
          if (c == "\"") { str(); continue }
          if (c == "{" || c == "[") d++
          else if (c == "}" || c == "]") { if (--d == 0) { i++; return } }
          i++
        }
        bad = 1
        return
      }
      while (i <= n && !index(",}] \t\r\n", substr(s, i, 1))) i++
    }
    END {
      n = length(s); i = 1; ws()
      if (substr(s, i, 1) != "{") exit
      i++
      for (;;) {
        ws()
        if (substr(s, i, 1) != "\"") exit
        k = str()
        ws()
        if (bad || substr(s, i, 1) != ":") exit
        i++; ws(); st = i
        if (substr(s, i, 1) == "\"") { v = str(); if (as == "json") v = substr(s, st, i - st) }
        else { skip(); v = substr(s, st, i - st) }
        if (bad || v == "" && substr(s, st, 1) != "\"") exit
        if (k == key) { printf "%s", v; exit }
        ws()
        if (substr(s, i, 1) != ",") exit
        i++
      }
    }'
}

# jl_norm_url URL [SUFFIX]: URL without trailing slashes, SUFFIX (default
# /mcp) removed once from the end, trailing slashes removed again.
jl_norm_url() {
  local u="$1" suffix="${2:-/mcp}"
  while [[ "$u" == */ ]]; do u="${u%/}"; done
  u="${u%"$suffix"}"
  while [[ "$u" == */ ]]; do u="${u%/}"; done
  printf '%s' "$u"
}
