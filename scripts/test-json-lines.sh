#!/usr/bin/env bash
# scripts/lib/json-lines.sh (the host script protocol), write_secret_value in
# scripts/lib/secret.sh and assert_json_lines in scripts/lib/testkit.sh.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# shellcheck source=lib/python.sh
. "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/json-lines.sh
. "${ROOT}/scripts/lib/json-lines.sh"
# shellcheck source=lib/secret.sh
. "${ROOT}/scripts/lib/secret.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

export STACK_PYTHON=host
export JL_JSON=1 JL_PREFIX=t
jl_init

eq() { [ "$2" = "$3" ] || fail "$1: want [$3], got [$2]"; }

# --- jl_value, jl_str --------------------------------------------------------
long="$(printf 'a%.0s' $(seq 600))"
eq "jl_value length" "$(jl_value "$long" | wc -c | tr -d ' ')" 602
eq "jl_str length" "$(jl_str "$long" | wc -c | tr -d ' ')" 502
eq "jl_value cleaning" "$(jl_value $'a\tb\x01"c\\')" '"a b\"c\\"'

# fd 3 is the stdout of the shell that ran jl_init, so each subshell below
# that redirects stdout runs jl_init itself.

# --- jl_exit_code ------------------------------------------------------------
for c in bad_input bad_slug exists not_found not_allowed use_addon_sh; do
  eq "exit code $c" "$(jl_exit_code "$c")" 2
done
eq "exit code missing_settings" "$(jl_exit_code missing_settings)" 3
for c in busy compose_failed; do eq "exit code $c" "$(jl_exit_code "$c")" 1; done
for c in command_failed login_refused local_off owner_mismatch stack_running; do
  eq "exit code $c" "$(jl_exit_code "$c")" 4
done

# --- jl_die ------------------------------------------------------------------
rc=0
( jl_init; jl_die boom ) > "$tmp/out" 2> "$tmp/err" || rc=$?
eq "jl_die exit" "$rc" 4
eq "jl_die out" "$(cat "$tmp/out")" '{"phase":"error","error":"command_failed","step":null,"message":"boom","logTail":[]}'
eq "jl_die err" "$(cat "$tmp/err")" '[t] ERROR: boom'
assert_json_lines "$tmp/out" error
( jl_init; JL_STEP=start jl_die boom ) > "$tmp/out" 2> /dev/null || true
case "$(cat "$tmp/out")" in *'"step":"start"'*) ;; *) fail "jl_die step: $(cat "$tmp/out")" ;; esac
rc=0
( jl_init; JL_JSON=0; jl_die boom ) > "$tmp/out" 2> "$tmp/err" || rc=$?
eq "jl_die plain exit" "$rc" 4
eq "jl_die plain out" "$(cat "$tmp/out")" ''
eq "jl_die plain err" "$(cat "$tmp/err")" '[t] ERROR: boom'
rc=0
( jl_init; jl_die nope bad_input ) > /dev/null 2>&1 || rc=$?
eq "jl_die code" "$rc" 2
rc=0
( jl_init; export JL_PREFIX=; jl_die boom ) > /dev/null 2> "$tmp/err" || rc=$?
eq "jl_fail no prefix" "$(cat "$tmp/err")" 'error: boom'

# --- jl_need_value -----------------------------------------------------------
rc=0
( jl_init; JL_JSON=1; jl_need_value --name ) > "$tmp/out" 2> /dev/null || rc=$?
eq "jl_need_value missing exit" "$rc" 2
case "$(cat "$tmp/out")" in
  *'"error":"bad_input"'*'--name needs a value'*) ;;
  *) fail "jl_need_value missing out: $(cat "$tmp/out")" ;;
esac
rc=0
( jl_init; jl_need_value --name Ada ) > /dev/null 2>&1 || rc=$?
eq "jl_need_value present" "$rc" 0

# --- jl_log ------------------------------------------------------------------
eq "jl_log" "$(jl_log hello 2>&1 > /dev/null)" '[t] hello'

# --- jl_read_input -----------------------------------------------------------
# The in_KEY variables are set by jl_read_input.
# shellcheck disable=SC2154
got="$(printf '{"a":"1","b":2}' | { jl_read_input a b; echo "$in_a|$in_b"; })"
eq "jl_read_input" "$got" '1|'
# shellcheck disable=SC2154
got="$(printf '{"a":"x y"}' | { jl_read_input a c; echo "$in_a|$in_c"; })"
eq "jl_read_input absent" "$got" 'x y|'
rc=0
printf '[]' | ( jl_init; jl_read_input a ) > "$tmp/out" 2> /dev/null || rc=$?
eq "jl_read_input bad exit" "$rc" 2
case "$(cat "$tmp/out")" in
  '{"phase":"error","error":"bad_input","step":null,"message":"stdin is not a JSON object"'*) ;;
  *) fail "jl_read_input bad out: $(cat "$tmp/out")" ;;
esac

# --- jl_norm_url -------------------------------------------------------------
eq "norm /mcp//" "$(jl_norm_url https://h/mcp//)" 'https://h'
eq "norm suffix" "$(jl_norm_url https://h/api/v2/mcp/ /api/v2/mcp)" 'https://h'
eq "norm plain" "$(jl_norm_url https://h/x)" 'https://h/x'

# --- write_secret_value ------------------------------------------------------
write_secret_value "$tmp/s/k" v
eq "secret content" "$(od -An -c "$tmp/s/k" | tr -d ' ')" 'v'
mode="$(stat -c %a "$tmp/s/k" 2> /dev/null || stat -f %Lp "$tmp/s/k")"
eq "secret mode" "$mode" 600
eq "secret leftovers" "$(ls -A "$tmp/s")" 'k'
write_secret_value "$tmp/s/k" w
eq "secret replaced" "$(cat "$tmp/s/k")" 'w'
write_secret_file "$tmp/s/r" die bare
eq "random length" "$(wc -c < "$tmp/s/r" | tr -d ' ')" 64

# --- assert_json_lines -------------------------------------------------------
printf '%s\n' '{"phase":"setup","step":"a","status":"running"}' '{"phase":"done"}' > "$tmp/good"
assert_json_lines "$tmp/good"
assert_json_lines "$tmp/good" "done"
bad() {
  ( assert_json_lines "$@" ) > /dev/null 2>&1 && fail "assert_json_lines accepted $*"
  return 0
}
printf '%s\n' 'oops' '{"phase":"done"}' > "$tmp/b1"
printf '%s\n' '{"step":"a"}' '{"phase":"done"}' > "$tmp/b2"
printf '%s\n' '{"phase":"done"}' '{"phase":"setup","step":"a","status":"done"}' > "$tmp/b3"
printf '%s\n' '{"phase":"error"}' '{"phase":"error"}' > "$tmp/b4"
bad "$tmp/b1"
bad "$tmp/b2"
bad "$tmp/b3"
bad "$tmp/b4"
bad "$tmp/good" error

echo "ok"
