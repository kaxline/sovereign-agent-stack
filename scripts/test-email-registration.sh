#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# Which Hermes profiles hermes-*-bootstrap gives the IMAP email add-on's two
# MCP servers (addons/email/addon.json), and which tools. EMAIL_ENABLED
# registers `email`; the EMAIL_DRAFTS_ENABLED gate registers `email-drafts`.
# Neither ever registers on api-server.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
export STACK_PYTHON=host
[ -f "${ROOT}/addons/email/addon.json" ] || fail "addons/email/addon.json is missing"
# The real addons/ dir: other add-ons add their own calls, so `got "$EMAIL"`
# keeps only the calls about the two email servers.
registration_harness
trap 'rm -rf "$REG_TMP"' EXIT
URL="http://email-mcp:8000/mcp"
DRAFTS_URL="http://email-drafts-mcp:8000/mcp"
EMAIL='^(register|pin|drop):[^:]*:email(-drafts)?:|^set:[^:]*:mcp_servers[.]email(-drafts)?[.]|^drop:[^:]*::http://email(-drafts)?-mcp:'

TOOLS="mail_status mail_search mail_get mail_thread"
DRAFT_TOOLS="mail_draft_create mail_draft_status"

# Off: every profile drops both URLs and registers nothing.
export EMAIL_ENABLED=0 EMAIL_DRAFTS_ENABLED=0
for profile in "" browser api-server; do
  run "$profile"; got "$EMAIL"
  p="${profile:-default}"
  expect_calls "off: ${p} should drop both URLs" "drop:${p}::${URL}" "drop:${p}::${DRAFTS_URL}"
done

# On: email on default and browser; email-drafts still dropped.
EMAIL_ENABLED=1
for profile in "" browser; do
  run "$profile"; got "$EMAIL"
  p="${profile:-default}"
  expect_calls "on: ${p} should register email and drop email-drafts" \
    "register:${p}:email:Email (read-only):${URL}:60:${TOOLS}" \
    "drop:${p}:email:${URL}" \
    "pin:${p}:email:${TOOLS}" \
    "drop:${p}::${DRAFTS_URL}"
done

# The gate adds email-drafts.
EMAIL_DRAFTS_ENABLED=1
for profile in "" browser; do
  run "$profile"; got "$EMAIL"
  p="${profile:-default}"
  expect_calls "gate on: ${p} should register email and email-drafts" \
    "register:${p}:email:Email (read-only):${URL}:60:${TOOLS}" \
    "drop:${p}:email:${URL}" \
    "pin:${p}:email:${TOOLS}" \
    "register:${p}:email-drafts:Email drafts (no sending):${DRAFTS_URL}:60:${DRAFT_TOOLS}" \
    "drop:${p}:email-drafts:${DRAFTS_URL}" \
    "pin:${p}:email-drafts:${DRAFT_TOOLS}"
done

# api-server only ever drops, whatever the flags say.
for EMAIL_ENABLED in 0 1; do
  for EMAIL_DRAFTS_ENABLED in 0 1; do
    run api-server; got "$EMAIL"
    expect_calls "api-server must drop, never register (EMAIL_ENABLED=${EMAIL_ENABLED} EMAIL_DRAFTS_ENABLED=${EMAIL_DRAFTS_ENABLED})" \
      "drop:api-server::${URL}" "drop:api-server::${DRAFTS_URL}"
  done
done

# Flags are read the way the bootstrap reads them: true and yes count.
EMAIL_DRAFTS_ENABLED=0
for on in true YES; do
  EMAIL_ENABLED="$on"
  run browser; got "$EMAIL"
  case "$calls" in
    "register:browser:email:"*) ;;
    *) fail "EMAIL_ENABLED=${on} should register ($calls)" ;;
  esac
done

# reconcile_stack_eager_tools re-pins the same tools under both names.
EMAIL_ENABLED=1 EMAIL_DRAFTS_ENABLED=1
pins=" $(addon_mcp_pin_args browser) "
for tool in $TOOLS; do
  case "$pins" in
    *" ${tool} mcp__email__${tool} "*) ;;
    *) fail "pin args for browser miss ${tool} ($pins)" ;;
  esac
done
for tool in $DRAFT_TOOLS; do
  case "$pins" in
    *" ${tool} mcp__email_drafts__${tool} "*) ;;
    *) fail "pin args for browser miss email-drafts ${tool} ($pins)" ;;
  esac
done
case "$(addon_mcp_pin_args api-server)" in
  *mcp__email__*|*mcp__email_drafts__*) fail "no email pin args on api-server" ;;
esac
EMAIL_ENABLED=0 EMAIL_DRAFTS_ENABLED=0
case "$(addon_mcp_pin_args browser)" in
  *mcp__email__*|*mcp__email_drafts__*) fail "no email pin args with the flags off" ;;
esac

# The read server has no write tool; creating a draft is the one write.
manifest="${ROOT}/addons/email/addon.json"
tools="$(python3 -c 'import json,sys
m=json.load(open(sys.argv[1]))
for n in ("email", "email-drafts"):
    e=[x for x in m["mcp"] if x["name"]==n][0]
    print(" ".join(e["tools"]), "|", " ".join(e["writeTools"]), "|", " ".join(e.get("pin", e["tools"])), "|", "env" in e)' "$manifest")"
[ "$tools" = "${TOOLS} |  | ${TOOLS} | False
${DRAFT_TOOLS} | mail_draft_create | ${DRAFT_TOOLS} | False" ] || fail "email tools, writeTools, pins and env ($tools)"

printf 'OK email MCP registration\n'
