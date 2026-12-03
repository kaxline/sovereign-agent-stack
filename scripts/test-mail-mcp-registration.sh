#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# Which Hermes profiles hermes-*-bootstrap gives the mail MCP, and which tools,
# through register_addon_mcp_servers reading addons/email-local/addon.json: the
# mail key with the four read tools, all pinned, on default and browser, never
# on api-server.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
export STACK_PYTHON=host
# The real addons/ dir: other add-ons add their own calls, so `got "$MAIL"`
# keeps only the calls about the mail server.
registration_harness
trap 'rm -rf "$REG_TMP"' EXIT
URL="http://mail-mcp:8000/mcp"
MAIL='^(register|pin|drop):[^:]*:mail:|^set:[^:]*:mcp_servers[.]mail[.]|^drop:[^:]*::http://(mail-mcp|elsewhere):'

TOOLS="mail_status mail_search mail_get mail_thread"

export MAIL_MCP_ENABLED=0 MAIL_DRAFTS_ENABLED=0
run ""; got "$MAIL"
expect_calls "disabled: default should only drop entries" "drop:default::${URL}"

MAIL_MCP_ENABLED=1
for profile in "" browser; do
  run "$profile"; got "$MAIL"
  p="${profile:-default}"
  expect_calls "${p} should register the four read tools and pin them" \
    "register:${p}:mail:Mail (read-only):${URL}:60:30:${TOOLS}" \
    "drop:${p}:mail:${URL}" \
    "pin:${p}:mail:${TOOLS}"
done

run api-server; got "$MAIL"
expect_calls "api-server must drop, never register" "drop:api-server::${URL}"

# Flags are read the way the bootstrap reads them: true and yes count.
for on in true TRUE yes YES; do
  MAIL_MCP_ENABLED="$on"
  run browser; got "$MAIL"
  case "$calls" in
    "register:browser:mail:"*) ;;
    *) fail "MAIL_MCP_ENABLED=${on} should register ($calls)" ;;
  esac
done

# MAIL_MCP_URL, MAIL_MCP_TIMEOUT and MAIL_MCP_CONNECT_TIMEOUT still override the manifest.
MAIL_MCP_ENABLED=1
export MAIL_MCP_URL="http://elsewhere:9000/mcp" MAIL_MCP_TIMEOUT=90 MAIL_MCP_CONNECT_TIMEOUT=45
run browser; got "$MAIL"
expect_calls "MAIL_MCP_* overrides the manifest" \
  "register:browser:mail:Mail (read-only):http://elsewhere:9000/mcp:90:45:${TOOLS}" \
  "drop:browser:mail:http://elsewhere:9000/mcp" \
  "pin:browser:mail:${TOOLS}"
MAIL_MCP_ENABLED=0
run browser; got "$MAIL"
expect_calls "MAIL_MCP_URL is the URL dropped" "drop:browser::http://elsewhere:9000/mcp"
unset MAIL_MCP_URL MAIL_MCP_TIMEOUT MAIL_MCP_CONNECT_TIMEOUT

# reconcile_stack_eager_tools re-pins the same tools under both names.
MAIL_MCP_ENABLED=1
pins=" $(addon_mcp_pin_args browser) "
for tool in $TOOLS; do
  case "$pins" in
    *" ${tool} mcp__mail__${tool} "*) ;;
    *) fail "pin args for browser miss ${tool} ($pins)" ;;
  esac
done
case "$(addon_mcp_pin_args api-server)" in
  *mcp__mail__*) fail "no mail pin args on api-server" ;;
esac
MAIL_MCP_ENABLED=0
case "$(addon_mcp_pin_args browser)" in
  *mcp__mail__*) fail "no mail pin args with the flag off" ;;
esac

# Only the four read tools, none of them a write tool.
manifest="${ROOT}/addons/email-local/addon.json"
tools="$(python3 -c 'import json,sys; m=json.load(open(sys.argv[1])); e=[x for x in m["mcp"] if x["name"]=="mail"][0]; print(" ".join(e["tools"]), "|", " ".join(e["writeTools"]))' "$manifest")"
[ "$tools" = "${TOOLS} | " ] || fail "mail tools and writeTools ($tools)"

printf 'OK mail MCP registration\n'
