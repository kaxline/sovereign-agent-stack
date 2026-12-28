#!/bin/sh
# hermes-*-bootstrap: when the stamp skips a run, and what a full run spawns.
#
# Runs the whole bootstrap against a scratch HERMES_HOME with stub `hermes` and
# `python3` on PATH. The stubs write no config, so a second run sees the same
# state as the first. The python3 stub passes `-c` through to the real one
# (sha256_stdin's fallback) and records each config_flush queue.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
bootstrap="${ROOT}/compose/hermes/bootstrap-api-profile.sh"
REAL_PYTHON="$(command -v python3)"
# The image's /bin/sh is dash; use it here too when it is installed.
BOOTSTRAP_SH="${BOOTSTRAP_SH:-$(command -v dash || echo sh)}"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
home="${tmp}/home"
mkdir -p "${tmp}/bin" "${tmp}/bootstrap" "${tmp}/addon-data/twenty/instances" \
  "${tmp}/addon-data/twenty/secrets" "${tmp}/addon-data/caldav/instances" \
  "${home}/profiles/api-server" "${home}/profiles/browser" "${home}/profiles/worker"
printf 'model:\n  default: test\n' > "${home}/config.yaml"
printf 'synthetic\n' > "${home}/profiles/api-server/SOUL.md"
printf 'synthetic\n' > "${home}/profiles/browser/SOUL.md"
# worker is a profile without a config.yaml yet: SOUL.md is what
# `hermes profile create` leaves, and enough for Hermes to list it.
printf 'synthetic\n' > "${home}/profiles/worker/SOUL.md"
printf 'API_SERVER_KEY=api-key\n' > "${tmp}/bootstrap/api-server.env"
printf 'API_SERVER_KEY=browser-key\n' > "${tmp}/bootstrap/browser.env"

cat > "${tmp}/bin/hermes" <<EOF
#!/bin/sh
echo "hermes \$*" >> "${tmp}/spawns"
exit 0
EOF

cat > "${tmp}/bin/python3" <<EOF
#!/bin/sh
[ "\${1:-}" = "-c" ] && exec "$REAL_PYTHON" "\$@"
# A script file (profile_config.py) brings no stdin to read.
if [ "\${1:-}" != "-" ]; then echo "python3" >> "${tmp}/spawns"; exit 0; fi
script="\$(cat)"
case "\$script" in
  *set_config_value*)
    echo "flush" >> "${tmp}/spawns"
    cat "\$3" >> "${tmp}/queue"
    exit "\${FLUSH_EXIT:-0}"
    ;;
esac
echo "python3" >> "${tmp}/spawns"
exit 0
EOF
chmod +x "${tmp}/bin/hermes" "${tmp}/bin/python3"

# run <profile> [VAR=value...]; leaves the log in $tmp/out
run() {
  _profile="$1"
  shift
  : > "${tmp}/spawns"
  : > "${tmp}/queue"
  _shared=1
  [ "$_profile" = browser ] && _shared=0
  _status=0
  env -i PATH="${tmp}/bin:/usr/bin:/bin:/usr/local/bin" \
    HERMES_HOME="$home" \
    HERMES_PROFILES_SH="${ROOT}/scripts/lib/hermes_profiles.sh" \
    HERMES_API_PROFILE_NAME="$_profile" \
    BOOTSTRAP_API_ENV="${tmp}/bootstrap/${_profile}.env" \
    ADDON_DATA_DIR="${tmp}/addon-data" \
    HERMES_BOOTSTRAP_SHARED="$_shared" \
    HERMES_AGENT_IMAGE_TAG=v0.22.5 \
    "$@" \
    "$BOOTSTRAP_SH" "$bootstrap" > "${tmp}/out" 2>&1 || _status=$?
  return "$_status"
}

skipped() { grep -q 'unchanged since the last run; skipping' "${tmp}/out"; }

# expect_skip|expect_full <message> <profile> [VAR=value...]
expect_skip() {
  _msg="$1"
  shift
  run "$@" || fail "${_msg} (exited non-zero)"
  skipped || fail "$_msg"
}
expect_full() {
  _msg="$1"
  shift
  run "$@" || fail "${_msg} (exited non-zero)"
  if skipped; then fail "$_msg"; fi
}
count() { grep -c "^$1" "${tmp}/spawns" || true; }

# A first run is full, sets every profile's keys in one flush per batch, and
# never starts the hermes CLI when its profile exists.
run api-server || fail "first api-server run exited non-zero: $(tail -5 "${tmp}/out")"
skipped && fail "first run skipped"
[ "$(count hermes)" = 0 ] || fail "expected no hermes call, got: $(grep ^hermes "${tmp}/spawns" | tr '\n' ';')"
for profile in "" api-server worker; do
  grep -q "^${profile}	terminal.backend	ssh$" "${tmp}/queue" || fail "terminal.backend not queued for '${profile:-default}'"
done
grep -q "^api-server	agent.max_turns	20$" "${tmp}/queue" || fail "agent.max_turns not queued"
[ -s "${home}/.bootstrap-stamps/api-server" ] || fail "no api-server stamp"
[ -s "${home}/.bootstrap-stamps/state" ] || fail "no state stamp"
grep -q '"running"' "${home}/profiles/api-server/gateway_state.json" || fail "gateway not marked running"

# Unchanged: skipped, nothing spawned, gateway still marked.
rm -f "${home}/profiles/api-server/gateway_state.json"
run api-server || fail "second api-server run exited non-zero"
skipped || fail "unchanged run was not skipped: $(tail -5 "${tmp}/out")"
if ! { [ "$(count hermes)" = 0 ] && [ "$(count flush)" = 0 ] && [ "$(count python3)" = 0 ]; }; then
  fail "skipped run spawned: $(tr '\n' ';' < "${tmp}/spawns")"
fi
grep -q '"running"' "${home}/profiles/api-server/gateway_state.json" || fail "skipped run did not mark the gateway"

# The browser bootstrap touches its own profile only.
run browser || fail "first browser run exited non-zero: $(tail -5 "${tmp}/out")"
skipped && fail "first browser run skipped"
others="$(grep -v '^browser	' "${tmp}/queue" || true)"
[ -z "$others" ] || fail "browser run queued keys for other profiles: $(echo "$others" | cut -f1,2 | tr '\n' ';')"
grep -q '^browser	model.max_tokens	1024$' "${tmp}/queue" || fail "browser model.max_tokens not queued"

# Both are skipped after the browser run recorded the shared state.
expect_skip "api-server not skipped after the browser run" api-server
expect_skip "browser not skipped on its second run" browser

# Hermes' stage2 hook appends a generated API_SERVER_KEY to the default .env on
# boot when there is none. That line is not a change, a full run keeps it, and
# any other key, or the same key in a named profile, is a change.
printf 'API_SERVER_KEY=generated-by-hermes\n' >> "${home}/.env"
expect_skip "a generated API_SERVER_KEY in the default .env forced a full run" api-server
expect_skip "a generated API_SERVER_KEY in the default .env forced a browser run" browser
expect_full "forced run was skipped" api-server HERMES_BOOTSTRAP_FORCE=1
grep -qx 'API_SERVER_KEY=generated-by-hermes' "${home}/.env" || fail "a full run removed the generated API_SERVER_KEY"
expect_full "run after the forced one was skipped" api-server
expect_skip "api-server not skipped with the generated key in place" api-server
printf 'API_SERVER_KEY_NOTE=x\n' >> "${home}/.env"
expect_full "another key in the default .env was skipped" api-server
sed 's/^API_SERVER_KEY=.*/API_SERVER_KEY=changed/' "${home}/profiles/api-server/.env" > "${tmp}/env"
cat "${tmp}/env" > "${home}/profiles/api-server/.env"
expect_full "a changed API_SERVER_KEY in a named profile was skipped" api-server

# A missing profile is created, also when a longer name contains it.
mkdir -p "${home}/profiles/api-server-2"
printf 'synthetic\n' > "${home}/profiles/api-server-2/SOUL.md"
mv "${home}/profiles/api-server" "${tmp}/kept"
run api-server || fail "run without the profile exited non-zero: $(tail -5 "${tmp}/out")"
grep -qx 'hermes profile create api-server --clone' "${tmp}/spawns" || fail "a missing profile was not created"
rm -rf "${home}/profiles/api-server" "${home}/profiles/api-server-2"
mv "${tmp}/kept" "${home}/profiles/api-server"
expect_full "restored profile was skipped" api-server
expect_skip "api-server not skipped after restoring the profile" api-server

# A changed input runs the full bootstrap.
run api-server HERMES_API_MAX_TURNS=21 || fail "changed-env run exited non-zero"
skipped && fail "changed environment was skipped"
grep -q "^api-server	agent.max_turns	21$" "${tmp}/queue" || fail "changed agent.max_turns not queued"
run api-server || fail "api-server rerun exited non-zero"
skipped && fail "reverted environment was skipped"
expect_skip "api-server not skipped after re-stamping" api-server

printf 'API_SERVER_KEY=rotated\n' > "${tmp}/bootstrap/api-server.env"
expect_full "changed api-server.env was skipped" api-server
printf '{"url": "https://dav.example.com/", "username": "sam@example.com"}\n' \
  > "${tmp}/addon-data/caldav/instances/personal.json"
expect_full "new CalDAV account was skipped" api-server
tw="${tmp}/addon-data/twenty"
printf '{"url": "http://twenty-server:3000", "access": "write"}\n' > "${tw}/instances/main.json"
printf 'key-a' > "${tw}/secrets/main.key_rw"
touch -t 202601010000 "${tw}/secrets/main.key_rw"
expect_full "new Twenty workspace was skipped" api-server
printf 'key-b' > "${tw}/secrets/main.key_rw"
touch -t 202601010000 "${tw}/secrets/main.key_rw"
expect_skip "a key file with the same name and mtime counts as unchanged" api-server
touch -t 202601010001 "${tw}/secrets/main.key_rw"
expect_full "rotated Twenty key (new mtime) was skipped" api-server
grep -q 'key-' "${home}/.bootstrap-stamps/api-server" && fail "the stamp holds a key"
printf '{"url": "http://twenty-server:3000", "access": "read"}\n' > "${tw}/instances/main.json"
expect_full "changed Twenty workspace access was skipped" api-server
rm "${tw}/instances/main.json" "${tw}/secrets/main.key_rw"
expect_full "removed Twenty workspace was skipped" api-server

# The web-browser token is copied into each attended profile's .env, so a
# replaced token file (new mtime, same path) must rerun the bootstrap.
tok="${tmp}/web-browser-agent"
printf 'tok-a' > "$tok"
touch -t 202601010000 "$tok"
expect_full "new web-browser token file was skipped" api-server WEB_BROWSER_TOKEN_FILE="$tok"
expect_skip "an unchanged web-browser token file was not skipped" api-server WEB_BROWSER_TOKEN_FILE="$tok"
touch -t 202601010001 "$tok"
expect_full "replaced web-browser token file was skipped" api-server WEB_BROWSER_TOKEN_FILE="$tok"
grep -q 'tok-' "${home}/.bootstrap-stamps/api-server" && fail "the stamp holds the token"
rm "$tok"
expect_full "removed web-browser token file was skipped" api-server WEB_BROWSER_TOKEN_FILE="$tok"
# Back to the default environment for the cases below.
expect_full "default token path was skipped" api-server

# Config changed outside the bootstrap, or a profile added: full run.
expect_skip "api-server not skipped before the config edit" api-server
printf 'model:\n  default: edited\n' > "${home}/config.yaml"
expect_full "hand-edited config.yaml was skipped" api-server
# A folder that is not a profile yet (a memories/ bind-mount target) changes
# nothing and gets nothing written into it.
mkdir -p "${home}/profiles/shell/memories"
expect_skip "a folder that is not a profile forced a full run" api-server
run api-server HERMES_BOOTSTRAP_FORCE=1 || fail "forced run exited non-zero"
grep -q "^shell	" "${tmp}/queue" && fail "the bootstrap queued keys for a folder that is not a profile"
mkdir -p "${home}/profiles/new-worker"
printf 'synthetic\n' > "${home}/profiles/new-worker/SOUL.md"
expect_full "new profile was skipped" api-server
grep -q "^new-worker	terminal.backend	ssh$" "${tmp}/queue" || fail "new profile not swept"

# Forced.
expect_full "HERMES_BOOTSTRAP_FORCE=1 was skipped" api-server HERMES_BOOTSTRAP_FORCE=1

# A failed flush fails the run and leaves no stamp, so the next start retries.
run api-server HERMES_BOOTSTRAP_FORCE=1 FLUSH_EXIT=1 && fail "failed flush exited zero"
[ -e "${home}/.bootstrap-stamps/api-server" ] && fail "failed run left a stamp"
expect_full "run after a failed one was skipped" api-server

# HERMES_BOOTSTRAP_ONLY=cron-fence (scripts/cron-fence.sh) runs only the fence,
# one python3 per profile with a config.yaml, and leaves the stamps alone.
printf 'model:\n  default: test\n' > "${home}/profiles/worker/config.yaml"
expect_full "run after adding worker's config.yaml was skipped" api-server
stamps="$(cat "${home}/.bootstrap-stamps/api-server" "${home}/.bootstrap-stamps/state")"
fence_only() {
  run api-server HERMES_BOOTSTRAP_ONLY=cron-fence "$@"
}
fence_only || fail "fence-only run exited non-zero: $(tail -5 "${tmp}/out")"
if ! { [ "$(count hermes)" = 0 ] && [ "$(count flush)" = 0 ] && [ "$(count python3)" = 2 ]; }; then
  fail "fence-only run should spawn two fences (default, worker), spawned: $(tr '\n' ';' < "${tmp}/spawns")"
fi
fence_only HERMES_CRON_FENCE_PROFILE=worker || fail "fence-only run for worker exited non-zero"
[ "$(count python3)" = 1 ] || fail "fence-only run for worker spawned: $(tr '\n' ';' < "${tmp}/spawns")"
fence_only HERMES_CRON_FENCE_PROFILE=default || fail "fence-only run for default exited non-zero"
[ "$(count python3)" = 1 ] || fail "fence-only run for default spawned: $(tr '\n' ';' < "${tmp}/spawns")"
_rc=0; fence_only HERMES_CRON_FENCE_PROFILE=browser || _rc=$?
[ "$_rc" = 3 ] || fail "a profile without config.yaml should exit 3, got ${_rc}"
_rc=0; fence_only HERMES_CRON_FENCE_PROFILE=../x || _rc=$?
[ "$_rc" = 2 ] || fail "a bad profile name should exit 2, got ${_rc}"
_rc=0; run api-server HERMES_BOOTSTRAP_ONLY=everything || _rc=$?
[ "$_rc" = 2 ] || fail "an unknown HERMES_BOOTSTRAP_ONLY should exit 2, got ${_rc}"
[ "$(cat "${home}/.bootstrap-stamps/api-server" "${home}/.bootstrap-stamps/state")" = "$stamps" ] \
  || fail "fence-only runs changed the stamps"

printf 'OK bootstrap stamp\n'
