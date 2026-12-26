#!/usr/bin/env bash
# Create an independent Hermes agent profile (channel-agnostic).
# Seeds SOUL with three-tier memory guidance, registers the agent, and optionally
# attaches Buzz when HERMES_BUZZ_ENABLED=1 or WITH=buzz.
#
# Usage:
#   make agent-create NAME=software-engineer DISPLAY_NAME="Software Engineer"
#   ./scripts/agent-create.sh software-engineer "Software Engineer"
#   WITH=buzz ROLE="Implements features." ./scripts/agent-create.sh coder
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/hermes-yaml.sh
source "${ROOT}/scripts/lib/hermes-yaml.sh"
# shellcheck source=lib/agent-registry.sh
source "${ROOT}/scripts/lib/agent-registry.sh"
require_python3

NAME="${1:-${NAME:-}}"
DISPLAY_NAME="${2:-${DISPLAY_NAME:-}}"
ROLE_BLURB="${ROLE:-${ROLE_BLURB:-Focus on your specialty; collaborate with humans and other agents in shared rooms and project files.}}"
WITH="${WITH:-}"

[[ -n "$NAME" ]] || die "Usage: $0 <agent-slug> [display-name]
  Example: $0 software-engineer \"Software Engineer\"
  Env: ROLE=… WITH=buzz"

case "$NAME" in
  *[!a-z0-9_-]*|"")
    die "NAME must be a lowercase slug (a-z, 0-9, _, -): got '${NAME}'"
    ;;
esac
if is_reserved_profile "$NAME"; then
  die "NAME '${NAME}' is reserved by this stack"
fi

if [[ -z "$DISPLAY_NAME" ]]; then
  DISPLAY_NAME="$NAME"
fi

[[ -f .env ]] || die ".env missing — run ./scripts/setup.sh first"

if ! svc_running hermes; then
  die "hermes container is not running — make up first"
fi

# soul_is_seeded FILE: whether FILE is still a default Hermes wrote itself, as
# after a run that stopped between creating the profile and seeding it. Asks
# the running image, which knows its own text and the older ones. Fails, so the
# file is kept, when the image can't say.
soul_is_seeded() {
  docker compose exec -T -u hermes -w /opt/hermes hermes /opt/hermes/.venv/bin/python -c '
import sys
from hermes_cli.default_soul import DEFAULT_SOUL_MD, is_legacy_template_soul
text = sys.stdin.buffer.read().decode("utf-8")
sys.exit(0 if text.strip() == DEFAULT_SOUL_MD.strip() or is_legacy_template_soul(text) else 1)
' < "$1" 2> /dev/null
}

profile_dir="data/hermes/profiles/${NAME}"
created=0
if [[ -d "$profile_dir" ]]; then
  log "Profile directory already exists: ${profile_dir}"
else
  log "Creating Hermes profile '${NAME}'"
  docker compose exec -T hermes hermes profile create "$NAME"
  created=1
fi

[[ -d "$profile_dir" ]] || die "expected ${profile_dir} after profile create"

# Independent agents keep their own memories/ — never the browser/api-server overlay.
mkdir -p "${profile_dir}/memories"

template="${ROOT}/compose/hermes/agent-soul.template.md"
soul="${profile_dir}/SOUL.md"
if [[ -f "$template" ]]; then
  if [[ "$created" -eq 1 || ! -f "$soul" ]] || soul_is_seeded "$soul"; then
    # Escape sed replacement delimiters for display/role text.
    _esc() { printf '%s' "$1" | sed -e 's/[\/&]/\\&/g'; }
    sed -e "s/{{DISPLAY_NAME}}/$(_esc "$DISPLAY_NAME")/g" \
        -e "s/{{NAME}}/$(_esc "$NAME")/g" \
        -e "s/{{ROLE_BLURB}}/$(_esc "$ROLE_BLURB")/g" \
        "$template" > "$soul"
    log "Wrote ${soul}"
  else
    log "Keeping existing ${soul}"
  fi
else
  die "missing template ${template}"
fi

mark_gateway_running "$NAME"
log "Marked gateway_state=running for '${NAME}'"

agent_registry_upsert "$NAME" "$DISPLAY_NAME" "$ROLE_BLURB"
agent_registry_sync_siblings

attach_buzz=0
case "$(echo "${WITH}" | tr '[:upper:]' '[:lower:]')" in
  buzz|1|true|yes) attach_buzz=1 ;;
esac

env_true HERMES_BUZZ_ENABLED && attach_buzz=1

if [[ "$attach_buzz" -eq 1 ]]; then
  log "Attaching Buzz transport for '${NAME}'…"
  DISPLAY_NAME="$DISPLAY_NAME" ./scripts/agent-attach-buzz.sh "$NAME"
else
  cat <<EOF

Agent ready (local only — under data/hermes/, not git):

  Name:         ${NAME}
  Display name: ${DISPLAY_NAME}
  Home:         ${profile_dir}
  Registry:     data/hermes/agents/registry.json

Memory tiers (see SOUL.md and docs/agents.md):
  Private:  ${profile_dir}/memories/ + this profile's sessions
  Project:  /opt/projects/
  Global:   /opt/memory/

Next steps:
  1. Edit ${profile_dir}/SOUL.md to refine the role
  2. Recreate Hermes so s6 registers the gateway:
       make hermes-recreate
  3. Optional rooms/DMs: make agent-create NAME=${NAME} WITH=buzz
     (or: ./scripts/agent-attach-buzz.sh ${NAME})

See docs/agents.md.
EOF
fi
