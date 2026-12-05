#!/usr/bin/env bash
# Sync Buzz settings into operator-owned Hermes profiles from HERMES_BUZZ_ENABLED.
# Profiles are never created here — they must already exist under data/hermes/profiles/.
# Called by make ensure-local and scripts/setup.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"

# shellcheck source=lib/hermes-yaml.sh
source "${ROOT}/scripts/lib/hermes-yaml.sh"
# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/agent-registry.sh
source "${ROOT}/scripts/lib/agent-registry.sh"
# shellcheck source=lib/buzz.sh
source "${ROOT}/scripts/lib/buzz.sh"

log() { printf '==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# Disable the Buzz adapter on a stack profile (browser, api-server), which must
# not hold a Buzz identity lock.
disable_buzz_on_stack_profile() {
  local profile_name="$1"
  local cfg="data/hermes/profiles/${profile_name}/config.yaml"
  [[ -f "$cfg" ]] || return 0

  hermes_set_platform_disabled "$profile_name" buzz
}

# Seed recommended Buzz gateway + display defaults for an agent profile. Each
# key is written with Hermes's round-trip writer, as disable_buzz_on_agent_profile
# does, so the operator's comments and layout survive.
enable_buzz_on_profile_config() {
  local profile_name="$1"
  local relay_url="$2"
  [[ -f "data/hermes/profiles/${profile_name}/config.yaml" ]] || return 0

  hermes_python "$profile_name" "$relay_url" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, "/opt/hermes")
from hermes_cli.config import read_user_config_raw
from utils import atomic_roundtrip_yaml_update

name, relay = sys.argv[1], sys.argv[2]
path = Path(f"/opt/data/profiles/{name}/config.yaml")
if not path.is_file():
    raise SystemExit(0)
data = read_user_config_raw(path)


def has(dotted):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


# gateway.platforms.buzz is Hermes's canonical place; top-level
# platforms.buzz.enabled is pinned too for adapters that read it there.
# Local Buzz communities already ACL via relay membership. Hermes' separate
# allowlist (allow_all_users=false + empty BUZZ_ALLOWED_USERS) rejects the human
# with "Unauthorized user" after the eyes ack and never calls the LLM.
always = {
    "gateway.platforms.buzz.enabled": True,
    "gateway.platforms.buzz.extra.allow_all_users": True,
    "platforms.buzz.enabled": True,
}
if relay:
    always["gateway.platforms.buzz.extra.relay_url"] = relay
defaults = {
    "gateway.platforms.buzz.extra.require_mention": True,
    "display.platforms.buzz.interim_assistant_messages": False,
    "display.platforms.buzz.tool_progress": "off",
}
updates = dict(always)
updates.update({k: v for k, v in defaults.items() if not has(k)})
for key, value in updates.items():
    atomic_roundtrip_yaml_update(path, key, value)
print(f"enabled gateway.platforms.buzz on {name} allow_all_users=true")
PY
}

# Turn Buzz off on an agent profile without touching its keys: both
# enabled flags that enable_buzz_on_profile_config sets go to false, so the
# gateway stops starting the adapter (and retrying an absent relay).
disable_buzz_on_agent_profile() {
  local profile_name="$1"
  [[ -f "data/hermes/profiles/${profile_name}/config.yaml" ]] || return 0

  hermes_python "$profile_name" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, "/opt/hermes")
from hermes_cli.config import read_user_config_raw
from utils import atomic_roundtrip_yaml_update

name = sys.argv[1]
path = Path(f"/opt/data/profiles/{name}/config.yaml")
data = read_user_config_raw(path)
changed = []
for key, node in (("gateway.platforms.buzz.enabled", ((data.get("gateway") or {}).get("platforms") or {}).get("buzz")),
                  ("platforms.buzz.enabled", (data.get("platforms") or {}).get("buzz"))):
    if isinstance(node, dict) and node.get("enabled") is not False:
        atomic_roundtrip_yaml_update(path, key, False)
        changed.append(key)
print(f"disabled {', '.join(changed)} on {name}" if changed else f"Buzz already off on {name}")
PY
}

clear_seeded_buzz_env() {
  local hermes_env="$1"
  [[ -f "$hermes_env" ]] || return 0
  # Keep BUZZ_PRIVATE_KEY — operator secret; only clear shared relay seed if we manage disable.
  remove_env "$hermes_env" BUZZ_RELAY_URL
  remove_env "$hermes_env" BUZZ_ALLOW_ALL_USERS
  remove_env "$hermes_env" BUZZ_CLI_PATH
}

[[ -f .env ]] || die ".env missing — run ./scripts/setup.sh first"

enabled=0
env_true HERMES_BUZZ_ENABLED && enabled=1

# A stack that never configured Buzz has nothing to sync. Hermes's adapter needs
# a relay URL and a private key before it connects, so no pin is needed either.
if [[ "$enabled" -eq 0 && -z "$(env_get HERMES_BUZZ_PROFILES)" && -z "$(env_get BUZZ_RELAY_URL)" ]]; then
  exit 0
fi

# Always keep stack gateways off Buzz (identity lock + WebUI/n8n roles).
disable_buzz_on_stack_profile browser
disable_buzz_on_stack_profile api-server

if [[ "$enabled" -eq 1 ]]; then
  relay="$(env_get BUZZ_RELAY_URL)"
  profiles_csv="$(env_get HERMES_BUZZ_PROFILES)"
  profiles_csv="${profiles_csv// /}"

  if [[ -z "$profiles_csv" ]]; then
    warn "HERMES_BUZZ_ENABLED=1 but HERMES_BUZZ_PROFILES is empty — create agents with: make agent-create NAME=<slug> WITH=buzz"
  fi

  if [[ -z "$relay" ]]; then
    warn "BUZZ_RELAY_URL is empty — set it in .env before expecting Buzz to connect"
  fi

  mkdir -p data/hermes/.local/bin
  if [[ ! -x data/hermes/.local/bin/buzz ]]; then
    warn "Buzz CLI missing at data/hermes/.local/bin/buzz — run: make buzz-cli-install"
  fi

  IFS=',' read -r -a buzz_profiles <<< "$profiles_csv"
  for name in ${buzz_profiles[@]+"${buzz_profiles[@]}"}; do
    [[ -n "$name" ]] || continue
    case "$name" in
      browser|api-server)
        warn "refusing to enable Buzz on reserved profile '${name}'"
        continue
        ;;
    esac
    profile_dir="data/hermes/profiles/${name}"
    if [[ ! -d "$profile_dir" ]]; then
      warn "Buzz profile '${name}' not found at ${profile_dir} — create with: make agent-create NAME=${name} WITH=buzz"
      continue
    fi
    if [[ -f "$AGENT_REGISTRY_FILE" ]]; then
      if ! agent_registry_has "$name"; then
        warn "Buzz profile '${name}' is not in data/hermes/agents/registry.json — make agent-create NAME=${name} (does not auto-create)"
      fi
    fi
    mkdir -p "$profile_dir"
    touch "${profile_dir}/.env"
    if [[ -n "$relay" ]]; then
      # Keep loopback hostnames as-is: Buzz communities are keyed by URL host,
      # so ws://host.docker.internal would be a different community than Desktop's
      # ws://localhost. Reachability is handled by compose/hermes/06-buzz-localhost-proxy.
      upsert_env "${profile_dir}/.env" BUZZ_RELAY_URL "$relay"
    fi
    upsert_env "${profile_dir}/.env" BUZZ_CLI_PATH "/opt/data/.local/bin/buzz"
    # Mirror config: community membership is the ACL; Hermes allowlist must not
    # block the operator after the eyes reaction.
    upsert_env "${profile_dir}/.env" BUZZ_ALLOW_ALL_USERS "true"
    # Do not overwrite an existing private key.
    if [[ "$(buzz_key_state "${profile_dir}/.env")" == missing ]]; then
      upsert_env "${profile_dir}/.env" BUZZ_PRIVATE_KEY "$BUZZ_KEY_PLACEHOLDER"
      log "Seeded BUZZ_PRIVATE_KEY=${BUZZ_KEY_PLACEHOLDER} in ${profile_dir}/.env — replace with the agent nsec"
    fi
    enable_buzz_on_profile_config "$name" "$relay"
    mark_gateway_running "$name"
    log "Buzz seeded for profile '${name}'"
  done
else
  # When disabled, turn the adapter off on the agent profiles but keep their
  # private keys, so HERMES_BUZZ_ENABLED=1 brings them back as they were.
  profiles_csv="$(env_get HERMES_BUZZ_PROFILES)"
  IFS=',' read -r -a buzz_profiles <<< "${profiles_csv// /}"
  for name in ${buzz_profiles[@]+"${buzz_profiles[@]}"}; do
    [[ -n "$name" ]] || continue
    out="$(disable_buzz_on_agent_profile "$name")"
    [[ -z "$out" ]] || log "$out"
  done
  log "HERMES_BUZZ_ENABLED=0 — Buzz off on browser/api-server and HERMES_BUZZ_PROFILES; keys kept"
fi
