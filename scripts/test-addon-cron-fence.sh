#!/bin/sh
# The bootstrap's cron fence (fence_mail_from_cron) keeps the browser, and
# add-ons whose manifest doesn't set permissions.cron true, out of
# platform_toolsets.cron.
#
#   sh scripts/test-addon-cron-fence.sh [--host-only | --image]
#
# The host part checks the wiring. The image part runs the real function in
# nousresearch/hermes-agent (Hermes's YAML writer lives there) against scratch
# configs; it is skipped when Docker or the image is missing unless --image
# or HERMES_IMAGE_REQUIRED=1 is given.
set -eu

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
BOOTSTRAP=compose/hermes/bootstrap-api-profile.sh
# shellcheck source=lib/hermes-image.sh
. scripts/lib/hermes-image.sh
IMAGE="$HERMES_IMAGE"

FENCE_PY=compose/hermes/cron_fence.py
# shellcheck disable=SC2016 # the literal bootstrap line
grep -q '_out="$(python3 "$CRON_FENCE_PY" "$_fmc_cfg" "$ADDON_MANIFEST_PY" "$ADDONS_DIR" "$ADDON_DATA_DIR")"' "$BOOTSTRAP" \
  || fail "fence_mail_from_cron must pass the add-on manifests and instance stores to cron_fence.py"
grep -q '^      - ./compose/hermes/cron_fence.py:/bootstrap/cron_fence.py:ro$' docker-compose.yml \
  || fail "hermes-api-bootstrap mounts cron_fence.py at /bootstrap"
grep -q 'addon_manifest.cron_fence(Path(addons_dir), data_dir=Path(data_dir))' "$FENCE_PY" \
  || fail "the fence reads instance names from the stores"
# A connected Actual budget's write entry sits at a path under the fenced rw
# URL's host (http://actual-mcp-rw:3000/<slug>/mcp), so the fence compares
# scheme, host and port.
grep -q 'origin(str(servers\[n\].get("url", ""))) in addon_origins' "$FENCE_PY" \
  || fail "the fence matches add-on URLs by scheme, host and port"
grep -q 'allow_urls = addon_manifest.cron_client_allow(Path(addons_dir))' "$FENCE_PY" \
  || fail "the fence reads which add-ons let a client allow an entry in cron"
# What cron_fence returns for each manifest is checked in test-addon-manifests.py.
echo "ok: host wiring"

hermes_image_gate "${1:-}" "image checks"

work="$(mktemp -d "${TMPDIR:-/tmp}/addon-cron-fence.XXXXXX")"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/home" "$work/addons-off/gptr"
python3 - "$work/addons-off/gptr/addon.json" <<'PY'
import json
import sys
sys.path.insert(0, "scripts/lib")
import addon_manifest as am
m = json.load(open("addons/gptr/addon.json"))
m["permissions"]["cron"] = False
open(sys.argv[1], "w").write(am.canonical(m))
PY
# Twenty: one workspace in a synthetic store, and a copy of its manifest with cron false.
mkdir -p "$work/addon-data/twenty/instances" "$work/addons-crm-off/twenty"
printf '{"url": "http://twenty-server:3000", "access": "write"}\n' > "$work/addon-data/twenty/instances/main.json"
python3 - "$work/addons-crm-off/twenty/addon.json" <<'PY'
import json
import sys
sys.path.insert(0, "scripts/lib")
import addon_manifest as am
m = json.load(open("addons/twenty/addon.json"))
m["permissions"]["cron"] = False
open(sys.argv[1], "w").write(am.canonical(m))
PY
# Actual (cron "ro", {access} in its instance URL): one connected budget.
mkdir -p "$work/addon-data/actual/instances"
printf '{"server": "local", "sync_id": "s1", "bind": {"default": "rw"}}\n' > "$work/addon-data/actual/instances/main.json"
# CalDAV: one account, registered by the stack as caldav-work.
mkdir -p "$work/addon-data/caldav/instances"
printf '{"url": "https://cal.example.com/dav", "username": "someone"}\n' > "$work/addon-data/caldav/instances/work.json"
fn_source "$BOOTSTRAP" fence_mail_from_cron > "$work/fence.sh"
cat "$ROOT/scripts/lib/hermes_profiles.sh" > "$work/sweep.sh"
for fn in is_true config_path_for for_each_profile for_each_other_profile fence_mail_from_cron_all_profiles; do
  fn_source "$BOOTSTRAP" "$fn" >> "$work/sweep.sh"
done
# A Hermes home with the bootstrap's own profile, an agent made by
# make agent-create, and a profile directory without a config.yaml.
mkdir -p "$work/hh/profiles/api-server" "$work/hh/profiles/orchestrator" "$work/hh/profiles/bare"
cat > "$work/run.sh" <<'EOF'
set -eu
# Files made here (Hermes' config backups and logs under /h too) are root's;
# on Linux the runner couldn't delete them.
trap 'chown -R "$HOST_IDS" /w' EXIT
log() { printf '%s\n' "$*"; }
config_path_for() { echo /h/config.yaml; }
. /w/fence.sh
seed() {
  rm -f /h/.mail-cron-toolsets.json
  printf 'mcp_servers:\n  gptr:\n    url: http://gptr-mcp:8000/sse\n  searxng:\n    url: http://searxng-mcp:8000/mcp\n' > /h/config.yaml
}
seed_budget() {
  rm -f /h/.mail-cron-toolsets.json
  printf 'mcp_servers:\n  budget-main:\n    url: %s\n  searxng:\n    url: http://searxng-mcp:8000/mcp\n' "$1" > /h/config.yaml
}
seed_crm() {
  rm -f /h/.mail-cron-toolsets.json
  printf 'mcp_servers:\n  crm-main:\n    url: http://twenty-server:3000/mcp\n  searxng:\n    url: http://searxng-mcp:8000/mcp\n' > /h/config.yaml
}
cron_list() {
  python3 -c 'import sys; sys.path.insert(0, "/opt/hermes"); import hermes_yaml as y
c = (y.safe_load(open("/h/config.yaml")) or {}).get("platform_toolsets") or {}
print(",".join(map(str, c.get("cron") or [])))'
}
# What Hermes resolves for cron from a list, as the scheduler sees it.
cron_resolves() {
  python3 -c 'import sys; sys.path.insert(0, "/opt/hermes"); import hermes_yaml as y
from hermes_cli.tools_config import _get_platform_tools
print(",".join(sorted(_get_platform_tools(y.safe_load(open("/h/config.yaml")), "cron", include_default_mcp_servers=False))))'
}
seed_list() {
  rm -f /h/.mail-cron-toolsets.json
  printf 'mcp_servers:\n  searxng:\n    url: http://searxng-mcp:8000/mcp\nplatform_toolsets:\n  cron:\n' > /h/config.yaml
  for t in "$@"; do printf '  - %s\n' "$t" >> /h/config.yaml; done
}

ADDON_MANIFEST_PY=/bootstrap/addon_manifest.py
CRON_FENCE_PY=/bootstrap/cron_fence.py
ADDON_DATA_DIR=/w/addon-data
ADDONS_DIR=/bootstrap/addons; seed; fence_mail_from_cron ""
echo "true:$(cron_list)"
echo "resolves:$(cron_resolves)"
# A list an earlier bootstrap pinned (bundle and all) is rewritten.
printf '["hermes-cron", "searxng"]' > /h/.mail-cron-toolsets.json
printf 'mcp_servers:\n  searxng:\n    url: http://searxng-mcp:8000/mcp\nplatform_toolsets:\n  cron:\n  - hermes-cron\n  - searxng\n' > /h/config.yaml
fence_mail_from_cron ""
echo "old-pin:$(cron_list)"
seed_list hermes-cron searxng; fence_mail_from_cron ""
echo "own-bundle:$(cron_list)"
seed_list terminal browser searxng; fence_mail_from_cron ""
echo "own-browser:$(cron_list)"
seed_list terminal web; fence_mail_from_cron ""
echo "own-no-mcp:$(cron_list)"
# Hermes takes mcp-<server> for <server> on a hand-written list.
printf 'mcp_servers:\n  mail:\n    url: http://mail-mcp:8000/mcp\n  searxng:\n    url: http://searxng-mcp:8000/mcp\n  notes:\n    url: http://notes.example.com/mcp\nplatform_toolsets:\n  cron:\n  - terminal\n  - mcp-mail\n  - mcp-searxng\n' > /h/config.yaml
fence_mail_from_cron ""
echo "own-prefixed:$(cron_list)"
seed_list terminal web; fence_mail_from_cron "" >/dev/null
first="$(cat /h/config.yaml)"; fence_mail_from_cron "" >/dev/null
[ "$(cat /h/config.yaml)" = "$first" ] && echo "own-idempotent"
ADDONS_DIR=/w/addons-off; seed; fence_mail_from_cron ""
echo "false:$(cron_list)"
ADDONS_DIR=/bootstrap/addons; seed_budget http://actual-mcp-ro:3000/main/mcp; fence_mail_from_cron ""
echo "ro-at-ro:$(cron_list)"
seed_budget http://actual-mcp-rw:3000/main/mcp; fence_mail_from_cron ""
echo "ro-at-rw:$(cron_list)"
seed_crm; fence_mail_from_cron ""
echo "crm-ro:$(cron_list)"
ADDONS_DIR=/w/addons-crm-off; seed_crm; fence_mail_from_cron ""
echo "crm-false:$(cron_list)"
ADDONS_DIR=/w/addons-off
ADDON_MANIFEST_PY=/nope.py; fence_mail_from_cron "" >/dev/null
echo "missing:$(cron_list)"
ADDON_MANIFEST_PY=/bootstrap/addon_manifest.py; ADDONS_DIR=/bootstrap/addons; fence_mail_from_cron ""
echo "back:$(cron_list)"
# A client adds a server after the list was pinned: it isn't on the list until
# the fence runs again (scripts/cron-fence.sh), and is on it after.
seed; fence_mail_from_cron "" >/dev/null
python3 - <<'PY'
import sys
sys.path.insert(0, "/bootstrap")
from pathlib import Path
from profile_config import load, save
c = load(Path("/h/config.yaml"))
c["mcp_servers"]["example"] = {"url": "http://host.docker.internal:7777/mcp"}
save(Path("/h/config.yaml"), c)
PY
# As the scheduler resolves it, every enabled server allowed (include_default_mcp_servers).
echo "client-before:$(python3 -c 'import sys; sys.path.insert(0, "/opt/hermes"); import hermes_yaml as y
from hermes_cli.tools_config import _get_platform_tools
print(",".join(sorted(_get_platform_tools(y.safe_load(open("/h/config.yaml")), "cron"))))')"
fence_mail_from_cron "" >/dev/null
echo "client-after:$(cron_list)"
# A client's own entry at caldav-mcp, under a name that isn't caldav-<slug>.
rm -f /h/.mail-cron-toolsets.json
printf 'mcp_servers:\n  calendar-personal:\n    url: http://caldav-mcp:8080/mcp\n  searxng:\n    url: http://searxng-mcp:8000/mcp\n' > /h/config.yaml
fence_mail_from_cron ""
echo "client-caldav:$(cron_list)"

# cron_fence on a client's entry. seed_marked NAME=URL[=MARK] ... writes those
# servers plus searxng and clears the pinned list.
seed_marked() {
  rm -f /h/.mail-cron-toolsets.json
  python3 - "$@" <<'PY'
import sys
sys.path.insert(0, "/bootstrap")
from pathlib import Path
from profile_config import save
servers = {}
for arg in sys.argv[1:]:
    name, url, *mark = arg.split("=", 2)
    servers[name] = {"url": url}
    if mark:
        servers[name]["cron_fence"] = True if mark[0] == "true" else mark[0]
servers["searxng"] = {"url": "http://searxng-mcp:8000/mcp"}
save(Path("/h/config.yaml"), {"mcp_servers": servers})
PY
}
# unmark NAME takes cron_fence off an entry, keeping the pinned list.
unmark() {
  python3 - "$1" <<'PY'
import sys
sys.path.insert(0, "/bootstrap")
from pathlib import Path
from profile_config import load, save
c = load(Path("/h/config.yaml"))
c["mcp_servers"][sys.argv[1]].pop("cron_fence")
save(Path("/h/config.yaml"), c)
PY
}
MAC=calendar-mac=http://host.docker.internal:7790/mcp
BRIDGE=boundary=http://host.docker.internal:7791/mcp
CALDAV=http://caldav-mcp:8080/mcp
ADDONS_DIR=/bootstrap/addons
seed_marked "$MAC=fenced" "$BRIDGE"; fence_mail_from_cron ""
echo "fenced:$(cron_list)"
# A cron list naming calendar-mac resolves to it, as a job's own list would.
echo "fenced-job:$(python3 -c 'import sys; sys.path.insert(0, "/opt/hermes"); import hermes_yaml as y
from hermes_cli.tools_config import _get_platform_tools
c = y.safe_load(open("/h/config.yaml")); c["platform_toolsets"]["cron"] = ["calendar-mac"]
print(",".join(sorted(_get_platform_tools(c, "cron", include_default_mcp_servers=False))))')"
unmark calendar-mac; fence_mail_from_cron "" >/dev/null
echo "fenced-removed:$(cron_list)"
seed_marked "calendar-personal=$CALDAV=allowed" "caldav-work=$CALDAV=allowed"
fence_mail_from_cron ""
echo "allowed:$(cron_list)"
unmark calendar-personal; unmark caldav-work; fence_mail_from_cron "" >/dev/null
echo "allowed-removed:$(cron_list)"
seed_marked "inbox=http://mail-mcp:8000/mcp=allowed"; fence_mail_from_cron ""
echo "allowed-mail:$(cron_list)"
ADDONS_DIR=/w/addons-off; seed_marked "research=http://gptr-mcp:8000/sse=allowed"; fence_mail_from_cron ""
echo "allowed-other:$(cron_list)"
ADDONS_DIR=/bootstrap/addons
seed_marked "$BRIDGE=yes"; fence_mail_from_cron ""
echo "bad-value:$(cron_list)"
seed_marked "$BRIDGE=true"; fence_mail_from_cron ""
echo "bool-value:$(cron_list)"
# A hand-written list: fenced takes the server out, allowed adds nothing.
seed_marked "calendar-personal=$CALDAV=allowed" "$MAC=fenced"
python3 - <<'PY'
import sys
sys.path.insert(0, "/bootstrap")
from pathlib import Path
from profile_config import load, save
c = load(Path("/h/config.yaml"))
c["platform_toolsets"] = {"cron": ["terminal", "calendar-mac", "searxng"]}
save(Path("/h/config.yaml"), c)
PY
fence_mail_from_cron "" >/dev/null
echo "hand:$(cron_list)"
# Hermes loads a marked entry as it is.
echo "hermes-loads:$(HERMES_HOME=/h python3 -c 'import sys; sys.path.insert(0, "/opt/hermes")
try:  # v1.0.0 moved it to tools/mcp/transport.py
    from tools.mcp.transport import _load_mcp_config
except ImportError:  # v0.23.6
    from tools.mcp.config import _load_mcp_config
print(_load_mcp_config()["calendar-mac"].get("cron_fence"))' 2>/dev/null)"

# The sweep: every profile under profiles/ is fenced, not only the default and
# this bootstrap's own.
. /w/sweep.sh
HERMES_HOME=/w/hh
seed_home() {
  find /w/hh -name .mail-cron-toolsets.json -delete
  for c in /w/hh/config.yaml /w/hh/profiles/api-server/config.yaml /w/hh/profiles/orchestrator/config.yaml; do
    printf 'mcp_servers:\n  mail:\n    url: http://mail-mcp:8000/mcp\n  searxng:\n    url: http://searxng-mcp:8000/mcp\n' > "$c"
  done
}
home_lists() {
  for c in /w/hh/config.yaml /w/hh/profiles/api-server/config.yaml /w/hh/profiles/orchestrator/config.yaml; do
    printf '%s %s\n' "$c" "$(python3 -c 'import sys; sys.path.insert(0, "/opt/hermes"); import hermes_yaml as y
c = (y.safe_load(open(sys.argv[1])) or {}).get("platform_toolsets") or {}
print(",".join(map(str, c.get("cron") or [])))' "$c")"
  done
}
seed_home; PROFILE=api-server BOOTSTRAP_SHARED=1 fence_mail_from_cron_all_profiles >/dev/null
home_lists | sed 's/^/shared:/'
[ ! -e /w/hh/profiles/bare/config.yaml ] && echo "bare-untouched"
seed_home; PROFILE=api-server BOOTSTRAP_SHARED=0 fence_mail_from_cron_all_profiles >/dev/null
home_lists | sed 's/^/own:/'
EOF

out="$(docker run --rm --entrypoint /bin/sh -e HOST_IDS="$(id -u):$(id -g)" \
  -v "$ROOT/addons:/bootstrap/addons:ro" \
  -v "$ROOT/compose/hermes/profile_config.py:/bootstrap/profile_config.py:ro" \
  -v "$ROOT/compose/hermes/cron_fence.py:/bootstrap/cron_fence.py:ro" \
  -v "$ROOT/scripts/lib/addon_manifest.py:/bootstrap/addon_manifest.py:ro" \
  -v "$ROOT/scripts/lib/addonspec:/bootstrap/addonspec:ro" \
  -v "$work:/w" -v "$work/home:/h" "$IMAGE" /w/run.sh 2>&1)" || fail "fence run failed: $out"

expect() { printf '%s\n' "$out" | grep -qx -- "$1" || fail "$2 (output: $out)"; }
# Hermes' cron toolsets without browser, as the fence reads them from the image.
core="$(printf '%s\n' "$out" | sed -n 's/^true:\(.*\),gptr,searxng$/\1/p')"
[ -n "$core" ] || fail "cron true pins the core toolsets plus gptr and searxng (output: $out)"
case ",$core," in *,browser,*) fail "the pinned list holds browser: $core" ;; esac
case ",$core," in *,terminal,*) ;; *) fail "the pinned list lost Hermes' other cron toolsets: $core" ;; esac
printf '%s\n' "$out" | grep -q '^resolves:.*browser' && fail "Hermes still resolves browser for cron (output: $out)"
printf '%s\n' "$out" | grep -q '^resolves:.*terminal' || fail "Hermes resolves the pinned list (output: $out)"
expect "false:$core,searxng" "cron false pins a cron list without gptr"
expect "ro-at-ro:$core,budget-main,searxng" "a budget (cron ro) registered at its ro URL stays in cron"
expect "ro-at-rw:$core,searxng" "a budget (cron ro) registered at its rw URL is fenced"
expect "crm-ro:$core,crm-main,searxng" "Twenty (cron true) leaves crm-* entries in cron"
expect "crm-false:$core,searxng" "an instances add-on with cron false fences crm-main"
expect "missing:$core,searxng" "a missing module keeps the list it wrote"
expect "back:$core,crm-main,searxng" "crm-main comes back once the manifest allows cron; browser stays out"
printf '%s\n' "$out" | grep -q '^client-before:.*searxng' || fail "client-before resolved nothing (output: $out)"
printf '%s\n' "$out" | grep -q '^client-before:.*example' \
  && fail "a server added after the pin reached cron before the fence ran again (output: $out)"
expect "client-after:$core,example,gptr,searxng" "a server added after the pin is on the list once the fence runs again"
expect "client-caldav:$core,searxng" "a client's entry at caldav-mcp under its own name is fenced"
expect "fenced:$core,boundary,searxng" "calendar-mac marked fenced is off the list; the unmarked bridge stays"
expect "fenced-job:calendar-mac" "a cron list naming a fenced calendar-mac resolves to it"
expect "fenced-removed:$core,boundary,calendar-mac,searxng" "removing the mark puts calendar-mac back"
expect "allowed:$core,calendar-personal,searxng" "a client's CalDAV entry marked allowed is in cron; caldav-<slug> is not"
expect "allowed-removed:$core,searxng" "removing the mark takes the CalDAV entry out again"
expect "allowed-mail:$core,searxng" "allowed is refused at a mail address"
expect "allowed-other:$core,searxng" "allowed is refused at an add-on without cronClientAllow"
expect "bad-value:$core,searxng" "an unknown cron_fence value fences the server"
expect "bool-value:$core,searxng" "a YAML boolean cron_fence fences the server"
expect "hand:terminal,searxng" "a hand-written list loses a fenced server and gains no allowed one"
expect "hermes-loads:fenced" "Hermes loads an entry carrying cron_fence"
expect "WARNING: cron_fence: allowed refused for caldav-work on default: the stack manages this entry; it stays out of cron" \
  "the log names the stack's own entry"
expect "WARNING: cron_fence: allowed refused for inbox on default: it is at a mail or Messages address; it stays out of cron" \
  "the log names a mail address"
expect "WARNING: cron_fence: allowed refused for research on default: its add-on doesn't let clients allow it in cron; it stays out of cron" \
  "the log names an add-on without cronClientAllow"
expect "WARNING: cron_fence on boundary (default) is not fenced or allowed; it stays out of cron" \
  "the log names an unknown value"
expect "old-pin:$core,searxng" "a list an earlier bootstrap pinned is rewritten without browser"
expect "own-bundle:$core,searxng" "a hand-written hermes-cron is replaced by its toolsets without browser"
expect "own-browser:terminal,searxng" "browser is taken out of a hand-written list"
expect "own-no-mcp:terminal,web,searxng" "a hand-written list naming no MCP server gets the unfenced ones"
expect "own-prefixed:terminal,mcp-searxng" "mcp-mail comes off a hand-written list; mcp-searxng counts as a named server"
expect "own-idempotent" "a second run leaves a hand-written list alone"
expect "shared:/w/hh/config.yaml $core,searxng" "the sweep fences the default profile"
expect "shared:/w/hh/profiles/api-server/config.yaml $core,searxng" "the sweep fences the bootstrap's own profile"
expect "shared:/w/hh/profiles/orchestrator/config.yaml $core,searxng" "the sweep fences an agent profile from make agent-create"
expect "bare-untouched" "a profile without config.yaml is skipped, not created"
expect "own:/w/hh/profiles/api-server/config.yaml $core,searxng" "a bootstrap not running the shared steps fences its own profile"
expect "own:/w/hh/profiles/orchestrator/config.yaml " "a bootstrap not running the shared steps leaves other profiles to the one that does"
echo "ok: image ($IMAGE)"
