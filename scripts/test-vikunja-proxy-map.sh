#!/usr/bin/env bash
# vikunja-proxy's login map: the template goes through the nginx image's own
# envsubst entrypoint, `nginx -t` accepts it with and without a map file, and
# a running proxy in front of a stub upstream sends the mapped body for the
# default and ?instance=main, and answers 503 when no map exists. The proxy
# also passes paths and queries on as sent, keeps /login-local's access rules,
# and follows the upstream to a new address without a restart.
#
#   bash scripts/test-vikunja-proxy-map.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

skip() { printf 'SKIP %s\n' "$1"; exit 77; }
command -v docker >/dev/null 2>&1 || skip "docker is not installed"
docker info >/dev/null 2>&1 || skip "the Docker daemon is not running"
# The image the compose file pins for vikunja-proxy.
IMAGE="$(compose_cat "$ROOT" | sed -n 's/.*VIKUNJA_PROXY_IMAGE:-\([^}]*\)}.*/\1/p' | head -1)"
[ -n "$IMAGE" ] || fail "no vikunja-proxy image in the compose files"
# The NGINX_* environment compose gives the service, which its entrypoint reads.
ENV_ARGS=()
while IFS= read -r line; do
  [ -z "$line" ] || ENV_ARGS+=(-e "$line")
done <<ENVS
$(sed -n '/^  vikunja-proxy:/,/^  [a-z]/s/^      - \(NGINX_.*\)$/\1/p' "${ROOT}/addons/vikunja/compose.yml")
ENVS
[ "${#ENV_ARGS[@]}" -gt 0 ] || fail "no NGINX_ environment for vikunja-proxy in addons/vikunja/compose.yml"
# Pulled when missing: CI's runners start without it, and run-tests.py --strict
# fails a skip.
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "pulling ${IMAGE}" >&2
  docker pull -q "$IMAGE" >/dev/null 2>&1 || skip "$IMAGE is not pulled and docker pull failed"
fi

tmp="$(mktemp -d)"
suffix="$$"
net="vkproxy-test-${suffix}"
cleanup() {
  docker rm -f "vkproxy-test-proxy-${suffix}" "vkproxy-test-stub-${suffix}" \
    "vkproxy-test-filler-${suffix}" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT

TEMPLATE="${ROOT}/compose/vikunja-proxy/default.conf.template"
HTML="${ROOT}/compose/vikunja-proxy/login-local.html"
mkdir -p "$tmp/empty" "$tmp/mapped"
cat > "$tmp/mapped/login-map.conf" <<'MAP'
"" '{"username":"keith.a","password":"0a1b2c","long_token":true}';
main '{"username":"keith.a","password":"0a1b2c","long_token":true}';
MAP

# Runs the image's entrypoint (envsubst into conf.d) and then nginx -t.
nginx_t() { # MAPDIR
  docker run --rm --network none --add-host vikunja:127.0.0.1 "${ENV_ARGS[@]}" \
    -v "$TEMPLATE:/etc/nginx/templates/default.conf.template:ro" \
    -v "$HTML:/usr/share/nginx/html/login-local.html:ro" \
    -v "$1:/etc/nginx/vikunja:ro" "$IMAGE" nginx -t 2>&1
}
out="$(nginx_t "$tmp/empty")" || fail "nginx -t with no map file: $out"
ok "nginx -t passes with no map file"
out="$(nginx_t "$tmp/mapped")" || fail "nginx -t with a map file: $out"
ok "nginx -t passes with a map file"

# Live: a stub Vikunja logs the request line and body it receives on
# /api/v1/login, and answers any other path with the request line it got.
cat > "$tmp/stub.conf" <<'CONF'
log_format body escape=none '$request $request_body';
server {
    listen 3456;
    location / { default_type text/plain; return 200 "stub got $request"; }
    location /api/v1/login {
        access_log /dev/stdout body;
        proxy_pass http://127.0.0.1:3457;
    }
}
server {
    listen 3457;
    default_type application/json;
    return 200 '{"token":"stub"}';
}
CONF
docker network create --internal "$net" >/dev/null
start_stub() {
  docker run -d --name "vkproxy-test-stub-${suffix}" --network "$net" --network-alias vikunja \
    -v "$tmp/stub.conf:/etc/nginx/conf.d/default.conf:ro" "$IMAGE" >/dev/null
}
stub_address() {
  docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "vkproxy-test-stub-${suffix}"
}
start_stub

start_proxy() { # MAPDIR
  docker rm -f "vkproxy-test-proxy-${suffix}" >/dev/null 2>&1 || true
  docker run -d --name "vkproxy-test-proxy-${suffix}" --network "$net" "${ENV_ARGS[@]}" \
    -v "$TEMPLATE:/etc/nginx/templates/default.conf.template:ro" \
    -v "$HTML:/usr/share/nginx/html/login-local.html:ro" \
    -v "$1:/etc/nginx/vikunja:ro" "$IMAGE" >/dev/null
  i=0
  until docker exec "vkproxy-test-proxy-${suffix}" wget -q -O /dev/null http://127.0.0.1:8080/login-local 2>/dev/null; do
    i=$((i + 1)); [ "$i" -lt 30 ] || fail "the proxy did not start: $(docker logs "vkproxy-test-proxy-${suffix}" 2>&1 | tail -5)"
    sleep 0.5
  done
}
session() { # QUERY: prints the response status line and body
  docker exec "vkproxy-test-proxy-${suffix}" \
    wget -S -O- --header 'Sec-Fetch-Site: same-origin' "http://127.0.0.1:8080/login-local/session$1" 2>&1 || true
}
get() { # PATH [CURL ARGS]: prints the body, then the status on its own line
  local path="$1"; shift
  docker exec "vkproxy-test-proxy-${suffix}" \
    curl -s --max-time 5 -w '\n%{http_code}\n' "$@" "http://127.0.0.1:8080${path}" 2>&1 || true
}
status() { get "$@" | tail -1; }
stub_bodies() { docker logs "vkproxy-test-stub-${suffix}" 2>&1; }

start_proxy "$tmp/mapped"
want='{"username":"keith.a","password":"0a1b2c","long_token":true}'
res="$(session '')"
case "$res" in *'"token":"stub"'*) ;; *) fail "default session: $res" ;; esac
[ "$(stub_bodies | grep -cF -- "$want")" -ge 1 ] || fail "stub never saw the mapped body: $(stub_bodies)"
ok "the default session sends the mapped login body"
res="$(session '?instance=main')"
case "$res" in *'"token":"stub"'*) ;; *) fail "?instance=main session: $res" ;; esac
[ "$(stub_bodies | grep -cF -- "$want")" -ge 2 ] || fail "stub did not see a second mapped body: $(stub_bodies)"
ok "?instance=main sends the mapped login body"
res="$(session '?instance=other')"
case "$res" in *' 503 '*) ;; *) fail "unmapped instance should be 503: $res" ;; esac
ok "an instance with no map line answers 503"

stub_bodies | grep -qF -- "POST /api/v1/login" || fail "the login is not a POST to /api/v1/login: $(stub_bodies)"
ok "the session posts to Vikunja's login path"

res="$(get '/api/v1/tasks/a%2Fb?page=2&s=x%20y')"
case "$res" in *'stub got GET /api/v1/tasks/a%2Fb?page=2&s=x%20y HTTP/1.1'*) ;; *) fail "path and query changed on the way: $res" ;; esac
ok "any other path reaches Vikunja with its path and query as sent"

[ "$(status /login-local)" = 200 ] || fail "/login-local on 127.0.0.1 should be 200"
[ "$(status /login-local -H 'Host: evil.example')" = 403 ] || fail "/login-local for another host name should be 403"
[ "$(status /login-local/session -H 'Host: evil.example')" = 403 ] || fail "the session for another host name should be 403"
[ "$(status /login-local/session -H 'Sec-Fetch-Site: cross-site')" = 403 ] || fail "a cross-site session fetch should be 403"
[ "$(status /login-local/session -X POST)" = 403 ] || fail "a POST to the session should be 403"
ok "/login-local refuses other host names, cross-site fetches and POST"

# A recreated Vikunja comes back at another address. The filler takes the old one.
old="$(stub_address)"
docker rm -f "vkproxy-test-stub-${suffix}" >/dev/null
docker run -d --name "vkproxy-test-filler-${suffix}" --network "$net" --entrypoint sleep "$IMAGE" 600 >/dev/null
start_stub
new="$(stub_address)"
[ -n "$new" ] && [ "$new" != "$old" ] || fail "the recreated stub kept its address ($old), so this checks nothing"
i=0
until [ "$(status /api/v1/info)" = 200 ]; do
  i=$((i + 1)); [ "$i" -lt 30 ] || fail "the proxy still answers $(status /api/v1/info) after vikunja moved from $old to $new"
  sleep 1
done
res="$(session '')"
case "$res" in *'"token":"stub"'*) ;; *) fail "session after vikunja moved: $res" ;; esac
ok "a recreated vikunja is found at its new address without a restart"

start_proxy "$tmp/empty"
before="$(stub_bodies | grep -cF -- "$want")"
res="$(session '')"
case "$res" in *' 503 '*) ;; *) fail "no map file should be 503: $res" ;; esac
[ "$(stub_bodies | grep -cF -- "$want")" = "$before" ] || fail "the stub got a login with no map file"
ok "no map file answers 503 and sends nothing upstream"
