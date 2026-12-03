#!/usr/bin/env bash
# Temporary LightRAG fixture for eval/kb-query.
#
# Inserts one text document via POST /documents/text (does not scan inputs/),
# then deletes it with DELETE /documents/delete_document. The scripted harness
# wraps kb-query with install/remove; WebUI paste can call these by hand.
#
# Usage:
#   ./scripts/kb-eval-fixture.sh install
#   ./scripts/kb-eval-fixture.sh remove
#   ./scripts/kb-eval-fixture.sh status
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"

SRC="${ROOT}/eval/tool-calling/kb-fixture.md"
FILE_SOURCE="aurora-kb-eval.md"
STATE="${ROOT}/data/hermes/eval/kb-fixture-state.json"
TIMEOUT="${KB_EVAL_FIXTURE_TIMEOUT:-600}"

usage() {
  cat <<'EOF'
Usage: ./scripts/kb-eval-fixture.sh <install|remove|status>

  install   POST /documents/text (aurora-kb-eval), wait until processed
  remove    DELETE that doc by id and drop any leftover inputs/ copy
  status    Print whether the fixture is currently in the hot KB

The scripted harness (make tool-eval-run CASE=kb-query) calls install/remove
around the case. WebUI: install, paste the prompt, then remove.
EOF
}

log() { printf '[kb-eval-fixture] %s\n' "$1"; }
die() { printf '[kb-eval-fixture] ERROR: %s\n' "$1" >&2; exit 1; }

require_rag() {
  has_compose_profile rag \
    || die "rag profile is not enabled (COMPOSE_PROFILES=$(env_get COMPOSE_PROFILES core))"
  [[ -n "$(env_get WORKSPACE)" ]] || die "WORKSPACE unset in .env"
  [[ -n "$(env_get LIGHTRAG_API_KEY)" ]] || die "LIGHTRAG_API_KEY unset in .env"
}

# lr ACTION: scripts/lib/lightrag_client.py's fixture ACTION (status, insert
# or delete) against the LightRAG on .env's PORT.
lr() {
  python3 "${ROOT}/scripts/lib/lightrag_client.py" fixture "$1" \
    --port "$(env_get PORT 9621)" --key "$(env_get LIGHTRAG_API_KEY)" \
    --src "$SRC" --file-source "$FILE_SOURCE" --state "$STATE" \
    --timeout "$TIMEOUT" --workspace "$(env_get WORKSPACE)"
}

remove_inputs_copy() {
  local dest
  dest="$(resolve_data_root_path)/inputs/$(env_get WORKSPACE)/${FILE_SOURCE}"
  if [[ -f "$dest" ]]; then
    rm -f "$dest"
    log "removed leftover inputs copy ${dest}"
  fi
}

cmd_install() {
  require_rag
  [[ -f "$SRC" ]] || die "missing ${SRC}"
  remove_inputs_copy
  log "inserting ${FILE_SOURCE} via POST /documents/text (timeout ${TIMEOUT}s)"
  local out
  out="$(lr insert)" || die "install failed"
  log "ready ${out}"
}

cmd_remove() {
  require_rag
  remove_inputs_copy
  local out
  out="$(lr delete)" || die "remove failed"
  log "cleaned ${out}"
}

cmd_status() {
  require_rag
  lr status
}

main() {
  local cmd="${1:-install}"
  case "$cmd" in
    install) cmd_install ;;
    remove|uninstall|clean) cmd_remove ;;
    status) cmd_status ;;
    -h|--help|help) usage ;;
    *) usage >&2; die "unknown command: ${cmd}" ;;
  esac
}

main "$@"
