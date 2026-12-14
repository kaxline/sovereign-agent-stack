#!/usr/bin/env bash
# Buzz host scripts against fake env files and stub binaries; nothing here
# contacts a relay. Covers buzz_relay_port and buzz_key_state in lib/buzz.sh,
# buzz-admin.sh reading the Buzz checkout's .env without running it, and
# agent-attach-buzz.sh passing the relay URL to the container unchanged.
#
#   bash scripts/test-buzz-host.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

failed=0
check() {
  local label="$1" got="$2" want="$3"
  if [[ "$got" == "$want" ]]; then
    echo "ok: ${label}"
  else
    echo "FAIL: ${label}: got '${got}', want '${want}'"
    failed=1
  fi
}

# --- lib/buzz.sh ------------------------------------------------------------

mkdir -p "${tmp}/stack/scripts"
cp -R "${ROOT}/scripts/lib" "${tmp}/stack/scripts/lib"
(
  cd "${tmp}/stack"
  # shellcheck disable=SC2329  # lib/buzz.sh calls die
  die() { printf 'error: %s\n' "$*" >&2; exit 1; }
  # shellcheck source=lib/env.sh
  source scripts/lib/env.sh
  # shellcheck source=lib/buzz.sh
  source scripts/lib/buzz.sh

  check "port from ws://localhost:3000" "$(buzz_relay_port ws://localhost:3000)" 3000
  check "port from ws://127.0.0.1:4100/" "$(buzz_relay_port ws://127.0.0.1:4100/)" 4100
  check "port from wss://relay.example.com" "$(buzz_relay_port wss://relay.example.com)" 3000
  check "port from empty URL" "$(buzz_relay_port '')" 3000
  : > .env
  check "port with BUZZ_RELAY_URL unset" "$(buzz_relay_port)" 3000
  printf 'BUZZ_RELAY_URL=ws://localhost:3900\n' > .env
  check "port from .env" "$(buzz_relay_port)" 3900

  k="${tmp}/key.env"
  check "key state, no file" "$(buzz_key_state "${tmp}/absent.env")" missing
  printf 'OTHER=1\n' > "$k"
  check "key state, no line" "$(buzz_key_state "$k")" missing
  printf 'BUZZ_PRIVATE_KEY=\n' > "$k"
  check "key state, empty" "$(buzz_key_state "$k")" placeholder
  printf 'BUZZ_PRIVATE_KEY=""\n' > "$k"
  check "key state, quoted empty" "$(buzz_key_state "$k")" placeholder
  printf "BUZZ_PRIVATE_KEY=''\n" > "$k"
  check "key state, single-quoted empty" "$(buzz_key_state "$k")" placeholder
  printf 'BUZZ_PRIVATE_KEY=CHANGE_ME\n' > "$k"
  check "key state, placeholder" "$(buzz_key_state "$k")" placeholder
  printf 'BUZZ_PRIVATE_KEY="CHANGE_ME"\n' > "$k"
  check "key state, quoted placeholder" "$(buzz_key_state "$k")" placeholder
  printf 'BUZZ_PRIVATE_KEY=nsec1examplekey\n' > "$k"
  check "key state, real" "$(buzz_key_state "$k")" set
  [[ "$failed" -eq 0 ]]
) || failed=1

# --- buzz-admin.sh: reads the checkout's .env, never runs it ----------------

stack="${tmp}/admin-stack"
buzz="${tmp}/buzz"
mkdir -p "${stack}/scripts" "${buzz}/crates/buzz-admin" "${buzz}/target/release"
cp -R "${ROOT}/scripts/lib" "${stack}/scripts/lib"
cp "${ROOT}/scripts/buzz-admin.sh" "${stack}/scripts/"
: > "${buzz}/Cargo.toml"
cat > "${buzz}/target/release/buzz-admin" <<'EOF'
#!/bin/sh
echo "DATABASE_URL=${DATABASE_URL:-}"
echo "REDIS_URL=${REDIS_URL:-}"
echo "BUZZ_RELAY_PRIVATE_KEY=${BUZZ_RELAY_PRIVATE_KEY:-}"
echo "RELAY_URL=${RELAY_URL:-}"
echo "UNRELATED=${UNRELATED:-}"
EOF
chmod +x "${buzz}/target/release/buzz-admin"
printf 'BUZZ_LOCAL_DIR_PATH=%s\n' "$buzz" > "${stack}/.env"
cat > "${buzz}/.env" <<EOF
DATABASE_URL="postgres://buzz@localhost/buzz"
REDIS_URL=redis://localhost:6379
BUZZ_RELAY_PRIVATE_KEY='relay-secret'
RELAY_URL=ws://127.0.0.1:4100
UNRELATED=x
TOUCHED=\$(touch ${tmp}/ran)
EOF
out="$(env -u DATABASE_URL -u REDIS_URL -u RELAY_URL REDIS_URL=redis://kept \
  bash "${stack}/scripts/buzz-admin.sh" list-members 2>&1)" || {
  echo "FAIL: buzz-admin.sh exited non-zero"
  printf '%s\n' "$out"
  failed=1
}
check "admin DATABASE_URL" "$(grep '^DATABASE_URL=' <<< "$out")" "DATABASE_URL=postgres://buzz@localhost/buzz"
check "admin REDIS_URL" "$(grep '^REDIS_URL=' <<< "$out")" "REDIS_URL=redis://localhost:6379"
check "admin BUZZ_RELAY_PRIVATE_KEY" "$(grep '^BUZZ_RELAY_PRIVATE_KEY=' <<< "$out")" "BUZZ_RELAY_PRIVATE_KEY=relay-secret"
check "admin RELAY_URL" "$(grep '^RELAY_URL=' <<< "$out")" "RELAY_URL=ws://127.0.0.1:4100"
check "admin leaves other keys" "$(grep '^UNRELATED=' <<< "$out")" "UNRELATED="
check "admin does not run the .env" "$([[ -e "${tmp}/ran" ]] && echo ran || echo not-run)" not-run
check "admin loopback note uses the URL's port" \
  "$(grep -c "NOTE: 'localhost:4100' is a separate community" <<< "$out")" 1

# A key the checkout's .env leaves empty keeps the exported value.
printf 'RELAY_URL=\n' > "${buzz}/.env"
out="$(RELAY_URL=ws://localhost:3000 bash "${stack}/scripts/buzz-admin.sh" list-members 2>&1)"
check "admin keeps exported RELAY_URL" "$(grep '^RELAY_URL=' <<< "$out")" "RELAY_URL=ws://localhost:3000"
check "admin loopback note at 3000" \
  "$(grep -c "NOTE: '127.0.0.1:3000' is a separate community" <<< "$out")" 1

# --- agent-attach-buzz.sh: secrets stay off command lines ------------------

mkdir -p "${tmp}/bin"
# The stubs log their arguments one per line, then the values they received
# through the environment.
cat > "${tmp}/bin/docker" <<'EOF'
#!/bin/sh
printf '%s\n' "$@" > "$DOCKER_LOG"
printf 'env BUZZ_PRIVATE_KEY=%s\nenv BUZZ_RELAY_URL=%s\n' \
  "${BUZZ_PRIVATE_KEY:-}" "${BUZZ_RELAY_URL:-}" >> "$DOCKER_LOG"
EOF
cat > "${tmp}/bin/psql" <<'EOF'
#!/bin/sh
printf '%s\n' "$@" > "$PSQL_LOG"
printf 'env PGPASSWORD=%s\n' "${PGPASSWORD:-}" >> "$PSQL_LOG"
EOF
chmod +x "${tmp}/bin/docker" "${tmp}/bin/psql"
fns=""
for name in is_uuid hermes_buzz dburl_part resolve_channel_id; do
  fn="$(awk -v n="$name" '$0 ~ "^" n "\\(\\) \\{" { on = 1 } on { print } on && /^\}/ { exit }' \
    "${ROOT}/scripts/agent-attach-buzz.sh")"
  [[ -n "$fn" ]] || { echo "FAIL: ${name} not found in agent-attach-buzz.sh"; failed=1; }
  fns+="${fn}"$'\n'
done
(
  eval "$fns"
  key="nsec1stubagentkeynotreal"
  export DOCKER_LOG="${tmp}/docker.log" PSQL_LOG="${tmp}/psql.log"
  PATH="${tmp}/bin:${PATH}"
  hermes_buzz "$key" ws://localhost:3000 channels list
  check "hermes_buzz no argument holds the key" "$(grep -v '^env ' "$DOCKER_LOG" | grep -c -F "$key")" 0
  check "hermes_buzz passes the key by name" "$(grep -c -x -- 'BUZZ_PRIVATE_KEY' "$DOCKER_LOG")" 1
  check "hermes_buzz key in the environment" "$(grep -c -x "env BUZZ_PRIVATE_KEY=${key}" "$DOCKER_LOG")" 1
  check "hermes_buzz relay URL" "$(grep '^env BUZZ_RELAY_URL=' "$DOCKER_LOG")" "env BUZZ_RELAY_URL=ws://localhost:3000"

  check "dburl_part url" "$(printf 'postgres://buzz:p%%40ss@db:5432/buzz?sslmode=disable' | dburl_part url)" \
    "postgres://buzz@db:5432/buzz?sslmode=disable"
  check "dburl_part password" "$(printf 'postgres://buzz:p%%40ss@db:5432/buzz' | dburl_part password)" "p@ss"
  check "dburl_part no password" "$(printf 'postgres://db/buzz' | dburl_part url)" "postgres://db/buzz"

  # Name lookup through psql: the password goes in PGPASSWORD only.
  bz="${tmp}/buzz-db"
  mkdir -p "$bz"
  printf 'DATABASE_URL=postgres://buzz:s3cretpw@db:5432/buzz\n' > "${bz}/.env"
  # shellcheck disable=SC2329  # called by resolve_channel_id
  env_get() { [[ "$1" == BUZZ_LOCAL_DIR_PATH ]] && printf '%s' "$bz"; }
  # shellcheck disable=SC2329  # called by resolve_channel_id
  resolve_dir_path() { printf '%s' "$1"; }
  # shellcheck disable=SC2329  # called by resolve_channel_id
  env_get_file() { sed -n "s/^$2=//p" "$1"; }
  # shellcheck disable=SC2329  # called by resolve_channel_id
  svc_running() { return 1; }
  resolve_channel_id Welcome "$key" ws://localhost:3000 || true
  check "psql no argument holds the password" "$(grep -v '^env ' "$PSQL_LOG" | grep -c s3cretpw)" 0
  check "psql gets the URL without the password" "$(grep -c -x 'postgres://buzz@db:5432/buzz' "$PSQL_LOG")" 1
  check "psql password in PGPASSWORD" "$(grep -c -x 'env PGPASSWORD=s3cretpw' "$PSQL_LOG")" 1
  [[ "$failed" -eq 0 ]]
) || failed=1

# --- s6/buzz-localhost-proxy: loopback is the URL's host --------------------
# On this host /bootstrap/buzz-localhost-proxy.py is missing, so `run` stops
# at that check instead of starting the proxy.

proxy_dir="${ROOT}/compose/hermes/s6/buzz-localhost-proxy"
proxy_run="${proxy_dir}/run"
for url in ws://localhost.example.com:3000 wss://relay.example.com/localhost ws://127.0.0.1.example.com; do
  out="$(HERMES_BUZZ_ENABLED=1 BUZZ_RELAY_URL="$url" bash "$proxy_run" 2>&1 || true)"
  check "proxy skips ${url}" "$(grep -c 'is not loopback' <<< "$out")" 1
done
for url in ws://localhost:3000 ws://LOCALHOST:4100/path ws://127.0.0.1; do
  out="$(HERMES_BUZZ_ENABLED=1 BUZZ_RELAY_URL="$url" bash "$proxy_run" 2>&1 || true)"
  check "proxy treats ${url} as loopback" "$(grep -c 'is not loopback' <<< "$out")" 0
  check "proxy reaches the file check for ${url}" "$(grep -c 'missing /bootstrap/buzz-localhost-proxy.py' <<< "$out")" 1
done
out="$(HERMES_BUZZ_ENABLED=1 BUZZ_RELAY_URL=ws://localhost:30x0 bash "$proxy_run" 2>&1 || true)"
check "proxy skips a non-numeric port" "$(grep -c 'no usable port' <<< "$out")" 1

# s6 runs it (AS-0424): a skip exits 0 and `finish` turns that into 125, so
# s6-supervise leaves the slot down; any other exit restarts the proxy.
rc=0; HERMES_BUZZ_ENABLED=0 bash "$proxy_run" >/dev/null 2>&1 || rc=$?
check "run exits 0 when disabled" "$rc" 0
rc=0; sh "${proxy_dir}/finish" 0 0 || rc=$?
check "finish leaves the slot down after a skip" "$rc" 125
rc=0; sh "${proxy_dir}/finish" 1 0 || rc=$?
check "finish restarts after a crash" "$rc" 0
rc=0; sh "${proxy_dir}/finish" 256 15 || rc=$?
check "finish restarts after a signal" "$rc" 0
check "proxy is an s6 longrun" "$(cat "${proxy_dir}/type" 2>/dev/null)" longrun
check "proxy depends on base" "$([[ -f "${proxy_dir}/dependencies.d/base" ]] && echo yes)" yes
check "proxy is in the user bundle" "$([[ -f "${ROOT}/compose/hermes/s6/user-contents/buzz-localhost-proxy" ]] && echo yes)" yes
# shellcheck disable=SC2016 # matches the literal "$proxy_py" in run
check "run execs the proxy, as hermes when root" "$(grep -c 'exec .*python "\$proxy_py"$' "$proxy_run") $(grep -c '^exec s6-setuidgid hermes ' "$proxy_run")" "2 1"
check "no cont-init copy left" "$([[ -e "${ROOT}/compose/hermes/06-buzz-localhost-proxy.sh" ]] && echo present)" ""
check "proxy keeps no pidfile or log file" "$(grep -c '\.pid\|/var/log' "$proxy_run")" 0
check "proxy has no upstream probe" "$(grep -c 'create_connection' "$proxy_run" "${ROOT}/compose/hermes/buzz-localhost-proxy.py" | awk -F: '{ s += $2 } END { print s }')" 1

# --- agent-attach-buzz.sh: failed ACL add or channel join return 1 ---------
# The caller turns a 1 into the "NOT ready" summary instead of "ready".

fns=""
for name in is_hex64 add_relay_member join_default_channel; do
  fn="$(awk -v n="$name" '$0 ~ "^" n "\\(\\) \\{" { on = 1 } on { print } on && /^\}/ { exit }' \
    "${ROOT}/scripts/agent-attach-buzz.sh")"
  [[ -n "$fn" ]] || { echo "FAIL: ${name} not found in agent-attach-buzz.sh"; failed=1; }
  fns+="${fn}"$'\n'
done
(
  eval "$fns"
  # shellcheck disable=SC2329  # called by the extracted functions
  log() { :; }
  # shellcheck disable=SC2329  # called by the extracted functions
  warn() { :; }
  # shellcheck disable=SC2329  # called by join_default_channel
  env_get() { printf '%s' "${2:-}"; }
  # shellcheck disable=SC2329  # called by join_default_channel
  resolve_operator_key() { return 1; }
  # shellcheck disable=SC2329  # called by join_default_channel
  normalize_pubkey_hex() { printf '%s' "$1"; }
  acl="${tmp}/acl"
  mkdir -p "${acl}/scripts"
  cd "$acl"
  pub="$(printf 'a%.0s' {1..64})"

  printf '#!/bin/sh\necho "relay unreachable" >&2\nexit 1\n' > scripts/buzz-admin.sh
  chmod +x scripts/buzz-admin.sh
  rc=0; add_relay_member "$pub" || rc=$?
  check "add_relay_member failure returns 1" "$rc" 1
  printf '#!/bin/sh\necho "pubkey already exists" >&2\nexit 1\n' > scripts/buzz-admin.sh
  rc=0; add_relay_member "$pub" || rc=$?
  check "add_relay_member already a member returns 0" "$rc" 0
  printf '#!/bin/sh\nexit 0\n' > scripts/buzz-admin.sh
  rc=0; add_relay_member "$pub" || rc=$?
  check "add_relay_member success returns 0" "$rc" 0

  # shellcheck disable=SC2329  # called by join_default_channel
  resolve_channel_id() { return 1; }
  rc=0; join_default_channel key "$pub" ws://localhost:3000 || rc=$?
  check "join_default_channel unresolved channel returns 1" "$rc" 1
  # shellcheck disable=SC2329  # called by join_default_channel
  resolve_channel_id() { printf '%s' 00000000-0000-0000-0000-000000000000; }
  # shellcheck disable=SC2329  # called by join_default_channel
  run_buzz() { echo "channel is private"; return 1; }
  rc=0; join_default_channel key "$pub" ws://localhost:3000 || rc=$?
  check "join_default_channel failed join returns 1" "$rc" 1
  # shellcheck disable=SC2329  # called by join_default_channel
  run_buzz() { return 0; }
  rc=0; join_default_channel key "$pub" ws://localhost:3000 || rc=$?
  check "join_default_channel joined returns 0" "$rc" 0
  [[ "$failed" -eq 0 ]]
) || failed=1

[[ "$failed" -eq 0 ]] || exit 1
echo "ok buzz host scripts"
