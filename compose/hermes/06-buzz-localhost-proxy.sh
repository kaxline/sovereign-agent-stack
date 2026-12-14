#!/command/with-contenv bash
# Start a localhost→host.docker.internal TCP proxy for the Buzz relay so
# agent profiles can keep BUZZ_RELAY_URL=ws://localhost:3000 (community host
# must match Desktop) while still reaching the host-side `just relay`.
set -euo pipefail

log() { echo "[buzz-localhost-proxy] $*"; }

# Only relevant when Buzz is enabled and the configured relay is loopback.
# Flag rule of env_truthy in scripts/lib/env.sh (not mounted here): 1, true,
# yes or on, any case, ends trimmed.
enabled="$(printf '%s' "${HERMES_BUZZ_ENABLED:-0}" | tr '[:upper:]' '[:lower:]')"
enabled="${enabled#"${enabled%%[![:space:]]*}"}"
enabled="${enabled%"${enabled##*[![:space:]]}"}"
case "$enabled" in
  1|true|yes|on) ;;
  *)
    log "HERMES_BUZZ_ENABLED off — skip"
    exit 0
    ;;
esac

# Host and port of scheme://[user@]host[:port][/path] (port defaults to 3000).
relay="${BUZZ_RELAY_URL:-}"
hostport="${relay#*://}"
hostport="${hostport%%[/?#]*}"
hostport="${hostport##*@}"
host="$(printf '%s' "${hostport%%:*}" | tr '[:upper:]' '[:lower:]')"
port=3000
if [[ "$hostport" == *:* ]]; then
  port="${hostport##*:}"
fi
case "$host" in
  localhost|127.0.0.1) ;;
  *)
    log "BUZZ_RELAY_URL is not loopback (${relay:-empty}) — skip"
    exit 0
    ;;
esac
if [[ ! "$port" =~ ^[0-9]+$ ]]; then
  log "BUZZ_RELAY_URL has no usable port (${relay}) — skip"
  exit 0
fi

# The proxy forwards to the same port on host.docker.internal.
export BUZZ_LOCAL_PROXY_PORT="$port"

# Already listening (recreate / re-run)?
if (echo >/dev/tcp/127.0.0.1/"$port") >/dev/null 2>&1; then
  log "127.0.0.1:${port} already accepting — skip"
  exit 0
fi

proxy_py="/bootstrap/buzz-localhost-proxy.py"
if [[ ! -f "$proxy_py" ]]; then
  log "missing ${proxy_py} — skip"
  exit 0
fi

# No upstream probe: the proxy connects per client, so a relay started after
# hermes is reached without a recreate. While it is down, clients fail to
# connect.
log "starting proxy 127.0.0.1:${port} → host.docker.internal:${port}"
# A plain background child, so cont-init can finish. Nothing supervises it: if
# it exits, Buzz loopback calls fail until hermes is recreated. Its output goes
# to /var/log/buzz-localhost-proxy.log inside the container, not docker logs.
python3 "$proxy_py" >>/var/log/buzz-localhost-proxy.log 2>&1 &
proxy_pid=$!
sleep 0.3
if (echo >/dev/tcp/127.0.0.1/"$port") >/dev/null 2>&1; then
  log "proxy up (pid ${proxy_pid})"
else
  log "proxy failed to bind — see /var/log/buzz-localhost-proxy.log"
fi
