#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# shellcheck disable=SC2015  # "A && B || fail" is the check: fail runs when either test is false
# shellcheck disable=SC2016  # the expected headers hold a literal ${HOUSE_<SLUG>_TOKEN}
# Connected Home Assistant homes (<data root>/addons/home-assistant/instances)
# as Hermes MCP entries, on a synthetic store with the real manifest: `main`
# connected read-only, `cabin` with write access.
#
#   sh scripts/test-home-assistant-registration.sh [--host-only | --image]
#
# The host part runs addon_manifest.py's plans and the bootstrap's
# register_addon_instance_servers with the testkit's stubbed writers. The image
# part runs that function and the cron fence in the pinned Hermes image with the
# real writers, for the config.yaml Hermes reads, and Hermes's own tool filter.
# It is skipped when Docker or the image is missing unless --image or
# HERMES_IMAGE_REQUIRED=1 is given.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# shellcheck source=lib/hermes-image.sh
. "${ROOT}/scripts/lib/hermes-image.sh"
bootstrap="${ROOT}/compose/hermes/bootstrap-api-profile.sh"
manifest_py="${ROOT}/scripts/lib/addon_manifest.py"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
data="${tmp}/addon-data"
idir="${data}/home-assistant/instances"
mkdir -p "$idir" "${data}/home-assistant/secrets"
printf '{"url": "http://192.0.2.10:8123", "access": "read"}\n' > "${idir}/main.json"
printf '{"url": "http://192.0.2.11:8123", "access": "write"}\n' > "${idir}/cabin.json"
printf 'token-never-printed-main' > "${data}/home-assistant/secrets/main.token"
printf 'token-never-printed-cabin' > "${data}/home-assistant/secrets/cabin.token"

MAIN_URL="http://192.0.2.10:8123/api/mcp/assist"
CABIN_URL="http://192.0.2.11:8123/api/mcp/assist"
READS="homeassistant__GetLiveContext llm__GetDateTime calendar__get_events todo__get_items media_player__search_media"
ALL="${READS} intent__HassTurnOn intent__HassTurnOff *"
MAIN_AUTH='{"Authorization": "Bearer ${HOUSE_MAIN_TOKEN}"}'
CABIN_AUTH='{"Authorization": "Bearer ${HOUSE_CABIN_TOKEN}"}'
ON="HOME_ASSISTANT_ENABLED=1"
plan() { env "$ON" python3 "$manifest_py" instances-plan "${ROOT}/addons" "$data" "$1" 2> "${tmp}/plan.err"; }
line() { plan "$1" | grep "^$2|" || true; }
field() { printf '%s' "$1" | cut -d'|' -f"$2"; }
hdr() { python3 -c 'import json,sys; h=json.loads(sys.argv[1] or "{}"); print(json.dumps(h, sort_keys=True))' "$1"; }

[ -f "${ROOT}/addons/home-assistant/addon.json" ] || fail "addons/home-assistant/addon.json is missing"
case "$(plan default)" in *token-never-printed*) fail "the plan prints a token" ;; esac
[ ! -s "${tmp}/plan.err" ] || fail "instances-plan warned: $(cat "${tmp}/plan.err")"

l="$(line default 'house-\*')"
[ "$(field "$l" 3)" = 1 ] && [ "$(field "$l" 5)" = TOKEN ] && [ "$(field "$l" 10)" = HOME_ASSISTANT_ENABLED ] \
  || fail "the add-on line ($l)"

for prof in default browser; do
  l="$(line "$prof" house-main)"
  [ "$(field "$l" 3)" = 1 ] && [ "$(field "$l" 4)" = "$MAIN_URL" ] && [ "$(field "$l" 13)" = "$READS" ] \
    || fail "${prof}: house-main has the five read tools and no * ($l)"
  [ "$(hdr "$(field "$l" 14)")" = "$MAIN_AUTH" ] || fail "${prof}: house-main's header ($(field "$l" 14))"
  l="$(line "$prof" house-cabin)"
  [ "$(field "$l" 3)" = 1 ] && [ "$(field "$l" 4)" = "$CABIN_URL" ] && [ "$(field "$l" 13)" = "$ALL" ] \
    || fail "${prof}: house-cabin has the read tools, the two intents and * ($l)"
  [ "$(hdr "$(field "$l" 14)")" = "$CABIN_AUTH" ] || fail "${prof}: house-cabin's header ($(field "$l" 14))"
done
for name in house-main house-cabin; do
  l="$(line api-server "$name")"
  [ "$(field "$l" 3)" = 0 ] && [ "$(field "$l" 10)" = "profile not in the manifest's mcp.profiles" ] \
    || fail "api-server gets no ${name} ($l)"
done
ON="HOME_ASSISTANT_ENABLED=0"
l="$(line default house-cabin)"
[ "$(field "$l" 3)" = 0 ] || fail "flag off turns the homes off ($l)"
echo "ok: instances-plan"

fence="$(python3 - "${ROOT}/addons" "$data" "$manifest_py" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[3]).parent))
import addon_manifest as am
names, urls = am.cron_fence(Path(sys.argv[1]), {}, data_dir=Path(sys.argv[2]))
print(" ".join(n for n in names if n.startswith("house-")) + "|" + " ".join(u for u in urls if "192.0.2." in u))
PY
)"
[ "$fence" = "house-cabin house-main|${MAIN_URL} ${CABIN_URL}" ] || fail "cron is fenced from every home (got $fence)"
echo "ok: cron fence"

registration_harness
trap 'rm -rf "$tmp" "$REG_TMP"' EXIT
ADDON_DATA_DIR="$data"
HOME_ASSISTANT_ENABLED=1
export HOME_ASSISTANT_ENABLED
register_addon_instance_servers ""
got 'house-|HOUSE_'
# Only the .env write may hold a token; the entries carry a reference.
case "$(printf '%s\n' "$calls" | grep -v '^env:')" in
  *token-never-printed*) fail "a token reached an MCP entry ($calls)" ;;
esac
case "$calls" in
  *"env:default:HOUSE_MAIN_TOKEN=token-never-printed-main"*) ;;
  *) fail "main's token goes into the profile's .env as HOUSE_MAIN_TOKEN ($calls)" ;;
esac
register_addon_instance_servers api-server
got 'house-|HOUSE_'
case "$calls" in *"headers:api-server:house-"*) fail "api-server registers a home ($calls)" ;; esac
echo "ok: register_addon_instance_servers (stubs)"
unset HOME_ASSISTANT_ENABLED

hermes_image_gate "${1:-}" "image checks"

img="${tmp}/img"
mkdir -p "$img"
cp -R "$data" "${img}/addon-data"
{
  for fn in addon_instances_plan addon_instance_key_env addon_instances_warn_none \
    register_addon_instance_servers write_headers_mcp_entry write_mcp_search_keywords \
    reconcile_addon_instance_servers remove_env_key replace_file upsert_env pin_mcp_tools mcp_tool_name \
    set_mcp_trust pin_tool_search_always_include ensure_yaml_list_items profile_config install_instance_key \
    fence_mail_from_cron; do
    fn_source "$bootstrap" "$fn"
  done
  cat <<'EOF2'
log() { printf '%s\n' "$1"; }
config_path_for() { echo "/t/${1:-default}.yaml"; }
profile_env_file() { echo "/t/${1:-default}.env"; }
ADDONS_DIR=/addons
ADDON_MANIFEST_PY=/stacklib/addon_manifest.py
PROFILE_CONFIG_PY=/bootstrap/profile_config.py
INSTANCE_RECONCILE_PY=/bootstrap/instance_reconcile.py
CRON_FENCE_PY=/bootstrap/cron_fence.py
ADDON_DATA_DIR=/t/addon-data
EOF2
} > "${img}/fn.sh"

# Servers a person added by hand under the names an add-on prefix of home-, ha-
# or hass- would have claimed.
for profile in default browser api-server; do
  cat > "${img}/${profile}.yaml" <<'EOF2'
mcp_servers:
  home-assistant:
    url: http://192.0.2.20:8123/api/mcp
  ha-mcp:
    url: http://192.0.2.21:8086/mcp
  hass-mcp:
    command: hass-mcp
EOF2
  printf 'OTHER=1\n' > "${img}/${profile}.env"
done
chmod -R a+rwX "$img"

# in_image FLAG COMMAND...: a shell in the Hermes image with the bootstrap's
# functions and the store in /t.
in_image() {
  _flag="$1"
  shift
  docker run --rm -i --network none --entrypoint sh -v "${img}:/t" -v "${ROOT}/addons:/addons:ro" \
    -v "${manifest_py}:/stacklib/addon_manifest.py:ro" \
    -v "${ROOT}/scripts/lib/addonspec:/stacklib/addonspec:ro" \
    -v "${ROOT}/compose/hermes:/bootstrap:ro" \
    -e HOME_ASSISTANT_ENABLED="$_flag" -e PYTHONDONTWRITEBYTECODE=1 "$HERMES_IMAGE" "$@"
}
# bootstrap_profiles FLAG: what the bootstraps do for the homes, on all three
# profiles: register, then fence cron.
bootstrap_profiles() {
  in_image "$1" -c '. /t/fn.sh
    register_addon_instance_servers "" && fence_mail_from_cron "" || exit 1
    for p in browser api-server; do
      register_addon_instance_servers "$p" && fence_mail_from_cron "$p" || exit 1
    done' > "${tmp}/out" 2>&1 \
    || { cat "${tmp}/out" >&2; fail "bootstrap in the image exited non-zero"; }
  if grep -q 'token-never-printed' "${tmp}/out" "${img}"/*.yaml; then fail "a token reached the log or a config.yaml"; fi
}
# config_is EXPR: EXPR, one python check per line, holds in the image over
# `servers`, `cron`, `pins` and `env` of each profile.
config_is() {
  cat > "${img}/check.py" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
import hermes_yaml
from tools.mcp.schema import _normalize_name_filter, matches_name_filter

READS = ["homeassistant__GetLiveContext", "llm__GetDateTime", "calendar__get_events", "todo__get_items",
         "media_player__search_media"]
ALL = READS + ["intent__HassTurnOn", "intent__HassTurnOff", "*"]
HAND = {"home-assistant": {"url": "http://192.0.2.20:8123/api/mcp"},
        "ha-mcp": {"url": "http://192.0.2.21:8086/mcp"}, "hass-mcp": {"command": "hass-mcp"}}


def read(profile):
    config = hermes_yaml.safe_load(Path(f"/t/{profile}.yaml").read_text()) or {}
    return (config.get("mcp_servers") or {},
            (config.get("platform_toolsets") or {}).get("cron"),
            ((config.get("tools") or {}).get("tool_search") or {}).get("always_include") or [],
            Path(f"/t/{profile}.env").read_text().splitlines())


def registers(entry, tool):
    """Whether Hermes registers TOOL from ENTRY: its include filter."""
    return matches_name_filter(tool, _normalize_name_filter(entry["tools"]["include"], "include"))


failed = 0
for line in sys.stdin.read().splitlines():
    try:
        assert eval(line), line
    except Exception as exc:
        failed = 1
        print(f"FAIL image: {line}: {type(exc).__name__}")
if failed:
    for profile in ("default", "browser", "api-server"):
        print(profile, read(profile))
sys.exit(failed)
PY
  chmod a+r "${img}/check.py"
  printf '%s\n' "$1" | in_image 1 -c 'python3 /t/check.py' || fail "image: $2"
  echo "ok: image: $2"
}

bootstrap_profiles 1
config_is 'read("default")[0]["house-main"]["tools"]["include"] == READS
read("default")[0]["house-cabin"]["tools"]["include"] == ALL
read("browser")[0]["house-main"]["tools"]["include"] == READS
read("browser")[0]["house-cabin"]["tools"]["include"] == ALL
read("default")[0]["house-main"]["url"] == "http://192.0.2.10:8123/api/mcp/assist"
read("default")[0]["house-main"]["headers"] == {"Authorization": "Bearer ${HOUSE_MAIN_TOKEN}"}
read("browser")[0]["house-cabin"]["headers"] == {"Authorization": "Bearer ${HOUSE_CABIN_TOKEN}"}
"HOUSE_MAIN_TOKEN=token-never-printed-main" in read("default")[3]
"HOUSE_CABIN_TOKEN=token-never-printed-cabin" in read("browser")[3]
"mcp__house_main__homeassistant__GetLiveContext" in read("default")[2]' "each home registers its own level's tools"

config_is 'sorted(read("api-server")[0]) == sorted(HAND)
not any(l.startswith("HOUSE_") for l in read("api-server")[3])
all(read(p)[1] for p in ("default", "browser", "api-server"))
not any(n.startswith("house-") for p in ("default", "browser", "api-server") for n in read(p)[1])' \
  "api-server and cron get no home"

config_is 'registers(read("default")[0]["house-cabin"], "script__goodnight")
not registers(read("default")[0]["house-main"], "script__goodnight")
registers(read("default")[0]["house-main"], "homeassistant__GetLiveContext")' \
  "* registers a script tool with write access only"

config_is 'all({n: read(p)[0].get(n) for n in HAND} == HAND for p in ("default", "browser", "api-server"))' \
  "servers added by hand survive a bootstrap"

printf '{"url": "http://192.0.2.11:8123", "access": "read"}\n' > "${img}/addon-data/home-assistant/instances/cabin.json"
bootstrap_profiles 1
config_is 'all(read(p)[0]["house-cabin"]["tools"]["include"] == READS for p in ("default", "browser"))
not registers(read("default")[0]["house-cabin"], "script__goodnight")
not registers(read("browser")[0]["house-cabin"], "intent__HassTurnOn")' \
  "lowering a home to read removes its control tools"

rm "${img}/addon-data/home-assistant/instances/main.json"
bootstrap_profiles 1
config_is 'all("house-main" not in read(p)[0] for p in ("default", "browser"))
all(not any(l.startswith("HOUSE_MAIN_TOKEN=") for l in read(p)[3]) for p in ("default", "browser"))
not any("house_main" in pin for p in ("default", "browser") for pin in read(p)[2])
"house-cabin" in read("default")[0]
"HOUSE_CABIN_TOKEN=token-never-printed-cabin" in read("default")[3]
"OTHER=1" in read("default")[3]
all({n: read(p)[0].get(n) for n in HAND} == HAND for p in ("default", "browser"))' \
  "removing a home removes its entry and key"

bootstrap_profiles 0
config_is 'all(sorted(read(p)[0]) == sorted(HAND) for p in ("default", "browser", "api-server"))
not any(l.startswith("HOUSE_") for p in ("default", "browser") for l in read(p)[3])' \
  "the flag off leaves only the servers added by hand"

echo "OK Home Assistant registration"
