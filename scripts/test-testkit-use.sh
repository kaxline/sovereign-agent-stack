#!/bin/sh
# Shell tests use scripts/lib/testkit.sh's ok, bad and mode_of instead of
# defining their own. A test that needs its own copy goes in the baseline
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
scripts/test-addon-cli.sh bad
scripts/test-addon-cli.sh ok
scripts/test-addon-dirs.sh mode_of
scripts/test-addon-gateway.sh bad
scripts/test-addon-gateway.sh ok
scripts/test-bitwarden-connect.sh bad
scripts/test-bitwarden-connect.sh mode_of
scripts/test-bitwarden-connect.sh ok
scripts/test-bitwarden-enable-dirs.sh bad
scripts/test-bitwarden-enable-dirs.sh mode_of
scripts/test-bitwarden-enable-dirs.sh ok
scripts/test-crm-sh.sh mode_of
scripts/test-local-files.sh bad
scripts/test-no-host-python.sh bad
scripts/test-secret-sh.sh mode_of
scripts/test-seed-data-root.sh bad
scripts/test-todo-connect.sh mode_of
scripts/test-todo-doctor.sh ok
scripts/test-twenty-addon-cli.sh bad
scripts/test-twenty-addon-cli.sh mode_of
scripts/test-twenty-addon-cli.sh ok
scripts/test-vault-sh.sh mode_of
scripts/test-vikunja-proxy-map.sh ok
scripts/test-web-browser-secrets.sh mode_of
'
# test-testkit.sh and test-json-lines.sh test the kits themselves, so their
# bad can't come from testkit.sh. test-todo-keys.sh's ok is an assertion on
# the key command's exit, not a reporter. The rest are left for the sweep in
# AS-0312.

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

finish "OK tests use testkit's ok/bad/mode_of"
