#!/bin/sh
# Shell tests use scripts/lib/testkit.sh's ok, bad and mode_of instead of
# defining their own. Python tests and image drivers likewise import fail,
# expect, free_port and fn_source from scripts/lib/testkit.py (see the second
# check below). A test that needs its own copy goes in the baseline
# below with the reason; the baseline only shrinks, and an entry whose file no
# longer defines the function fails until it is removed.
#
#   sh scripts/test-testkit-use.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

# FILE NAME, one per line.
BASELINE='
scripts/test-testkit.sh bad
scripts/test-json-lines.sh bad
scripts/test-todo-keys.sh ok
'
# test-testkit.sh and test-json-lines.sh test the kits themselves, so their
# bad can't come from testkit.sh. test-todo-keys.sh's ok is an assertion on
# the key command's exit, not a reporter.

found="$(git -C "$ROOT" grep -nE '^(ok|bad|mode_of)\(\) *\{' -- 'scripts/test-*.sh' \
  | sed -E 's/^([^:]+):[0-9]+:([a-z_]+)\(.*/\1 \2/' | sort -u)" || found=""

for entry in $(printf '%s\n' "$found" | tr ' ' '|'); do
  file="${entry%|*}"
  name="${entry#*|}"
  case "$BASELINE" in
    *"
${file} ${name}
"*) ;;
    *) bad "${file} defines its own ${name}(); source scripts/lib/testkit.sh and use its ok/bad/mode_of" ;;
  esac
done

for entry in $(printf '%s\n' "$BASELINE" | tr ' ' '|'); do
  case "
${found}
" in
    *"
${entry%|*} ${entry#*|}
"*) ;;
    *) bad "baseline entry ${entry%|*} ${entry#*|} no longer matches; remove it from the baseline in $0" ;;
  esac
done

# Python tests: a def of fail, expect or free_port, or a re.search that cuts a
# shell function out of a script, is a pasted copy of testkit.py. PY_BASELINE
# lists FILE COUNT for the files that still have copies; a count may only go
# down, and an entry that is higher than the file's count fails until lowered.
#   scripts/test-bitwarden-broker.py, test-bitwarden-signer.py: another branch
#   (test/bitwarden-collect-parity) is splitting them; convert after it lands.
PY_BASELINE='
imessage/tests/test-messages-app.py 2
imessage/tests/test-messages-index.py 2
imessage/tests/test-messages-mcp-container.py 2
imessage/tests/test-messages-mcp.py 2
imessage/tests/test-messages-watch.py 2
imessage/tests/test-synthetic-messages.py 2
scripts/test-bitwarden-broker.py 2
scripts/test-bitwarden-fill.py 1
scripts/test-bitwarden-signer.py 2
scripts/test-caldav-foreign-entries.py 2
scripts/test-cron-fence-module.py 3
scripts/test-email-e2e.py 2
scripts/test-instance-reconcile.py 3
scripts/test-llm-proxy.py 1
scripts/test-mcp-connect-timeout.py 3
scripts/test-messages-webhook-config.py 2
scripts/test-profile-config.py 2
scripts/test-triage-cron-monitor.py 1
scripts/test-vault-export-login.py 1
scripts/test-web-browser-gateway.py 1
'
PY_MSG="import fail/expect/free_port/fn_source from testkit (drivers: /stack-lib via hermes_image.run_driver)"

py_found="$(git -C "$ROOT" grep -cE -e '^def (fail|expect|free_port)\(' \
  -e 're\.search\(r.*\\\(\\\) \\?\{' -- 'scripts/test-*.py' 'imessage/tests/*.py' \
  | sed -E 's/:([0-9]+)$/ \1/' | sort)" || py_found=""

printf '%s\n' "$py_found" | while read -r file count; do
  [ -n "$file" ] || continue
  allowed="$(printf '%s\n' "$PY_BASELINE" | awk -v f="$file" '$1 == f { print $2 }')"
  if [ "$count" -gt "${allowed:-0}" ]; then
    echo "${file} has ${count} pasted testkit helper(s), baseline ${allowed:-0}: ${PY_MSG}"
  fi
done > "${TMPDIR:-/tmp}/testkit-use.$$"
while read -r line; do bad "$line"; done < "${TMPDIR:-/tmp}/testkit-use.$$"
rm -f "${TMPDIR:-/tmp}/testkit-use.$$"

printf '%s\n' "$PY_BASELINE" | while read -r file count; do
  [ -n "$file" ] || continue
  actual="$(printf '%s\n' "$py_found" | awk -v f="$file" '$1 == f { print $2 }')"
  if [ "${actual:-0}" -lt "$count" ]; then
    echo "baseline entry ${file} ${count} is now ${actual:-0}; lower it in $0"
  fi
done > "${TMPDIR:-/tmp}/testkit-use.$$"
while read -r line; do bad "$line"; done < "${TMPDIR:-/tmp}/testkit-use.$$"
rm -f "${TMPDIR:-/tmp}/testkit-use.$$"

finish "OK tests use testkit's helpers"
