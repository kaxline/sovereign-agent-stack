#!/usr/bin/env bash
# vikunja-proxy's login map: the template goes through the nginx image's own
# envsubst entrypoint, `nginx -t` accepts it with and without a map file, and
# a running proxy in front of a stub upstream sends the mapped body for the
# default and ?instance=main, and answers 503 when no map exists.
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
IMAGE="$(sed -n 's/.*VIKUNJA_PROXY_IMAGE:-\([^}]*\)}.*/\1/p' "${ROOT}/docker-compose.yml" | head -1)"
[ -n "$IMAGE" ] || fail "no vikunja-proxy image in docker-compose.yml"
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
  docker rm -f "vkproxy-test-proxy-${suffix}" "vkproxy-test-stub-${suffix}" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT
ok() { printf 'ok: %s\n' "$1"; }

TEMPLATE="${ROOT}/compose/vikunja-proxy/default.conf.template"
HTML="${ROOT}/compose/vikunja-proxy/login-local.html"
mkdir -p "$tmp/empty" "$tmp/mapped"
cat > "$tmp/mapped/login-map.conf" <<'MAP'
"" '{"username":"keith.a","password":"0a1b2c","long_token":true}';
main '{"username":"keith.a","password":"0a1b2c","long_token":true}';
MAP

# Runs the image's entrypoint (envsubst into conf.d) and then nginx -t.
nginx_t() { # MAPDIR
  docker run --rm --network none --add-host vikunja:127.0.0.1 \
    -e NGINX_ENVSUBST_FILTER='^VIKUNJA_' \
    -v "$TEMPLATE:/etc/nginx/templates/default.conf.template:ro" \
    -v "$HTML:/usr/share/nginx/html/login-local.html:ro" \
    -v "$1:/etc/nginx/vikunja:ro" "$IMAGE" nginx -t 2>&1
}
out="$(nginx_t "$tmp/empty")" || fail "nginx -t with no map file: $out"
ok "nginx -t passes with no map file"
out="$(nginx_t "$tmp/mapped")" || fail "nginx -t with a map file: $out"
ok "nginx -t passes with a map file"

# Live: a stub Vikunja logs the request body it receives on /api/v1/login.
cat > "$tmp/stub.conf" <<'CONF'
log_format body escape=none '$request_body';
server {
    listen 3456;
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
docker run -d --name "vkproxy-test-stub-${suffix}" --network "$net" --network-alias vikunja \
  -v "$tmp/stub.conf:/etc/nginx/conf.d/default.conf:ro" "$IMAGE" >/dev/null

start_proxy() { # MAPDIR
  docker rm -f "vkproxy-test-proxy-${suffix}" >/dev/null 2>&1 || true
  docker run -d --name "vkproxy-test-proxy-${suffix}" --network "$net" \
    -e NGINX_ENVSUBST_FILTER='^VIKUNJA_' \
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

start_proxy "$tmp/empty"
before="$(stub_bodies | grep -cF -- "$want")"
res="$(session '')"
case "$res" in *' 503 '*) ;; *) fail "no map file should be 503: $res" ;; esac
[ "$(stub_bodies | grep -cF -- "$want")" = "$before" ] || fail "the stub got a login with no map file"
ok "no map file answers 503 and sends nothing upstream"
