#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# Which Hermes profiles hermes-*-bootstrap gives the GPT Researcher MCP, and
# which tools, through register_addon_mcp_servers reading addons/gptr/addon.json:
# the gptr key over SSE with five tools and three pins on default and browser,
# never on api-server.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# Only GPT Researcher's manifest: other add-ons add their own drop calls.
registration_harness gptr
addons="$ADDONS_DIR"
trap 'rm -rf "$REG_TMP"' EXIT
compose="${REG_TMP}/compose.yml"
compose_cat "$ROOT" > "$compose"

URL="http://gptr-mcp:8000/sse"
TOOLS="deep_research quick_search write_report get_research_sources get_research_context"
PINS="deep_research quick_search write_report"

export GPTR_MCP_ENABLED=0
run ""; got
expect_calls "disabled: default should only drop entries" "drop:default::${URL}"

GPTR_MCP_ENABLED=1
for profile in "" browser; do
  run "$profile"; got
  p="${profile:-default}"
  expect_calls "${p} registers the five tools over SSE and pins three" \
    "register:${p}:gptr:GPT Researcher:${URL}:900:30:${TOOLS}" \
    "drop:${p}:gptr:${URL}" \
    "set:${p}:mcp_servers.gptr.transport=sse" \
    "pin:${p}:gptr:${PINS}"
done
run api-server; got
expect_calls "api-server must drop, never register" "drop:api-server::${URL}"

# GPTR_MCP_URL and GPTR_MCP_TIMEOUT still override the manifest.
export GPTR_MCP_URL="http://elsewhere:9000/sse" GPTR_MCP_TIMEOUT=60
run browser; got
case "$calls" in
  "register:browser:gptr:GPT Researcher:http://elsewhere:9000/sse:60:"*) ;;
  *) fail "GPTR_MCP_URL and GPTR_MCP_TIMEOUT override the manifest ($calls)" ;;
esac
GPTR_MCP_ENABLED=0
run browser; got
expect_calls "GPTR_MCP_URL is the URL dropped" "drop:browser::http://elsewhere:9000/sse"
unset GPTR_MCP_URL GPTR_MCP_TIMEOUT

# reconcile_stack_eager_tools re-pins the same tools under both names.
GPTR_MCP_ENABLED=1
pins="$(addon_mcp_pin_args browser)"
[ "$pins" = " deep_research mcp__gptr__deep_research quick_search mcp__gptr__quick_search write_report mcp__gptr__write_report" ] \
  || fail "pin args for browser ($pins)"
[ -z "$(addon_mcp_pin_args api-server)" ] || fail "no pin args on api-server"
GPTR_MCP_ENABLED=0
[ -z "$(addon_mcp_pin_args browser)" ] || fail "no pin args with the flag off"

# A broken manifest is skipped, not fatal.
broken="${REG_TMP}/broken"
mkdir -p "${broken}/gptr"
printf '{not json' > "${broken}/gptr/addon.json"
ADDONS_DIR="$broken"
GPTR_MCP_ENABLED=1
run browser 2>/dev/null; got
expect_calls "a broken manifest registers nothing"
ADDONS_DIR="$addons"

# Compose: gptr-mcp starts with research or automation, and the REST service
# only with automation. test-addon-manifests.py checks the flag reaches both
# bootstraps and its sync-profiles row.
sed -n '/^  gptr-mcp:/,/^    container_name:/p' "$compose" | grep -q 'profiles: \["research", "automation"\]' \
  || fail "gptr-mcp must be in the research and automation profiles"
sed -n '/^  gpt-researcher:/,/^    container_name:/p' "$compose" | grep -q 'profiles: \["automation"\]' \
  || fail "gpt-researcher (REST, port 8000) stays in automation only"

printf 'OK GPT Researcher MCP registration\n'
