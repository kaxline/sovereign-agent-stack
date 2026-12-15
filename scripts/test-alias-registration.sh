#!/bin/sh
# shellcheck disable=SC2034  # read by the eval'd bootstrap functions
# shellcheck disable=SC2154  # calls is set by got (lib/testkit.sh)
# shellcheck disable=SC2015  # "A && B || fail" is the check: fail runs when either test is false
# shellcheck disable=SC2016  # the expected headers hold a literal ${ALIAS_<SLUG>_API_KEY}
# Connected email-alias accounts (<data root>/addons/email-alias/instances) as
# Hermes MCP entries: addon_manifest.py instances-plan on a synthetic store
# with the real manifest, the cron fence, and the bootstrap's
# register_addon_instance_servers with the testkit's stubbed writers. An addy
# account with no url or domain gets no X-Alias-Url or X-Alias-Domain header;
# a SimpleLogin account with both gets both. The key file's content is never
# printed: headers carry ${ALIAS_<SLUG>_API_KEY}.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
bootstrap="${ROOT}/compose/hermes/bootstrap-api-profile.sh"
manifest_py="${ROOT}/scripts/lib/addon_manifest.py"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
data="${tmp}/addon-data"
idir="${data}/email-alias/instances"
mkdir -p "$idir" "${data}/email-alias/secrets"
printf '{"service": "addy"}\n' > "${idir}/home.json"
printf '{"service": "simplelogin", "url": "https://sl.example.com", "domain": "d.example.com", "extra_mailbox": "b@example.org"}\n' \
  > "${idir}/work.json"
printf 'key-never-printed-home' > "${data}/email-alias/secrets/home.api_key"
printf 'key-never-printed-work' > "${data}/email-alias/secrets/work.api_key"

URL="http://alias-mcp:8080/mcp"
TOOLS="alias_create alias_list alias_disable"
ON="EMAIL_ALIAS_ENABLED=1"
plan() { env "$ON" python3 "$manifest_py" instances-plan "${ROOT}/addons" "$data" "$1" 2> "${tmp}/plan.err"; }
line() { plan "$1" | grep "^$2|" || true; }
field() { printf '%s' "$1" | cut -d'|' -f"$2"; }
hdr() { python3 -c 'import json,sys; h=json.loads(sys.argv[1] or "{}"); print(json.dumps(h, sort_keys=True))' "$1"; }

[ -f "${ROOT}/addons/email-alias/addon.json" ] || fail "addons/email-alias/addon.json is missing"
case "$(plan default)" in *key-never-printed*) fail "the plan prints a key" ;; esac
[ ! -s "${tmp}/plan.err" ] || fail "instances-plan warned: $(cat "${tmp}/plan.err")"

l="$(line default 'alias-\*')"
[ "$(field "$l" 3)" = 1 ] && [ "$(field "$l" 5)" = API_KEY ] && [ "$(field "$l" 10)" = EMAIL_ALIAS_ENABLED ] \
  || fail "the add-on line ($l)"

for prof in default browser; do
  l="$(line "$prof" alias-home)"
  [ "$(field "$l" 3)" = 1 ] && [ "$(field "$l" 4)" = "$URL" ] && [ "$(field "$l" 13)" = "$TOOLS" ] \
    || fail "${prof}: alias-home is on at ${URL} with the three tools ($l)"
  [ "$(hdr "$(field "$l" 14)")" = '{"X-Alias-Key": "${ALIAS_HOME_API_KEY}", "X-Alias-Service": "addy"}' ] \
    || fail "${prof}: alias-home's headers leave out the empty url, domain and mailbox ($(field "$l" 14))"
  l="$(line "$prof" alias-work)"
  [ "$(field "$l" 3)" = 1 ] && [ "$(hdr "$(field "$l" 14)")" = '{"X-Alias-Domain": "d.example.com", "X-Alias-Extra-Mailbox": "b@example.org", "X-Alias-Key": "${ALIAS_WORK_API_KEY}", "X-Alias-Service": "simplelogin", "X-Alias-Url": "https://sl.example.com"}' ] \
    || fail "${prof}: alias-work carries every header ($l)"
done
l="$(line api-server alias-home)"
[ "$(field "$l" 3)" = 0 ] && [ "$(field "$l" 10)" = "profile not in the manifest's mcp.profiles" ] \
  || fail "api-server gets no alias entry ($l)"

ON="EMAIL_ALIAS_ENABLED=0"
l="$(line default alias-home)"
[ "$(field "$l" 3)" = 0 ] || fail "flag off turns the accounts off ($l)"
echo "ok: instances-plan"

fence="$(python3 - "${ROOT}/addons" "$data" "$manifest_py" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[3]).parent))
import addon_manifest as am
names, urls = am.cron_fence(Path(sys.argv[1]), {}, data_dir=Path(sys.argv[2]))
print(" ".join(n for n in names if n.startswith("alias-")) + "|" + " ".join(u for u in urls if "alias-mcp" in u))
PY
)"
[ "$fence" = "alias-home alias-work|${URL}" ] || fail "cron is fenced from every account (got $fence)"
echo "ok: cron fence"

registration_harness
trap 'rm -rf "$tmp" "$REG_TMP"' EXIT
load_fns "$bootstrap" addon_instances_plan register_addon_instance_servers addon_instances_warn_none \
  install_instance_key
ADDON_DATA_DIR="$data"
EMAIL_ALIAS_ENABLED=1
export EMAIL_ALIAS_ENABLED
register_addon_instance_servers ""
got 'alias-|ALIAS_'
# Only the .env write may hold the key; the entries carry a reference.
case "$(printf '%s\n' "$calls" | grep -v '^env:')" in
  *key-never-printed*) fail "a key reached an MCP entry ($calls)" ;;
esac
case "$calls" in
  *"headers:default:alias-home:${URL}:"*"${TOOLS}"*) ;;
  *) fail "alias-home registers with headers and the three tools ($calls)" ;;
esac
case "$calls" in
  *"env:default:ALIAS_HOME_API_KEY=key-never-printed-home"*) ;;
  *) fail "alias-home's key goes into the profile's .env as ALIAS_HOME_API_KEY ($calls)" ;;
esac
register_addon_instance_servers api-server
got 'alias-|ALIAS_'
case "$calls" in *"headers:api-server:alias-"*) fail "api-server registers an alias entry ($calls)" ;; esac
echo "ok: register_addon_instance_servers (stubs)"
