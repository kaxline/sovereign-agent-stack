#!/usr/bin/env bash
# Shared agent registry + SOUL sibling-marker helpers.
# Source from repo-root scripts:  source "${ROOT}/scripts/lib/agent-registry.sh"
#
# Expects ROOT to be set to the assistant repo root.
# Uses: log (optional; falls back to printf).
#
# agent_registry_has runs through stack_python, so it needs no host python3.
# The functions that write the registry or SOUL files run host python3; callers
# of those run require_python3 first.

: "${ROOT:?ROOT must be set before sourcing agent-registry.sh}"

# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"

AGENT_REGISTRY_DIR="${ROOT}/data/hermes/agents"
AGENT_REGISTRY_FILE="${AGENT_REGISTRY_DIR}/registry.json"

_agent_reg_log() {
  # Prefer caller-defined log(); declare -F matches functions only, so
  # /usr/bin/log on macOS is never called.
  if declare -F log >/dev/null 2>&1; then
    log "$@"
  else
    printf '==> %s\n' "$*"
  fi
}

# Return 0 if name is a profile this stack owns, so no agent may take it.
is_reserved_profile() {
  case "$1" in
    browser|api-server|default) return 0 ;;
  esac
  return 1
}

# Registry reads and writes live in agent_registry.py. It refuses to touch a
# registry it cannot parse, so callers stop (exit 1) instead of dropping the
# other agents' entries.
_agent_registry_py() {
  python3 "${ROOT}/scripts/lib/agent_registry.py" "$AGENT_REGISTRY_FILE" "$@"
}

# Upsert one agent into registry.json.
# Args: name display_name role [buzz_pubkey]
agent_registry_upsert() {
  _agent_registry_py upsert "$1" "$2" "$3" "${4:-}" || return 1
  _agent_reg_log "Updated agent registry: ${AGENT_REGISTRY_FILE}"
}

# Set or clear transports.buzz.pubkey for an agent (creates the entry if missing).
# Args: name buzz_pubkey
agent_registry_set_buzz_pubkey() {
  _agent_registry_py set-buzz-pubkey "$1" "$2"
}

# Rewrite <!-- agents:siblings --> blocks in every registered agent's SOUL.md.
agent_registry_sync_siblings() {
  [[ -f "$AGENT_REGISTRY_FILE" ]] || return 0
  _agent_registry_py sync-siblings "${ROOT}/data/hermes/profiles" || return 1
  _agent_reg_log "Synced sibling markers in agent SOUL.md files"
}

# Return 0 if name is listed in the agent registry.
agent_registry_has() {
  local name="$1"
  [[ -f "$AGENT_REGISTRY_FILE" ]] || return 1
  NAME="$name" REGISTRY="$AGENT_REGISTRY_FILE" stack_python --env NAME --env REGISTRY - <<'PY'
import json, os, sys
from pathlib import Path
path = Path(os.environ["REGISTRY"])
name = os.environ["NAME"]
try:
    data = json.loads(path.read_text())
except Exception:
    sys.exit(1)
for a in data.get("agents", []):
    if isinstance(a, dict) and a.get("name") == name:
        sys.exit(0)
sys.exit(1)
PY
}
