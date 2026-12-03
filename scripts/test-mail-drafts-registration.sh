#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# Which Hermes profiles hermes-*-bootstrap gives the mail drafts MCP, and which
# tools, through register_addon_mcp_servers reading addons/email-local/addon.json,
# whose drafts entry has when: {gate: MAIL_DRAFTS_ENABLED}: the two draft tools,
# both pinned, on default and browser, never on api-server.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
export STACK_PYTHON=host
# The real addons/ dir: other add-ons add their own calls, so `got "$DRAFTS"`
# keeps only the calls about the drafts server, and `got "$MAIL_AND_DRAFTS"`
# adds the mail server's.
registration_harness
trap 'rm -rf "$REG_TMP"' EXIT
URL="http://mail-drafts-mcp:8000/mcp"
MAIL_URL="http://mail-mcp:8000/mcp"
DRAFTS='^(register|pin|drop):[^:]*:drafts:|^set:[^:]*:mcp_servers[.]drafts[.]|^drop:[^:]*::http://(mail-drafts-mcp|elsewhere):'
MAIL_AND_DRAFTS='^(register|pin|drop):[^:]*:(mail|drafts):|^set:[^:]*:mcp_servers[.](mail|drafts)[.]|^drop:[^:]*::http://(mail-mcp|mail-drafts-mcp|elsewhere):'

TOOLS="mail_draft_create mail_draft_status"

export MAIL_MCP_ENABLED=0 MAIL_DRAFTS_ENABLED=0
run ""; got "$DRAFTS"
expect_calls "disabled: default should only drop entries" "drop:default::${URL}"

MAIL_DRAFTS_ENABLED=1
for profile in "" browser; do
  run "$profile"; got "$DRAFTS"
  p="${profile:-default}"
  expect_calls "${p} should register the two draft tools and pin them" \
    "register:${p}:drafts:Mail drafts (no sending):${URL}:60:30:${TOOLS}" \
    "drop:${p}:drafts:${URL}" \
    "pin:${p}:drafts:${TOOLS}"
done

run api-server; got "$DRAFTS"
expect_calls "api-server must drop, never register" "drop:api-server::${URL}"

# The drafts gate stands on its own: drafts on and mail off registers drafts
# and drops mail, on both interactive profiles.
MAIL_MCP_ENABLED=0 MAIL_DRAFTS_ENABLED=1
for profile in "" browser; do
  run "$profile"; got "$MAIL_AND_DRAFTS"
  p="${profile:-default}"
  expect_calls "${p}: drafts on, mail off registers drafts and drops mail" \
    "drop:${p}::${MAIL_URL}" \
    "register:${p}:drafts:Mail drafts (no sending):${URL}:60:30:${TOOLS}" \
    "drop:${p}:drafts:${URL}" \
    "pin:${p}:drafts:${TOOLS}"
done

# MAIL_DRAFTS_MCP_URL and its timeouts still override the manifest.
export MAIL_DRAFTS_MCP_URL="http://elsewhere:9000/mcp" MAIL_DRAFTS_MCP_TIMEOUT=90 MAIL_DRAFTS_MCP_CONNECT_TIMEOUT=45
run browser; got "$DRAFTS"
expect_calls "MAIL_DRAFTS_MCP_* overrides the manifest" \
  "register:browser:drafts:Mail drafts (no sending):http://elsewhere:9000/mcp:90:45:${TOOLS}" \
  "drop:browser:drafts:http://elsewhere:9000/mcp" \
  "pin:browser:drafts:${TOOLS}"
unset MAIL_DRAFTS_MCP_URL MAIL_DRAFTS_MCP_TIMEOUT MAIL_DRAFTS_MCP_CONNECT_TIMEOUT

# reconcile_stack_eager_tools re-pins the same tools under both names.
pins=" $(addon_mcp_pin_args browser) "
for tool in $TOOLS; do
  case "$pins" in
    *" ${tool} mcp__drafts__${tool} "*) ;;
    *) fail "pin args for browser miss ${tool} ($pins)" ;;
  esac
done
case "$(addon_mcp_pin_args api-server)" in
  *mcp__drafts__*) fail "no drafts pin args on api-server" ;;
esac
MAIL_DRAFTS_ENABLED=0
case "$(addon_mcp_pin_args browser)" in
  *mcp__drafts__*) fail "no drafts pin args with the gate off" ;;
esac

# Only the two draft tools; creating a draft is the one write.
manifest="${ROOT}/addons/email-local/addon.json"
tools="$(python3 -c 'import json,sys; m=json.load(open(sys.argv[1])); e=[x for x in m["mcp"] if x["name"]=="drafts"][0]; print(" ".join(e["tools"]), "|", " ".join(e["writeTools"]))' "$manifest")"
[ "$tools" = "${TOOLS} | mail_draft_create" ] || fail "drafts tools and writeTools ($tools)"

printf 'OK mail drafts MCP registration\n'
