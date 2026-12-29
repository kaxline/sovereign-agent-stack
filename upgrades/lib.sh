# shellcheck shell=bash
# Helpers for upgrade hooks (upgrades/vX.Y.Z.sh). A hook sources this file,
# runs from the stack root after the new version's files and setup.sh, and
# before the stack starts. It asks for work after the start, and reports what
# the user must do, by printing directives on stdout; logs go to stderr.
#
#   rebuild SERVICE        rebuild SERVICE's image and recreate it
#   reload_hermes          run both bootstraps forced and recreate hermes
#   needs_user ID MESSAGE  something the upgrade can't do for the user
#   notice MESSAGE         a behaviour change worth reading, no action needed
#
# Below those are shared steps: rebuild_for_profiles, pin for .env image tags, the container helpers
# (service_ids, service_image, stop_service, which need PROJECT set from
# compose_project) and backup_hermes_home for a Hermes bump.
#
# scripts/upgrade.sh runs the hooks and acts on the directives. Hooks must be
# idempotent: an upgrade that fails halfway runs them again.

UPGRADE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=../scripts/lib/env.sh
source "${UPGRADE_ROOT}/scripts/lib/env.sh"
# shellcheck source=../scripts/lib/hermes_profiles.sh
source "${UPGRADE_ROOT}/scripts/lib/hermes_profiles.sh"

rebuild() { printf 'rebuild\t%s\n' "$1"; }
# rebuild_for_profiles PROFILE:SERVICE...: rebuild each SERVICE whose PROFILE
# COMPOSE_PROFILES lists.
rebuild_for_profiles() {
  local pair
  for pair in "$@"; do
    if has_compose_profile "${pair%%:*}"; then rebuild "${pair#*:}"; fi
  done
}
reload_hermes() { printf 'reload_hermes\n'; }
needs_user() { printf 'needs_user\t%s\t%s\n' "$1" "$2"; }
notice() { printf 'notice\t%s\n' "$1"; }

# enabled FLAG: whether .env turns FLAG on (env_true: 1, true, yes, on).
enabled() { env_true "$1"; }

# hermes_env_files: the default profile's .env and each live named profile's.
hermes_env_files() {
  local home="${UPGRADE_ROOT}/data/hermes"
  [[ -f "${home}/.env" ]] && printf '%s\n' "${home}/.env"
  hermes_each_live_profile "$home" hermes_env_file
  return 0
}

# hermes_env_file NAME DIR: prints DIR/.env when it exists.
hermes_env_file() {
  [[ -f "$2/.env" ]] && printf '%s\n' "$2/.env"
  return 0
}

# override_files: the compose files beside docker-compose.yml that this install
# adds, from .env's COMPOSE_FILE and the default override file.
override_files() {
  local list f
  list="$(env_get COMPOSE_FILE)"
  local IFS=':'
  for f in $list; do
    [[ "$f" == docker-compose.yml || "$f" == ./docker-compose.yml ]] && continue
    [[ -f "$f" ]] && printf '%s\n' "$f"
  done
  [[ -f docker-compose.override.yml ]] && printf '%s\n' docker-compose.override.yml
  return 0
}

# pin KEY OLD NEW: a .env line still holding the previous release's value OLD
# moves to NEW. A value of the user's own stays, with a notice.
pin() {
  local cur
  cur="$(env_get "$1")"
  if [[ "$cur" == "$2" ]]; then
    upsert_env .env "$1" "$3"
    echo "${1}: ${2} -> ${3} in .env" >&2
  elif [[ -n "$cur" && "$cur" != "$3" ]]; then
    notice "${1}=${cur} in .env is kept; this release ships ${3}."
  fi
}

# compose_project: this install's compose project name, or nothing when docker
# or its compose config is unavailable. Hooks that touch containers set
# PROJECT="$(compose_project)" once; the service helpers below read PROJECT.
compose_project() {
  command -v docker > /dev/null 2>&1 || return 0
  docker compose config 2> /dev/null | sed -n 's/^name: *//p' | head -1 || true
}

# service_ids SERVICE [running]: container ids of SERVICE in this project.
service_ids() {
  local args=(-q --filter "label=com.docker.compose.project=${PROJECT}"
    --filter "label=com.docker.compose.service=$1")
  if [[ "${2:-}" == running ]]; then args+=(--filter status=running); else args+=(-a); fi
  docker ps "${args[@]}" 2> /dev/null || true
}

# service_image SERVICE: the image SERVICE's container was made from, if any.
service_image() {
  local id
  id="$(service_ids "$1" | head -1)"
  [[ -n "$id" ]] || return 0
  docker inspect --format '{{.Config.Image}}' "$id" 2> /dev/null || true
}

# stop_service SERVICE: stop SERVICE's running containers before a backup.
stop_service() {
  local ids
  ids="$(service_ids "$1" running)"
  [[ -z "$ids" ]] && return 0
  # shellcheck disable=SC2086  # one id per word
  docker stop $ids > /dev/null || die "couldn't stop $1 for its backup"
  echo "stopped $1 for its backup" >&2
}

# backup_hermes_home VERSION: copy data/hermes to
# data/hermes.bak-<date>-pre-VERSION with hermes and hermes-webui stopped,
# unless such a copy exists. The caller decides whether the install is moving
# to VERSION. A failed copy stops the upgrade.
backup_hermes_home() {
  local bak s
  [[ -d data/hermes ]] || return 0
  compgen -G "data/hermes.bak-*-pre-$1" > /dev/null && return 0
  if [[ -n "${PROJECT:-}" ]]; then
    for s in hermes-webui hermes; do stop_service "$s"; done
  fi
  bak="data/hermes.bak-$(date +%F)-pre-$1"
  rm -rf "${bak}.partial"
  if ! cp -Rp data/hermes "${bak}.partial"; then
    rm -rf "${bak}.partial"
    die "couldn't copy data/hermes to ${bak}. Make that copy yourself (sudo cp -Rp data/hermes ${bak} when some files belong to root), then run the upgrade again."
  fi
  mv "${bak}.partial" "$bak"
  echo "backed up data/hermes to ${bak}" >&2
}
