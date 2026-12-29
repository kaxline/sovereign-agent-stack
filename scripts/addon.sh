#!/usr/bin/env bash
# shellcheck source-path=SCRIPTDIR
# List, configure, enable, disable, connect, disconnect and run built-in add-ons
# (addons/<id>/addon.json), and change an instance's access.
# This is the interface Boundary calls; scripts/lib/addon_cli.py does the
# parsing and file work in the Hermes image (stack_python), so the host needs
# only bash and the container engine.
#
#   scripts/addon.sh list --json [--sizes]
#   scripts/addon.sh configure <short-id> [--instance <slug>] < values.json
#   scripts/addon.sh configure <short-id> --instance <slug> --remove
#   scripts/addon.sh enable <short-id> [--reinit] [--json]
#   scripts/addon.sh disable <short-id> [--purge] [--json]
#   scripts/addon.sh connect <short-id> --instance <slug> [--force] [--json] < values.json
#   scripts/addon.sh connect <short-id> --instance <slug> --endpoint <url> [--force] [--json] < credentials.json
#   scripts/addon.sh check <short-id> --instance <slug> [--json] [< values.json]
#   scripts/addon.sh access <short-id> --instance <slug> read|write [--json]
#   scripts/addon.sh disconnect <short-id> --instance <slug> [--json]
#   scripts/addon.sh remove <short-id> --delete-data [--json]
#   scripts/addon.sh run <short-id> <command> [--instance <slug>]
#   scripts/addon.sh instances <short-id> --json
#   scripts/addon.sh secret <short-id> --instance <slug> --level ro|rw
#
# configure reads one JSON object on stdin. Secret values go only to
# data/addons/<short-id>/secrets; bool settings with a flag write that flag to
# .env while the add-on is enabled. enable checks every required setting, runs
# the manifest's prepare hook (every time, as step prepare, before anything
# changes), writes each manifest `generate` secret that .env lacks, sets
# builtin.flag=1 (and each
# gate flag a stored setting owns), runs gateway.sync when the manifest has a
# gateway, syncs COMPOSE_PROFILES, builds and starts the
# services whose gate is on, runs the manifest's init hook once (--reinit runs
# it again; data/addons/<short-id>/state.json records it) and reloads Hermes. disable sets the flag and every
# gate flag to 0, runs gateway.sync, syncs, stops the services and reloads; --purge then runs
# remove --delete-data's work in the same lock, and prints one done line.
#
# remove --delete-data refuses (bad_input) while the add-on is enabled. It
# runs `docker compose rm -f -s` on every service and one-shot, removes each
# compose volume in data.volumes that exists, drops each data.schemas schema
# and its svc_<schema> role with `scripts/db.sh service-remove` (starting
# postgres-db for it, and stopping it after, when it isn't running), and
# deletes each data.paths
# directory and data/addons/<short-id>, all as step delete. A data path is its
# env from the caller's environment, then .env, else its default, made
# absolute against the repo root without resolving symlinks. It is deleted
# only when it lies inside ./data or ASSISTANT_DATA_ROOT, isn't one of them,
# doesn't hold one, isn't, doesn't hold and doesn't lie in hermes, addons or a
# USER_DATA_SUBDIRS directory under either, has no symlink between
# the data directory and itself, and no other enabled add-on declares it or a
# path that overlaps it. Otherwise a `delete` line with "kept" and "reason"
# reports it and it stays. A symlink is unlinked, never followed.
#
# Reloading Hermes (step reload, run by enable, disable, connect and
# disconnect) runs both bootstraps with HERMES_BOOTSTRAP_FORCE=1 and then
# scripts/vault.sh reload-plugins. It never recreates hermes, and the done
# line's restart is always empty (kept for clients that read it). disable also stops each `uses` service that addon_cli.py maps to a
# compose service when `docker compose config --services` no longer lists it.
#
# connect on a terminal (stdin is one, and no --json or --endpoint) asks
# instead. It refuses an existing slug without --force first, runs
# `addon.sh enable` when the add-on is off, then asks for every
# instances.settings entry with no default that isn't optional, and for an
# entry with mcp.instances.auth the two keys (Enter to skip, one needed).
# Secrets aren't echoed. When the entry has an access setting, writeTools or
# {access} in its URL, it asks whether the agent may make changes; only y or Y
# means write. The question comes after the check and its counts, or, with a
# connect hook, right after the other questions and before the lock and the
# hook. With only a read-only key it isn't asked; with only a read-write key,
# declining stores nothing and runs no hook. EOF at a prompt stores nothing.
#
# connect stages the values on stdin in data/addons/.staging.XXXXXX (mode
# 0600, removed on exit; check uses .check.PID.XXXXXX) and checks them against
# instances.settings. When the
# manifest has instances.connect, step check runs that hook with
# --slug <slug> --json and the values on stdin; it checks the credential and
# stores what it keeps. Step register then writes the instance as configure
# --instance does, and step reload reloads Hermes. The done line carries the
# hook's account and mcp names. With --force an existing slug is replaced: the
# hook gets --replace after --slug <slug>, and only once it passes does step
# register rewrite the instance from the new values alone, so settings left
# out fall back to their defaults and stored secrets left out are deleted. A
# failed check leaves the old instance as it was; a failed reload after
# register leaves the new one. The done line then has "replaced":true.
# --force on an unknown slug is a plain connect. disconnect runs instances.disconnect (stdin
# /dev/null) as step check, removes the instance (register) and reloads. A
# hook's output is redacted before it is logged or relayed: each secret value
# from the staged values becomes [redacted]. An existing slug on connect is
# exists (without --force), an unknown one on disconnect not_found, both exit 2.
#
# An add-on with an mcp.instances entry and no connect hook is checked instead,
# in step check, before register: `docker compose run` starts
# scripts/lib/addon_probe.py in a one-off container of the hermes service, with
# the request (URL, headers and keys) on stdin. It sends MCP initialize and
# tools/list once per key given, then calls instances.check's tool; a check.py
# replaces those default requests with its own. A failure is a shared error
# name or one in instances.errors, and nothing is stored.
# The done line carries the check's "result" and, when it returned any,
# "writeIncludes" ([{"key","label","count"}]). When the URL is on a service of
# the add-on that is off, the instance is stored unchecked and done has
# "checked":false.
#
# check runs that check alone, on the values on stdin, or on the stored
# instance when stdin is empty or a terminal. It takes no lock, stores nothing
# and doesn't reload. An unknown slug with no values is not_found (exit 2); an
# add-on without a check and a stored endpoint instance are bad_input.
#
# access changes what the agent may do with a stored instance: the instance's
# access setting when mcp.instances.access names one, else its `bind` (each
# profile of the stored bind, or of mcp.profiles, at ro or rw; api-server never
# rw, and never added to an endpoint instance). With an access setting, write
# also raises the profiles of a stored bind to rw, api-server staying ro. An unknown slug is not_found
# (exit 2). An add-on with one access level, a missing key and `write` on an
# instance shared with this stack read-only are bad_input, before anything is
# contacted. write runs the connection check on the stored instance (none for
# an endpoint instance or a connect hook; with the add-on's service off, done
# has "checked":false) and, on a terminal without --json, asks whether the
# agent may make changes: only y or Y goes on, anything else exits 0 with
# nothing changed. Without a terminal and without --json, write applies without
# asking. read runs no check and never asks. Then step register stores the
# level and step reload reloads Hermes, also when the instance already had that
# level. A failed reload leaves the level stored. configure --instance doesn't
# reload; it says so on stderr when the values hold the access setting or `bind`.
#
# connect --endpoint registers a share that another stack serves at <url> (an
# add-on with a `share` block). stdin is {"access": "read"|"write", "trust":
# "trusted"|"untrusted", "bind": {PROFILE: ro|rw}, "ro": KEY, "rw": KEY}; access
# defaults to read, trust to trusted, bind is optional and rw is needed only for
# write. The instance holds the endpoint, access, trust and bind; the keys go to
# data/addons/<short-id>/secrets (addon_manifest.endpoint_auth names them). Step register
# writes it, step reload reloads Hermes; there is no check step and the
# add-on's connect hook never runs. Its MCP URL is <url> plus the query of the
# manifest's mcp.instances.url, and it registers whether or not the add-on is
# enabled. --force replaces an existing slug (done has "replaced":true); a
# refused endpoint, an add-on without `share` and a missing key are bad_input.
# disconnect of an endpoint instance skips the add-on's disconnect hook and
# removes the instance and its keys; disable leaves it registered.
#
# An init or connect hook's done line may carry "result", an object. Its
# string, finite number and bool values under keys of a letter followed by up
# to 63 letters, digits or _ (at most 32 entries, strings cleaned as every
# output string is) go into the done line of enable or connect as "result".
# Anything else is dropped, and there is no "result" when nothing is left or
# when the hook failed. A connect hook's result is redacted like the rest of
# its output; an init hook's is not.
#
# --json prints one JSON object per line on stdout (scripts/lib/addon-events.sh):
# `pull` lines (enable only: it pulls the images first), `setup` lines per
# step, then one `done` or `error` line. Step output goes to stderr without
# --json.
#
# configure, enable, disable, connect, access, disconnect and remove hold
# data/addons/.lock (a symlink to their PID) while they run; a second call
# fails with busy. A failed or interrupted enable writes the flags back as they were, syncs
# COMPOSE_PROFILES and stops the services if the add-on was off, and its
# error line has "rolledBack":true. A hook's error line may carry a positive
# integer "retryAfter" (seconds); the add-on's error line then has the same
# "retryAfter" field. Any other value is dropped.
#
# Exit codes: 0 success, 1 compose_failed, busy or an invalid data root
# (command_failed), 2 bad_input (invalid input or usage) and connect's exists
# and disconnect's not_found, 3 missing_settings, 4 command_failed (run:
# docker compose run failed; addon_cli.py failed; SIGINT or SIGTERM; an
# unexpected exit) and every error a hook or a check reports.
#
# enable, run and a hook that runs in a compose service first run
# `docker compose build --quiet` on that service (build_images), so a service
# built from this repo never runs an image older than its source.
#
# ADDONS_DIR overrides addons/ (tests). STACK_PYTHON=host uses host python3.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"
# shellcheck source=lib/secret.sh
source "${ROOT}/scripts/lib/secret.sh"
# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/addon-events.sh
source "${ROOT}/scripts/lib/addon-events.sh"
# shellcheck source=lib/stack-lock.sh
source "${ROOT}/scripts/lib/stack-lock.sh"
# shellcheck source=lib/addon-connect.sh
source "${ROOT}/scripts/lib/addon-connect.sh"
# For jl_line_get only: addon.sh prints its own protocol.
# shellcheck source=lib/json-lines.sh
source "${ROOT}/scripts/lib/json-lines.sh"

# usage: the synopsis, the header's indented command lines, on stdout.
usage() { awk 'NR > 1 && !/^#/ { exit } /^#   / { sub(/^# */, ""); print }' "${BASH_SOURCE[0]}"; }
# usage_error REASON: `error: usage: REASON` and the synopsis on stderr, exit 2.
# In JSON mode, a bad_input error line instead.
usage_error() {
  [[ "$EV_JSON" == 1 ]] && ev_fail bad_input "" "usage: $1" ""
  printf 'error: usage: %s\n' "$1" >&2
  usage >&2
  exit 2
}

# bool_word VALUE: sets BOOL to 1 or 0 for a bool word in any case, else
# returns 1. It sets a variable and uses bracket patterns so that no call
# forks: bash 3.2 has no ${v,,}, and env_flags_json calls this for every .env
# line, where a `tr` per line cost ~0.6s a run. Spaces at either end are
# trimmed, as env_truthy and addon_manifest.truthy do.
bool_word() {
  local v="$1"
  v="${v#"${v%%[![:space:]]*}"}"
  v="${v%"${v##*[![:space:]]}"}"
  case "$v" in
    1 | [Tt][Rr][Uu][Ee] | [Yy][Ee][Ss] | [Oo][Nn]) BOOL=1 ;;
    0 | [Ff][Aa][Ll][Ss][Ee] | [Nn][Oo] | [Oo][Ff][Ff] | "") BOOL=0 ;;
    *) return 1 ;;
  esac
}

truthy() {
  bool_word "$1" && [[ "$BOOL" == 1 ]]
}

ADDONS="${ADDONS_DIR:-${ROOT}/addons}"
# ASSISTANT_DATA_ROOT from the environment wins over .env, as it does for
# compose. Checked below, once --json is known.
DATA_ROOT="$(resolve_data_root_path)"

# json_flags JSON: "FLAG VALUE" per line from configure's {"flags":{"FLAG":"1",...}}.
json_flags() {
  local flags
  flags="$(jl_line_get "$1" flags)"
  flags="${flags#"{"}"
  printf '%s' "${flags%"}"}" | tr ',' '\n' \
    | sed -n 's/^"\([A-Z][A-Z0-9_]*\)":"\([01]\)"$/\1 \2/p'
}

# write_flags LINES: writes each "FLAG VALUE" line to .env.
write_flags() {
  local flag value
  while read -r flag value; do
    [[ -n "$flag" ]] || continue
    upsert_env .env "$flag" "$value"
  done <<EOF_FLAGS
$1
EOF_FLAGS
}

# The plan plan-enable or plan-disable printed, as read_plan PLAN leaves it.
# PLAN_FLAGS holds "FLAG VALUE" lines; every other list holds one item per
# line, NAME or NAME@FLAG as addon_cli.py prints it.
PLAN_BUILTIN=""
PLAN_FLAGS=""
PLAN_SERVICES=""
PLAN_ONESHOTS=""
PLAN_STOP=""
PLAN_MOUNTS=""
PLAN_HERMES_USER=""
PLAN_GENERATE=""
PLAN_MCP=""
PLAN_USES=""
PLAN_SYNC=""
read_plan() {
  local key value flag_value
  PLAN_BUILTIN="" PLAN_FLAGS="" PLAN_SERVICES="" PLAN_ONESHOTS="" PLAN_STOP=""
  PLAN_MOUNTS="" PLAN_HERMES_USER="" PLAN_GENERATE="" PLAN_MCP="" PLAN_USES="" PLAN_SYNC=""
  while read -r key value flag_value; do
    case "$key" in
      "") ;;
      builtin) PLAN_BUILTIN="$value" ;;
      flag) PLAN_FLAGS+="${value} ${flag_value}"$'\n' ;;
      service) PLAN_SERVICES+="${value}"$'\n' ;;
      oneshot) PLAN_ONESHOTS+="${value}"$'\n' ;;
      stop) PLAN_STOP+="${value}"$'\n' ;;
      mount) PLAN_MOUNTS+="${value}"$'\n' ;;
      hermes-user) PLAN_HERMES_USER+="${value}"$'\n' ;;
      generate) PLAN_GENERATE+="${value}"$'\n' ;;
      mcp) PLAN_MCP+="${value}"$'\n' ;;
      uses) PLAN_USES+="${value}"$'\n' ;;
      sync) PLAN_SYNC="$value" ;;
      *) ev_fail command_failed flags "addon_cli.py printed an unknown plan line: ${key}" "" ;;
    esac
  done <<EOF_PLAN
$1
EOF_PLAN
}

# .env flags as {"NAME":"1"|"0"} for every line whose value is a bool word.
# The first line for a name wins, as in env_get.
env_flags_json() {
  local out="" seen="," key val
  [[ -f .env ]] || { printf '{}'; return; }
  while IFS='=' read -r key val; do
    [[ "$seen" == *",${key},"* ]] && continue
    seen="${seen}${key},"
    val="${val%\"}"; val="${val#\"}"; val="${val%\'}"; val="${val#\'}"
    bool_word "$val" || continue
    out="${out:+${out},}\"${key}\":\"${BOOL}\""
  done < <(grep -E '^[A-Z][A-Z0-9_]*=' .env || true)
  printf '{%s}' "$out"
}

# Compose resolves the project from COMPOSE_PROJECT_NAME (environment, then
# .env), else the directory name, lowercased, keeping [a-z0-9_-].
compose_project() {
  local p="${COMPOSE_PROJECT_NAME:-$(env_get COMPOSE_PROJECT_NAME)}"
  [[ -n "$p" ]] || p="$(basename "$ROOT" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')"
  printf '%s\n' "$p"
}

# reload_hermes: the two bootstraps with HERMES_BOOTSTRAP_FORCE=1, then
# vault.sh reload-plugins, which tells Hermes to reload the profiles the
# bootstrap marked. It does not recreate hermes. Returns 1 when a bootstrap
# fails and 2 when reload-plugins fails.
reload_hermes() {
  hermes_bootstraps_forced || return 1
  ./scripts/vault.sh reload-plugins || return 2
}
# reload_step [NOTE]: reload_hermes as step reload. A bootstrap failure is
# compose_failed, a reload-plugins failure command_failed; NOTE ends the message.
reload_step() {
  local rc=0 note="${1:+; $1}"
  run_step reload "" reload_hermes || rc=$?
  case "$rc" in
    0) ;;
    2) ev_fail command_failed reload "vault.sh reload-plugins failed${note}" "$EV_LAST_LOG" ;;
    *) ev_fail compose_failed reload "a Hermes bootstrap failed${note}" "$EV_LAST_LOG" ;;
  esac
}

# cli_checked STEP ARGS...: addon_cli with stdin from $CLI_IN (default /dev/null) and its stdout in
# CLI_OUT. On failure, ev_fail with cli's own error line as the message:
# exit 2 is bad_input, 3 missing_settings (addon_cli's Fail(..., 3)), anything else command_failed.
# An empty STEP gives "step":null.
CLI_OUT=""
CLI_OPEN_STEP=""
cli_checked() {
  local step="$1" err rc=0 msg code
  shift
  err="$(ev_log cli)"
  CLI_OUT="$(addon_cli "$@" < "${CLI_IN:-/dev/null}" 2> "$err")" || rc=$?
  [[ "$rc" == 0 ]] && return 0
  msg="$(sed -n 's/^error: //p' "$err" | tail -n 1)"
  [[ -n "$msg" ]] || msg="addon_cli.py $1 failed (exit ${rc})"
  case "$rc" in
    2) code=bad_input ;;
    3) code=missing_settings ;;
    *) code=command_failed ;;
  esac
  if [[ -n "$CLI_OPEN_STEP" ]]; then
    ev_step "$CLI_OPEN_STEP" error
    CLI_OPEN_STEP=""
  fi
  ev_fail "$code" "$step" "$msg" "$err"
}
# cli_step STEP ARGS...: cli_checked as a step of its own, between running and
# done (or error) lines.
cli_step() {
  local step="$1"
  shift
  ev_step "$step" running
  CLI_OPEN_STEP="$step"
  cli_checked "$step" "$@"
  CLI_OPEN_STEP=""
  ev_step "$step" "done"
}

# The staged values of connect. stage_stdin copies stdin to a 0600 file under
# data/addons, which the Hermes container mounts, so addon_cli.py can read it
# by path; on_exit removes it.
STAGED=""
# stage_stdin [NAME]: NAME starts the file's name after the dot.
stage_stdin() {
  stage_file "${1:-}"
  cat > "$STAGED" || ev_fail command_failed "" "reading the values on stdin failed" ""
}
# stage_file [NAME]: makes STAGED, empty.
stage_file() {
  local old
  old="$(umask)"
  umask 077
  STAGED="$(mktemp "${DATA_ROOT}/addons/.${1:-staging}.XXXXXX")" || STAGED=""
  umask "$old"
  [[ -n "$STAGED" ]] || ev_fail command_failed "" "could not create a staging file in ${DATA_ROOT}/addons" ""
}

# The lock: data/addons/.lock, shared with scripts/env.sh. scripts/lib/stack-lock.sh
# has the format, the takeover of a dead holder's lock, STACK_CLIENT and
# STACK_LOCK_TIMEOUT. A busy error names the holder in its message and, in
# JSON mode, as "holder".
addon_lock() {
  local lock="${DATA_ROOT}/addons/.lock" rc=0
  stack_lock "$lock" || rc=$?
  case "$rc" in
    0) clear_staging ;;
    2) ev_fail busy "" "${lock} exists and is not a lock symlink; remove it if no add-on change is running" "" ;;
    *)
      EV_HOLDER="$(stack_lock_holder_json)"
      local who
      who="$(stack_lock_busy_text)"
      ev_fail busy "" "another add-on change is running${who:+ (${who})}" "" ;;
  esac
}
# clear_staging: deletes data/addons/.staging.* left by a connect that was
# killed before its EXIT trap ran. They hold plaintext values. Only the lock
# holder calls it, so no other run owns one.
clear_staging() {
  local f pid
  rm -f "${DATA_ROOT}/addons"/.staging.*
  # check stages without the lock, under its PID: only a dead one's goes.
  for f in "${DATA_ROOT}/addons"/.check.*; do
    [[ -f "$f" ]] || continue
    pid="${f##*/.check.}"
    kill -0 "${pid%%.*}" 2> /dev/null || rm -f "$f"
  done
}
addon_unlock() { stack_unlock; }
# on_exit: the EXIT trap. A run that exits non-zero without an error line (a
# `set -e` exit) while enable's rollback is armed, or in JSON mode, gets one
# here: the rollback runs and the error is command_failed (exit 4).
on_exit() {
  local rc=$? fail=0
  if [[ "$rc" != 0 && "$EV_ERRORED" != 1 && ( -n "$EV_ON_FAIL" || "$EV_JSON" == 1 ) ]]; then
    fail=1
    ev_error command_failed "$EV_STEP" "addon.sh stopped unexpectedly (exit ${rc})" "$EV_CUR_LOG"
  fi
  tty_restore
  if [[ -n "$STAGED" ]]; then
    rm -f "$STAGED"
  fi
  if [[ -n "$SIZES_DIR" ]]; then
    rm -rf "$SIZES_DIR"
  fi
  addon_unlock
  ev_cleanup
  if [[ "$fail" == 1 ]]; then
    exit "$(ev_exit_status command_failed)"
  fi
}

# apply_flags: writes the plan's flags to .env, runs a gateway add-on's sync
# script (which reads them from .env) and syncs COMPOSE_PROFILES.
apply_flags() {
  write_flags "$PLAN_FLAGS"
  # Explicit returns: run_step calls this from an || list, where set -e is off.
  [[ -z "$PLAN_SYNC" ]] || "${ROOT}/${PLAN_SYNC}" || return 1
  "${ROOT}/scripts/sync-profiles.sh"
}

# generate_secrets: writes each of the manifest's `generate` secrets to
# .env when its value is empty or a placeholder, as setup.sh does, and skips
# one whose _FILE form is set. A set value is never replaced. Not rolled back:
# a failed enable may already have started a service with the value.
generate_secrets() {
  local entry key encoding size value
  while IFS= read -r entry; do
    [[ -n "$entry" ]] || continue
    key="${entry%%:*}"
    encoding="${entry#*:}"
    size="${encoding#*:}"
    encoding="${encoding%%:*}"
    [[ -z "$(env_get "${key}_FILE")" ]] || continue
    value="$(env_get "$key")"
    [[ -z "$value" ]] || env_placeholder "$value" || continue
    value="$(random_value "$encoding" "$size")" || return 1
    upsert_env .env "$key" "$value" || return 1
    echo "Set $key"
  done <<EOF_GENERATE
$PLAN_GENERATE
EOF_GENERATE
}

# enable_env: the generated secrets, then the flags (step flags).
enable_env() {
  generate_secrets || return 1
  apply_flags
}

# Rollback for enable. rollback_record saves each plan flag's .env line
# (or that it had none) and arms rollback; EV_ON_FAIL runs it on any failure,
# including SIGINT and SIGTERM.
ROLLBACK_FLAGS=""
ROLLBACK_STOP=0
ROLLBACK_SERVICES=""
ROLLBACK_SYNC=""
rollback_record() {
  local flag value line
  ROLLBACK_FLAGS=""
  while read -r flag value; do
    [[ -n "$flag" ]] || continue
    if line="$(grep -m 1 -E "^${flag}=" .env 2> /dev/null)"; then
      ROLLBACK_FLAGS="${ROLLBACK_FLAGS}${flag} 1 ${line#*=}"$'\n'
    else
      ROLLBACK_FLAGS="${ROLLBACK_FLAGS}${flag} 0"$'\n'
    fi
  done <<EOF_FLAGS
$PLAN_FLAGS
EOF_FLAGS
  ROLLBACK_STOP=0
  truthy "$(env_get "$PLAN_BUILTIN")" || ROLLBACK_STOP=1
  ROLLBACK_SERVICES="${PLAN_SERVICES}${PLAN_ONESHOTS}"
  ROLLBACK_SYNC="$PLAN_SYNC"
  EV_ON_FAIL=rollback
}

# rollback: puts the recorded .env lines back, syncs and stops the services if
# the add-on was off. Output goes to a log (JSON mode) or stderr (fd 4, as it
# may run from a trap inside a step's redirection).
rollback() {
  if [[ "$EV_JSON" == 1 ]]; then
    rollback_apply > "$(ev_log rollback)" 2>&1 || true
  else
    rollback_apply >&4 2>&4 || true
  fi
}
rollback_apply() {
  local flag present value services=()
  while read -r flag present value; do
    [[ -n "$flag" ]] || continue
    if [[ "$present" == 1 ]]; then
      upsert_env .env "$flag" "$value"
    else
      remove_env .env "$flag"
    fi
  done <<EOF_FLAGS
$ROLLBACK_FLAGS
EOF_FLAGS
  EV_ROLLED_BACK=1
  [[ -z "$ROLLBACK_SYNC" ]] || "${ROOT}/${ROLLBACK_SYNC}" || true
  "${ROOT}/scripts/sync-profiles.sh" || true
  if [[ "$ROLLBACK_STOP" == 1 ]]; then
    while IFS= read -r flag; do
      [[ -n "$flag" ]] && services+=("${flag%%@*}")
    done <<EOF_SERVICES
$ROLLBACK_SERVICES
EOF_SERVICES
    [[ ${#services[@]} -gt 0 ]] && docker compose stop "${services[@]}"
  fi
  return 0
}

# gate_on GATE: the gate's value after the plan's flags are written.
gate_on() {
  local flag value v=""
  while read -r flag value; do
    [[ "$flag" == "$1" ]] && v="$value"
  done <<EOF_FLAGS
$PLAN_FLAGS
EOF_FLAGS
  [[ -n "$v" ]] || v="$(env_get "$1")"
  truthy "$v"
}

# build_images SERVICES...: `docker compose build --quiet` for the named
# services, so a service built from this repo never runs an image older than
# its source. Compose skips services without a build section and doesn't
# build dependencies; an unchanged build is a cache hit. Compose's output goes
# to stderr only when the build fails, so stdout stays clean for hooks and run.
build_images() {
  local log rc=0
  log="$(mktemp)"
  docker compose build --quiet "$@" > "$log" 2>&1 || rc=$?
  [[ "$rc" == 0 ]] || cat "$log" >&2
  rm -f "$log"
  return "$rc"
}
# BUILD_FAILED: start_oneshot's and start_services' status for a failed build.
BUILD_FAILED=86
# start_oneshot NAME: builds the one-shot, then runs it to completion.
start_oneshot() {
  build_images "$1" || return "$BUILD_FAILED"
  docker compose up --no-deps --exit-code-from "$1" "$1"
}
# start_services SERVICES...: builds the services, then starts them and waits.
start_services() {
  build_images "$@" || return "$BUILD_FAILED"
  docker compose up -d --wait "$@"
}

# pull_stream LOG SERVICES...: one compose pull per service, its output
# appended to LOG and framed by marker objects so pull-events can name the
# service. Compose 2.2x labels events with the service; newer versions label
# them "Image <ref>". Only missing images are pulled (enable isn't an upgrade,
# and a machine offline or with a local-only image must still enable), and
# images with a build section are left to build_images in step start.
pull_stream() {
  local log="$1" s
  shift
  for s in "$@"; do
    printf '{"addonPull":"start","service":"%s"}\n' "$s"
    docker compose --progress json pull --policy missing --ignore-buildable "$s" 2>&1 | tee -a "$log" || return 1
    printf '{"addonPull":"done","service":"%s"}\n' "$s"
  done
}
# pull_images SERVICES...: JSON mode only. pull lines on stdout, compose's
# output in a log; a failure is compose_failed at step pull.
pull_images() {
  local csv log rc=0
  [[ "$EV_JSON" == 1 && $# -gt 0 ]] || return 0
  csv="$(IFS=,; printf '%s' "$*")"
  log="$(ev_log pull)"
  EV_STEP=pull
  EV_CUR_LOG="$log"
  ev_wait pull_pipe "$log" "$csv" "$@" || rc=$?
  EV_CUR_LOG=""
  [[ "$rc" == 0 ]] || ev_fail compose_failed pull "docker compose pull failed for: $*" "$log"
}
pull_pipe() {
  local log="$1" csv="$2"
  shift 2
  pull_stream "$log" "$@" | addon_cli pull-events "$csv"
}

# Hooks. An init hook that succeeds is recorded (mark-init) inside its step.
# run_hook STEP SID HOOK [plan-hook options]: runs the manifest's hook as
# step STEP. Sets HOOK_ACCOUNT (the `account`
# its `done` line reported, else empty), HOOK_MCP (its `mcp` names,
# comma-separated) and HOOK_MESSAGE (its `message`, cleaned, else empty). The hook's stdin is HOOK_STDIN. Events and the result
# come from the hook's stdout only; its stderr goes to the step log and is
# never parsed. With HOOK_REDACT set (a staged values file), stdout and stderr
# each go through `addon_cli redact` before anything stores or prints them. A hook that fails goes through
# ev_fail, so the caller's rollback runs: its error line's name passes through
# when it is a shared name or in instances.errors, any other name becomes
# command_failed (addon_cli.py hook-result decides). In JSON mode the hook's
# `setup` and `pull` lines are printed inside the step with "step" set and
# their strings cleaned; everything else goes to the step log.
HOOK_ACCOUNT=""
HOOK_MCP=""
HOOK_MESSAGE=""
HOOK_RESULT=""
HOOK_STDIN=/dev/null
HOOK_REDACT=""
# hook_exec RAW SID HOOK KIND STEP ARGV...: KIND is `script` (run from ROOT) or
# a compose service. The hook's stdout is copied to RAW and filtered by
# hook-events; its stderr goes to this function's stderr (the step log). The step fails, so it never shows `done` first, when the hook
# exits non-zero, when it printed an `error` line (even with exit 0), or when
# recording init fails. Host files are never passed to cli: RAW goes on stdin.
hook_exec() {
  local raw="$1" sid="$2" hook="$3" kind="$4" step="$5" st code
  shift 5
  set +e
  hook_split "$sid" "$kind" "$@" 5>&1 | hook_filter "$sid" | tee "$raw" | hook_events "$step"
  st=("${PIPESTATUS[@]}")
  set -e
  [[ "${st[1]}" == 0 && "${st[2]}" == 0 && "${st[3]}" == 0 ]] || return 1
  [[ "${st[0]}" == 0 ]] || return "${st[0]}"
  code="$(addon_cli hook-result "$sid" 0 < "$raw" 2> /dev/null | sed -n 1p)" || return 1
  [[ -z "$code" ]] || return 1
  if [[ "$hook" == init ]] && ! addon_cli mark-init "$sid" < "$raw"; then
    printf '{"phase":"error","error":"command_failed","message":"recording init in state.json failed"}\n' >> "$raw"
    return 1
  fi
}
# hook_split SID KIND ARGV...: the hook with its stdout on fd 5 and its stderr
# through hook_filter to stderr. Returns the hook's status, or 1 when the
# stderr filter failed.
hook_split() {
  local sid="$1" st
  shift
  set +e
  hook_cmd "$@" 2>&1 1>&5 5>&- | hook_filter "$sid" >&2 5>&-
  st=("${PIPESTATUS[@]}")
  set -e
  [[ "${st[1]}" == 0 ]] || return 1
  return "${st[0]}"
}
# hook_filter SID: `addon_cli redact` with HOOK_REDACT, else cat.
hook_filter() {
  if [[ -n "$HOOK_REDACT" ]]; then addon_cli redact "$1" "$HOOK_REDACT"; else cat; fi
}
# hook_cmd KIND ARGV...: the hook itself, stdin from HOOK_STDIN.
hook_cmd() {
  local kind="$1"
  shift
  if [[ "$kind" == script ]]; then
    "$@" < "$HOOK_STDIN"
  else
    build_images "$kind" || return 1
    docker compose run --rm --no-deps -T "$kind" "$@" < "$HOOK_STDIN"
  fi
}
hook_events() {
  if [[ "$EV_JSON" == 1 ]]; then addon_cli hook-events "$1" >&3; else addon_cli hook-events "$1"; fi
}
run_hook() {
  local step="$1" sid="$2" hook="$3" raw rc=0 line first="" kind="" argv=() out code msg
  shift 3
  HOOK_ACCOUNT=""
  HOOK_MCP=""
  HOOK_MESSAGE=""
  HOOK_RESULT=""
  cli_checked "$step" plan-hook "$sid" "$hook" "$@"
  [[ -n "$CLI_OUT" ]] || return 0
  while IFS= read -r line; do
    if [[ -z "$first" ]]; then first="$line"; else argv+=("$line"); fi
  done <<EOF_HOOK
$CLI_OUT
EOF_HOOK
  if [[ "$first" == script ]]; then kind=script; else kind="${first#service }"; fi
  raw="$(ev_log hook)"
  run_step "$step" "" hook_exec "$raw" "$sid" "$hook" "$kind" "$step" "${argv[@]}" || rc=$?
  CLI_IN="$raw" cli_checked "$step" hook-result "$sid" "$rc"
  out="$CLI_OUT"
  code="$(printf '%s\n' "$out" | sed -n 1p)"
  msg="$(printf '%s\n' "$out" | sed -n 2p)"
  HOOK_ACCOUNT="$(printf '%s\n' "$out" | sed -n 3p)"
  HOOK_MCP="$(printf '%s\n' "$out" | sed -n 4p)"
  HOOK_MESSAGE="$(printf '%s\n' "$out" | sed -n 5p)"
  EV_RETRY_AFTER="$(printf '%s\n' "$out" | sed -n 6p)"
  HOOK_RESULT="$(printf '%s\n' "$out" | sed -n 7p)"
  [[ -z "$code" ]] || ev_fail "$code" "$step" "$msg" "$EV_LAST_LOG"
}

# cmd_list --json [--sizes]: the catalog. Image and memory figures come from
# `docker compose --profile '*' config`, which reads every service and starts
# nothing; when it fails the catalog prints without them and one warning goes
# to stderr. --sizes also asks the registry for each image's manifest
# (docker manifest inspect --verbose) to add downloadSize. list takes no lock.
# SIZES_DIR: list --sizes's scratch directory; on_exit removes it.
SIZES_DIR=""
cmd_list() {
  local sizes=0 json=0 config="" platform="" dir="" images image n=0 args=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --json) json=1; shift ;;
      --sizes) sizes=1; shift ;;
      *) usage_error "list takes --json and --sizes only" ;;
    esac
  done
  [[ "$json" == 1 ]] || usage_error "list takes --json and --sizes only"
  if ! config="$(docker compose --profile '*' config --format json 2> /dev/null)"; then
    config=""
    printf 'warning: docker compose config failed; listing without image and memory figures\n' >&2
  fi
  if [[ "$sizes" == 1 && -n "$config" ]]; then
    # Under the data root so the Hermes container, which mounts only the repo,
    # the data root and the add-ons dir, can read it.
    mkdir -p "${DATA_ROOT}/addons"
    SIZES_DIR="$(mktemp -d "${DATA_ROOT}/addons/.sizes.XXXXXX")" || SIZES_DIR=""
    dir="$SIZES_DIR"
  fi
  if [[ -n "$dir" ]]; then
    platform="$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}' 2> /dev/null)" || platform=""
    if [[ -n "$platform" ]]; then
      images="$(printf '%s' "$config" | addon_cli images 2> /dev/null)" || images=""
      while IFS= read -r image; do
        [[ -n "$image" ]] || continue
        n=$((n + 1))
        printf '%s\n' "$image" > "${dir}/${n}.image"
        docker manifest inspect --verbose "$image" > "${dir}/${n}.json" 2> /dev/null || rm -f "${dir}/${n}.image" "${dir}/${n}.json"
      done <<< "$images"
      args=(--sizes-dir "$dir" --platform "$platform")
    else
      printf 'warning: docker version failed; listing without download sizes\n' >&2
    fi
  fi
  printf '%s' "$config" | addon_cli list --flags "$(env_flags_json)" ${args[@]+"${args[@]}"}
}

cmd_configure() {
  local sid="${1:-}" instance="" remove=0 out rc=0 flags
  [[ -n "$sid" ]] || usage_error "configure needs a short id"
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --instance) [[ $# -ge 2 ]] || usage_error "--instance needs a slug"; instance="$2"; shift 2 ;;
      --remove) remove=1; shift ;;
      *) usage_error "configure: unknown option $1" ;;
    esac
  done
  addon_lock
  if [[ "$remove" == 1 ]]; then
    [[ -n "$instance" ]] || { printf 'error: --remove needs --instance\n' >&2; exit 2; }
    addon_cli remove-instance "$sid" "$instance" < /dev/null
    return
  fi
  if [[ -n "$instance" ]]; then
    out="$(addon_cli configure "$sid" --instance "$instance")" || rc=$?
  else
    # addon_cli returns gate flags only while builtin.flag is on in .env, so
    # configure never switches on part of a disabled add-on.
    flags="$(env_flags_json)"
    out="$(addon_cli configure "$sid" --flags "$flags")" || rc=$?
  fi
  [[ "$rc" == 0 ]] || exit "$rc"
  write_flags "$(json_flags "$out")"
}

# start_failed SERVICES...: after `up -d --wait` fails, finds the container
# that exited non-zero (SERVICES in the order given: one-shots, then the
# rest). Docker blames the service that depends on a failed one-shot, so
# `up`'s own output often names the wrong one. Without such a container the
# error keeps the `up` output as logTail and has no target.
start_failed() {
  local up_log="$EV_LAST_LOG" csv="" svc bad="" log
  for svc in "$@"; do csv="${csv:+${csv},}${svc}"; done
  bad="$(docker compose ps -a --format json "$@" 2> /dev/null | addon_cli failed-container "$csv" 2> /dev/null)" || bad=""
  if [[ -n "$bad" ]]; then
    log="$(ev_log logs)"
    docker compose logs --no-color --tail 20 "$bad" > "$log" 2>&1 || true
    EV_TARGET="$bad"
    ev_fail compose_failed start "docker compose up failed: $bad exited with an error" "$log"
  fi
  ev_fail compose_failed start "docker compose up failed for: $*" "$up_log"
}

# gated_names LIST [off]: the names in LIST (a plan list such as
# PLAN_SERVICES) whose gate is on or that have no gate, one per line. With
# "off", the names whose gate is off.
gated_names() {
  local entry gate
  while IFS= read -r entry; do
    [[ -n "$entry" ]] || continue
    gate=""
    [[ "$entry" == *@* ]] && gate="${entry#*@}"
    if [[ "${2:-}" == off ]]; then
      if [[ -n "$gate" ]] && ! gate_on "$gate"; then
        printf '%s\n' "${entry%%@*}"
      fi
    elif [[ -z "$gate" ]] || gate_on "$gate"; then
      printf '%s\n' "${entry%%@*}"
    fi
  done <<EOF_ENTRIES
$1
EOF_ENTRIES
}

# check_hermes_user: on Linux, the services that mount add-on directories
# (PLAN_MOUNTS) or run as HERMES_UID (PLAN_HERMES_USER, from their compose
# user:) share files with the caller, so HERMES_UID:HERMES_GID must be the
# caller's ids or those files are unreadable. Runs before any flag is written.
check_hermes_user() {
  local kind flag want have
  [[ -n "${PLAN_MOUNTS}${PLAN_HERMES_USER}" ]] || return 0
  [[ "$(uname -s)" == Linux ]] || return 0
  for kind in UID GID; do
    flag=-u
    [[ "$kind" == UID ]] || flag=-g
    want="$(env_get "HERMES_${kind}" 1000)"
    have="$(id "$flag")"
    [[ "$want" == "$have" ]] \
      || ev_fail bad_input "" "HERMES_${kind} ${want} is not your user id ${have}; set HERMES_UID and HERMES_GID in .env" ""
  done
}

cmd_enable() {
  local sid="${1:-}" name mcp reinit=()
  [[ -n "$sid" ]] || usage_error "enable takes one short id"
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --reinit) reinit=(--reinit); shift ;;
      *) usage_error "enable: unknown option $1" ;;
    esac
  done
  addon_lock
  cli_checked flags plan-enable "$sid"
  read_plan "$CLI_OUT"
  check_hermes_user
  local services=() oneshots=() stops=() list
  list="$(gated_names "$PLAN_SERVICES")"
  [[ -z "$list" ]] || while IFS= read -r name; do services+=("$name"); done <<EOF_SERVICES
$list
EOF_SERVICES
  list="$(gated_names "$PLAN_ONESHOTS")"
  [[ -z "$list" ]] || while IFS= read -r name; do oneshots+=("$name"); done <<EOF_ONESHOTS
$list
EOF_ONESHOTS
  list="$(gated_names "$PLAN_STOP" off)"
  [[ -z "$list" ]] || while IFS= read -r name; do stops+=("$name"); done <<EOF_STOPS
$list
EOF_STOPS
  pull_images ${services[@]+"${services[@]}"} ${oneshots[@]+"${oneshots[@]}"}
  rollback_record
  # Before the flags: a failed prepare leaves the add-on as it was.
  run_hook prepare "$sid" prepare
  run_step flags "" enable_env \
    || ev_fail command_failed flags "writing the generated secrets or the flags, or syncing COMPOSE_PROFILES, failed" "$EV_LAST_LOG"
  # One-shots run to completion first: a service may depend on one.
  local rc
  for name in ${oneshots[@]+"${oneshots[@]}"}; do
    rc=0
    run_step start "$name" start_oneshot "$name" || rc=$?
    if [[ "$rc" == "$BUILD_FAILED" ]]; then
      EV_TARGET="$name"
      ev_fail compose_failed start "docker compose build failed for: $name" "$EV_LAST_LOG"
    elif [[ "$rc" != 0 ]]; then
      EV_TARGET="$name"
      ev_fail compose_failed start "one-shot service $name failed" "$EV_LAST_LOG"
    fi
  done
  if [[ ${#services[@]} -gt 0 ]]; then
    rc=0
    run_step start "" start_services "${services[@]}" || rc=$?
    if [[ "$rc" == "$BUILD_FAILED" ]]; then
      ev_fail compose_failed start "docker compose build failed for: ${services[*]}" "$EV_LAST_LOG"
    elif [[ "$rc" != 0 ]]; then
      start_failed ${oneshots[@]+"${oneshots[@]}"} "${services[@]}"
    fi
  fi
  if [[ ${#stops[@]} -gt 0 ]]; then
    run_step stop "" docker compose stop "${stops[@]}" \
      || ev_fail compose_failed stop "docker compose stop failed for: ${stops[*]}" "$EV_LAST_LOG"
  fi
  run_hook init "$sid" init ${reinit[@]+"${reinit[@]}"}
  reload_step
  EV_ON_FAIL=""
  # The manifest's gated names, then the init hook's, each once.
  mcp="$({ gated_names "$PLAN_MCP"; printf '%s\n' "$HOOK_MCP" | tr ',' '\n'; } | awk 'NF && !seen[$0]++' | paste -sd, -)"
  EV_ACCOUNT="$HOOK_ACCOUNT" EV_MESSAGE="$HOOK_MESSAGE" EV_RESULT="$HOOK_RESULT" \
    ev_done "$sid" enable "$mcp"
}

# stop_unused_uses: stops each compose service the manifest's `uses` maps
# to (step stop, with that target) unless `docker compose config --services`,
# which applies the active profiles, still lists it. A service no profile gates
# is always listed, so it is never stopped.
stop_unused_uses() {
  local names=() name active="" cfg_log
  while IFS= read -r name; do
    [[ -n "$name" ]] && names+=("$name")
  done <<EOF_USES
$PLAN_USES
EOF_USES
  [[ ${#names[@]} -gt 0 ]] || return 0
  cfg_log="$(ev_log config)"
  active="$(docker compose config --services 2> "$cfg_log")" \
    || ev_fail compose_failed stop "docker compose config --services failed" "$cfg_log"
  for name in "${names[@]}"; do
    if ! printf '%s\n' "$active" | grep -qx -- "$name"; then
      run_step stop "$name" docker compose stop "$name" \
        || { EV_TARGET="$name"; ev_fail compose_failed stop "docker compose stop failed for: $name" "$EV_LAST_LOG"; }
    fi
  done
}

cmd_disable() {
  local sid="${1:-}" purge=0 line
  [[ -n "$sid" ]] || usage_error "disable needs a short id"
  shift
  case "${1:-}" in
    "") ;;
    --purge) purge=1; shift ;;
    *) usage_error "disable: unknown option $1" ;;
  esac
  [[ $# -eq 0 ]] || usage_error "disable: too many arguments"
  addon_lock
  cli_checked flags plan-disable "$sid" --flags "$(env_flags_json)"
  read_plan "$CLI_OUT"
  run_step flags "" apply_flags \
    || ev_fail command_failed flags "writing the flags or syncing COMPOSE_PROFILES failed" "$EV_LAST_LOG"
  local services=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && services+=("$line")
  done <<EOF_SERVICES
$PLAN_SERVICES
EOF_SERVICES
  if [[ ${#services[@]} -gt 0 ]]; then
    run_step stop "" docker compose stop "${services[@]}" \
      || ev_fail compose_failed stop "docker compose stop failed for: ${services[*]}" "$EV_LAST_LOG"
  fi
  stop_unused_uses
  reload_step
  [[ "$purge" == 1 ]] && remove_data "$sid"
  ev_done "$sid" disable
}

# data_env_json SID: sets DATA_ENV_JSON to {"NAME":"VALUE",...} for the env
# names `data-envs` gives (those data.paths declare, and nothing else from
# .env), each from the caller's exported environment, then .env, with a
# leading ~ expanded to $HOME. Empty values are left out, as compose's
# ${NAME:-default} ignores them. Only backslash and quote are escaped: a
# control character makes the JSON invalid, and plan-remove refuses it.
DATA_ENV_JSON=""
data_env_json() {
  local name value out=""
  cli_checked "" data-envs "$1"
  while IFS= read -r name; do
    [[ "$name" =~ ^[A-Z][A-Z0-9_]*$ ]] || continue
    # The exported environment only: addon.sh's own variables don't count.
    value="$(printenv "$name" || true)"
    [[ -n "$value" ]] || value="$(env_get "$name")"
    [[ -n "$value" ]] || continue
    # Compose expands a leading ~ to the home directory.
    # shellcheck disable=SC2088 # a literal ~ in the value
    if [[ "$value" == "~" ]]; then
      value="$HOME"
    elif [[ "$value" == "~/"* ]]; then
      value="${HOME}/${value#\~/}"
    fi
    value="${value//\\/\\\\}"
    value="${value//\"/\\\"}"
    out="${out:+${out},}\"${name}\":\"${value}\""
  done <<EOF_NAMES
$CLI_OUT
EOF_NAMES
  DATA_ENV_JSON="{${out}}"
}

# ev_kept PATH REASON: the delete line for a data path that stays.
ev_kept() {
  if [[ "$EV_JSON" == 1 ]]; then
    printf '{"phase":"setup","step":"delete","status":"done","kept":%s,"reason":%s}\n' \
      "$(json_str "$1")" "$(json_str "$2")" >&3
  else
    printf 'kept %s: %s\n' "$1" "$2" >&4
  fi
}

# delete_path SID PATH: `addon_cli delete-path`. On Linux a service that runs
# as its own user (Twenty's Postgres) leaves files the caller can't delete.
# delete-path answers those with FOREIGN_FILES, only for a real directory it
# has agreed to delete; a root container with nothing else mounted empties the
# directory, and delete-path runs again. find doesn't follow symlinks.
FOREIGN_FILES=5
delete_path() {
  local sid="$1" path="$2" rc=0
  addon_cli delete-path "$path" --repo "$ROOT" --sid "$sid" < /dev/null || rc=$?
  [[ "$rc" == "$FOREIGN_FILES" ]] || return "$rc"
  printf 'emptying %s in a container as root\n' "$path"
  docker run --rm --user 0:0 --network none --mount "type=bind,source=${path},target=/data" \
    --entrypoint find "$(stack_hermes_image)" /data -mindepth 1 -delete || return 1
  addon_cli delete-path "$path" --repo "$ROOT" --sid "$sid" < /dev/null
}

# remove_data SID: remove --delete-data's work, under the caller's lock. Paths
# go from plan-remove to delete-path one per line: plan-remove refuses a path
# with a control character.
remove_data() {
  local sid="$1" line services=() volumes=() schemas=() paths=() project vol schema path msg started=0 reload=0
  data_env_json "$sid"
  cli_checked "" plan-remove "$sid" --env "$DATA_ENV_JSON" --flags "$(env_flags_json)" --repo "$ROOT"
  while IFS= read -r line; do
    case "$line" in
      "service "*) services+=("${line#service }") ;;
      "volume "*) volumes+=("${line#volume }") ;;
      "schema "*) schemas+=("${line#schema }") ;;
      "delete "*) paths+=("${line#delete }") ;;
      reload) reload=1 ;;
      "kept "*) line="${line#kept }"; ev_kept "${line#*$'\t'}" "${line%%$'\t'*}" ;;
    esac
  done <<EOF_PLAN
$CLI_OUT
EOF_PLAN
  # A stopped container still holds its volumes and bind mounts.
  if [[ ${#services[@]} -gt 0 ]]; then
    run_step delete "" docker compose rm -f -s "${services[@]}" \
      || ev_fail compose_failed delete "docker compose rm failed for: ${services[*]}" "$EV_LAST_LOG"
  fi
  project="$(compose_project)"
  for vol in ${volumes[@]+"${volumes[@]}"}; do
    if docker volume inspect "${project}_${vol}" > /dev/null 2>&1; then
      run_step delete "$vol" docker volume rm "${project}_${vol}" \
        || { EV_TARGET="$vol"; ev_fail compose_failed delete "docker volume rm ${project}_${vol} failed" "$EV_LAST_LOG"; }
    fi
  done
  # Schemas in the shared Postgres. postgres-db is named explicitly, which
  # starts it even when no active profile includes it; it is stopped again
  # only when this call started it.
  if [[ ${#schemas[@]} -gt 0 ]]; then
    if [[ -z "$(docker ps -q --filter "label=com.docker.compose.project=${project}" \
      --filter label=com.docker.compose.service=postgres-db --filter status=running 2> /dev/null)" ]]; then
      run_step delete postgres-db docker compose up -d --wait postgres-db \
        || { EV_TARGET=postgres-db; ev_fail compose_failed delete "starting postgres-db to drop ${schemas[*]} failed" "$EV_LAST_LOG"; }
      started=1
    fi
    for schema in "${schemas[@]}"; do
      run_step delete "$schema" "${ROOT}/scripts/db.sh" service-remove "$schema" --yes \
        || { EV_TARGET="$schema"; ev_fail command_failed delete "dropping schema ${schema} failed" "$EV_LAST_LOG"; }
    done
    if [[ "$started" == 1 ]]; then
      run_step delete postgres-db docker compose stop postgres-db \
        || { EV_TARGET=postgres-db; ev_fail compose_failed delete "docker compose stop postgres-db failed" "$EV_LAST_LOG"; }
    fi
  fi
  for path in ${paths[@]+"${paths[@]}"}; do
    if ! run_step delete "$path" delete_path "$sid" "$path"; then
      msg=""
      [[ -n "$EV_LAST_LOG" ]] && msg="$(sed -n 's/^error: //p' "$EV_LAST_LOG" | tail -n 1)"
      EV_TARGET="$path"
      ev_fail command_failed delete "deleting ${path} failed${msg:+: ${msg}}" "$EV_LAST_LOG"
    fi
  done
  # An endpoint instance registers while the add-on is off, so its removal
  # needs a reload; the one disable ran came before the delete.
  [[ "$reload" == 0 ]] || reload_step
}

cmd_remove() {
  local sid="${1:-}" delete=0
  [[ -n "$sid" ]] || usage_error "remove needs a short id"
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --delete-data) delete=1; shift ;;
      *) usage_error "remove: unknown option $1" ;;
    esac
  done
  [[ "$delete" == 1 ]] || usage_error "remove needs --delete-data"
  addon_lock
  remove_data "$sid"
  ev_done "$sid" remove
}

# instance_args CMD ARGS...: the slug from `--instance SLUG` in INSTANCE_SLUG,
# and INSTANCE_FORCE=1 for --force, which only connect takes.
INSTANCE_SLUG=""
INSTANCE_FORCE=0
INSTANCE_ENDPOINT=""
INSTANCE_ENDPOINT_SET=0
instance_args() {
  local cmd="$1"
  shift
  INSTANCE_SLUG=""
  INSTANCE_FORCE=0
  INSTANCE_ENDPOINT=""
  INSTANCE_ENDPOINT_SET=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --instance) [[ $# -ge 2 && -n "$2" ]] || usage_error "--instance needs a slug"; INSTANCE_SLUG="$2"; shift 2 ;;
      --force) [[ "$cmd" == connect ]] || usage_error "${cmd}: unknown option $1"; INSTANCE_FORCE=1; shift ;;
      --endpoint)
        [[ "$cmd" == connect ]] || usage_error "${cmd}: unknown option $1"
        [[ $# -ge 2 && -n "$2" ]] || usage_error "--endpoint needs a URL"
        INSTANCE_ENDPOINT="$2"; INSTANCE_ENDPOINT_SET=1; shift 2 ;;
      *) usage_error "${cmd}: unknown option $1" ;;
    esac
  done
  [[ -n "$INSTANCE_SLUG" ]] || usage_error "${cmd} needs --instance <slug>"
}

# require_new_slug SID SLUG [--slug-only]: refuse an existing instance SLUG
# with exists unless --force (INSTANCE_FORCE), and set replace_args to
# (--replace) when it exists. Without --slug-only, check-instance also checks
# the staged values.
replace_args=()
require_new_slug() {
  local sid="$1" slug="$2"
  shift 2
  replace_args=()
  CLI_IN="$STAGED" cli_checked "" check-instance "$sid" "$slug" "$@"
  [[ "$CLI_OUT" != new ]] || return 0
  if [[ "$INSTANCE_FORCE" != 1 ]]; then
    EV_EXIT=2
    ev_fail exists "" "${sid} already has an instance ${slug}" ""
  fi
  replace_args=(--replace)
}

# connect_endpoint SID SLUG: connect --endpoint, after the lock and the staging.
# No check step: the add-on's connect hook belongs to its own connect.
connect_endpoint() {
  local sid="$1" slug="$2" replace=0
  require_new_slug "$sid" "$slug" --slug-only
  CLI_IN="$STAGED" cli_step register connect-endpoint "$sid" "$slug" --endpoint "$INSTANCE_ENDPOINT" \
    ${replace_args[@]+"${replace_args[@]}"}
  [[ "$CLI_OUT" != replaced ]] || replace=1
  reload_step
  EV_REPLACED="$replace" ev_done "$sid" connect
}

# connect_prompt SID SLUG: connect's part before the lock in a terminal: the
# slug check, enable when the add-on is off (it takes the same lock), then the
# questions, the write question too for an add-on with a connect hook.
connect_prompt() {
  local sid="$1"
  require_new_slug "$sid" "$2" --slug-only
  connect_info "$sid"
  if ! truthy "$(env_get "$CONNECT_FLAG")"; then
    printf '%s is off. Turning it on.\n' "$CONNECT_TITLE" >&2
    "$BASH" "${ROOT}/scripts/addon.sh" enable "$sid" || exit $?
  fi
  connect_answers "$sid"
  # A hook shows no counts and may store a credential, so its question comes
  # before it runs, and before the lock.
  [[ "$CONNECT_HOOK" != 1 ]] || connect_level
}

# stage_answers SID: the staged values from the answers.
stage_answers() {
  stage_file
  # printf is a builtin, so the answers reach no argv.
  printf '%s' "$PROMPT_LINES" > "$STAGED"
  PROMPT_LINES=""
  CLI_IN="$STAGED" cli_checked "" prompt-values "$1"
  printf '%s\n' "$CLI_OUT" > "$STAGED"
  CLI_OUT=""
}

# connect_level: the write question, its answer (read or write) in
# CONNECT_LEVEL, left empty when there is no level to choose. With only a
# read-only key it isn't asked; with only a read-write key, declining ends the
# run with nothing stored.
CONNECT_LEVEL=""
connect_level() {
  CONNECT_LEVEL=""
  [[ "$CONNECT_ASK" == 1 ]] || return 0
  if [[ "$GIVEN_RO" == 1 && "$GIVEN_RW" == 0 ]]; then
    CONNECT_LEVEL="read"
  elif ask_access; then
    CONNECT_LEVEL="write"
  elif [[ "$GIVEN_RO" == 0 && "$GIVEN_RW" == 1 ]]; then
    printf 'Read access needs a read-only key. Nothing was stored.\n' >&2
    exit 0
  else
    CONNECT_LEVEL="read"
  fi
}

# stage_level SID: puts CONNECT_LEVEL in the staged values.
stage_level() {
  [[ -n "$CONNECT_LEVEL" ]] || return 0
  CLI_IN="$STAGED" cli_checked "" staged-access "$1" "$CONNECT_LEVEL"
  printf '%s\n' "$CLI_OUT" > "$STAGED"
  CLI_OUT=""
}

cmd_connect() {
  local sid="${1:-}" slug prompted=0 state=connected
  [[ -n "$sid" ]] || usage_error "connect needs a short id"
  shift
  instance_args connect "$@"
  slug="$INSTANCE_SLUG"
  # For the rest of the run: a trace would print the answers, or the check's
  # request with its keys.
  set +x
  if [[ -t 0 && "$EV_JSON" != 1 && "$INSTANCE_ENDPOINT_SET" != 1 ]]; then
    prompted=1
    connect_prompt "$sid" "$slug"
  fi
  addon_lock
  if [[ "$prompted" == 1 ]]; then stage_answers "$sid"; else stage_stdin; fi
  EV_REDACT="$STAGED"
  EV_REDACT_SID="$sid"
  if [[ "$INSTANCE_ENDPOINT_SET" == 1 ]]; then
    connect_endpoint "$sid" "$slug"
    return 0
  fi
  [[ "$prompted" != 1 || "$CONNECT_HOOK" != 1 ]] || stage_level "$sid"
  require_new_slug "$sid" "$slug"
  HOOK_STDIN="$STAGED"
  HOOK_REDACT="$STAGED"
  run_hook check "$sid" connect --slug "$slug" ${replace_args[@]+"${replace_args[@]}"}
  HOOK_STDIN=/dev/null
  HOOK_REDACT=""
  run_check "$sid" "$slug"
  if [[ "$prompted" == 1 ]]; then
    if [[ "$CHECK_APPLIES" == 1 && "$CHECK_DONE" == 0 ]]; then
      echo "Not checked: the add-on's service is off." >&2
    else
      echo "Connected." >&2
    fi
    if [[ "$CONNECT_HOOK" != 1 ]]; then
      connect_level
      stage_level "$sid"
    fi
  fi
  CLI_IN="$STAGED" cli_step register configure "$sid" --instance "$slug" ${replace_args[@]+"${replace_args[@]}"}
  reload_step
  # An add-on has a connect hook or a check, never both.
  EV_ACCOUNT="$HOOK_ACCOUNT" EV_MESSAGE="$HOOK_MESSAGE" EV_RESULT="${HOOK_RESULT:-$CHECK_RESULT}" \
    EV_INCLUDES="$CHECK_INCLUDES" EV_CHECKED="$(check_skipped)" \
    EV_REPLACED="${#replace_args[@]}" ev_done "$sid" connect "$HOOK_MCP"
  if [[ "$prompted" == 1 ]]; then
    [[ -z "$CONNECT_SKIPPED" ]] \
      || printf "Other settings weren't asked for: %s. See %s.\n" "$CONNECT_SKIPPED" "$CONNECT_DOCS" >&2
    # Last, below the bootstrap's log, which has pushed "Connected." out of sight.
    [[ "$CHECK_APPLIES" != 1 || "$CHECK_DONE" == 1 ]] || state="stored but not checked"
    printf '%s %s is %s%s.\n' "$sid" "$slug" "$state" "${CONNECT_LEVEL:+ with ${CONNECT_LEVEL} access}" >&2
  fi
}

# check_skipped: ev_done's EV_CHECKED, 0 when there was a check and it didn't run.
check_skipped() {
  [[ "$CHECK_APPLIES" == 1 && "$CHECK_DONE" == 0 ]] && echo 0
  return 0
}

# cmd_check: connect's check alone, on the values on stdin, or on the stored
# instance when stdin is empty. It takes no lock and stores nothing.
cmd_check() {
  local sid="${1:-}" slug stored=""
  [[ -n "$sid" ]] || usage_error "check needs a short id"
  shift
  instance_args check "$@"
  slug="$INSTANCE_SLUG"
  # The check's request holds the keys: a trace would print them.
  set +x
  mkdir -p "${DATA_ROOT}/addons"
  # A terminal has no values to wait for.
  if [[ -t 0 ]]; then
    stored=--stored
  else
    stage_stdin "check.$$"
    grep -q '[^[:space:]]' "$STAGED" || stored=--stored
  fi
  if [[ -n "$stored" ]]; then
    cli_checked "" check-instance "$sid" "$slug" --slug-only
    if [[ "$CLI_OUT" == new ]]; then
      EV_EXIT=2
      ev_fail not_found "" "${sid} has no instance ${slug}" ""
    fi
  else
    EV_REDACT="$STAGED"
    EV_REDACT_SID="$sid"
  fi
  run_check "$sid" "$slug" "$stored"
  [[ "$CHECK_APPLIES" == 1 ]] || ev_fail bad_input "" "${sid} has no connection check" ""
  if [[ "$EV_JSON" != 1 ]]; then
    if [[ "$CHECK_DONE" == 1 ]]; then echo "Connected." >&2; else echo "Not checked: the add-on's service is off." >&2; fi
  fi
  EV_RESULT="$CHECK_RESULT" EV_INCLUDES="$CHECK_INCLUDES" EV_CHECKED="$(check_skipped)" ev_done "$sid" check
}

# cmd_access: under the lock from before the check until the reload ends.
cmd_access() {
  local sid="${1:-}" slug="" level="" kind values
  [[ -n "$sid" ]] || usage_error "access needs a short id"
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --instance) [[ $# -ge 2 && -n "$2" ]] || usage_error "--instance needs a slug"; slug="$2"; shift 2 ;;
      read | write) [[ -z "$level" ]] || usage_error "access takes one level"; level="$1"; shift ;;
      *) usage_error "access: unknown option $1" ;;
    esac
  done
  [[ -n "$slug" && -n "$level" ]] || usage_error "access needs --instance <slug> and read or write"
  # The check's request holds the keys: a trace would print them.
  set +x
  addon_lock
  cli_checked "" check-instance "$sid" "$slug" --slug-only --kind
  kind="$CLI_OUT"
  if [[ "$kind" == new ]]; then
    EV_EXIT=2
    ev_fail not_found "" "${sid} has no instance ${slug}" ""
  fi
  # Every refusal comes from here, before the server is contacted.
  cli_checked "" access-values "$sid" "$slug" "$level"
  values="$(ev_log values)"
  printf '%s\n' "$CLI_OUT" > "$values"
  if [[ "$level" == write ]]; then
    # An endpoint instance has no check.
    [[ "$kind" == endpoint ]] || run_check "$sid" "$slug" --stored
    if [[ "$EV_JSON" != 1 && "$CHECK_APPLIES" == 1 ]]; then
      if [[ "$CHECK_DONE" == 1 ]]; then echo "Connected." >&2; else echo "Not checked: the add-on's service is off." >&2; fi
    fi
    if [[ -t 0 && "$EV_JSON" != 1 ]] && ! ask_access; then
      echo "Access is unchanged." >&2
      return 0
    fi
  fi
  CLI_IN="$values" cli_step register configure "$sid" --instance "$slug"
  reload_step "${level} access is stored but Hermes still has the old tools; run the command again"
  [[ "$EV_JSON" == 1 ]] || printf '%s %s now has %s access.\n' "$sid" "$slug" "$level" >&2
  EV_RESULT="$CHECK_RESULT" EV_INCLUDES="$CHECK_INCLUDES" EV_CHECKED="$(check_skipped)" ev_done "$sid" access
}

cmd_disconnect() {
  local sid="${1:-}" slug
  [[ -n "$sid" ]] || usage_error "disconnect needs a short id"
  shift
  instance_args disconnect "$@"
  slug="$INSTANCE_SLUG"
  addon_lock
  cli_checked "" check-instance "$sid" "$slug" --slug-only --kind
  if [[ "$CLI_OUT" == new ]]; then
    EV_EXIT=2
    ev_fail not_found "" "${sid} has no instance ${slug}" ""
  fi
  # An endpoint instance never ran the add-on's connect hook, so its
  # disconnect hook has nothing to undo.
  if [[ "$CLI_OUT" != endpoint ]]; then
    run_hook check "$sid" disconnect --slug "$slug"
  fi
  cli_step register remove-instance "$sid" "$slug"
  reload_step
  EV_MESSAGE="$HOOK_MESSAGE" ev_done "$sid" disconnect
}

cmd_run() {
  local sid="${1:-}" command="${2:-}" plan rc=0 line
  [[ -n "$sid" && -n "$command" ]] || usage_error "run needs a short id and a command"
  shift 2
  local planargs=(plan-run "$sid" "$command")
  case "${1:-}" in
    "") ;;
    --instance) [[ $# -eq 2 ]] || usage_error "--instance needs one slug"; planargs+=(--instance "$2"); shift 2 ;;
    *) usage_error "run: unknown option $1" ;;
  esac
  [[ $# -eq 0 ]] || usage_error "run: too many arguments"
  plan="$(addon_cli "${planargs[@]}" < /dev/null)" || rc=$?
  [[ "$rc" == 0 ]] || exit "$rc"
  local argv=()
  while IFS= read -r line; do
    argv+=("$line")
  done <<EOF_ARGV
$plan
EOF_ARGV
  build_images "${argv[0]}" || exit 4
  docker compose run --rm --no-deps -T "${argv[@]}" || exit 4
}

# cmd_instances <short-id> --json: one JSON object per instance on stdout, with
# the MCP URL as a client on this host reaches it (compose services become
# 127.0.0.1 on their published port, from `docker compose config`), and whether
# each level's key exists. Never a key. Takes no lock.
cmd_instances() {
  local sid="${1:-}" config=""
  [[ -n "$sid" ]] || usage_error "instances needs a short id"
  shift
  [[ "${1:-}" == --json && $# -eq 1 ]] || usage_error "instances takes --json only"
  if ! config="$(docker compose --profile '*' config --format json 2> /dev/null)"; then
    config=""
    printf 'warning: docker compose config failed; instance URLs on compose services are null\n' >&2
  fi
  printf '%s' "$config" | addon_cli instances "$sid" --flags "$(env_flags_json)"
}

# cmd_secret <short-id> --instance <slug> --level ro|rw: prints one key, no
# newline, for an add-on with a share block. It takes no lock and does not
# touch the event or log files, so the value goes only to stdout; every refusal
# is exit 2 with the reason on stderr.
cmd_secret() {
  local sid="${1:-}" slug="" level=""
  [[ -n "$sid" ]] || usage_error "secret needs a short id"
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --instance) [[ $# -ge 2 && -n "$2" ]] || usage_error "--instance needs a slug"; slug="$2"; shift 2 ;;
      --level) [[ $# -ge 2 && -n "$2" ]] || usage_error "--level needs ro or rw"; level="$2"; shift 2 ;;
      *) usage_error "secret: unknown option $1" ;;
    esac
  done
  [[ -n "$slug" && -n "$level" ]] || usage_error "secret needs --instance and --level"
  addon_cli secret "$sid" "$slug" "$level" < /dev/null
}

trap on_exit EXIT

sub="${1:-}"
[[ -n "$sub" ]] || usage_error "no command given"
shift
# --json may come anywhere among the options of the commands that take it.
json=0
args=()
case "$sub" in
  enable | disable | connect | check | access | disconnect | remove)
    for a in "$@"; do
      if [[ "$a" == --json ]]; then json=1; else args+=("$a"); fi
    done
    set -- ${args[@]+"${args[@]}"}
    ;;
esac
# list and run change nothing and keep the shell's default signal handling.
case "$sub" in
  configure | enable | disable | connect | check | access | disconnect | remove) ev_init "$json" ;;
esac
# An invalid data root is the stack's configuration, not the call's input:
# command_failed, keeping the exit 1 it always had.
if ! msg="$(validate_data_root_path "$DATA_ROOT" 2>&1)"; then
  case "$sub" in
    configure | enable | disable | connect | check | access | disconnect | remove) EV_EXIT=1; ev_fail command_failed "" "$msg" "" ;;
    *) printf '%s\n' "$msg" >&2; exit 1 ;;
  esac
fi
case "$sub" in
  list) cmd_list "$@" ;;
  configure) cmd_configure "$@" ;;
  enable) cmd_enable "$@" ;;
  disable) cmd_disable "$@" ;;
  connect) cmd_connect "$@" ;;
  check) cmd_check "$@" ;;
  access) cmd_access "$@" ;;
  disconnect) cmd_disconnect "$@" ;;
  remove) cmd_remove "$@" ;;
  run) cmd_run "$@" ;;
  instances) cmd_instances "$@" ;;
  secret) cmd_secret "$@" ;;
  -h | --help | help) usage ;;
  *) printf 'error: unknown command %s\n' "$sub" >&2; exit 2 ;;
esac
