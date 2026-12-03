#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# What hermes-*-bootstrap does with the LightRAG MCP, with LIGHTRAG_MCP_ENABLED
# on and off, through register_addon_mcp_servers reading
# addons/lightrag/addon.json: the lightrag key with the five read tools, all
# pinned, on default, browser and api-server; with the flag off, every entry
# at the LightRAG URL is dropped whatever its key.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
bootstrap="${ROOT}/compose/hermes/bootstrap-api-profile.sh"
# Only LightRAG's manifest: other add-ons add their own drop calls.
registration_harness lightrag
trap 'rm -rf "$REG_TMP"' EXIT

unset LIGHTRAG_MCP_URL LIGHTRAG_MCP_TIMEOUT LIGHTRAG_MCP_CONNECT_TIMEOUT
URL="http://lightrag-mcp:8000/mcp"
TOOLS="query_document get_documents get_pipeline_status get_graph_labels check_lightrag_health"

# Off: every entry on the LightRAG URL goes, whatever its key, so the
# unfiltered lightrag-mcp copy cloned from default goes too.
for flag in 0 "" false no; do
  export LIGHTRAG_MCP_ENABLED="$flag"
  for profile in api-server browser ""; do
    run "$profile"; got
    p="${profile:-default}"
    expect_calls "LIGHTRAG_MCP_ENABLED='${flag}': ${p} should only drop entries" "drop:${p}::${URL}"
  done
done

# On: the five read tools, the unfiltered duplicate dropped, pins.
for flag in 1 true yes; do
  export LIGHTRAG_MCP_ENABLED="$flag"
  for profile in api-server browser ""; do
    run "$profile"; got
    p="${profile:-default}"
    expect_calls "LIGHTRAG_MCP_ENABLED='${flag}': ${p} registers the five read tools" \
      "register:${p}:lightrag:LightRAG:${URL}:120:30:${TOOLS}" \
      "drop:${p}:lightrag:${URL}" \
      "pin:${p}:lightrag:${TOOLS}"
  done
done

# LIGHTRAG_MCP_URL and the timeouts still override the manifest.
export LIGHTRAG_MCP_URL="http://x:1/mcp" LIGHTRAG_MCP_TIMEOUT=60 LIGHTRAG_MCP_CONNECT_TIMEOUT=15
run browser; got
expect_calls "LIGHTRAG_MCP_URL and the timeouts override the manifest" \
  "register:browser:lightrag:LightRAG:http://x:1/mcp:60:15:${TOOLS}" \
  "drop:browser:lightrag:http://x:1/mcp" \
  "pin:browser:lightrag:${TOOLS}"
LIGHTRAG_MCP_ENABLED=0
run api-server; got
expect_calls "LIGHTRAG_MCP_URL applies to the drop" "drop:api-server::http://x:1/mcp"
unset LIGHTRAG_MCP_URL LIGHTRAG_MCP_TIMEOUT LIGHTRAG_MCP_CONNECT_TIMEOUT

# An invalid manifest (here: not canonical JSON) fails closed: the URL is
# dropped from every profile, flag on or off.
tr -d '\n' < "${ROOT}/addons/lightrag/addon.json" > "${ADDONS_DIR}/lightrag/addon.json"
for flag in 0 1; do
  LIGHTRAG_MCP_ENABLED="$flag"
  run api-server 2>/dev/null; got
  expect_calls "invalid manifest, flag ${flag}: api-server should drop the URL" "drop:api-server::${URL}"
  run "" 2>/dev/null; got
  expect_calls "invalid manifest, flag ${flag}: default should drop the URL" "drop:default::${URL}"
done
cp "${ROOT}/addons/lightrag/addon.json" "${ADDONS_DIR}/lightrag/addon.json"

# reconcile_stack_eager_tools re-pins the same tools under both names.
LIGHTRAG_MCP_ENABLED=1
want=""
for t in $TOOLS; do want="${want} ${t} mcp__lightrag__${t}"; done
for profile in api-server browser ""; do
  [ "$(addon_mcp_pin_args "$profile")" = "$want" ] || fail "pin args for ${profile:-default}"
done
LIGHTRAG_MCP_ENABLED=0
[ -z "$(addon_mcp_pin_args browser)" ] || fail "no pin args with the flag off"

# The bootstrap carries no LightRAG-specific registration any more.
grep -q 'register_lightrag_mcp_servers\|LIGHTRAG_MCP_TOOLS' "$bootstrap" \
  && fail "LightRAG registration must come from the manifest only"

printf 'OK LightRAG MCP registration\n'
