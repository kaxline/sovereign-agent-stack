# shellcheck shell=bash
# The shell side of the member-key commands, crm.sh key and todo.sh key
# (Boundary's per-person keys): the options both take, and key_finish, which
# turns the helper's output (scripts/lib/key_protocol.py) into protocol lines.
# Source after json-lines.sh and env.sh. Each script keeps its own sign-in
# rules and helper call.
#
# bash 3.2 compatible.

# key_parse SCRIPT DEFAULT_SLUG LOGIN ACTION [OPTIONS...]: checks
# `SCRIPT key ACTION OPTIONS...` and sets KEY_ACTION, KEY_SLUG (DEFAULT_SLUG
# without --slug; it may be empty), KEY_OWNER_STDIN (1 or empty), KEY_LOGIN
# (with --owner-stdin, all of stdin) and KEY_ARGS, the helper's options after
# its action and slug. LOGIN is the login's user field, named in the message
# for an empty stdin. A bad call ends the run with bad_input or bad_slug.
key_parse() {
  local script="$1" name="" access="" id=""
  KEY_SLUG="$2"
  local login_field="$3"
  KEY_ACTION="${4:-}"
  KEY_OWNER_STDIN=""
  KEY_LOGIN=""
  KEY_ARGS=()
  shift 3
  [[ $# -eq 0 ]] || shift
  case "$KEY_ACTION" in
    create | revoke | list) ;;
    *) jl_die "usage: ${script} key create|revoke|list (${script} --help)" bad_input ;;
  esac
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --name) jl_need_value "$@"; name="$2"; shift 2 ;;
      --access) jl_need_value "$@"; access="$2"; shift 2 ;;
      --id) jl_need_value "$@"; id="$2"; shift 2 ;;
      --slug) jl_need_value "$@"; KEY_SLUG="$2"; shift 2 ;;
      --owner-stdin) KEY_OWNER_STDIN=1; shift ;;
      --json) shift ;;
      *) jl_die "unknown option for key ${KEY_ACTION}: $1" bad_input ;;
    esac
  done
  [[ -z "$KEY_SLUG" ]] || jl_need_slug "$KEY_SLUG"
  case "$KEY_ACTION" in
    create)
      [[ -n "$name" ]] || jl_die "key create needs --name" bad_input
      [[ "$access" == read || "$access" == write ]] || jl_die "key create needs --access read or write" bad_input
      [[ -z "$id" ]] || jl_die "unknown option for key create: --id" bad_input
      KEY_ARGS=(--name "$name" --access "$access") ;;
    revoke)
      [[ -n "$id" ]] || jl_die "key revoke needs --id" bad_input
      [[ -z "$name$access" ]] || jl_die "key revoke takes only --id and --slug" bad_input
      KEY_ARGS=(--id "$id") ;;
    list)
      [[ -n "$name" ]] || jl_die "key list needs --name" bad_input
      [[ -z "$id$access" ]] || jl_die "key list takes only --name and --slug" bad_input
      KEY_ARGS=(--name "$name") ;;
  esac
  if [[ -n "$KEY_OWNER_STDIN" ]]; then
    # Read with the builtin, before anything else can consume stdin. The login
    # then travels only through this shell's memory and a pipe to the helper:
    # no argv, no environment, no container env.
    IFS= read -r -d '' KEY_LOGIN || true
    [[ -n "${KEY_LOGIN//[[:space:]]/}" ]] \
      || jl_die "--owner-stdin needs {\"${login_field}\", \"password\"} on stdin; stdin is empty" bad_input
    KEY_ARGS+=(--owner-stdin)
  fi
}

# key_finish HELPER ACTION RC OUT [FLAG]: ends a key command from its helper's
# stdout OUT and exit status RC. On success OUT is "id<TAB>token" for create,
# "id<TAB>name" lines for list (with FLAG, a third 1/0 column that becomes a
# FLAG boolean) and empty for revoke; on failure one "CODE<TAB>message" line
# (anything else is command_failed, naming HELPER). The result goes to fd 3:
# in JSON mode one done line, else the token (create) or "id name" lines (list).
key_finish() {
  local helper="$1" action="$2" rc="$3" out="$4" flag="${5:-}" line code msg id token name extra
  local list="" sep="" member=""
  if [[ "$rc" != 0 ]]; then
    line="${out%%$'\n'*}"
    code=command_failed
    msg="${helper} ${action} failed (exit ${rc})"
    if [[ "$line" == *$'\t'* && "${line%%$'\t'*}" =~ ^[a-z_]+$ ]]; then
      code="${line%%$'\t'*}"
      msg="${line#*$'\t'}"
    fi
    jl_fail "$code" "" "$msg"
  fi
  case "$action" in
    create)
      IFS=$'\t' read -r id token <<< "$out"
      [[ -n "$id" && -n "$token" ]] || jl_fail command_failed "" "the key helper returned no token"
      if [[ "$JL_JSON" == 1 ]]; then
        jl_done "\"id\":$(jl_value "$id"),\"token\":$(jl_value "$token")"
      else
        printf '%s\n' "$token" >&3
      fi ;;
    revoke) jl_done "" ;;
    list)
      while IFS=$'\t' read -r id name extra; do
        [[ -n "$id" ]] || continue
        if [[ "$JL_JSON" == 1 ]]; then
          member=""
          [[ -z "$flag" ]] || member=",\"${flag}\":$([[ "$extra" == 1 ]] && echo true || echo false)"
          list="${list}${sep}{\"id\":$(jl_value "$id"),\"name\":$(jl_value "$name")${member}}"
          sep=,
        else
          printf '%s %s\n' "$id" "$name" >&3
        fi
      done <<< "$out"
      jl_done "\"keys\":[${list}]" ;;
  esac
}
