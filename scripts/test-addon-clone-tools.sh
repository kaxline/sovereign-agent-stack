#!/bin/sh
# browser and api-server are cloned from default at a fresh install, so they
# start with default's add-on MCP entries, tools.include and all. The add-on
# registration must leave each profile with exactly the tools its manifest
# access gives it: Messages registers browser "ro", and a browser that kept
# default's list would hold messages_triage_batch.
#
#   sh scripts/test-addon-clone-tools.sh [--host-only | --image]
#
# The image part runs register_addon_mcp_servers and
# register_addon_instance_servers in nousresearch/hermes-agent (Hermes's YAML
# writer lives there) with every add-on flag on and a synthetic Actual budget
# bound rw on default and ro elsewhere: default first, then a copy of its
# config as the cloned profile, then a second run on both.
# It is skipped when Docker or the image is missing unless --image or
# HERMES_IMAGE_REQUIRED=1 is given.
set -eu

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
BOOTSTRAP=compose/hermes/bootstrap-api-profile.sh
# shellcheck source=lib/hermes-image.sh
. scripts/lib/hermes-image.sh
IMAGE="$HERMES_IMAGE"

# Host wiring: register_mcp_server writes the allowlist exactly.
# shellcheck disable=SC2016 # the literal bootstrap line
grep -q 'set_yaml_list --exact "$(config_path_for "$_rms_profile")" "mcp_servers.${_rms_key}.tools.include"' "$BOOTSTRAP" \
  || fail "register_mcp_server must write tools.include with set_yaml_list --exact"
echo "ok: host wiring"

hermes_image_gate "${1:-}" "image checks"

work="$(mktemp -d "${TMPDIR:-/tmp}/addon-clone-tools.XXXXXX")"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/home" "$work/addon-data/actual/instances" \
  "$work/addon-data/vikunja/instances" "$work/addon-data/vikunja/secrets"
printf '{"url": "http://vikunja:3456", "access": "write", "local": true}\n' \
  > "$work/addon-data/vikunja/instances/main.json"
printf ro > "$work/addon-data/vikunja/secrets/main.token_ro"
printf rw > "$work/addon-data/vikunja/secrets/main.token_rw"
printf '{"server": "local", "sync_id": "s1", "bind": {"default": "rw", "browser": "ro", "api-server": "ro"}}\n' \
  > "$work/addon-data/actual/instances/home.json"
for fn in addon_mcp_plan register_addon_mcp_servers register_mcp_server set_yaml_list profile_config \
    drop_mcp_entries_for_url write_bearer_mcp_entry write_headers_mcp_entry write_mcp_search_keywords config_path_for \
    addon_instances_plan register_addon_instance_servers addon_instances_warn_none \
    reconcile_addon_instance_servers addon_instance_key_env install_instance_key; do
  fn_source "$BOOTSTRAP" "$fn"
done > "$work/fns.sh"

# Every built-in add-on flag on. Instances with a key file (Vikunja's todos-main)
# get a Bearer entry without tools.include: the token's scopes decide.
flags="$(python3 - <<'PY'
import json
from pathlib import Path
for p in sorted(Path("addons").glob("*/addon.json")):
    flag = (json.loads(p.read_text()).get("builtin") or {}).get("flag")
    if flag:
        print(f"{flag}=1")
PY
)"
# Vikunja's bundled instance needs its gate on to register, so its search_keywords land.
printf '%s\nVIKUNJA_LOCAL_ENABLED=1\n' "$flags" > "$work/flags.env"

cat > "$work/star.json" <<'JSON'
{
  "manifestVersion": 1,
  "id": "com.example.star",
  "version": "1.0.0",
  "title": "Star",
  "tagline": "Synthetic",
  "description": "An instance add-on whose tools hold *.",
  "builtin": {
    "flag": "STAR_ENABLED",
    "profile": "star",
    "seed": false
  },
  "instances": {
    "name": "server",
    "settings": {
      "url": {
        "type": "url"
      }
    }
  },
  "mcp": {
    "instances": {
      "name": "star-{slug}",
      "url": "{setting:url}/mcp"
    },
    "transport": "http",
    "timeout": 60,
    "tools": [
      "read_thing",
      "*"
    ],
    "writeTools": [
      "*"
    ],
    "profiles": {
      "default": "rw",
      "star-ro": "ro"
    }
  },
  "permissions": {
    "reads": [],
    "egress": []
  }
}
JSON

cat > "$work/run.sh" <<'EOF'
set -eu
# Files made here are root's; on Linux the runner couldn't delete them.
trap 'chown -R "$HOST_IDS" /w' EXIT
log() { :; }
hermes_config_set() { :; }
hermes_config_unset() { :; }
pin_mcp_tools() { :; }
set_mcp_trust() { :; }
profile_env_file() { echo /h/.env; }
remove_env_key() { :; }
upsert_env() { :; }
HERMES_HOME=/h
ADDONS_DIR=/bootstrap/addons
ADDON_MANIFEST_PY=/bootstrap/addon_manifest.py
PROFILE_CONFIG_PY=/bootstrap/profile_config.py
INSTANCE_RECONCILE_PY=/bootstrap/instance_reconcile.py
ADDON_DATA_DIR=/w/addon-data
set -a
. /w/flags.env
set +a
. /w/fns.sh

# What each profile's add-on entries should allow, from the plan.
want_lines() {
  addon_mcp_plan "$1" | while IFS='|' read -r name _t on access _u _to _c _tr tools _rest; do
    if [ "$on" = 1 ] && [ -n "$access" ] && [ -n "$tools" ]; then printf '%s=%s\n' "$name" "$tools"; fi
  done
  addon_instances_plan "$1" | while IFS='|' read -r name _t on _u _k kf _to _c _p _r _h _s tools _rest; do
    if [ "$on" = 1 ] && [ -z "$kf" ] && [ -n "$tools" ]; then printf '%s=%s\n' "$name" "$tools"; fi
  done
}
want() { want_lines "$1" | sort; }
register() {
  register_addon_mcp_servers "$1"
  register_addon_instance_servers "$1"
}
# What the profile's config.yaml allows, for the add-on entries in want.
have() {
  python3 - "$(config_path_for "$1")" "$2" <<'PY'
import sys
sys.path.insert(0, "/opt/hermes")
import hermes_yaml as y
cfg = y.safe_load(open(sys.argv[1])) or {}
servers = cfg.get("mcp_servers") or {}
for line in sys.argv[2].splitlines():
    name = line.split("=", 1)[0]
    inc = ((servers.get(name) or {}).get("tools") or {}).get("include")
    print(f"{name}={' '.join(map(str, inc or []))}")
PY
}

printf "{}\n" > /h/config.yaml
register ""
want_default="$(want "")"
[ "$(have "" "$want_default")" = "$want_default" ] && echo "default-fresh"
default_before="$(cat /h/config.yaml)"
for p in browser api-server; do
  mkdir -p "/h/profiles/$p"
  cp /h/config.yaml "/h/profiles/$p/config.yaml"
  register "$p"
  w="$(want "$p")"
  h="$(have "$p" "$w")"
  if [ "$h" = "$w" ]; then echo "${p}-clone"; else printf '%s-clone-diff\nwant:\n%s\nhave:\n%s\n' "$p" "$w" "$h"; fi
  register "$p"
  [ "$(have "$p" "$w")" = "$w" ] && echo "${p}-rerun"
done
register ""
[ "$(cat /h/config.yaml)" = "$default_before" ] && echo "default-rerun"
# search_keywords from addons/vikunja mcp.keywords on todos-main, and on no server without keywords.
kw() {
  python3 - "$(config_path_for "$1")" <<'PY'
import json, sys
sys.path.insert(0, "/opt/hermes")
import hermes_yaml as y
servers = (y.safe_load(open(sys.argv[1])) or {}).get("mcp_servers") or {}
print(json.dumps({k: v["search_keywords"] for k, v in servers.items() if "search_keywords" in v}, sort_keys=True))
PY
}
want_kw="{\"todos-main\": $(python3 /bootstrap/addon_manifest.py mcp-keywords /bootstrap/addons todos-main)}"
for p in "" browser api-server; do
  [ "$(kw "$p")" = "$want_kw" ] && echo "${p:-default}-keywords"
done
# messages on browser: the read tools, never the triage batch.
have browser "messages=" | grep -q messages_triage_batch || echo "browser-no-triage"
# The budget: every tool on default, the read tools on browser.
have "" "budget-home=" | grep -q create-transaction && echo "default-budget-rw"
have browser "budget-home=" | grep -q 'budget-home=get-' && echo "browser-budget-present"
have browser "budget-home=" | grep -q create-transaction || echo "browser-budget-ro"
# Before 0.3.21 Vikunja was one server, todos, keyed by TODOS_KEY: the
# instance registration removes the entry, its pins and the key, and keeps todos-main.
cat > /h/config.yaml <<'YAML'
mcp_servers:
  todos:
    url: http://vikunja:3456/api/v2/mcp
tools:
  tool_search:
    always_include:
      - session_search
      - mcp__todos__tasks_list
YAML
remove_env_key() { echo "$2" >> /w/removed; }
register_addon_instance_servers ""
grep -qx TODOS_KEY /w/removed && echo "legacy-todos-key"
[ -z "$(have "" "todos=" | grep -v '^todos=$')" ] && ! grep -q 'mcp__todos__' /h/config.yaml && echo "legacy-todos-entry"
grep -q '^  todos-main:' /h/config.yaml && echo "legacy-todos-main"
# With no todos-* server kept (main off, nothing connected), the old entry,
# its pins and TODOS_KEY stay, so Hermes' todo tools keep working before migrate.
cat > /h/config.yaml <<'YAML'
mcp_servers:
  todos:
    url: http://vikunja:3456/api/v2/mcp
tools:
  tool_search:
    always_include:
      - session_search
      - mcp__todos__tasks_list
YAML
: > /w/removed
(
  VIKUNJA_LOCAL_ENABLED=0
  remove_env_key() { echo "$2" >> /w/removed; }
  register_addon_instance_servers ""
)
grep -q '^  todos:' /h/config.yaml && grep -q 'mcp__todos__tasks_list' /h/config.yaml \
  && ! grep -qx TODOS_KEY /w/removed && echo "legacy-kept-without-instance"
# An instance entry whose tools hold *, registered from a directory with files:
# the shell must hand * on as it is, not as the file names, and not at ro.
mkdir -p /w/star/addons/star /w/star/data/star/instances /w/star/cwd /h/profiles/star-ro
cp /w/star.json /w/star/addons/star/addon.json
printf '{"url": "http://star.example.com", "bind": {"default": "rw", "star-ro": "ro"}}\n' \
  > /w/star/data/star/instances/main.json
: > /w/star/cwd/a
: > /w/star/cwd/b
printf '{}\n' > /h/config.yaml
printf '{}\n' > /h/profiles/star-ro/config.yaml
(
  cd /w/star/cwd
  ADDONS_DIR=/w/star/addons ADDON_DATA_DIR=/w/star/data STAR_ENABLED=1
  export STAR_ENABLED
  register_addon_instance_servers ""
  register_addon_instance_servers star-ro
)
echo "star-rw [$(have "" "star-main=")]"
echo "star-ro [$(have star-ro "star-main=")]"
# The same with mcp.instances.headers, which write_headers_mcp_entry registers.
python3 - /w/star/addons/star/addon.json <<'PY'
import json, sys
manifest = json.load(open(sys.argv[1]))
manifest["mcp"]["instances"]["headers"] = {"X-Star-Url": "{setting:url}"}
with open(sys.argv[1], "w") as f:
    f.write(json.dumps(manifest, indent=2) + "\n")
PY
printf '{}\n' > /h/config.yaml
printf '{}\n' > /h/profiles/star-ro/config.yaml
(
  cd /w/star/cwd
  ADDONS_DIR=/w/star/addons ADDON_DATA_DIR=/w/star/data STAR_ENABLED=1
  export STAR_ENABLED
  register_addon_instance_servers ""
  register_addon_instance_servers star-ro
)
grep -q 'X-Star-Url' /h/config.yaml && grep -q 'X-Star-Url' /h/profiles/star-ro/config.yaml && echo "star-headers"
echo "star-headers-rw [$(have "" "star-main=")]"
echo "star-headers-ro [$(have star-ro "star-main=")]"
EOF

out="$(docker run --rm --entrypoint /bin/sh -e HOST_IDS="$(id -u):$(id -g)" \
  -v "$ROOT/addons:/bootstrap/addons:ro" \
  -v "$ROOT/compose/hermes/profile_config.py:/bootstrap/profile_config.py:ro" \
  -v "$ROOT/compose/hermes/instance_reconcile.py:/bootstrap/instance_reconcile.py:ro" \
  -v "$ROOT/scripts/lib/addon_manifest.py:/bootstrap/addon_manifest.py:ro" \
  -v "$ROOT/scripts/lib/addonspec:/bootstrap/addonspec:ro" \
  -v "$work:/w" -v "$work/home:/h" "$IMAGE" ${TRACE:+-x} /w/run.sh 2>&1)" || fail "registration run failed: $out"

expect() { printf '%s\n' "$out" | grep -qx -- "$1" || fail "$2 (output: $out)"; }
expect default-fresh "default gets each add-on's rw list on a fresh install"
expect browser-clone "browser ends up with exactly its manifest tools after the clone"
expect browser-rerun "a second bootstrap leaves browser's lists exact"
expect api-server-clone "api-server ends up with exactly its manifest tools after the clone"
expect api-server-rerun "a second bootstrap leaves api-server's lists exact"
expect default-rerun "a second bootstrap leaves default's config unchanged"
for p in default browser api-server; do
  expect "${p}-keywords" "${p} gets todos-main search_keywords from the manifest and no others"
done
expect legacy-todos-key "the pre-0.3.21 TODOS_KEY is removed from the profile .env"
expect legacy-todos-entry "the pre-0.3.21 todos entry and its pins are removed"
expect legacy-todos-main "todos-main is registered beside the removed entry"
expect legacy-kept-without-instance "the pre-0.3.21 todos entry, pins and key stay while no todos-* server is kept"
expect 'star-rw \[star-main=read_thing \*\]' "an rw instance's tools.include ends with * and holds no file name"
expect 'star-ro \[star-main=read_thing\]' "an ro instance's tools.include has no *"
expect star-headers "an instance with headers is registered with them"
expect 'star-headers-rw \[star-main=read_thing \*\]' "with headers, an rw instance's tools.include ends with * and holds no file name"
expect 'star-headers-ro \[star-main=read_thing\]' "with headers, an ro instance's tools.include has no *"
expect browser-no-triage "browser must not hold messages_triage_batch"
expect default-budget-rw "a budget bound rw on default gets the write tools there"
expect browser-budget-present "a budget bound ro on browser registers there"
expect browser-budget-ro "a budget bound ro on browser must not keep default's write tools"
echo "OK add-on tool lists on cloned profiles"
