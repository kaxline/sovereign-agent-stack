#!/usr/bin/env bash
# The first run (setup.sh, then crm.sh, todo.sh and budget.sh init, then make
# doctor, install.sh's last step) needs only bash, the base system's tools and
# the container engine: no python3, node or make on the host. See CHANGELOG.md
# v0.3.11 and docs/extending.md.
#
# 1. Source check: the scripts on that path never call python3 or node
#    directly, outside the STACK_PYTHON=host branch.
# 2. Live check, in the Hermes image that stack_python runs: with a PATH built
#    from /bin and /usr/bin minus python3, node and make, plus docker,
#    stack_python runs a script and sync-terminal-backend.sh writes its
#    override into a scratch root. --host-only leaves it out; a missing image
#    skips it, unless --image or HERMES_IMAGE_REQUIRED=1 (run-tests.py
#    --strict, hermes-image.yml) makes that a failure.
#
#   bash scripts/test-no-host-python.sh [--host-only|--image]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

FIRST_RUN="scripts/setup.sh scripts/sync-profiles.sh scripts/sync-signal-profile.sh
scripts/sync-buzz-profile.sh scripts/sync-terminal-backend.sh scripts/check-n8n-keys.sh
scripts/todo.sh scripts/crm.sh scripts/vault.sh scripts/budget.sh scripts/db.sh scripts/lib/env.sh scripts/lib/data-root.sh scripts/lib/secret.sh scripts/lib/coding-roots.sh
scripts/lib/hermes-yaml.sh scripts/lib/mcp-probe.sh scripts/lib/addon-human.sh scripts/lib/doctor-twenty.sh scripts/addon.sh scripts/doctor.sh"

# A command position (line start, after ; & | ( or a keyword, after VAR=value
# prefixes) followed by python3, python or node.
cmd='(^|[;&|(]|\bthen|\bdo|\belse|\bif|\belif|\bwhile|\buntil|!)[[:space:]]*([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*(python3?|node)([[:space:]]|$)'
for f in $FIRST_RUN; do
  [[ -f "$f" ]] || { bad "${f} is listed but missing"; continue; }
  # Drop comments, then the host-mode branch, which is opt-in.
  hits="$(sed -e 's/^[[:space:]]*#.*//' "$f" | grep -nE "$cmd" || true)"
  [[ -z "$hits" ]] || bad "${f} runs host python3/node: ${hits}"
  if grep -nE '^[[:space:]]*require_python3' "$f" >/dev/null; then
    bad "${f} calls require_python3"
  fi
done
# shellcheck disable=SC2154  # tk_failed is testkit.sh's count of bad calls
[[ "$tk_failed" -eq 0 ]] && ok "first-run scripts run no host python3 or node"

# sync-profiles.sh reads add-on manifests with awk. A scratch copy of the
# script gets a manifest with a builtin block and one gate; --table must list both.
gate_root="$(mktemp -d)"
mkdir -p "$gate_root/scripts" "$gate_root/addons/demo"
cp -R scripts/sync-profiles.sh scripts/lib "$gate_root/scripts/"
cat > "$gate_root/addons/demo/addon.json" <<'JSON'
{
  "builtin": {
    "flag": "DEMO_ENABLED",
    "profile": "demo",
    "seed": true
  },
  "gates": [
    {
      "flag": "DEMO_EXTRA_ENABLED",
      "profile": "demo-extra",
      "seed": false
    }
  ],
  "services": {}
}
JSON
gate_rows="$(bash "$gate_root/scripts/sync-profiles.sh" --table 2>&1 || true)"
rm -rf "$gate_root"
if printf '%s\n' "$gate_rows" | grep -qx 'DEMO_ENABLED demo 1' \
  && printf '%s\n' "$gate_rows" | grep -qx 'DEMO_EXTRA_ENABLED demo-extra 0'; then
  echo "ok: sync-profiles.sh lists an add-on's gate rows without python3"
else
  bad "sync-profiles.sh --table did not list the demo gate: $(printf '%s\n' "$gate_rows" | tail -3)"
fi

# --- Live check ---
# hermes_image_gate exits 0 when the live check is left out, so the host
# part's result has to be settled first.
finish
# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/hermes-image.sh
source "${ROOT}/scripts/lib/hermes-image.sh"
# The image stack_python runs, which follows .env's HERMES_AGENT_IMAGE_TAG.
# shellcheck disable=SC2034 # read by hermes_image_gate
HERMES_IMAGE="$(stack_hermes_image)"
hermes_image_gate "${1:-}" "live check"
docker_bin="$(command -v docker)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/root"
# On merged-/usr systems /bin is /usr/bin, so each name comes up twice. -L as
# well as -e, since a dangling link (grub-ntldr-img on Ubuntu runners) fails -e.
for dir in /bin /usr/bin; do
  for tool in "$dir"/*; do
    name="${tool##*/}"
    case "$name" in python|python3|python3.*|node|make) continue ;; esac
    [[ -e "$tmp/bin/$name" || -L "$tmp/bin/$name" ]] || ln -s "$tool" "$tmp/bin/$name"
  done
done
# docker and its credential helpers, wherever they live.
for tool in "$(dirname "$docker_bin")"/docker* "$(dirname "$docker_bin")"/podman*; do
  [[ -e "$tool" && ! -e "$tmp/bin/${tool##*/}" && ! -L "$tmp/bin/${tool##*/}" ]] && ln -s "$tool" "$tmp/bin/${tool##*/}"
done
# Make sure the trimmed PATH really lacks them.
for name in python3 node make; do
  if PATH="$tmp/bin" command -v "$name" >/dev/null 2>&1; then bad "trimmed PATH still has ${name}"; fi
done

out="$(PATH="$tmp/bin" ROOT="$ROOT" /bin/bash -c '
  set -euo pipefail
  source scripts/lib/python.sh
  printf "import sys; print(sys.version_info >= (3, 9))\n" | stack_python -
' 2>&1 || true)"
if [[ "$out" == True ]]; then
  echo "ok: stack_python runs without host python3"
else
  bad "stack_python without host python3: ${out}"
fi

printf 'HERMES_TERMINAL_BACKEND=ssh\nCODING_EXTRA_ROOTS=%s/code\nCONTEXT_EXTRA_ROOTS=\n' "$tmp" > "$tmp/root/.env"
if PATH="$tmp/bin" SYNC_TERMINAL_ROOT="$tmp/root" /bin/bash scripts/sync-terminal-backend.sh > "$tmp/sync.log" 2>&1 \
  && grep -q "$tmp/code:$tmp/code" "$tmp/root/docker-compose.override.yml"; then
  echo "ok: sync-terminal-backend.sh runs without host python3"
else
  bad "sync-terminal-backend.sh without host python3: $(tail -3 "$tmp/sync.log")"
fi

finish "OK no host python3, node or make on the first run"
