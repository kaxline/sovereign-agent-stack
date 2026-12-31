#!/usr/bin/env bash
# scripts/upgrade.sh: which hooks run, the directives, the start it asks
# scripts/up.sh for, the --json result, and the shipped hooks on a synthetic
# stack. scripts/up.sh is replaced by a stub that records its arguments.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# shipped_hooks: puts the repo's own upgrade hooks, and the libs they source,
# in $stack.
shipped_hooks() {
  # shellcheck disable=SC2046  # hook names have no spaces
  testkit_stack "$stack" $(cd "$ROOT" && ls upgrades/v*.sh)
}

new_stack() {
  stack="${tmp}/$1"
  testkit_stack "$stack" scripts/upgrade.sh upgrades/lib.sh
  # shellcheck disable=SC2016  # expanded by the stub
  printf '#!/bin/sh\necho "$*" > "$(dirname "$0")/../up.args"\n' > "${stack}/scripts/up.sh"
  chmod +x "${stack}/scripts/up.sh"
  : > "${stack}/.env"
}
run() { (cd "$stack" && bash scripts/upgrade.sh "$@"); }
hook() {
  # shellcheck disable=SC2016  # expanded by the hook
  printf '#!/usr/bin/env bash\nset -eu\nsource "$(dirname "$0")/lib.sh"\necho "$STACK_FROM>$STACK_TO" >> "$(dirname "$0")/../ran"\n%s\n' "$2" \
    > "${stack}/upgrades/$1.sh"
}

# --- selection and directives ------------------------------------------------
new_stack sel
hook v0.3.9 'notice "nine"'
hook v0.3.10 'rebuild broker; needs_user ten-id "ten: do a thing"'
hook v0.3.11 'rebuild broker; reload_hermes; notice "eleven"'
hook v0.4.0 'notice "four"'
printf 'v0.3.11\n' > "${stack}/.stack-version"

out="$(run --from v0.3.9 --json)" || fail "upgrade failed: $out"
[ "$(cat "${stack}/ran")" = "$(printf 'v0.3.9>v0.3.11\nv0.3.9>v0.3.11')" ] \
  || fail "hooks run: $(cat "${stack}/ran")"
[ "$(cat "${stack}/up.args")" = "--build broker --reload-hermes" ] \
  || fail "up.sh args: $(cat "${stack}/up.args")"
done_line="$(printf '%s\n' "$out" | tail -1)"
python3 - "$done_line" << 'EOF' || fail "done line: $done_line"
import json, sys
d = json.loads(sys.argv[1])
assert d["phase"] == "done", d
assert d["hooks"] == ["v0.3.10", "v0.3.11"], d  # numeric order, v0.3.9 excluded
assert d["needs_user"] == [{"id": "ten-id", "message": "ten: do a thing", "version": "v0.3.10"}], d
assert [n["message"] for n in d["notices"]] == ["eleven"], d
EOF
printf '%s\n' "$out" | grep -q '"step":"start","status":"done"' || fail "no start step"

# Same version: no hooks, still starts. --no-start doesn't.
rm -f "${stack}/ran" "${stack}/up.args"
run --from v0.3.11 --json > /dev/null
[ ! -e "${stack}/ran" ] || fail "hooks ran for an unchanged version"
[ -e "${stack}/up.args" ] || fail "no start for an unchanged version"
rm -f "${stack}/up.args"
run --from v0.3.9 --to v0.3.10 --no-start --json > /dev/null
[ ! -e "${stack}/up.args" ] || fail "--no-start started"

# A git describe suffix runs that tag's hooks.
rm -f "${stack}/ran"
run --from v0.3.10 --to v0.3.11-4-gabc1234 --no-start > /dev/null 2>&1
[ "$(wc -l < "${stack}/ran" | tr -d ' ')" = 1 ] || fail "describe suffix"

expect_error() {
  want_rc="$1" want="$2"
  shift 2
  set +e
  out="$(run "$@" --json 2> /dev/null)"
  rc=$?
  set -e
  [ "$rc" = "$want_rc" ] || fail "$* exit $rc, want $want_rc"
  case "$out" in *"\"error\":\"${want}\""*) ;; *) fail "$*: $out" ;; esac
}
expect_error 2 bad_input --from v0.4.0 --to v0.3.11
expect_error 2 bad_input --from main
expect_error 2 bad_input --to v0.3.11
# A bad option before --json still gets the JSON error line.
expect_error 2 bad_input --bogus

# A failing hook stops the upgrade before the start.
hook v0.3.12 'echo "broken step" >&2; exit 3'
rm -f "${stack}/up.args"
expect_error 4 command_failed --from v0.3.11 --to v0.3.12
case "$(printf '%s\n' "$out" | tail -1)" in *'"step":"hook"'*'v0.3.12 failed: broken step'*'"logTail":["broken step"]'*) ;; *) fail "hook failure: $out" ;; esac
[ ! -e "${stack}/up.args" ] || fail "started after a failed hook"
hook v0.3.12 'echo "bogus thing"'
expect_error 4 command_failed --from v0.3.11 --to v0.3.12

# --- the shipped hooks ---------------------------------------------------------
new_stack shipped
shipped_hooks
mkdir -p "${stack}/data/hermes/profiles/work" "${stack}/compose/caldav-mcp/accounts"
printf 'A=1\nVIKUNJA_MCP_TOKEN=old\n' > "${stack}/data/hermes/.env"
printf 'VIKUNJA_MCP_TOKEN=old\nTODOS_KEY=new\n' > "${stack}/data/hermes/profiles/work/.env"
printf 'URL=x\n' > "${stack}/compose/caldav-mcp/accounts/home.env"
printf 'BITWARDEN_ENABLED=1\n' > "${stack}/.env"

out="$(run --from v0.3.14 --to v0.3.16 --json)" || fail "shipped hooks failed: $out"
grep -q VIKUNJA_MCP_TOKEN "${stack}/data/hermes/.env" "${stack}/data/hermes/profiles/work/.env" \
  && fail "VIKUNJA_MCP_TOKEN left in a profile .env"
grep -q '^TODOS_KEY=new$' "${stack}/data/hermes/profiles/work/.env" || fail "TODOS_KEY lost"
[ "$(cat "${stack}/up.args")" = "--build bitwarden-broker --reload-hermes" ] \
  || fail "shipped up.sh args: $(cat "${stack}/up.args")"
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "shipped done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert d["hooks"] == ["v0.3.15", "v0.3.16"], d
assert [n["id"] for n in d["needs_user"]] == ["caldav-reconnect-home", "bitwarden-in-page-fill"], d
assert len(d["notices"]) == 2, d
EOF

# Without Bitwarden, v0.3.16 asks for nothing; run again, v0.3.15 is idempotent.
printf 'BITWARDEN_ENABLED=0\n' > "${stack}/.env"
rm "${stack}/compose/caldav-mcp/accounts/home.env"
out="$(run --from v0.3.14 --to v0.3.16 --json)"
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "no-bitwarden args: $(cat "${stack}/up.args")"
case "$out" in *'"needs_user":[]'*) ;; *) fail "no-bitwarden needs_user: $out" ;; esac

# --- v0.3.17 -------------------------------------------------------------------
# A docker stub: compose config names the project, one bitwarden_signin volume
# whose options come from $VOL_OPTS.
new_stack v317
shipped_hooks
mkdir -p "${stack}/bin"
cat > "${stack}/bin/docker" << 'EOF'
#!/bin/sh
case "$1 $2" in
  "compose config") echo "name: proj" ;;
  "volume ls") echo proj_bitwarden_signin ;;
  "volume inspect") echo "$VOL_OPTS" ;;
esac
EOF
chmod +x "${stack}/bin/docker"
printf '%s\n' 'OPENCODE_MCP_ENABLED=1' 'BITWARDEN_ENABLED=1' \
  'NEO4J_USERNAME=neo4j                  # Neo4j requires the admin user' \
  'NEO4J_PASSWORD=pw#1   # >= 8 chars' "GPTR_MCP_URL='http://g:8000/sse # kept'" \
  'LLM_BINDING_API_KEY=local-llm' > "${stack}/.env"
v317() { (cd "$stack" && PATH="${stack}/bin:${PATH}" VOL_OPTS="$1" bash scripts/upgrade.sh --from v0.3.16 --to v0.3.17 --json); }
out="$(v317 'uid=1000,gid=1000,mode=0700,size=1m')" || fail "v0.3.17 hook failed: $out"
[ "$(cat "${stack}/up.args")" = "--build opencode-mcp" ] || fail "v0.3.17 up.sh args: $(cat "${stack}/up.args")"
case "$out" in *'"needs_user":[{"id":"bitwarden-signin-volume"'*'proj_bitwarden_signin'*) ;; *) fail "v0.3.17 volume needs_user: $out" ;; esac
grep -qx 'NEO4J_USERNAME=neo4j' "${stack}/.env" || fail "NEO4J_USERNAME comment kept: $(cat "${stack}/.env")"
grep -qx 'NEO4J_PASSWORD=pw#1' "${stack}/.env" || fail "NEO4J_PASSWORD: $(cat "${stack}/.env")"
grep -qx "GPTR_MCP_URL='http://g:8000/sse # kept'" "${stack}/.env" || fail "quoted value changed: $(cat "${stack}/.env")"
grep -qx 'LLM_BINDING_API_KEY=local-llm' "${stack}/.env" || fail "plain value changed"
# The new volume options ask for nothing; a second run changes nothing.
cp "${stack}/.env" "${tmp}/env.before"
out="$(v317 'mode=1777,size=1m')"
case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.17 new volume needs_user: $out" ;; esac
cmp -s "${stack}/.env" "${tmp}/env.before" || fail "v0.3.17 not idempotent on .env"

# --- v0.3.18 -------------------------------------------------------------------
# A docker stub backed by files in stub/: <service>.image means its container
# exists, <service>.running that it runs, n8n_storage that the volume exists.
# Every call is logged to docker.log; DUMP_FAIL=1 makes pg_dump fail.
new_stack v318
shipped_hooks
mkdir -p "${stack}/bin" "${stack}/stub" "${stack}/data/hermes" "${stack}/data/addons/twenty/instances"
cat > "${stack}/bin/docker" << 'EOF'
#!/bin/sh
d="$(dirname "$0")/../stub"
echo "$*" >> "$d/../docker.log"
svc="$(printf '%s\n' "$@" | sed -n 's/^label=com.docker.compose.service=//p')"
case "$*" in
  "compose config") echo "name: proj" ;;
  "volume ls"*) [ -e "$d/n8n_storage" ] && echo proj_n8n_storage ;;
  ps*status=running*) [ -e "$d/${svc}.running" ] && echo "id-${svc}" ;;
  ps*) [ -e "$d/${svc}.image" ] && echo "id-${svc}" ;;
  inspect*) cat "$d/${4#id-}.image" ;;
  "stop "*) rm -f "$d/${2#id-}.running" ;;
  compose*" exec -T "*"-db pg_dump "*) [ -z "${DUMP_FAIL:-}" ] || exit 1; echo "-- DUMP" ;;
  compose*" run "*" tar n8n "*) echo TAR ;;
esac
exit 0
EOF
chmod +x "${stack}/bin/docker"
echo state > "${stack}/data/hermes/state.txt"
echo '{"local": true}' > "${stack}/data/addons/twenty/instances/main.json"
echo nousresearch/hermes-agent:v0.23.1 > "${stack}/stub/hermes.image"
: > "${stack}/stub/hermes.running"
echo n8nio/n8n:2.47.4 > "${stack}/stub/n8n.image"
: > "${stack}/stub/n8n.running"
: > "${stack}/stub/n8n_storage"
echo twentycrm/twenty:v2.55.0 > "${stack}/stub/twenty-server.image"
printf '%s\n' 'COMPOSE_PROFILES=core,crm' 'HERMES_AGENT_IMAGE_TAG=v0.23.1' 'HERMES_WEBUI_IMAGE_TAG=0.52.544' \
  'SIGNAL_CLI_IMAGE=registry.gitlab.com/packaging/signal-cli/signal-cli-jre:v0-14-9-2' \
  'N8N_IMAGE=n8nio/n8n:2.47.4' 'OLLAMA_IMAGE=ollama/ollama:0.40.12' 'TWENTY_IMAGE=twentycrm/twenty:v2.55.0' \
  'TWENTY_LOCAL_ENABLED=1' 'AUTOMATION_ENABLED=1' 'BITWARDEN_ENABLED=1' 'OPENCODE_MCP_ENABLED=1' > "${stack}/.env"
v318() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/upgrade.sh --from v0.3.17 --to v0.3.18 --json); }
count() { find "${stack}/$1" -maxdepth 1 -name "$2" 2> /dev/null | wc -l | tr -d ' '; }

out="$(v318)" || fail "v0.3.18 hook failed: $out"
for want in HERMES_AGENT_IMAGE_TAG=v0.23.2 HERMES_WEBUI_IMAGE_TAG=0.52.702 \
  SIGNAL_CLI_IMAGE=registry.gitlab.com/packaging/signal-cli/signal-cli-jre:v0-14-10-1 \
  N8N_IMAGE=n8nio/n8n:2.48.7 OLLAMA_IMAGE=ollama/ollama:0.40.12 TWENTY_IMAGE=twentycrm/twenty:v2.60.3; do
  grep -qx "$want" "${stack}/.env" || fail "v0.3.18 .env lacks ${want}: $(cat "${stack}/.env")"
done
grep -q MCP_SEARXNG_IMAGE "${stack}/.env" && fail "v0.3.18 added an unset pin"
[ "$(cat "${stack}"/data/hermes.bak-*-pre-v0.23.2/state.txt)" = state ] || fail "no Hermes backup"
[ "$(cat "${stack}"/data/backups/n8n-before-2.48.7-*.tar)" = TAR ] || fail "no n8n backup"
[ "$(cat "${stack}"/data/twenty/backups/twenty-before-v2.60.3-*.sql)" = "-- DUMP" ] || fail "no Twenty dump"
grep -qx 'stop id-hermes' "${stack}/docker.log" || fail "hermes not stopped for its backup"
grep -qx 'stop id-n8n' "${stack}/docker.log" || fail "n8n not stopped for its backup"
grep -q 'up -d --wait twenty-db$' "${stack}/docker.log" || fail "twenty-db not started for the dump"
[ "$(cat "${stack}/up.args")" = "--build bitwarden-broker --build bitwarden-signin --build opencode --reload-hermes" ] \
  || fail "v0.3.18 up.sh args: $(cat "${stack}/up.args")"
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.18 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert [n["id"] for n in d["needs_user"]] == ["twenty-crm-init"], d
assert "crm-init ROTATE=1" in d["needs_user"][0]["message"], d
notes = " ".join(n["message"] for n in d["notices"])
assert "OLLAMA_IMAGE=ollama/ollama:0.40.12" in notes and "twenty-before-v2.60.3-" in notes, d
EOF

# A second run makes no new backup and leaves .env alone.
cp "${stack}/.env" "${tmp}/env.before"
: > "${stack}/stub/hermes.running"
rm "${stack}/docker.log"
out="$(v318)" || fail "v0.3.18 second run failed: $out"
cmp -s "${stack}/.env" "${tmp}/env.before" || fail "v0.3.18 not idempotent on .env"
[ "$(count data 'hermes.bak-*')" = 1 ] || fail "second Hermes backup"
grep -Eq '^(stop|compose.* (run|exec|up) )' "${stack}/docker.log" && fail "second run touched containers: $(cat "${stack}/docker.log")"

# A failed dump stops the upgrade before the start and leaves no dump behind.
rm -f "${stack}"/data/twenty/backups/*.sql "${stack}/up.args"
set +e
out="$( (cd "$stack" && PATH="${stack}/bin:${PATH}" DUMP_FAIL=1 bash scripts/upgrade.sh --from v0.3.17 --to v0.3.18 --json 2> /dev/null))"
rc=$?
set -e
[ "$rc" = 4 ] || fail "failed dump exit ${rc}: $out"
case "$out" in *'pg_dump of twenty-db failed'*) ;; *) fail "failed dump message: $out" ;; esac
[ "$(count data/twenty/backups 'twenty-*')" = 0 ] || fail "failed dump left a file"
[ ! -e "${stack}/up.args" ] || fail "started after a failed dump"

# twenty-server already on the new image: nothing to dump. Without the local
# instance or a stored local workspace there is no crm-init step.
echo twentycrm/twenty:v2.60.3 > "${stack}/stub/twenty-server.image"
out="$(cd "$stack" && PATH="${stack}/bin:${PATH}" DUMP_FAIL=1 bash scripts/upgrade.sh --from v0.3.17 --to v0.3.18 --json)" \
  || fail "v0.3.18 on a migrated Twenty: $out"
printf 'TWENTY_LOCAL_ENABLED=0\n' > "${stack}/.env"
out="$(v318)" || fail "v0.3.18 without Twenty: $out"
case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.18 without Twenty needs_user: $out" ;; esac
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "v0.3.18 bare up.sh args: $(cat "${stack}/up.args")"

# --- v0.3.19 -------------------------------------------------------------------
# uname is stubbed so the Linux notice can be checked on any host. The CA files
# are made with the host's openssl, named as tls.py names them.
new_stack v319
shipped_hooks
mkdir -p "${stack}/bin" "${stack}/data/addons/bitwarden/local/tls"
# shellcheck disable=SC2016  # expanded by the stub
printf '#!/bin/sh\necho "${UNAME:-Darwin}"\n' > "${stack}/bin/uname"
chmod +x "${stack}/bin/uname"
make_ca() {
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 -subj /CN=test \
    -keyout "${tmp}/ca.key" -out "${stack}/data/addons/bitwarden/local/tls/ca.crt" \
    -addext "nameConstraints=critical,$(printf 'permitted;DNS:%s,' "$@" | sed 's/,$//')" 2> /dev/null \
    || fail "openssl couldn't make a test CA"
}
printf '%s\n' 'OPENCODE_MCP_ENABLED=1' 'BITWARDEN_LOCAL_ENABLED=1' 'VAULTWARDEN_PORT=8333' > "${stack}/.env"
v319() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/upgrade.sh --from v0.3.18 --to v0.3.19 --json); }

# A CA from before this release: rotate it. On Linux, the chown notice.
make_ca vaultwarden.vault.internal
out="$(UNAME=Linux v319)" || fail "v0.3.19 hook failed: $out"
[ "$(cat "${stack}/up.args")" = "--build opencode --build opencode-mcp --reload-hermes" ] \
  || fail "v0.3.19 up.sh args: $(cat "${stack}/up.args")"
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.19 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert [n["id"] for n in d["needs_user"]] == ["bitwarden-local-ca"], d
assert "tls --rotate" in d["needs_user"][0]["message"], d
assert "https://vaultwarden.localhost:8333" in d["needs_user"][0]["message"], d
notes = " ".join(n["message"] for n in d["notices"])
assert "chown" in notes and "https://vaultwarden.localhost:8333" in notes, d
EOF

# A CA with exactly the two names needs nothing; off Linux, no chown notice.
# The hook writes nothing, so a second run is the same.
make_ca vaultwarden.vault.internal vaultwarden.localhost
cp "${stack}/.env" "${tmp}/env.before"
for _ in 1 2; do
  out="$(v319)" || fail "v0.3.19 with a new CA: $out"
  case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.19 new CA needs_user: $out" ;; esac
  case "$out" in *chown*) fail "v0.3.19 chown notice off Linux: $out" ;; esac
done
cmp -s "${stack}/.env" "${tmp}/env.before" || fail "v0.3.19 changed .env"

# A CA for bare localhost too (the unreleased 519ac06 one) is replaced as well.
make_ca vaultwarden.vault.internal vaultwarden.localhost localhost
out="$(v319)" || fail "v0.3.19 with a localhost CA: $out"
case "$out" in *'"needs_user":[{"id":"bitwarden-local-ca"'*) ;; *) fail "v0.3.19 localhost CA: $out" ;; esac

# Local mode on but never initialised: no CA, nothing to rotate.
rm "${stack}/data/addons/bitwarden/local/tls/ca.crt"
out="$(v319)" || fail "v0.3.19 without a CA: $out"
case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.19 without a CA needs_user: $out" ;; esac

# Neither add-on: only the Hermes reload.
: > "${stack}/.env"
out="$(UNAME=Linux v319)" || fail "v0.3.19 bare: $out"
case "$out" in *'"needs_user":[],"notices":[]'*) ;; *) fail "v0.3.19 bare result: $out" ;; esac
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "v0.3.19 bare up.sh args: $(cat "${stack}/up.args")"

# --- v0.3.20 -------------------------------------------------------------------
new_stack v320
shipped_hooks
v320() { (cd "$stack" && bash scripts/upgrade.sh --from v0.3.19 --to v0.3.20 --json); }

# The gateway profile and Actual on, and an override mounting the old key path.
printf '%s\n' 'COMPOSE_PROFILES=core, client-gateway' 'ACTUAL_MCP_ENABLED=true' \
  'COMPOSE_FILE=docker-compose.yml:extra.yml' > "${stack}/.env"
printf 'services:\n  hermes-browser-bootstrap:\n    environment:\n      - BOOTSTRAP_API_ENV=/bootstrap/browser.env\n' \
  > "${stack}/extra.yml"
printf 'services: {}\n' > "${stack}/docker-compose.override.yml"
cp "${stack}/.env" "${tmp}/env.before"
for _ in 1 2; do
  out="$(v320)" || fail "v0.3.20 hook failed: $out"
  [ "$(cat "${stack}/up.args")" = "--build client-gateway --build actual-mcp-rw --build actual-mcp-ro --reload-hermes" ] \
    || fail "v0.3.20 up.sh args: $(cat "${stack}/up.args")"
  python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.20 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert [n["id"] for n in d["needs_user"]] == ["bootstrap-key-mount"], d
m = d["needs_user"][0]["message"]
assert m.startswith("extra.yml mounts") and "/bootstrap/profile.env" in m, d
assert d["notices"] == [], d
EOF
done
cmp -s "${stack}/.env" "${tmp}/env.before" || fail "v0.3.20 changed .env"

# The default override with the new path, and the old one: only the old one is named.
printf 'services:\n  hermes-api-bootstrap:\n    volumes:\n      - ./k.env:/bootstrap/profile.env:ro\n' > "${stack}/extra.yml"
printf 'services:\n  hermes-api-bootstrap:\n    volumes:\n      - ./k.env:/bootstrap/api-server.env:ro\n' \
  > "${stack}/docker-compose.override.yml"
out="$(v320)" || fail "v0.3.20 default override: $out"
case "$out" in *'"message":"docker-compose.override.yml mounts'*) ;; *) fail "v0.3.20 default override: $out" ;; esac

# Neither add-on, no overrides: only the Hermes reload. Naming client-gateway
# on up.sh would start it, so it isn't rebuilt outside its profile.
rm "${stack}/extra.yml" "${stack}/docker-compose.override.yml"
: > "${stack}/.env"
out="$(v320)" || fail "v0.3.20 bare: $out"
case "$out" in *'"needs_user":[],"notices":[]'*) ;; *) fail "v0.3.20 bare result: $out" ;; esac
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "v0.3.20 bare up.sh args: $(cat "${stack}/up.args")"

# --- v0.3.21 -------------------------------------------------------------------
new_stack v321
shipped_hooks
v321() { (cd "$stack" && bash scripts/upgrade.sh --from v0.3.20 --to v0.3.21 --json); }

# Actual and both email add-ons on, three of the four Vikunja keys (no
# password), and an override that still sets a token for the bootstrap.
printf '%s\n' 'ACTUAL_MCP_ENABLED=1' 'EMAIL_ENABLED=1' 'EMAIL_DRAFTS_ENABLED=yes' \
  'VIKUNJA_USERNAME=me' 'VIKUNJA_MCP_TOKEN_RO=ro' 'VIKUNJA_MCP_TOKEN_RW=rw' > "${stack}/.env"
printf 'services:\n  hermes-api-bootstrap:\n    environment:\n      - VIKUNJA_MCP_TOKEN_RO=ro\n' \
  > "${stack}/docker-compose.override.yml"
cp "${stack}/.env" "${tmp}/env.before"
for _ in 1 2; do
  out="$(v321)" || fail "v0.3.21 hook failed: $out"
  [ "$(cat "${stack}/up.args")" = "--build actual-mcp-rw --build actual-mcp-ro --build email-indexer --build email-outbox --reload-hermes" ] \
    || fail "v0.3.21 up.sh args: $(cat "${stack}/up.args")"
  python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.21 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert [n["id"] for n in d["needs_user"]] == ["vikunja-main", "vikunja-env-override"], d
assert "no VIKUNJA_PASSWORD," in d["needs_user"][0]["message"], d
assert d["needs_user"][1]["message"].startswith("docker-compose.override.yml sets"), d
assert len(d["notices"]) == 1 and "mcp__todos_main__" in d["notices"][0]["message"], d
EOF
done
cmp -s "${stack}/.env" "${tmp}/env.before" || fail "v0.3.21 changed .env"

# All four keys: todo.sh migrate can move them, so nothing to ask. Instance main
# already stored (a second upgrade, keys gone): the same.
printf '%s\n' 'VIKUNJA_USERNAME=me' 'VIKUNJA_PASSWORD=pw' 'VIKUNJA_MCP_TOKEN_RO=ro' \
  'VIKUNJA_MCP_TOKEN_RW=rw' > "${stack}/.env"
rm "${stack}/docker-compose.override.yml"
out="$(v321)" || fail "v0.3.21 all keys: $out"
case "$out" in *'"needs_user":[],"notices":[{'*) ;; *) fail "v0.3.21 all keys: $out" ;; esac
mkdir -p "${stack}/data/addons/vikunja/instances"
: > "${stack}/data/addons/vikunja/instances/main.json"
printf 'VIKUNJA_USERNAME=me\n' > "${stack}/.env"
out="$(v321)" || fail "v0.3.21 main stored: $out"
case "$out" in *'"needs_user":[],"notices":[{'*) ;; *) fail "v0.3.21 main stored: $out" ;; esac

# No add-ons and no Vikunja: only the Hermes reload.
rm -r "${stack}/data/addons"
: > "${stack}/.env"
out="$(v321)" || fail "v0.3.21 bare: $out"
case "$out" in *'"needs_user":[],"notices":[]'*) ;; *) fail "v0.3.21 bare result: $out" ;; esac
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "v0.3.21 bare up.sh args: $(cat "${stack}/up.args")"

# --- v0.3.22 -------------------------------------------------------------------
# v0.3.18's docker stub. v0.3.21's pins move, a value of the user's own stays
# with a notice, and the Hermes home, n8n's volume, the local Twenty database
# and LightRAG's storage are backed up once.
new_stack v322
shipped_hooks
mkdir -p "${stack}/bin" "${stack}/stub" "${stack}/data/hermes" "${stack}/data/rag_storage/kb"
echo twentycrm/twenty:v2.60.3 > "${stack}/stub/twenty-server.image"
cp "${tmp}/v318/bin/docker" "${stack}/bin/docker"
echo state > "${stack}/data/hermes/state.txt"
echo vectors > "${stack}/data/rag_storage/kb/vdb_chunks.json"
echo ghcr.io/hkuds/lightrag:v1.5.7 > "${stack}/stub/lightrag.image"
: > "${stack}/stub/lightrag.running"
echo nousresearch/hermes-agent:v0.23.2 > "${stack}/stub/hermes.image"
: > "${stack}/stub/hermes.running"
echo n8nio/n8n:2.48.7 > "${stack}/stub/n8n.image"
: > "${stack}/stub/n8n.running"
: > "${stack}/stub/n8n_storage"
printf '%s\n' 'COMPOSE_PROFILES=core,client-gateway,rag' 'AUTOMATION_ENABLED=1' 'BITWARDEN_ENABLED=1' \
  'WEB_BROWSER_ENABLED=1' 'ACTUAL_MCP_ENABLED=1' 'HERMES_BUZZ_ENABLED=1' 'TWENTY_LOCAL_ENABLED=1' \
  'TWENTY_IMAGE=twentycrm/twenty:v2.60.3' 'HERMES_AGENT_IMAGE_TAG=v0.23.2' 'HERMES_WEBUI_IMAGE_TAG=0.52.702' \
  'N8N_IMAGE=n8nio/n8n:2.48.7' 'OLLAMA_IMAGE=ollama/ollama:0.40.12' 'VIKUNJA_PROXY_IMAGE=nginx:1.30.7-alpine' \
  'LIGHTRAG_IMAGE=ghcr.io/hkuds/lightrag:v1.5.7' \
  'SEARXNG_IMAGE=docker.io/searxng/searxng:2026.10.24-ef0ec03da' \
  'ACTUAL_SERVER_IMAGE=actualbudget/actual-server:26.11.0@sha256:06cf186569cf58d93e12659ff1a517b65b5b0ebee7050a3991d4bd8a1d398da6' \
  > "${stack}/.env"
v322() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/upgrade.sh --from v0.3.21 --to v0.3.22 --json); }

out="$(v322)" || fail "v0.3.22 hook failed: $out"
for want in HERMES_AGENT_IMAGE_TAG=v0.23.6 HERMES_WEBUI_IMAGE_TAG=0.52.777 \
  N8N_IMAGE=n8nio/n8n:2.50.8 OLLAMA_IMAGE=ollama/ollama:0.40.12 VIKUNJA_PROXY_IMAGE=nginx:1.30.8-alpine \
  LIGHTRAG_IMAGE=ghcr.io/hkuds/lightrag:v1.5.8 \
  TWENTY_IMAGE=twentycrm/twenty:v2.71.0 SEARXNG_IMAGE=docker.io/searxng/searxng:2026.12.6-410179429 \
  ACTUAL_SERVER_IMAGE=actualbudget/actual-server:26.12.0@sha256:8d54b6672b0f006b24280899baa16feb84f68b4e79b14040aaaed4227ebe3316; do
  grep -qx "$want" "${stack}/.env" || fail "v0.3.22 .env lacks ${want}: $(cat "${stack}/.env")"
done
grep -Eq 'MCP_SEARXNG_IMAGE|VAULTWARDEN_TLS_IMAGE|BUZZ_CLI_VERSION' "${stack}/.env" && fail "v0.3.22 added an unset pin"
[ "$(cat "${stack}"/data/backups/n8n-before-2.50.8-*.tar)" = TAR ] || fail "v0.3.22 no n8n backup"
grep -qx 'stop id-n8n' "${stack}/docker.log" || fail "v0.3.22 n8n not stopped for its backup"
[ "$(cat "${stack}"/data/hermes.bak-*-pre-v0.23.6/state.txt)" = state ] || fail "v0.3.22 no Hermes backup"
grep -qx 'stop id-hermes' "${stack}/docker.log" || fail "v0.3.22 hermes not stopped for its backup"
[ "$(cat "${stack}"/data/rag_storage.bak-*-pre-v1.5.8/kb/vdb_chunks.json)" = vectors ] || fail "v0.3.22 no LightRAG backup"
grep -qx 'stop id-lightrag' "${stack}/docker.log" || fail "v0.3.22 lightrag not stopped for its backup"
[ "$(cat "${stack}"/data/twenty/backups/twenty-before-v2.71.0-*.sql)" = "-- DUMP" ] || fail "v0.3.22 no Twenty dump"
grep -q 'up -d --wait twenty-db$' "${stack}/docker.log" || fail "v0.3.22 twenty-db not started for the dump"
[ "$(cat "${stack}/up.args")" = "--build bitwarden-signin --build client-gateway --build bitwarden-broker --build web-browser --build actual-mcp-rw --build actual-mcp-ro --reload-hermes" ] \
  || fail "v0.3.22 up.sh args: $(cat "${stack}/up.args")"
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.22 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert d["needs_user"] == [], d
notes = [n["message"] for n in d["notices"]]
assert len(notes) == 5, d
assert "v0.23.6" in notes[0] and "LIGHTRAG_WEBUI_PASSWORD" in notes[1], d
assert "OLLAMA_IMAGE=ollama/ollama:0.40.12" in notes[2], d
assert "twenty-before-v2.71.0-" in notes[3] and "TWENTY_ENCRYPTION_KEY" in notes[3], d
assert "buzz-cli-install" in notes[4], d
EOF

# A second run makes no new backup and leaves .env alone.
cp "${stack}/.env" "${tmp}/env.before"
rm "${stack}/docker.log"
: > "${stack}/stub/hermes.running"
out="$(v322)" || fail "v0.3.22 second run failed: $out"
cmp -s "${stack}/.env" "${tmp}/env.before" || fail "v0.3.22 not idempotent on .env"
[ "$(find "${stack}/data/backups" -name 'n8n-before-*' | wc -l | tr -d ' ')" = 1 ] || fail "v0.3.22 second n8n backup"
[ "$(find "${stack}/data" -maxdepth 1 -name 'hermes.bak-*' | wc -l | tr -d ' ')" = 1 ] || fail "v0.3.22 second Hermes backup"
[ "$(find "${stack}/data" -maxdepth 1 -name 'rag_storage.bak-*' | wc -l | tr -d ' ')" = 1 ] || fail "v0.3.22 second LightRAG backup"
grep -Eq '^(stop|compose.* (run|exec|up) )' "${stack}/docker.log" && fail "v0.3.22 second run touched containers: $(cat "${stack}/docker.log")"

# A failed dump stops the upgrade before the start and leaves no dump behind.
rm -f "${stack}"/data/twenty/backups/*.sql "${stack}/up.args"
set +e
out="$( (cd "$stack" && PATH="${stack}/bin:${PATH}" DUMP_FAIL=1 bash scripts/upgrade.sh --from v0.3.21 --to v0.3.22 --json 2> /dev/null))"
rc=$?
set -e
[ "$rc" = 4 ] || fail "v0.3.22 failed dump exit ${rc}: $out"
case "$out" in *'pg_dump of twenty-db failed'*) ;; *) fail "v0.3.22 failed dump message: $out" ;; esac
[ -z "$(find "${stack}/data/twenty/backups" -name 'twenty-*')" ] || fail "v0.3.22 failed dump left a file"
[ ! -e "${stack}/up.args" ] || fail "v0.3.22 started after a failed dump"

# twenty-server already on the new image: nothing to dump.
echo twentycrm/twenty:v2.71.0 > "${stack}/stub/twenty-server.image"
out="$(cd "$stack" && PATH="${stack}/bin:${PATH}" DUMP_FAIL=1 bash scripts/upgrade.sh --from v0.3.21 --to v0.3.22 --json)" \
  || fail "v0.3.22 on a migrated Twenty: $out"

# Storage v1.5.8 has already started on (it wrote the anchor) isn't backed up.
mv "${stack}"/data/rag_storage.bak-*-pre-v1.5.8 "${tmp}/rag.bak"
: > "${stack}/data/rag_storage/config_storage_anchor.json"
out="$(v322)" || fail "v0.3.22 anchored run failed: $out"
compgen -G "${stack}/data/rag_storage.bak-*" > /dev/null && fail "v0.3.22 backed up storage v1.5.8 already ran on"

# Nothing enabled: no rebuilds and no new backup; Hermes reloads and its
# notice stays, as on every install.
: > "${stack}/.env"
rm -f "${stack}/up.args"
out="$(v322)" || fail "v0.3.22 bare: $out"
case "$out" in *'"needs_user":[],"notices":[{'*'v0.23.6'*'}]'*) ;; *) fail "v0.3.22 bare result: $out" ;; esac
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "v0.3.22 bare up.sh args: $(cat "${stack}/up.args")"

# --- v0.3.23 -------------------------------------------------------------------
# OpenCode 2.5.1: opencode_data is backed up once while the container still has
# a 1.x image, opencode, opencode-mcp and gptr-mcp are rebuilt, and
# OPENCODE_SERVER_USERNAME leaves .env. The stub's opencode.version is what the
# image's opencode --version prints; TAR_FAIL=1 makes the tar fail.
new_stack v323
shipped_hooks
mkdir -p "${stack}/bin" "${stack}/stub"
cat > "${stack}/bin/docker" << 'EOF'
#!/bin/sh
d="$(dirname "$0")/../stub"
echo "$*" >> "$d/../docker.log"
svc="$(printf '%s\n' "$@" | sed -n 's/^label=com.docker.compose.service=//p')"
case "$*" in
  "compose config") [ -z "${CONFIG_FAIL:-}" ] || exit 1; echo "name: proj" ;;
  "volume ls"*volume=opencode_data*) [ -e "$d/opencode_data" ] && echo proj_opencode_data ;;
  "volume ls"*) ;;
  ps*status=running*) [ -e "$d/${svc}.running" ] && echo "id-${svc}" ;;
  ps*) [ -e "$d/${svc}.image" ] && echo "id-${svc}" ;;
  "inspect --format {{.Image}} "*) echo "sha256:${4#id-}" ;;
  "run --rm --entrypoint opencode sha256:opencode --version") cat "$d/opencode.version" ;;
  "stop "*) rm -f "$d/${2#id-}.running" ;;
  compose*" run "*" tar opencode "*) [ -z "${TAR_FAIL:-}" ] || exit 1; echo TAR ;;
esac
exit 0
EOF
chmod +x "${stack}/bin/docker"
echo assistant-opencode:local > "${stack}/stub/opencode.image"
echo 1.19.6 > "${stack}/stub/opencode.version"
: > "${stack}/stub/opencode.running"
echo assistant-opencode-mcp:local > "${stack}/stub/opencode-mcp.image"
: > "${stack}/stub/opencode-mcp.running"
: > "${stack}/stub/opencode_data"
printf '%s\n' 'COMPOSE_PROFILES=core,coding,research' 'OPENCODE_MCP_ENABLED=1' 'GPTR_MCP_ENABLED=1' \
  'OPENCODE_SERVER_USERNAME=opencode' 'OPENCODE_SERVER_PASSWORD=pw' > "${stack}/.env"
v323() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/upgrade.sh --from v0.3.22 --to v0.3.23 --json); }

out="$(v323)" || fail "v0.3.23 hook failed: $out"
[ "$(cat "${stack}"/data/backups/opencode-before-2.5.1-*.tar)" = TAR ] || fail "v0.3.23 no OpenCode backup"
grep -qx 'stop id-opencode-mcp' "${stack}/docker.log" || fail "v0.3.23 opencode-mcp not stopped for the backup"
grep -qx 'stop id-opencode' "${stack}/docker.log" || fail "v0.3.23 opencode not stopped for the backup"
grep -q 'run --rm --no-deps -T --entrypoint tar opencode -C /home/opencode/.local/share/opencode -cf - \.$' \
  "${stack}/docker.log" || fail "v0.3.23 tar call: $(cat "${stack}/docker.log")"
grep -q OPENCODE_SERVER_USERNAME "${stack}/.env" && fail "v0.3.23 left OPENCODE_SERVER_USERNAME in .env"
grep -qx 'OPENCODE_SERVER_PASSWORD=pw' "${stack}/.env" || fail "v0.3.23 lost OPENCODE_SERVER_PASSWORD"
up_args="$(cat "${stack}/up.args")"
case "$up_args" in *"--build opencode --build opencode-mcp --build gptr-mcp"*) ;; *) fail "v0.3.23 up.sh args: $up_args" ;; esac
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.23 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert d["needs_user"] == [], d
notes = [n["message"] for n in d["notices"] if "OpenCode" in n["message"]]
assert len(notes) == 2, d
assert not any("OPENCODE_SERVER_USERNAME" in n["message"] for n in d["notices"]), d
assert "opencode-before-2.5.1-" in notes[0] and "migration/v1" in notes[0], d
assert "2.5.1" in notes[1] and "subagents" in notes[1], d
EOF

# A second run makes no new backup and stops nothing.
rm "${stack}/docker.log"
: > "${stack}/stub/opencode.running"
out="$(v323)" || fail "v0.3.23 second run failed: $out"
[ "$(find "${stack}/data/backups" -name 'opencode-before-*' | wc -l | tr -d ' ')" = 1 ] || fail "v0.3.23 second backup"
grep -Eq '^(stop|compose.* run )' "${stack}/docker.log" && fail "v0.3.23 second run touched containers: $(cat "${stack}/docker.log")"

# A container already on 2.x is not backed up: its data has been converted.
rm -f "${stack}"/data/backups/opencode-before-*.tar "${stack}/docker.log"
echo 'opencode v2.5.1' > "${stack}/stub/opencode.version"
out="$(v323)" || fail "v0.3.23 on 2.x failed: $out"
compgen -G "${stack}/data/backups/opencode-before-*" > /dev/null && fail "v0.3.23 backed up data 2.x already converted"
grep -q '^stop' "${stack}/docker.log" && fail "v0.3.23 stopped a 2.x opencode"

# A failed tar stops the upgrade before the start and leaves nothing behind.
echo 1.19.6 > "${stack}/stub/opencode.version"
rm -f "${stack}/up.args"
set +e
out="$(TAR_FAIL=1 v323 2> /dev/null)"
rc=$?
set -e
[ "$rc" = 4 ] || fail "v0.3.23 failed backup exit ${rc}: $out"
case "$out" in *"couldn't back up OpenCode's data"*) ;; *) fail "v0.3.23 failed backup message: $out" ;; esac
[ -z "$(find "${stack}/data/backups" -name 'opencode-*')" ] || fail "v0.3.23 failed backup left a file"
[ ! -e "${stack}/up.args" ] || fail "v0.3.23 started after a failed backup"

# The coding profile without OPENCODE_MCP_ENABLED still runs opencode: backed
# up and rebuilt, opencode-mcp not. A custom username gets a notice.
rm -f "${stack}"/data/backups/opencode-before-*.tar "${stack}/up.args"
printf '%s\n' 'COMPOSE_PROFILES=core,coding' 'OPENCODE_SERVER_USERNAME=me' > "${stack}/.env"
out="$(v323)" || fail "v0.3.23 coding profile only: $out"
[ "$(cat "${stack}"/data/backups/opencode-before-2.5.1-*.tar)" = TAR ] || fail "v0.3.23 coding profile only: no backup"
up_args="$(cat "${stack}/up.args")"
case "$up_args " in *"--build opencode "*) ;; *) fail "v0.3.23 coding profile only up.sh args: $up_args" ;; esac
case "$up_args" in *opencode-mcp*) fail "v0.3.23 rebuilt opencode-mcp with it off: $up_args" ;; esac
case "$out" in *"OPENCODE_SERVER_USERNAME=me is gone"*) ;; *) fail "v0.3.23 no notice for a custom username: $out" ;; esac

# compose config failing with OpenCode on stops the upgrade before the start.
rm -f "${stack}"/data/backups/opencode-before-*.tar "${stack}/up.args"
set +e
out="$( (cd "$stack" && PATH="${stack}/bin:${PATH}" CONFIG_FAIL=1 bash scripts/upgrade.sh --from v0.3.22 --to v0.3.23 --json 2> /dev/null))"
rc=$?
set -e
[ "$rc" = 4 ] || fail "v0.3.23 without compose config exit ${rc}: $out"
case "$out" in *"needs docker compose config"*) ;; *) fail "v0.3.23 without compose config: $out" ;; esac
[ ! -e "${stack}/up.args" ] || fail "v0.3.23 started without a backup"

# OpenCode and gptr off: no OpenCode backup, rebuild or notice.
printf 'COMPOSE_PROFILES=core\n' > "${stack}/.env"
rm -f "${stack}/docker.log" "${stack}/up.args"
out="$(v323)" || fail "v0.3.23 bare: $out"
case "$(cat "${stack}/up.args")" in *opencode* | *gptr*) fail "v0.3.23 bare up.sh args: $(cat "${stack}/up.args")" ;; esac
case "$out" in *OpenCode*) fail "v0.3.23 bare notices: $out" ;; esac
compgen -G "${stack}/data/backups/opencode-before-*" > /dev/null && fail "v0.3.23 bare made a backup"
case "$(cat "${stack}/up.args")" in *--reload-hermes) ;; *) fail "v0.3.23 bare: no Hermes reload: $(cat "${stack}/up.args")" ;; esac

# Hermes v1.0.0: the home is backed up once with hermes stopped while the pin
# is v0.23.6 or unset, v0.3.22's pins move, a pin of the user's own stays with
# a notice, and bitwarden-signin and client-gateway are rebuilt.
v323_docker="${stack}/bin/docker"
new_stack v323h
shipped_hooks
mkdir -p "${stack}/bin" "${stack}/stub" "${stack}/data/hermes"
cp "$v323_docker" "${stack}/bin/docker"
echo state > "${stack}/data/hermes/state.txt"
echo nousresearch/hermes-agent:v0.23.6 > "${stack}/stub/hermes.image"
: > "${stack}/stub/hermes.running"
echo ghcr.io/nesquena/hermes-webui:0.52.777 > "${stack}/stub/hermes-webui.image"
: > "${stack}/stub/hermes-webui.running"
printf '%s\n' 'COMPOSE_PROFILES=core,client-gateway' 'BITWARDEN_ENABLED=1' \
  'HERMES_AGENT_IMAGE_TAG=v0.23.6' 'HERMES_WEBUI_IMAGE_TAG=0.52.777' > "${stack}/.env"
out="$(v323)" || fail "v0.3.23 Hermes: $out"
grep -qx HERMES_AGENT_IMAGE_TAG=v1.0.0 "${stack}/.env" || fail "v0.3.23 agent pin: $(cat "${stack}/.env")"
grep -qx HERMES_WEBUI_IMAGE_TAG=0.52.786 "${stack}/.env" || fail "v0.3.23 WebUI pin: $(cat "${stack}/.env")"
[ "$(cat "${stack}"/data/hermes.bak-*-pre-v1.0.0/state.txt)" = state ] || fail "v0.3.23 no Hermes backup"
grep -qx 'stop id-hermes' "${stack}/docker.log" || fail "v0.3.23 hermes not stopped for its backup"
grep -qx 'stop id-hermes-webui' "${stack}/docker.log" || fail "v0.3.23 hermes-webui not stopped for its backup"
[ "$(cat "${stack}/up.args")" = "--build bitwarden-signin --build client-gateway --reload-hermes" ] \
  || fail "v0.3.23 Hermes up.sh args: $(cat "${stack}/up.args")"
case "$out" in *'v1.0.0'*'trust: untrusted'*) ;; *) fail "v0.3.23 Hermes notice: $out" ;; esac

# A second run (pin now v1.0.0) makes no new backup and stops nothing.
rm -f "${stack}/docker.log"
: > "${stack}/stub/hermes.running"
out="$(v323)" || fail "v0.3.23 Hermes second run: $out"
[ "$(find "${stack}/data" -maxdepth 1 -name 'hermes.bak-*' | wc -l | tr -d ' ')" = 1 ] || fail "v0.3.23 second Hermes backup"
grep -q '^stop' "${stack}/docker.log" && fail "v0.3.23 second run stopped: $(cat "${stack}/docker.log")"

# A tag of the user's own is kept, with a notice, and gets no backup.
rm -rf "${stack}"/data/hermes.bak-*
printf '%s\n' 'HERMES_AGENT_IMAGE_TAG=v0.23.5' > "${stack}/.env"
out="$(v323)" || fail "v0.3.23 own Hermes tag: $out"
grep -qx HERMES_AGENT_IMAGE_TAG=v0.23.5 "${stack}/.env" || fail "v0.3.23 changed an own tag"
case "$out" in *'HERMES_AGENT_IMAGE_TAG=v0.23.5 in .env is kept'*) ;; *) fail "v0.3.23 own tag notice: $out" ;; esac
compgen -G "${stack}/data/hermes.bak-*" > /dev/null && fail "v0.3.23 backed up under an own tag"


# Triage jobs: a mail-triage or messages-triage job that still has monitor_url
# and no monitor_script is reported once per job; a current job, another job
# with monitor_url, or no jobs file reports nothing.
printf 'COMPOSE_PROFILES=core\n' > "${stack}/.env"
mkdir -p "${stack}/data/hermes/cron"
cat > "${stack}/data/hermes/cron/jobs.json" << 'EOF'
{"jobs": [
  {"name": "mail-triage", "monitor_url": "http://mail-mcp:8000/watermark", "schedule": "every 15m"},
  {"name": "messages-triage", "monitor_url": "http://messages-mcp:8000/watermark", "monitor_script": null},
  {"name": "news", "monitor_url": "https://example.com/feed"}
]}
EOF
out="$(v323)" || fail "v0.3.23 old triage jobs: $out"
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.23 old triage jobs done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert [n["id"] for n in d["needs_user"]] == ["mail-triage-monitor-script", "messages-triage-monitor-script"], d
assert "make mail-triage-cron SCHEDULE=" in d["needs_user"][0]["message"], d
assert "make messages-triage-cron SCHEDULE=" in d["needs_user"][1]["message"], d
EOF
# A second run reports the same, under the same ids.
out="$(v323)" || fail "v0.3.23 old triage jobs second run: $out"
case "$out" in *'"needs_user":[{"id":"mail-triage-monitor-script"'*) ;; *) fail "v0.3.23 triage second run: $out" ;; esac

cat > "${stack}/data/hermes/cron/jobs.json" << 'EOF'
{"jobs": [
  {"name": "mail-triage", "monitor_script": "mail-triage-watermark.py"},
  {"name": "messages-triage", "monitor_url": "http://messages-mcp:8000/watermark", "monitor_script": "messages-triage-watermark.py"}
]}
EOF
out="$(v323)" || fail "v0.3.23 current triage jobs: $out"
case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.23 current triage jobs needs_user: $out" ;; esac
case "$out" in *triage*) fail "v0.3.23 current triage jobs: $out" ;; esac

echo 'not json' > "${stack}/data/hermes/cron/jobs.json"
out="$(v323 2> /dev/null)" || fail "v0.3.23 unreadable jobs file: $out"
case "$out" in *'"needs_user":[]'*"Couldn't check data/hermes/cron/jobs.json"*) ;; *) fail "v0.3.23 unreadable jobs file: $out" ;; esac

rm -rf "${stack}/data/hermes/cron"
out="$(v323)" || fail "v0.3.23 no jobs file: $out"
case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.23 no jobs file needs_user: $out" ;; esac
case "$out" in *triage* | *jobs.json*) fail "v0.3.23 no jobs file: $out" ;; esac

# --- v0.3.24 -------------------------------------------------------------------
# Rebuilds follow COMPOSE_PROFILES, dead .env keys go, LIGHTRAG_BASE_IMAGE
# becomes LIGHTRAG_IMAGE, a TWENTY_<SLUG>_KEY goes only beside its CRM_ twin, a
# renamed profile is reported, and overrides of hermes' volumes get a notice.
new_stack v324
shipped_hooks
mkdir -p "${stack}/data/hermes/profiles/browser" "${stack}/data/hermes/profiles/work"
: > "${stack}/data/hermes/profiles/browser/config.yaml"
: > "${stack}/data/hermes/profiles/work/config.yaml"
printf '%s\n' 'TWENTY_MAIN_KEY=a' 'CRM_MAIN_KEY=a' 'TWENTY_OLD_KEY=b' 'OTHER=1' > "${stack}/data/hermes/.env"
printf '%s\n' 'TWENTY_SALES_KEY=c' 'CRM_SALES_KEY=c' > "${stack}/data/hermes/profiles/work/.env"
printf '%s\n' 'COMPOSE_PROFILES=core,coding,email,client-gateway' 'COMPOSE_FILE=docker-compose.yml:mine.yml' \
  'LIGHTRAG_MCP_CONNECT_TIMEOUT=30' 'MAIL_DRAFTS_MCP_CONNECT_TIMEOUT=30' 'LLM_CONNECT_TIMEOUT=10' \
  'HERMES_BROWSER_PROFILE_NAME=browser' 'HERMES_API_PROFILE_NAME=api' 'SEARXNG_URL=http://searxng:8080' \
  'LIGHTRAG_BASE_IMAGE=me/lightrag:1' 'HERMES_AGENT_IMAGE_TAG=v0.23.6' > "${stack}/.env"
printf 'services:\n  hermes:\n    volumes:\n      - ./x:/x\n' > "${stack}/mine.yml"
v324() { (cd "$stack" && bash scripts/upgrade.sh --from v0.3.23 --to v0.3.24 --json); }

out="$(v324)" || fail "v0.3.24 hook failed: $out"
[ "$(cat "${stack}/up.args")" = "--build client-gateway --build opencode --build opencode-mcp --build email-indexer --build email-mcp --reload-hermes" ] \
  || fail "v0.3.24 up.sh args: $(cat "${stack}/up.args")"
grep -Eq '_MCP_CONNECT_TIMEOUT|PROFILE_NAME|SEARXNG_URL|LIGHTRAG_BASE_IMAGE' "${stack}/.env" \
  && fail "v0.3.24 left a dead key: $(cat "${stack}/.env")"
grep -qx LLM_CONNECT_TIMEOUT=10 "${stack}/.env" || fail "v0.3.24 dropped LLM_CONNECT_TIMEOUT"
grep -qx LIGHTRAG_IMAGE=me/lightrag:1 "${stack}/.env" || fail "v0.3.24 no LIGHTRAG_IMAGE: $(cat "${stack}/.env")"
[ "$(cat "${stack}/data/hermes/.env")" = "$(printf '%s\n' CRM_MAIN_KEY=a TWENTY_OLD_KEY=b OTHER=1)" ] \
  || fail "v0.3.24 default profile .env: $(cat "${stack}/data/hermes/.env")"
[ "$(cat "${stack}/data/hermes/profiles/work/.env")" = CRM_SALES_KEY=c ] \
  || fail "v0.3.24 work profile .env: $(cat "${stack}/data/hermes/profiles/work/.env")"
python3 - "$(printf '%s\n' "$out" | tail -1)" << 'EOF' || fail "v0.3.24 done line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert [n["id"] for n in d["needs_user"]] == ["profile-name-api-server"], d
assert "HERMES_API_PROFILE_NAME=api" in d["needs_user"][0]["message"], d
notes = [n["message"] for n in d["notices"]]
assert len(notes) == 2, d
assert "HERMES_AGENT_IMAGE_TAG=v0.23.6" in notes[0], d
assert notes[1].startswith("mine.yml sets volumes on hermes"), d
EOF

# A second run changes nothing and asks the user nothing new.
cp "${stack}/.env" "${tmp}/env324"
out="$(v324)" || fail "v0.3.24 second run: $out"
cmp -s "${stack}/.env" "${tmp}/env324" || fail "v0.3.24 not idempotent on .env"
case "$out" in *'"needs_user":[]'*) ;; *) fail "v0.3.24 second run needs_user: $out" ;; esac

# Both image names set: LIGHTRAG_IMAGE wins, with a notice; core only rebuilds nothing.
printf '%s\n' 'LIGHTRAG_BASE_IMAGE=old/lr:1' 'LIGHTRAG_IMAGE=new/lr:2' > "${stack}/.env"
rm -f "${stack}/mine.yml"
out="$(v324)" || fail "v0.3.24 both image names: $out"
grep -qx LIGHTRAG_IMAGE=new/lr:2 "${stack}/.env" || fail "v0.3.24 changed LIGHTRAG_IMAGE: $(cat "${stack}/.env")"
grep -q LIGHTRAG_BASE_IMAGE "${stack}/.env" && fail "v0.3.24 left LIGHTRAG_BASE_IMAGE"
case "$out" in *'LIGHTRAG_BASE_IMAGE=old/lr:1 is gone'*) ;; *) fail "v0.3.24 both image names notice: $out" ;; esac
[ "$(cat "${stack}/up.args")" = "--reload-hermes" ] || fail "v0.3.24 core up.sh args: $(cat "${stack}/up.args")"

# --- v0.3.25 -------------------------------------------------------------------
# Rebuilds follow COMPOSE_PROFILES, Hermes always reloads, .env is untouched and
# the user has nothing to do.
new_stack v325
shipped_hooks
v325() { (cd "$stack" && bash scripts/upgrade.sh --from v0.3.24 --to v0.3.25 --json); }
v325_args() {
  printf 'COMPOSE_PROFILES=%s\n' "$1" > "${stack}/.env"
  cp "${stack}/.env" "${tmp}/env325"
  out="$(v325)" || fail "v0.3.25 hook failed on $1: $out"
  [ "$(cat "${stack}/up.args")" = "$2" ] || fail "v0.3.25 up.sh args on $1: $(cat "${stack}/up.args")"
  cmp -s "${stack}/.env" "${tmp}/env325" || fail "v0.3.25 changed .env: $(cat "${stack}/.env")"
  case "$out" in *'"hooks":["v0.3.25"],"needs_user":[],"notices":[]'*) ;; *) fail "v0.3.25 done line on $1: $out" ;; esac
}
v325_args core,bitwarden,client-gateway,coding,detector,email \
  "--build client-gateway --build bitwarden-broker --build bitwarden-signin --build opencode-mcp --build detector --reload-hermes"
v325_args core --reload-hermes

# --- v0.3.26 -------------------------------------------------------------------
# v0.3.25's pins move, a value of the user's own stays with a notice, and n8n,
# Twenty, Vikunja and Vaultwarden are each backed up once before their new
# images migrate them. v0.3.18's docker stub, plus Vaultwarden's tar and psql;
# sourced, the stub finds its files through this wrapper's $0.
new_stack v326
shipped_hooks
mkdir -p "${stack}/bin" "${stack}/stub"
cat > "${stack}/bin/docker" << EOF
#!/bin/sh
case "\$*" in
  compose*" run "*" tar vaultwarden "*)
    echo "\$*" >> "${stack}/docker.log"
    [ -z "\${TAR_FAIL:-}" ] || exit 1
    echo VAULT; exit 0 ;;
  compose*" exec -T postgres-db psql "*) echo "\${VIKUNJA_TABLES:-0}"; exit 0 ;;
esac
. "${tmp}/v318/bin/docker"
EOF
chmod +x "${stack}/bin/docker"
v326() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/upgrade.sh --from v0.3.25 --to v0.3.26 --json); }

# Rebuilds follow COMPOSE_PROFILES, Hermes always reloads, an .env without pins
# is untouched, and only an install with n8n gets the notice about its workflows.
v326_args() {
  printf 'COMPOSE_PROFILES=%s\n' "$1" > "${stack}/.env"
  cp "${stack}/.env" "${tmp}/env326"
  out="$(v326)" || fail "v0.3.26 hook failed on $1: $out"
  [ "$(cat "${stack}/up.args")" = "$2" ] || fail "v0.3.26 up.sh args on $1: $(cat "${stack}/up.args")"
  cmp -s "${stack}/.env" "${tmp}/env326" || fail "v0.3.26 changed .env: $(cat "${stack}/.env")"
}
v326_args core,web-browser,bitwarden,coding,email,email-drafts,mail,email-alias \
  "--build web-browser --build bitwarden-broker --build opencode-mcp --build email-indexer --build email-mcp --build email-outbox --build mail-mcp --build alias-mcp --reload-hermes"
case "$out" in *'"hooks":["v0.3.26"],"needs_user":[],"notices":[]'*) ;; *) fail "v0.3.26 done line: $out" ;; esac
[ ! -e "${stack}/data/backups" ] || fail "v0.3.26 made backups with nothing on"
v326_args core,automation --reload-hermes
case "$out" in *'"needs_user":[]'*'n8n-reimport WORKFLOWS=1'*) ;; *) fail "v0.3.26 n8n notice: $out" ;; esac

echo n8nio/n8n:2.50.8 > "${stack}/stub/n8n.image"
: > "${stack}/stub/n8n.running"
: > "${stack}/stub/n8n_storage"
echo twentycrm/twenty:v2.71.0 > "${stack}/stub/twenty-server.image"
echo vikunja/vikunja:2.8.0 > "${stack}/stub/vikunja.image"
echo vaultwarden/server:1.37.5@sha256:4fe1 > "${stack}/stub/vaultwarden.image"
: > "${stack}/stub/vaultwarden.running"
mkdir -p "${stack}/data/addons/bitwarden/vaultwarden" "${stack}/data/db"
printf '%s\n' 'COMPOSE_PROFILES=core' 'AUTOMATION_ENABLED=1' 'TWENTY_LOCAL_ENABLED=1' 'VIKUNJA_LOCAL_ENABLED=1' \
  'N8N_IMAGE=n8nio/n8n:2.50.8' 'TWENTY_IMAGE=twentycrm/twenty:v2.71.0' 'VIKUNJA_IMAGE=vikunja/vikunja:2.8.0' \
  'SQL_MCP_IMAGE=crystaldba/postgres-mcp:0.3.0' 'MCP_SEARXNG_IMAGE=isokoliuk/mcp-searxng:2.12.0' \
  'VAULTWARDEN_TLS_IMAGE=nginx:1.30.8-alpine' > "${stack}/.env"
rm -f "${stack}/docker.log"
out="$(v326)" || fail "v0.3.26 with pins failed: $out"
for want in N8N_IMAGE=n8nio/n8n:2.50.21 TWENTY_IMAGE=twentycrm/twenty:v2.75.3 VIKUNJA_IMAGE=vikunja/vikunja:2.9.1 \
  SQL_MCP_IMAGE=crystaldba/postgres-mcp:0.4.0 MCP_SEARXNG_IMAGE=isokoliuk/mcp-searxng:2.12.0 \
  VAULTWARDEN_TLS_IMAGE=nginx:1.30.9-alpine; do
  grep -qx "$want" "${stack}/.env" || fail "v0.3.26 .env lacks ${want}: $(cat "${stack}/.env")"
done
grep -q VIKUNJA_PROXY_IMAGE "${stack}/.env" && fail "v0.3.26 added an unset pin"
case "$out" in *'MCP_SEARXNG_IMAGE=isokoliuk/mcp-searxng:2.12.0'*'twenty-before-v2.75.3-'*) ;; *) fail "v0.3.26 notices: $out" ;; esac
[ "$(cat "${stack}"/data/backups/n8n-before-2.50.21-*.tar)" = TAR ] || fail "v0.3.26 no n8n backup"
[ "$(cat "${stack}"/data/backups/vaultwarden-before-1.38.0-*.tar)" = VAULT ] || fail "v0.3.26 no Vaultwarden backup"
[ "$(cat "${stack}"/data/backups/vikunja-before-2.9.1-*.sql)" = "-- DUMP" ] || fail "v0.3.26 no Vikunja dump"
[ "$(cat "${stack}"/data/twenty/backups/twenty-before-v2.75.3-*.sql)" = "-- DUMP" ] || fail "v0.3.26 no Twenty dump"
grep -qx 'stop id-n8n' "${stack}/docker.log" || fail "v0.3.26 n8n not stopped"
[ "$(grep -nx 'stop id-vaultwarden' "${stack}/docker.log" | cut -d: -f1)" -lt "$(grep -n ' tar vaultwarden -C / -cf - data$' "${stack}/docker.log" | cut -d: -f1)" ] \
  || fail "v0.3.26 copied Vaultwarden before stopping it"
grep -q 'pg_dump -U postgres -n vikunja assistant$' "${stack}/docker.log" || fail "v0.3.26 Vikunja dump arguments"

# A second run makes no new backup.
rm "${stack}/docker.log"
v326 > /dev/null || fail "v0.3.26 second run"
grep -Eq '^(stop|compose.* (run|exec|up) )' "${stack}/docker.log" && fail "v0.3.26 second run touched containers: $(cat "${stack}/docker.log")"

# A failed Vaultwarden copy or Vikunja dump stops the upgrade before the start
# and leaves no partial file.
for case in TAR_FAIL:vaultwarden DUMP_FAIL:vikunja; do
  rm -f "${stack}/data/backups/${case#*:}"-* "${stack}/up.args"
  set +e
  out="$(export "${case%%:*}=1"; v326 2> /dev/null)"
  rc=$?
  set -e
  [ "$rc" = 4 ] || fail "v0.3.26 ${case} exit ${rc}: $out"
  [ -z "$(find "${stack}/data/backups" -name "${case#*:}-*")" ] || fail "v0.3.26 ${case} left a file"
  [ ! -e "${stack}/up.args" ] || fail "v0.3.26 started after ${case}"
  [ "$case" = DUMP_FAIL:vikunja ] || v326 > /dev/null || fail "v0.3.26 retry after ${case}"
done

# After docker compose down there are no containers, but the data is still
# migrated on the next start: Vaultwarden's folder is backed up, and Vikunja's
# schema when it has tables.
for tables in 0 42; do
  rm -rf "${stack}/data/backups" "${stack}/stub/vikunja.image" "${stack}/stub/vaultwarden.image"
  (export VIKUNJA_TABLES="$tables"; v326 > /dev/null) || fail "v0.3.26 without containers"
  [ -n "$(find "${stack}/data/backups" -name 'vaultwarden-before-*.tar')" ] || fail "v0.3.26 no Vaultwarden backup without a container"
  dumps="$(find "${stack}/data/backups" -name 'vikunja-before-*.sql' | wc -l | tr -d ' ')"
  [ "$dumps" = "$([ "$tables" = 0 ] && echo 0 || echo 1)" ] || fail "v0.3.26 with ${tables} Vikunja tables made ${dumps} dumps"
done

# Every service already on its new image: nothing to back up.
rm -rf "${stack}/data/backups" "${stack}/data/twenty"
echo n8nio/n8n:2.50.21 > "${stack}/stub/n8n.image"
echo twentycrm/twenty:v2.75.3 > "${stack}/stub/twenty-server.image"
echo vikunja/vikunja:2.9.1 > "${stack}/stub/vikunja.image"
echo vaultwarden/server:1.38.0@sha256:56a4 > "${stack}/stub/vaultwarden.image"
v326 > /dev/null || fail "v0.3.26 on migrated services"
[ ! -e "${stack}/data/backups" ] && [ ! -e "${stack}/data/twenty" ] || fail "v0.3.26 backed up migrated services"

# --- v0.3.27: Hermes v1.1.2 ------------------------------------------------------
# The home is backed up once, with hermes stopped, while the pin is v1.0.0 or
# unset; v0.3.26's pins move; the images built from Hermes are rebuilt where
# they are on; a tag of the user's own stays and gets no backup.
v327() { (cd "$stack" && PATH="${stack}/bin:${PATH}" bash scripts/upgrade.sh --from v0.3.26 --to v0.3.27 --json); }
new_stack v327
shipped_hooks
testkit_stack "$stack" scripts/lib/python.sh scripts/lib/opencode_providers.py
mkdir -p "${stack}/bin" "${stack}/stub" "${stack}/data/hermes"
cp "$v323_docker" "${stack}/bin/docker"
echo state > "${stack}/data/hermes/state.txt"
echo nousresearch/hermes-agent:v1.0.0 > "${stack}/stub/hermes.image"
echo ghcr.io/nesquena/hermes-webui:0.52.786 > "${stack}/stub/hermes-webui.image"
: > "${stack}/stub/hermes.running"
: > "${stack}/stub/hermes-webui.running"
printf '%s\n' 'COMPOSE_PROFILES=core,client-gateway' 'BITWARDEN_ENABLED=1' \
  'HERMES_AGENT_IMAGE_TAG=v1.0.0' 'HERMES_WEBUI_IMAGE_TAG=0.52.786' > "${stack}/.env"
out="$(v327)" || fail "v0.3.27: $out"
grep -qx HERMES_AGENT_IMAGE_TAG=v1.1.2 "${stack}/.env" || fail "v0.3.27 agent pin: $(cat "${stack}/.env")"
grep -qx HERMES_WEBUI_IMAGE_TAG=0.52.797 "${stack}/.env" || fail "v0.3.27 WebUI pin: $(cat "${stack}/.env")"
[ "$(cat "${stack}"/data/hermes.bak-*-pre-v1.1.2/state.txt)" = state ] || fail "v0.3.27 no Hermes backup"
grep -qx 'stop id-hermes' "${stack}/docker.log" || fail "v0.3.27 hermes not stopped for its backup"
grep -qx 'stop id-hermes-webui' "${stack}/docker.log" || fail "v0.3.27 hermes-webui not stopped for its backup"
[ "$(cat "${stack}/up.args")" = "--build bitwarden-signin --build client-gateway --build llm-proxy --reload-hermes" ] \
  || fail "v0.3.27 up.sh args: $(cat "${stack}/up.args")"
case "$out" in *'v1.1.2'*browser_exec*) ;; *) fail "v0.3.27 notice: $out" ;; esac

case "$out" in *'own tool list'* | *'check your cron jobs'*) fail "v0.3.27 cron notice without jobs: $out" ;; esac

# A second run (pin now v1.1.2) makes no new backup and stops nothing. Cron jobs
# whose own list names no server are named, with what they lose, never prompts.
testkit_stack "$stack" scripts/check-mail-cron.py scripts/lib/python.sh scripts/lib/hermes_profiles.py
mkdir -p "${stack}/data/hermes/profiles/browser/cron"
cat > "${stack}/data/hermes/profiles/browser/config.yaml" << 'EOF'
mcp_servers:
  house-main:
    url: http://homeassistant.example.com:8123/api/mcp
  searxng:
    url: http://mcp-searxng:3000/mcp
platform_toolsets:
  cron:
  - terminal
  - searxng
EOF
cat > "${stack}/data/hermes/profiles/browser/cron/jobs.json" << 'EOF'
{"jobs": [
  {"id": "a1", "name": "brief", "prompt": "SECRET-PROMPT", "enabled_toolsets": ["terminal"]},
  {"id": "a2", "name": "lights", "prompt": "SECRET-PROMPT", "enabled_toolsets": ["house-main"]},
  {"id": "a3", "name": "plain", "prompt": "SECRET-PROMPT"}
]}
EOF
rm -f "${stack}/docker.log"
: > "${stack}/stub/hermes.running"
out="$(v327)" || fail "v0.3.27 second run"
case "$out" in *"browser: cron job a1 'brief': house-main"*) ;; *) fail "v0.3.27 cron job notice: $out" ;; esac
case "$out" in *SECRET-PROMPT* | *"'lights'"* | *"'plain'"*) fail "v0.3.27 cron job notice says too much: $out" ;; esac
[ "$(find "${stack}/data" -maxdepth 1 -name 'hermes.bak-*' | wc -l | tr -d ' ')" = 1 ] || fail "v0.3.27 second backup"
grep -q '^stop' "${stack}/docker.log" && fail "v0.3.27 second run stopped: $(cat "${stack}/docker.log")"

# OpenCode's providers: only "local" writes nothing; others, and a model's own
# provider, go to .env once, without the disabled ones; a set value stays.
mkdir -p "${stack}/opencode"
printf '%s\n' '{"model": "local/m", "provider": {"local": {}}}' > "${stack}/opencode/opencode.local.json"
out="$(v327)" || fail "v0.3.27 local provider: $out"
grep -q OPENCODE_CONFIG_CONTENT "${stack}/.env" && fail "v0.3.27 wrote providers for local alone"
printf '%s\n' '{"model": "acme/m", "provider": {"local": {}, "ollama": {}, "openai": {}}, "disabled_providers": ["openai"]}' \
  > "${stack}/opencode/opencode.local.json"
out="$(v327)" || fail "v0.3.27 own providers: $out"
grep -qxF 'OPENCODE_CONFIG_CONTENT={"enabled_providers":["acme","local","ollama"]}' "${stack}/.env" \
  || fail "v0.3.27 providers: $(cat "${stack}/.env")"
case "$out" in *'only the providers named in .env'*) ;; *) fail "v0.3.27 provider notice: $out" ;; esac
# A list the config already has is kept as it is, never widened to every
# provider the config defines.
grep -v OPENCODE_CONFIG_CONTENT "${stack}/.env" > "${stack}/.env.new" && mv "${stack}/.env.new" "${stack}/.env"
printf '%s\n' '{"model": "local/m", "provider": {"local": {}, "ollama": {}}, "enabled_providers": ["local"]}' \
  > "${stack}/opencode/opencode.local.json"
out="$(v327)" || fail "v0.3.27 own provider list: $out"
grep -q OPENCODE_CONFIG_CONTENT "${stack}/.env" && fail "v0.3.27 widened a provider list: $(cat "${stack}/.env")"
printf '%s\n' '{"provider": {"local": {}, "ollama": {}}, "enabled_providers": ["local", "acme", "openai"], "disabled_providers": ["openai"]}' \
  > "${stack}/opencode/opencode.local.json"
out="$(v327)" || fail "v0.3.27 own provider list: $out"
grep -qxF 'OPENCODE_CONFIG_CONTENT={"enabled_providers":["acme","local"]}' "${stack}/.env" \
  || fail "v0.3.27 own provider list: $(cat "${stack}/.env")"
printf '{broken\n' > "${stack}/opencode/opencode.local.json"
out="$(v327)" || fail "v0.3.27 providers second run: $out"
case "$out" in *opencode.local.json*) fail "v0.3.27 read the config with a value set: $out" ;; esac
grep -v OPENCODE_CONFIG_CONTENT "${stack}/.env" > "${stack}/.env.new" && mv "${stack}/.env.new" "${stack}/.env"
out="$(v327 2> /dev/null)" || fail "v0.3.27 broken OpenCode config: $out"
case "$out" in *"Couldn't read opencode/opencode.local.json"*) ;; *) fail "v0.3.27 broken config notice: $out" ;; esac

# An unset tag is backed up too, and only llm-proxy is rebuilt with both add-ons off.
rm -rf "${stack}"/data/hermes.bak-*
printf 'COMPOSE_PROFILES=core\n' > "${stack}/.env"
v327 > /dev/null || fail "v0.3.27 unset tag"
compgen -G "${stack}/data/hermes.bak-*-pre-v1.1.2" > /dev/null || fail "v0.3.27 no backup with an unset tag"
[ "$(cat "${stack}/up.args")" = "--build llm-proxy --reload-hermes" ] || fail "v0.3.27 bare up.sh args: $(cat "${stack}/up.args")"

rm -rf "${stack}"/data/hermes.bak-*
printf 'HERMES_AGENT_IMAGE_TAG=v1.0.1\n' > "${stack}/.env"
out="$(v327)" || fail "v0.3.27 own tag: $out"
grep -qx HERMES_AGENT_IMAGE_TAG=v1.0.1 "${stack}/.env" || fail "v0.3.27 changed an own tag"
case "$out" in *'HERMES_AGENT_IMAGE_TAG=v1.0.1 in .env is kept'*) ;; *) fail "v0.3.27 own tag notice: $out" ;; esac
compgen -G "${stack}/data/hermes.bak-*" > /dev/null && fail "v0.3.27 backed up under an own tag"

echo "ok upgrade.sh"
