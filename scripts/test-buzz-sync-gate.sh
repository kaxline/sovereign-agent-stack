#!/bin/sh
# sync-buzz-profile.sh leaves a stack that never configured Buzz alone: no
# docker run and no write to the browser/api-server configs. The image part
# enables Buzz on a scratch agent profile with the pinned Hermes image and
# checks the keys it sets and that the operator's comments survive.
#
#   sh scripts/test-buzz-sync-gate.sh [--host-only | --image]
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/hermes-image.sh
. "${ROOT}/scripts/lib/hermes-image.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "${tmp}/bin" "${tmp}/stack"
cp -R "${ROOT}/scripts" "${tmp}/stack/scripts"
mkdir -p "${tmp}/stack/data/hermes/profiles/browser"
: > "${tmp}/stack/data/hermes/profiles/browser/config.yaml"

cat > "${tmp}/bin/docker" <<'EOF'
#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
EOF
chmod +x "${tmp}/bin/docker"

export DOCKER_LOG="${tmp}/docker.log"
export PATH="${tmp}/bin:${PATH}"
cd "${tmp}/stack"

fail=0
expect() {
  want="$1"
  label="$2"
  : > "$DOCKER_LOG"
  ./scripts/sync-buzz-profile.sh > /dev/null 2>&1
  if [ -s "$DOCKER_LOG" ]; then got=runs; else got=skips; fi
  if [ "$got" = "$want" ]; then
    echo "ok: ${label} ${got}"
  else
    echo "FAIL: ${label} ${got}, want ${want}"
    fail=1
  fi
}

printf 'COMPOSE_PROFILES=core\n' > .env
expect skips "no Buzz keys"
printf 'HERMES_BUZZ_ENABLED=0\n' > .env
expect skips "HERMES_BUZZ_ENABLED=0"
printf 'HERMES_BUZZ_ENABLED=0\nBUZZ_RELAY_URL=ws://localhost:3000\n' > .env
expect runs "relay URL set"
printf 'HERMES_BUZZ_ENABLED=0\nHERMES_BUZZ_PROFILES=engineer\n' > .env
expect runs "profile listed"
printf 'HERMES_BUZZ_ENABLED=1\n' > .env
expect runs "HERMES_BUZZ_ENABLED=1"
[ "$fail" -eq 0 ] || exit 1

PATH="${PATH#"${tmp}/bin:"}"
hermes_image_gate "${1:-}" "image checks"

# The browser profile's Buzz pin goes through compose/hermes/profile_config.py.
mkdir -p compose/hermes
cp "${ROOT}/compose/hermes/profile_config.py" compose/hermes/
cfg=data/hermes/profiles/engineer/config.yaml
mkdir -p data/hermes/profiles/engineer
cat > "$cfg" <<'YAML'
# operator note: keep this
model:
  default: local  # inline note
display:
  platforms:
    buzz:
      tool_progress: all
YAML
printf 'HERMES_BUZZ_ENABLED=1\nHERMES_BUZZ_PROFILES=engineer\nBUZZ_RELAY_URL=ws://localhost:3000\n' > .env
HERMES_AGENT_IMAGE_TAG="${HERMES_IMAGE#*:}" ./scripts/sync-buzz-profile.sh > "${tmp}/out" 2>&1 \
  || { cat "${tmp}/out"; echo "FAIL: enable exited non-zero"; exit 1; }
text="$(cat "$cfg")"
case "$text" in
  *"# operator note: keep this"*"default: local  # inline note"*) echo "ok: enable keeps comments" ;;
  *) printf '%s\n' "$text"; echo "FAIL: enable dropped a comment"; exit 1 ;;
esac
got="$(docker run --rm -i -v "$(pwd)/${cfg}:/c.yaml:ro" --entrypoint python3 "$HERMES_IMAGE" - <<'PY'
import json, sys
sys.path.insert(0, "/opt/hermes")
import hermes_yaml
d = hermes_yaml.safe_load(open("/c.yaml"))
print(json.dumps([d["gateway"], d["platforms"], d["display"], d["model"]], sort_keys=True))
PY
)"
want='[{"platforms": {"buzz": {"enabled": true, "extra": {"allow_all_users": true, "relay_url": "ws://localhost:3000", "require_mention": true}}}}, {"buzz": {"enabled": true}}, {"platforms": {"buzz": {"interim_assistant_messages": false, "tool_progress": "all"}}}, {"default": "local"}]'
if [ "$got" = "$want" ]; then
  echo "ok: enable sets the Buzz keys and keeps tool_progress"
else
  printf 'got:  %s\nwant: %s\n' "$got" "$want"
  echo "FAIL: enabled config"
  exit 1
fi
