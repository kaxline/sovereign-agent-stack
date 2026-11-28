#!/usr/bin/env bash
# Prepare local config and start the stack: what `make up` runs, for hosts
# without make (scripts/install.sh, scripts/upgrade.sh).
#
#   scripts/up.sh [--prepare] [--build SERVICE]... [--reload-hermes]
#
# --prepare     only create the missing gitignored local configs and keys,
#               run the prepare steps setup.sh also runs
#               (prepare_local_stack in lib/local-files.sh), sync profiles
#               (`make ensure-local`), and start nothing
# --build S     rebuild service S's image and recreate it after the start
# --reload-hermes
#               after the start, run both Hermes bootstraps with
#               HERMES_BOOTSTRAP_FORCE=1 and recreate hermes (`make
#               hermes-reload`)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/local-files.sh
source "${ROOT}/scripts/lib/local-files.sh"

PREPARE_ONLY=0
RELOAD=0
builds=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --prepare) PREPARE_ONLY=1; shift ;;
    --build) builds+=("$2"); shift 2 ;;
    --reload-hermes) RELOAD=1; shift ;;
    *) printf 'error: unknown option %s\n' "$1" >&2; exit 2 ;;
  esac
done

ensure_local_files
./scripts/todo.sh ensure
./scripts/crm.sh ensure
./scripts/budget.sh ensure
prepare_local_stack
./scripts/sync-profiles.sh
./scripts/check-n8n-keys.sh

[[ "$PREPARE_ONLY" == 1 ]] && exit 0

./scripts/project-index-refresh.sh
echo "Profiles: $(env_get_file .env COMPOSE_PROFILES)"
./scripts/vault.sh pre-up
# A one-shot service that exits non-zero (a bootstrap, say) fails the whole
# `up` with only its name; print the end of its log, which says why.
if ! docker compose up -d; then
  docker compose ps -a --status exited --format '{{.Service}} {{.ExitCode}}' 2> /dev/null \
    | while read -r svc code; do
      [[ -n "$svc" && "$code" != 0 ]] || continue
      echo "--- ${svc} exited ${code}; the end of its log:" >&2
      docker compose logs --no-color --no-log-prefix --tail 15 "$svc" >&2 || true
    done
  exit 1
fi
./scripts/vault.sh up-hook

if [[ ${#builds[@]} -gt 0 ]]; then
  docker compose up -d --build "${builds[@]}"
fi

if [[ "$RELOAD" == 1 ]]; then
  docker compose run --rm -e HERMES_BOOTSTRAP_FORCE=1 hermes-api-bootstrap
  docker compose run --rm --no-deps -e HERMES_BOOTSTRAP_FORCE=1 hermes-browser-bootstrap
  docker compose up -d --no-deps --force-recreate hermes
fi
