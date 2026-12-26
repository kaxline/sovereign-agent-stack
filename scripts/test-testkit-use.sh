#!/bin/sh
# Tests use the helpers in scripts/lib/testkit.sh and testkit.py instead of
# defining their own: the reporters and mode_of, the stubs of the bootstrap's
# registration writers (registration_harness), and in Python tests and image
# drivers fail, expect, free_port and fn_source. A shell test that needs its
# own copy goes in the check's baseline with the reason; a baseline only
# shrinks, and an entry whose file no longer defines the function fails until
# it is removed.
#
#   sh scripts/test-testkit-use.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

# check_copies NAMES BASELINE ADVICE: the shell tests that define a function
# in NAMES (an ERE alternation) are exactly BASELINE's `FILE NAME` lines.
check_copies() {
  found="$(git -C "$ROOT" grep -nE "^($1)\\(\\) *\\{" -- 'scripts/test-*.sh' \
    | sed -E 's/^([^:]+):[0-9]+:([a-z_]+)\(.*/\1 \2/' | sort -u)" || found=""

  for entry in $(printf '%s\n' "$found" | tr ' ' '|'); do
    case "$2" in
      *"
${entry%|*} ${entry#*|}
"*) ;;
      *) bad "${entry%|*} defines its own ${entry#*|}(); $3" ;;
    esac
  done

  for entry in $(printf '%s\n' "$2" | tr ' ' '|'); do
    case "
${found}
" in
      *"
${entry%|*} ${entry#*|}
"*) ;;
      *) bad "baseline entry ${entry%|*} ${entry#*|} no longer matches; remove it from the baseline in $0" ;;
    esac
  done
}

# test-testkit.sh and test-json-lines.sh test the kits themselves, so their
# bad can't come from testkit.sh. test-todo-keys.sh's ok is an assertion on
# the key command's exit, not a reporter.
check_copies 'ok|bad|mode_of' '
scripts/test-testkit.sh bad
scripts/test-json-lines.sh bad
scripts/test-todo-keys.sh ok
' "source scripts/lib/testkit.sh and use its ok/bad/mode_of"

# test-addon-clone-tools.sh stubs the writers inside the Hermes image, where
# testkit.sh isn't mounted, and runs the real YAML writers. test-twenty-secrets.sh
# logs every argument to one file and searches it for a leaked key, with the
# real upsert_env.
check_copies 'register_mcp_server|write_bearer_mcp_entry|write_headers_mcp_entry|pin_mcp_tools|set_mcp_trust|reconcile_addon_instance_servers|remove_env_key|upsert_env|write_mcp_search_keywords|hermes_config_set|drop_mcp_entries_for_url' '
scripts/test-addon-clone-tools.sh hermes_config_set
scripts/test-addon-clone-tools.sh pin_mcp_tools
scripts/test-addon-clone-tools.sh remove_env_key
scripts/test-addon-clone-tools.sh set_mcp_trust
scripts/test-addon-clone-tools.sh upsert_env
scripts/test-twenty-secrets.sh pin_mcp_tools
scripts/test-twenty-secrets.sh reconcile_addon_instance_servers
scripts/test-twenty-secrets.sh set_mcp_trust
scripts/test-twenty-secrets.sh write_bearer_mcp_entry
scripts/test-twenty-secrets.sh write_mcp_search_keywords
' "use registration_harness from scripts/lib/testkit.sh, which stubs and records the bootstrap's writers"

# A sed or awk range from `NAME() {` to `}` cuts a function out of a script,
# which fn_source and load_fns do, failing when the function is missing.
cuts="$(git -C "$ROOT" grep -nE '\(\\*\) *\\*\{.*\^\\*\}' -- 'scripts/test-*.sh')" || cuts=""
if [ -n "$cuts" ]; then
  bad "functions cut out by hand, use fn_source or load_fns from scripts/lib/testkit.sh:
${cuts}"
fi

# A fake stack root is built with testkit_stack, which follows what a script
# sources: a hand-picked list of scripts/lib files breaks when a lib starts
# sourcing another. Copying a whole scripts/ or addons/ folder is fine.
lists="$(git -C "$ROOT" grep -nE -e '^ *cp .*scripts/lib(["/ ]|$)' -e '^ +"scripts/lib/[a-z_-]+\.sh",$' \
  -e 'shutil\.copy.*"lib"' -- 'scripts/test-*.sh' 'scripts/test-*.py')" || lists=""
if [ -n "$lists" ]; then
  bad "scripts/lib files copied by hand, use testkit_stack from scripts/lib/testkit.sh or testkit.py:
${lists}"
fi

# Python tests: a def of fail, expect or free_port, or a re.search that cuts a
# shell function out of a script, is a pasted copy of testkit.py.
PY_MSG="import fail/expect/free_port/fn_source from testkit (drivers: /stack-lib via the image driver runner)"

py_found="$(git -C "$ROOT" grep -nE -e '^def (fail|expect|free_port)\(' \
  -e 're\.search\(r.*\\\(\\\) \\?\{' -- 'scripts/test-*.py' 'imessage/tests/*.py')" || py_found=""

if [ -n "$py_found" ]; then
  bad "pasted testkit helpers, ${PY_MSG}:
${py_found}"
fi

finish "OK tests use testkit's helpers"
