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
# compose_project), backup_hermes_home for a Hermes bump, and backup_n8n,
# backup_twenty, backup_vikunja and backup_vaultwarden for theirs.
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

# The four backups below are for services that migrate their database on first
# start, forward only. IMAGE is the one this release ships, VERSION names the
# file. Each does nothing when the service is off or already runs IMAGE, or
# when a backup from before VERSION exists. A failed backup stops the upgrade.

# backup_n8n VERSION IMAGE: tar n8n's volume, with n8n stopped, to
# data/backups/n8n-before-VERSION-<date>.tar.
backup_n8n() {
  local new vol out
  enabled AUTOMATION_ENABLED && [[ -n "${PROJECT:-}" ]] || return 0
  new="$(env_get N8N_IMAGE "$2")"
  vol="$(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT}" \
    --filter "label=com.docker.compose.volume=n8n_storage" 2> /dev/null | head -1 || true)"
  [[ -n "$vol" && "$(service_image n8n)" != "$new" ]] || return 0
  compgen -G "data/backups/n8n-before-$1-*.tar" > /dev/null && return 0
  stop_service n8n
  mkdir -p data/backups
  out="data/backups/n8n-before-$1-$(date +%F).tar"
  # tar in place of n8n's entrypoint: n8n itself doesn't start, so nothing
  # migrates.
  if ! (umask 077 && compose_with_profile automation run --rm --no-deps -T --entrypoint tar n8n \
    -C /home/node -cf - .n8n > "${out}.partial"); then
    rm -f "${out}.partial"
    die "couldn't back up n8n's data (volume ${vol}) to ${out}"
  fi
  mv "${out}.partial" "$out"
  echo "backed up n8n's data to ${out}" >&2
}

# start_for_dump PROFILE SERVICE: start SERVICE when it isn't running.
start_for_dump() {
  [[ -z "$(service_ids "$2" running)" ]] || return 0
  echo "starting $2 for the dump" >&2
  compose_with_profile "$1" up -d --wait "$2" >&2 \
    || die "couldn't start $2 to dump it before the upgrade"
}

# pg_backup PROFILE SERVICE OUT PG_DUMP_ARG...: pg_dump from SERVICE's
# container to OUT, starting SERVICE when it isn't running.
pg_backup() {
  local profile="$1" service="$2" out="$3"
  shift 3
  start_for_dump "$profile" "$service"
  mkdir -p "$(dirname "$out")"
  if ! (umask 077 && compose_with_profile "$profile" exec -T "$service" \
    pg_dump "$@" > "${out}.partial") || [[ ! -s "${out}.partial" ]]; then
    rm -f "${out}.partial"
    die "pg_dump of ${service} failed; the new version would migrate its database with no way back, so the upgrade stops here"
  fi
  mv "${out}.partial" "$out"
}

# backup_twenty VERSION IMAGE: dump the local Twenty's database to
# <TWENTY_DATA_DIR>/backups/twenty-before-VERSION-<date>.sql.
backup_twenty() {
  local dir out
  enabled TWENTY_LOCAL_ENABLED || return 0
  [[ -n "${PROJECT:-}" ]] \
    || die "the local Twenty instance is on, and backing up its database before $1 migrates it needs docker compose"
  [[ "$(service_image twenty-server)" != "$(env_get TWENTY_IMAGE "$2")" ]] || return 0
  dir="$(expand_user_path "$(env_get TWENTY_DATA_DIR ./data/twenty)")"
  compgen -G "${dir}/backups/twenty-before-$1-*.sql" > /dev/null && return 0
  out="${dir}/backups/twenty-before-$1-$(date +%F).sql"
  pg_backup crm twenty-db "$out" -U twenty twenty
  notice "Twenty's database from before $1 is in ${out}. A restore also needs TWENTY_ENCRYPTION_KEY and TWENTY_DB_PASSWORD from .env; keep them with it."
}

# backup_vikunja VERSION IMAGE: dump the bundled Vikunja's schema to
# data/backups/vikunja-before-VERSION-<date>.sql. Without a container (after
# docker compose down) the database says whether there is anything to dump.
backup_vikunja() {
  local out image db tables
  enabled VIKUNJA_LOCAL_ENABLED && [[ -n "${PROJECT:-}" ]] || return 0
  image="$(service_image vikunja)"
  [[ "$image" != "$(env_get VIKUNJA_IMAGE "$2")" ]] || return 0
  compgen -G "data/backups/vikunja-before-$1-*.sql" > /dev/null && return 0
  db="$(env_get DB_NAME assistant)"
  if [[ -z "$image" ]]; then
    [[ -d "$(expand_user_path "$(env_get DB_DATA_DIR ./data/db)")" ]] || return 0
    start_for_dump todo postgres-db
    tables="$(compose_with_profile todo exec -T postgres-db psql -U postgres -d "$db" -tAc \
      "SELECT count(*) FROM pg_tables WHERE schemaname = 'vikunja'")" \
      || die "couldn't check whether Vikunja has data to back up before $1 migrates it"
    [[ "$tables" != 0 ]] || return 0
  fi
  out="data/backups/vikunja-before-$1-$(date +%F).sql"
  pg_backup todo postgres-db "$out" -U postgres -n vikunja "$db"
  echo "dumped Vikunja's schema to ${out}" >&2
}

# backup_vaultwarden VERSION IMAGE: tar the local Vaultwarden's /data, with it
# stopped, to data/backups/vaultwarden-before-VERSION-<date>.tar. It runs tar in
# the image, as root, so it works without a container and where the files belong
# to another user. Vaultwarden itself doesn't start, so nothing migrates.
backup_vaultwarden() {
  local dir out
  dir="$(expand_user_path "$(env_get BITWARDEN_HOST_DATA_DIR ./data/addons/bitwarden)")/vaultwarden"
  [[ -d "$dir" && "$(service_image vaultwarden)" != "$2"* ]] || return 0
  compgen -G "data/backups/vaultwarden-before-$1-*.tar" > /dev/null && return 0
  [[ -n "${PROJECT:-}" ]] \
    || die "backing up Vaultwarden's data before $1 migrates it needs docker compose"
  stop_service vaultwarden
  mkdir -p data/backups
  out="data/backups/vaultwarden-before-$1-$(date +%F).tar"
  if ! (umask 077 && compose_with_profile vault run --rm --no-deps -T --entrypoint tar vaultwarden \
    -C / -cf - data > "${out}.partial") || [[ ! -s "${out}.partial" ]]; then
    rm -f "${out}.partial"
    die "couldn't back up Vaultwarden's data to ${out}"
  fi
  mv "${out}.partial" "$out"
  echo "backed up Vaultwarden's data to ${out}" >&2
}
