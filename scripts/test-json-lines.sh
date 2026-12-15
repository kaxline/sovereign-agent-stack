#!/usr/bin/env bash
# scripts/lib/json-lines.sh (the host script protocol), write_secret_value in
# scripts/lib/secret.sh and assert_json_lines in scripts/lib/testkit.sh.
# The EXIT trap tests pass script text with unexpanded variables in single quotes.
# shellcheck disable=SC2016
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
# shellcheck source=lib/env.sh
. "${ROOT}/scripts/lib/env.sh"

tmp="$(mktemp -d)"

export STACK_PYTHON=host
export JL_JSON=1 JL_PREFIX=t
jl_init
# After jl_init, whose EXIT trap this replaces: a failing check prints no
# error line.
trap 'rm -rf "$tmp"' EXIT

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

# --- jl_scan_json, jl_reject_json --------------------------------------------
eq "scan finds --json" "$(JL_JSON=0; jl_scan_json status --slug a --json; echo "$JL_JSON")" 1
eq "scan without --json" "$(JL_JSON=0; jl_scan_json status --slug --jsonx; echo "$JL_JSON")" 0
eq "scan no args" "$(JL_JSON=0; jl_scan_json; echo "$JL_JSON")" 0
rc=0
( jl_init; jl_reject_json x.sh open open ensure ) > "$tmp/out" 2> /dev/null || rc=$?
eq "reject exit" "$rc" 2
eq "reject out" "$(cat "$tmp/out")" '{"phase":"error","error":"bad_input","step":null,"message":"open does not take --json; run x.sh --help","logTail":[]}'
rc=0
( jl_init; jl_reject_json x.sh status open ensure ) > "$tmp/out" 2>&1 || rc=$?
eq "reject other command" "$rc|$(cat "$tmp/out")" '0|'
rc=0
( jl_init; JL_JSON=0; jl_reject_json x.sh open open ensure ) > "$tmp/out" 2>&1 || rc=$?
eq "reject without --json" "$rc|$(cat "$tmp/out")" '0|'

# --- jl_need_slug ------------------------------------------------------------
rule='must be a lowercase letter followed by at most 30 of a-z, 0-9 and -'
for s in a a-1 "a$(printf 'b%.0s' $(seq 30))"; do
  rc=0
  ( jl_init; jl_need_slug "$s" ) > "$tmp/out" 2>&1 || rc=$?
  eq "slug $s" "$rc|$(cat "$tmp/out")" '0|'
done
for s in 9abc Bad_1 "a$(printf 'b%.0s' $(seq 31))" $'a\nb'; do
  rc=0
  ( jl_init; jl_need_slug "$s" ) > "$tmp/out" 2> /dev/null || rc=$?
  eq "bad slug $s exit" "$rc" 2
  case "$(cat "$tmp/out")" in
    *'"error":"bad_slug"'*"$rule"*) ;;
    *) fail "bad slug $s: $(cat "$tmp/out")" ;;
  esac
done
( jl_init; jl_need_slug 9abc ) > "$tmp/out" 2> /dev/null || true
eq "bad slug line" "$(cat "$tmp/out")" "{\"phase\":\"error\",\"error\":\"bad_slug\",\"step\":null,\"message\":\"slug '9abc' ${rule}\",\"logTail\":[]}"
( jl_init; jl_need_slug "" ) > "$tmp/out" 2> /dev/null || true
case "$(cat "$tmp/out")" in *"\"message\":\"--slug ${rule}\""*) ;; *) fail "empty slug: $(cat "$tmp/out")" ;; esac
( jl_init; JL_STEP=start jl_need_slug 9abc ) > "$tmp/out" 2> /dev/null || true
case "$(cat "$tmp/out")" in *'"step":"start"'*) ;; *) fail "jl_need_slug step: $(cat "$tmp/out")" ;; esac

# --- jl_escape, jl_escape_exact ----------------------------------------------
eq "escape" "$(jl_escape 'a"b\c')" 'a\"b\\c'
eq "escape keeps control" "$(jl_escape $'a\tb\x01c')" $'a\tb\x01c'
eq "escape_exact" "$(jl_escape_exact $'a"\\\t\n\r\x01\x1fz')" 'a\"\\\t\n\r\u0001\u001fz'
eq "escape_exact trailing newline" "$(jl_escape_exact $'pw\n')" 'pw\n'
eq "escape_exact plain" "$(jl_escape_exact 'héllo wörld')" 'héllo wörld'
for v in $'p"w\\\t\nx\x02' 'plain' $'\x7f\x1b[0m'; do
  # shellcheck disable=SC2016
  printf '"%s"' "$(jl_escape_exact "$v")" | python3 -I -c 'import json,sys; v=json.load(sys.stdin); sys.exit(0 if v == sys.argv[1] else 1)' "$v" \
    || fail "jl_escape_exact round trip: $(printf '%q' "$v")"
done

# --- EXIT trap: one done or error line per JSON run ---------------------------
# run_script BODY [ARGS...]: BODY as a host script that sources the lib under
# set -euo pipefail, run with ARGS; sets rc, and fills $tmp/out and $tmp/err.
cat > "$tmp/head.sh" << HEAD
set -euo pipefail
. "${ROOT}/scripts/lib/env.sh"
. "${ROOT}/scripts/lib/json-lines.sh"
JL_JSON=0 JL_PREFIX=s
jl_init
jl_scan_json "\$@"
WORK="\$(mktemp -d "${tmp}/work.XXXXXX")"
jl_on_exit 'rm -rf "\$WORK"'
jl_on_exit 'echo cleanup-ran >&2'
HEAD
mkdir -p "$tmp/td"
run_script() {
  { cat "$tmp/head.sh"; printf '%s\n' "$1"; } > "$tmp/s.sh"
  shift
  rc=0
  TMPDIR="$tmp/td" bash "$tmp/s.sh" "$@" > "$tmp/out" 2> "$tmp/err" || rc=$?
}
lines() { wc -l < "$tmp/out" | tr -d ' '; }
no_leftovers() {
  [ -z "$(ls "$tmp/td")" ] || fail "$1: marker left in TMPDIR: $(ls "$tmp/td")"
  [ -z "$(find "$tmp" -maxdepth 1 -name 'work.*')" ] || fail "$1: jl_on_exit cleanup didn't remove WORK"
  grep -q cleanup-ran "$tmp/err" || fail "$1: second jl_on_exit command didn't run"
}

# An unwrapped command that fails under set -e.
run_script 'JL_STEP=prep; mkdir "$WORK/a/b"; jl_done ""' --json
eq "unwrapped failure exit" "$rc" 1
eq "unwrapped failure lines" "$(lines)" 1
eq "unwrapped failure line" "$(cat "$tmp/out")" \
  '{"phase":"error","error":"command_failed","step":"prep","message":"failed with status 1: mkdir \"$WORK/a/b\"","logTail":[]}'
assert_json_lines "$tmp/out" error
grep -q '^\[s\] ERROR: failed with status 1: mkdir' "$tmp/err" || fail "unwrapped failure stderr: $(cat "$tmp/err")"
no_leftovers "unwrapped failure"

# Without --json: no line, same status.
run_script 'mkdir "$WORK/a/b"'
eq "plain failure exit" "$rc" 1
eq "plain failure out" "$(cat "$tmp/out")" ''
no_leftovers "plain failure"

# jl_die prints the only line.
run_script 'jl_die boom bad_input' --json
eq "jl_die exit" "$rc" 2
eq "jl_die lines" "$(lines)" 1
assert_json_lines "$tmp/out" error
no_leftovers "jl_die"

# jl_fail in $(...): the subshell printed the line, then the script fails.
run_script 'x="$(jl_fail not_found "" gone)"; echo "$x"' --json
eq "subshell jl_fail exit" "$rc" 2
eq "subshell jl_fail lines" "$(lines)" 1
case "$(cat "$tmp/out")" in *'"error":"not_found"'*) ;; *) fail "subshell jl_fail line: $(cat "$tmp/out")" ;; esac
no_leftovers "subshell jl_fail"

# A done line followed by a failure adds no error line.
run_script 'jl_done ""; false' --json
eq "done then fail exit" "$rc" 1
eq "done then fail out" "$(cat "$tmp/out")" '{"phase":"done"}'
no_leftovers "done then fail"

# Success: setup and done lines only, status 0.
run_script 'jl_setup s running; jl_done "\"a\":1"' --json
eq "success exit" "$rc" 0
eq "success lines" "$(lines)" 2
assert_json_lines "$tmp/out" "done"
no_leftovers "success"

# A plain exit with a status and no line.
run_script 'exit 3' --json
eq "exit 3 status" "$rc" 3
case "$(cat "$tmp/out")" in *'"message":"exited with status 3"'*) ;; *) fail "exit 3 line: $(cat "$tmp/out")" ;; esac

# A failing cleanup doesn't stop the others or change the status.
run_script 'jl_on_exit false; jl_on_exit "exit 7"; jl_on_exit "echo last-ran >&2"; jl_done ""' --json
eq "failing cleanup exit" "$rc" 0
grep -q last-ran "$tmp/err" || fail "a cleanup after a failing one didn't run"

# --- jl_get, jl_line_get -----------------------------------------------------
eq "line compact" "$(jl_line_get '{"a":"x","b":"y"}' b)" y
eq "line spaces" "$(jl_line_get '{ "a" :	"x" , "b"  :  "y" }' b)" y
# A literal backslash ends the expected value, not an escaped quote.
# shellcheck disable=SC1003
eq "line escaped quote" "$(jl_line_get '{"a":"say \"hi\" \\","b":1}' a)" 'say \"hi\" \\'
eq "line quote in value" "$(jl_line_get '{"m":"\"b\":\"no\"","b":"yes"}' b)" yes
eq "line missing" "$(jl_line_get '{"a":"x"}' b)" ''
eq "line substring key" "$(jl_line_get '{"slug_old":"no","old":"no2","slug":"yes"}' slug)" yes
eq "line longer key" "$(jl_line_get '{"slug":"no"}' slu)" ''
eq "line number" "$(jl_line_get '{"n":12,"m":-3.5e2}' m)" -3.5e2
eq "line bool" "$(jl_line_get '{"local":true}' local)" true
eq "line null" "$(jl_line_get '{"x":null}' x)" null
eq "line empty string" "$(jl_line_get '{"e":"","f":"g"}' f)" g
eq "line nested key ignored" "$(jl_line_get '{"o":{"a":"in"},"a":"out"}' a)" out
eq "line nested only" "$(jl_line_get '{"o":{"a":"in"}}' a)" ''
eq "line object" "$(jl_line_get '{"o":{"a":"}","b":[1]},"z":0}' o)" '{"a":"}","b":[1]}'
eq "line array" "$(jl_line_get '{"l":[1,"]",{"x":2}]}' l)" '[1,"]",{"x":2}]'
eq "line repeated key" "$(jl_line_get '{"a":"first","a":"second"}' a)" first
eq "line not an object" "$(jl_line_get '["a","b"]' a)" ''
eq "line not JSON" "$(jl_line_get 'a: b' a)" ''
eq "line truncated" "$(jl_line_get '{"a":"x' a)" ''
printf '{\n  "id": "org.example.todo",\n  "builtin": {\n    "flag": "A_ENABLED",\n    "id": "inner"\n  },\n  "name": "x\\"y",\n  "n": 3\n}\n' > "$tmp/j.json"
eq "file string" "$(jl_get "$tmp/j.json" id)" org.example.todo
eq "file escaped quote" "$(jl_get "$tmp/j.json" name)" 'x\"y'
eq "file number" "$(jl_get "$tmp/j.json" n)" 3
eq "file nested" "$(jl_line_get "$(jl_get "$tmp/j.json" builtin)" flag)" A_ENABLED
eq "file missing key" "$(jl_get "$tmp/j.json" flag)" ''
eq "file missing" "$(jl_get "$tmp/nope.json" id)" ''
printf '{"a":\r\n  "crlf"\r\n}\r\n' > "$tmp/crlf.json"
eq "file crlf" "$(jl_get "$tmp/crlf.json" a)" crlf
eq "line --json string" "$(jl_line_get --json '{"t":"true","e":""}' t)" '"true"'
eq "line --json empty" "$(jl_line_get --json '{"t":"true","e":""}' e)" '""'
eq "line --json bool" "$(jl_line_get --json '{"t":true}' t)" true
eq "file --json" "$(jl_get --json "$tmp/j.json" name)" '"x\"y"'
rc=0
jl_line_get '{"a b":1}' 'a b' 2> /dev/null || rc=$?
eq "bad key" "$rc" 2

# --- no JSON read with sed ---------------------------------------------------
# Shell scripts read JSON with jl_get/jl_line_get. install.sh parses its own
# log lines and can't source libs, so its three reads stay.
json_sed_re='sed [^|]*("[A-Za-z_]*"|\\"[A-Za-z_]*\\"|\\"\$\{?[0-9A-Za-z_]+\}?\\"|"'"'"'"\$[0-9A-Za-z_{}]+"'"'"'")(\[\[:space:\]\]\*| ?\*)?:'
json_sed_allowed='"needs_user":|"notices":|"phase":"done","path":'
hits="$(cd "$ROOT" && git grep -nE "$json_sed_re" -- '*.sh' ':!scripts/test-*' | grep -vE "^scripts/install\.sh:[0-9]+:.*(${json_sed_allowed})" || true)"
if [[ -n "$hits" ]]; then
  printf '%s\n' "$hits" | while IFS=: read -r f l _; do
    printf '%s:%s: read JSON with jl_get/jl_line_get (scripts/lib/json-lines.sh) instead of sed\n' "$f" "$l" >&2
  done
  fail "JSON read with sed"
fi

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
