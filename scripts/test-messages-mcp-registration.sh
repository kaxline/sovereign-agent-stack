#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# Which Hermes profiles hermes-*-bootstrap gives the messages MCP, and which
# tools, through register_addon_mcp_servers reading addons/messages/addon.json:
# the read tools on default and browser, the triage batch on default only,
# never on api-server.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
export STACK_PYTHON=host
# The real addons/ dir: other add-ons add their own calls, so `got "$MSG"`
# keeps only the calls about the messages server.
registration_harness
trap 'rm -rf "$REG_TMP"' EXIT
bootstrap="${ROOT}/compose/hermes/bootstrap-api-profile.sh"
URL="http://messages-mcp:8000/mcp"
MSG='^(register|pin|drop):[^:]*:messages:|^set:[^:]*:mcp_servers[.]messages[.]|^drop:[^:]*::http://(messages-mcp|elsewhere):'

READ="messages_status messages_chats messages_search messages_conversation messages_get"

export MESSAGES_MCP_ENABLED=0
for profile in "" browser api-server; do
  run "$profile"; got "$MSG"
  expect_calls "disabled: ${profile:-default} should only drop entries" "drop:${profile:-default}::${URL}"
done

MESSAGES_MCP_ENABLED=1
run ""; got "$MSG"
expect_calls "default registers the read tools plus the triage batch, and pins only the read tools" \
  "register:default:messages:Messages (read-only):${URL}:60:30:${READ} messages_triage_batch" \
  "drop:default:messages:${URL}" \
  "pin:default:messages:${READ}"
run browser; got "$MSG"
expect_calls "browser registers the read tools only" \
  "register:browser:messages:Messages (read-only):${URL}:60:30:${READ}" \
  "drop:browser:messages:${URL}" \
  "pin:browser:messages:${READ}"
run api-server; got "$MSG"
expect_calls "api-server must drop, never register" "drop:api-server::${URL}"

# Flags are read the way the bootstrap reads them: true and yes count.
for on in true TRUE yes YES; do
  MESSAGES_MCP_ENABLED="$on"
  run browser; got "$MSG"
  case "$calls" in
    "register:browser:messages:"*) ;;
    *) fail "MESSAGES_MCP_ENABLED=${on} should register ($calls)" ;;
  esac
done

# MESSAGES_MCP_URL, MESSAGES_MCP_TIMEOUT and MESSAGES_MCP_CONNECT_TIMEOUT still override the manifest.
MESSAGES_MCP_ENABLED=1
export MESSAGES_MCP_URL="http://elsewhere:9000/mcp" MESSAGES_MCP_TIMEOUT=90 MESSAGES_MCP_CONNECT_TIMEOUT=45
run browser; got "$MSG"
expect_calls "MESSAGES_MCP_* overrides the manifest" \
  "register:browser:messages:Messages (read-only):http://elsewhere:9000/mcp:90:45:${READ}" \
  "drop:browser:messages:http://elsewhere:9000/mcp" \
  "pin:browser:messages:${READ}"
MESSAGES_MCP_ENABLED=0
run browser; got "$MSG"
expect_calls "MESSAGES_MCP_URL is the URL dropped" "drop:browser::http://elsewhere:9000/mcp"
unset MESSAGES_MCP_URL MESSAGES_MCP_TIMEOUT MESSAGES_MCP_CONNECT_TIMEOUT

# reconcile_stack_eager_tools re-pins the read tools under both names, never
# the triage batch.
MESSAGES_MCP_ENABLED=1
for profile in "" browser; do
  pins=" $(addon_mcp_pin_args "$profile") "
  for tool in $READ; do
    case "$pins" in
      *" ${tool} mcp__messages__${tool} "*) ;;
      *) fail "pin args for ${profile:-default} miss ${tool} ($pins)" ;;
    esac
  done
  case "$pins" in
    *messages_triage_batch*) fail "messages_triage_batch is never pinned (${profile:-default})" ;;
  esac
done
case "$(addon_mcp_pin_args api-server)" in
  *mcp__messages__*) fail "no messages pin args on api-server" ;;
esac
MESSAGES_MCP_ENABLED=0
case "$(addon_mcp_pin_args browser)" in
  *mcp__messages__*) fail "no messages pin args with the flag off" ;;
esac

# Personal data: no api-server, no cron, no sending.
manifest="${ROOT}/addons/messages/addon.json"
perms="$(python3 -c 'import json,sys; m=json.load(open(sys.argv[1])); p=m["permissions"]; print(p["reads"], p["sends"], p["cron"], sorted(m["mcp"]["profiles"].items()))' "$manifest")"
[ "$perms" = "['messages'] False False [('browser', 'ro'), ('default', 'rw')]" ] \
  || fail "messages reads messages, never sends, stays out of cron and off api-server ($perms)"

grep -q '"messages-mcp:8000"' "$bootstrap" || fail "the cron fence must cover messages-mcp"
grep -q '"cron_job": "messages-triage"' "$bootstrap" || fail "the webhook route must fire messages-triage"
# Not in a pipeline: a missing function must fail here, not pass the grep.
webhook_src="$(fn_source "$bootstrap" configure_messages_webhook)" || exit 1
if printf '%s\n' "$webhook_src" | grep -q 'PROMPT = .*{chat\|PROMPT = .*{senders'; then
  fail "the webhook prompt must not carry chat or sender names"
fi

printf 'OK messages MCP registration\n'
