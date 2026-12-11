# The gitignored local overlay files compose mounts: compose/hermes/api-server.env
# and browser.env (with generated keys), searxng/settings.local.yml (with the
# SearXNG secret), opencode/opencode.local.json (pointed at llm-proxy) and the
# hermes-worker SSH key. setup.sh and up.sh (`make up`, `make ensure-local`)
# both create them through here, and both run prepare_local_stack for the
# prepare steps they share. Needs ROOT. Safe under /bin/bash 3.2.
#
#   # shellcheck source=lib/local-files.sh
#   source "${ROOT}/scripts/lib/local-files.sh"
#   ensure_local_files
#   prepare_local_stack

# shellcheck source=lib/env.sh
declare -F env_get_file > /dev/null || source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
# shellcheck source=lib/secret.sh
declare -F random_value > /dev/null || source "$(dirname "${BASH_SOURCE[0]}")/secret.sh"
# shellcheck source=lib/python.sh
declare -F stack_python > /dev/null || source "$(dirname "${BASH_SOURCE[0]}")/python.sh"

# Messages go through the caller's log and die when it has them (setup.sh
# prefixes [setup]), else plain lines.
local_files_log() {
  if declare -F log > /dev/null; then log "$1"; else printf '%s\n' "$1"; fi
}

local_files_die() {
  if declare -F die > /dev/null; then die "$1"; fi
  printf 'error: %s\n' "$1" >&2
  exit 1
}

# api-server.env and browser.env, each with a new 64-character API_SERVER_KEY
# when missing. An existing file keeps its key; browser.env gets
# HERMES_WEBUI_GATEWAY_API_KEY set to match it. Set LOCAL_FILES_QUIET=1 to
# skip the "Keeping existing" lines.
ensure_hermes_env_files() {
  local hermes_env="$ROOT/compose/hermes/api-server.env"
  local browser_env="$ROOT/compose/hermes/browser.env"
  if [[ ! -f "$hermes_env" ]]; then
    cp "$ROOT/compose/hermes/api-server.env.example" "$hermes_env"
    upsert_env "$hermes_env" API_SERVER_KEY "$(random_value hex 32)"
    local_files_log "Created compose/hermes/api-server.env"
  elif [[ "${LOCAL_FILES_QUIET:-0}" != 1 ]]; then
    local_files_log "Keeping existing compose/hermes/api-server.env"
  fi
  if [[ ! -f "$browser_env" ]]; then
    cp "$ROOT/compose/hermes/browser.env.example" "$browser_env"
    local browser_key
    browser_key="$(random_value hex 32)"
    upsert_env "$browser_env" API_SERVER_KEY "$browser_key"
    upsert_env "$browser_env" HERMES_WEBUI_GATEWAY_API_KEY "$browser_key"
    local_files_log "Created compose/hermes/browser.env"
  else
    # Keep an existing API_SERVER_KEY, but ensure the WebUI-preferred alias is
    # present and matches. WebUI's _reload_dotenv overwrites API_SERVER_KEY from
    # HERMES_HOME/.env; HERMES_WEBUI_GATEWAY_API_KEY survives that reload.
    local existing
    existing="$(env_get_file "$browser_env" API_SERVER_KEY)"
    existing="${existing%% #*}"
    existing="$(printf '%s' "$existing" | tr -d '\r')"
    if [[ -n "$existing" && "$(env_get_file "$browser_env" HERMES_WEBUI_GATEWAY_API_KEY)" != "$existing" ]]; then
      upsert_env "$browser_env" HERMES_WEBUI_GATEWAY_API_KEY "$existing"
    fi
    [[ "${LOCAL_FILES_QUIET:-0}" == 1 ]] || local_files_log "Keeping existing compose/hermes/browser.env"
  fi
}

# SEARXNG_SECRET from .env. A missing or placeholder value is replaced with a
# new one, written back to .env when there is one.
searxng_secret() {
  local secret=""
  [[ -f "$ROOT/.env" ]] && secret="$(env_get_file "$ROOT/.env" SEARXNG_SECRET)"
  if [[ -z "$secret" ]] || env_placeholder "$secret"; then
    secret="$(random_value hex 24)"
    if [[ -f "$ROOT/.env" ]]; then
      upsert_env "$ROOT/.env" SEARXNG_SECRET "$secret"
      local_files_log "Set SEARXNG_SECRET" >&2
    fi
  fi
  printf '%s' "$secret"
}

# sync_searxng_secret SECRET: write searxng/settings.local.yml from the
# tracked template with SECRET as its secret_key, replacing the file. Compose
# mounts the local file, which keeps setup from ever touching the tracked
# settings.yml.
sync_searxng_secret() {
  local secret="$1"
  local template="$ROOT/searxng/settings.yml"
  local settings="$ROOT/searxng/settings.local.yml"
  [[ -f "$template" ]] || local_files_die "Missing $template"
  local tmp line
  tmp="$(mktemp "$(dirname "$settings")/.$(basename "$settings").XXXXXX")"
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" =~ ^[[:space:]]*secret_key:[[:space:]]* ]]; then
      printf '  secret_key: "%s"\n' "$secret"
    else
      printf '%s\n' "$line"
    fi
  done < "$template" > "$tmp"
  mv "$tmp" "$settings"
  local_files_log "Synced SEARXNG_SECRET into searxng/settings.local.yml"
}

# Write opencode/opencode.local.json (gitignored) and leave tracked
# opencode.json as a placeholder template (provider "local", model
# "your-chat-model"). Real model ids and baseURL belong in the local overlay
# only. Compose mounts that overlay when it exists. An existing file keeps its
# models; its permission block is updated from the template, its providers are
# pointed at llm-proxy, and an SSE entry for gptr-mcp moves to the streamable
# HTTP endpoint (OpenCode 2 has no SSE client and skips "type": "sse" entries).
ensure_opencode_local_config() {
  local base="$ROOT/opencode/opencode.json"
  local local_cfg="$ROOT/opencode/opencode.local.json"
  [[ -f "$base" ]] || local_files_die "Missing $base"
  if [[ ! -f "$local_cfg" ]]; then
    cp "$base" "$local_cfg"
    local_files_log "Created opencode/opencode.local.json from opencode.json (edit provider/model for your server)"
  else
    # Merge headless permission defaults from the template without clobbering
    # provider/model settings the operator already tuned.
    if stack_python - "$base" "$local_cfg" <<'PY'
import json, sys
from pathlib import Path
base = json.loads(Path(sys.argv[1]).read_text())
local_path = Path(sys.argv[2])
local = json.loads(local_path.read_text())
perm = base.get("permission")
changed = False
if perm and local.get("permission") != perm:
    local["permission"] = perm
    changed = True
for name, server in (local.get("mcp") or {}).items():
    if not isinstance(server, dict) or server.get("type") != "sse":
        continue
    if server.get("url") == "http://gptr-mcp:8000/sse":
        server["type"] = "remote"
        server["url"] = "http://gptr-mcp:8000/mcp"
        changed = True
    else:
        print(f"warning: opencode.local.json mcp.{name} is an SSE server, which OpenCode 2 skips; "
              "point it at a streamable HTTP endpoint with \"type\": \"remote\"", file=sys.stderr)
if changed:
    local_path.write_text(json.dumps(local, indent=2) + "\n")
PY
    then
      local_files_log "Updated opencode.local.json from the template (permission block, gptr endpoint)"
    fi
  fi
  stack_python - "$local_cfg" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
cfg = json.loads(path.read_text())
proxy = "http://llm-proxy:4000/v1"
providers = cfg.get("provider") or {}
for block in providers.values():
    if not isinstance(block, dict):
        continue
    options = block.get("options")
    if not isinstance(options, dict):
        options = {}
        block["options"] = options
    options["baseURL"] = proxy
    options["apiKey"] = "local-llm"
path.write_text(json.dumps(cfg, indent=2) + "\n")
PY
  local_files_log "Pointed OpenCode providers at llm-proxy"
}

# ed25519 key for terminal.backend ssh. The private key is mounted only into
# hermes (docker-compose.hermes-terminal.yml). The public key is the worker's
# authorized_keys (compose/hermes/terminal-ssh.yml). Not a secret of the host
# .env, and never written into the worker environment. An existing key is kept.
ensure_hermes_worker_key() {
  local dir="$ROOT/compose/hermes/worker/ssh"
  local key="$dir/id_ed25519"
  mkdir -p "$dir"
  if [[ ! -f "$key" ]]; then
    command -v ssh-keygen > /dev/null 2>&1 \
      || local_files_die "ssh-keygen not found; it creates ${key} for the hermes-worker"
    ssh-keygen -q -t ed25519 -f "$key" -N "" -C hermes-worker
    local_files_log "Created hermes-worker SSH key"
  elif [[ "${LOCAL_FILES_QUIET:-0}" != 1 ]]; then
    local_files_log "Keeping existing hermes-worker SSH key"
  fi
  chmod 600 "$key"
  chmod 644 "${key}.pub"
}

# Create whichever local files are missing, the way setup.sh does, and leave
# existing ones as they are (apart from browser.env's matching alias). What
# up.sh runs before every start.
ensure_local_files() {
  LOCAL_FILES_QUIET=1 ensure_hermes_env_files
  [[ -f "$ROOT/searxng/settings.local.yml" ]] || sync_searxng_secret "$(searxng_secret)"
  [[ -f "$ROOT/opencode/opencode.local.json" ]] || ensure_opencode_local_config
  LOCAL_FILES_QUIET=1 ensure_hermes_worker_key
}

# The prepare steps setup.sh and up.sh share, after .env holds its defaults:
# bind-mount sources compose would otherwise create root-owned, the browser
# and Bitwarden broker tokens, and the Signal, Buzz and terminal-backend syncs.
# A new step that both need goes here.
prepare_local_stack() {
  (
    cd "$ROOT"
    # db-provision mounts the services dir; created before Docker does.
    mkdir -p compose/postgres/services
    # Every add-on's store under <data root>/addons, for core bind mounts.
    ./scripts/addon-dirs.sh
    # The browser service's token files, a mount source when its profile is on.
    ./scripts/web-browser-secrets.sh
    # The Bitwarden broker's API token; hermes mounts its folder on core.
    ./scripts/vault.sh api-token
    ./scripts/sync-signal-profile.sh
    ./scripts/sync-buzz-profile.sh
    ./scripts/sync-terminal-backend.sh
  )
}
