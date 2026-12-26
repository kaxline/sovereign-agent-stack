# Helpers shared by scripts/doctor.sh and its sections (scripts/lib/doctor-*.sh).
# doctor.sh sources this from the repo root with ROOT set; the section tests
# source it too, so a section runs against the same ok/bad/warn and DATA_ROOT
# it gets in doctor.
# shellcheck shell=bash

# shellcheck source=lib/env.sh
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
# shellcheck source=lib/data-root.sh
source "$(dirname "${BASH_SOURCE[0]}")/data-root.sh"
# jl_get reads instance files and manifests without python3.
# shellcheck source=lib/json-lines.sh
source "$(dirname "${BASH_SOURCE[0]}")/json-lines.sh"
# shellcheck source=lib/python.sh
source "$(dirname "${BASH_SOURCE[0]}")/python.sh"

# The user data root as written, and as an absolute path. ASSISTANT_DATA_ROOT
# from the environment wins over .env, as in compose, addon.sh and vault.sh.
DATA_ROOT_RAW="${ASSISTANT_DATA_ROOT:-$(env_get ASSISTANT_DATA_ROOT ./data)}"
# shellcheck disable=SC2034  # read by doctor.sh and the sections
DATA_ROOT="$(expand_user_path "$DATA_ROOT_RAW")"

PASS="${PASS:-0}"
FAIL="${FAIL:-0}"
WARN="${WARN:-0}"

ok() { printf '  OK  %s\n' "$1"; PASS=$((PASS + 1)); }
bad() { printf ' FAIL %s\n' "$1"; FAIL=$((FAIL + 1)); }
warn() { printf ' WARN %s\n' "$1"; WARN=$((WARN + 1)); }

# has_profile NAME: has_compose_profile under the name doctor.sh and the
# sections use.
has_profile() { has_compose_profile "$1"; }

# check_service_health SERVICE [NOTE]: one doctor line for SERVICE's health
# (service_health in env.sh).
# NOTE, when given, explains a "starting" state in parentheses.
check_service_health() {
  local state
  state="$(service_health "$1")"
  case "$state" in
    healthy) ok "${1} is healthy" ;;
    starting) warn "${1} is starting${2:+ ($2)}" ;;
    "") warn "${1} not running — make up" ;;
    *) bad "${1} is ${state} — docker compose logs ${1}" ;;
  esac
}

# check_flag_profile FLAG PROFILE [OKTEXT]: whether COMPOSE_PROFILES matches
# an add-on's .env flag. One OK line when PROFILE is on (OKTEXT replaces the
# default text), one FAIL line when FLAG is on and PROFILE is not, and nothing
# when both are off. FLAG and PROFILE are a row of sync-profiles.sh --table;
# test-doctor-kit.sh checks every call against it.
check_flag_profile() {
  if has_profile "$2"; then
    ok "${3:-COMPOSE_PROFILES includes $2}"
  elif env_true "$1"; then
    bad "${1}=1 but '${2}' not in COMPOSE_PROFILES — run make ensure-local"
  fi
}

# check_flag_set FLAG PROFILE NOTE: the other half of check_flag_profile. One
# OK line when FLAG is on, else a WARN that PROFILE is on without it, ending
# in NOTE (what Hermes misses).
check_flag_set() {
  if env_true "$1"; then
    ok "${1}=1"
  else
    warn "${2} profile on but ${1} is not 1 — ${3}"
  fi
}

# hermes_profile_config LABEL: the config.yaml of Hermes profile LABEL
# (default, api-server, browser), relative to the repo root.
hermes_profile_config() {
  if [[ "$1" == default ]]; then
    printf '%s\n' data/hermes/config.yaml
  else
    printf '%s\n' "data/hermes/profiles/${1}/config.yaml"
  fi
}

# check_profile_registers LABEL PATTERN WHAT [MISSING]: whether Hermes profile
# LABEL's config.yaml matches the extended regex PATTERN. An OK line naming
# WHAT when it does; when it doesn't and MISSING is given, a WARN that the
# profile has no MISSING entry. Nothing when the profile has no config.yaml.
check_profile_registers() {
  local cfg
  cfg="$(hermes_profile_config "$1")"
  [[ -f "$cfg" ]] || return 0
  if grep -qE -- "$2" "$cfg"; then
    ok "Hermes ${1} profile registers ${3}"
  elif [[ -n "${4:-}" ]]; then
    warn "Hermes ${1} profile has no ${4} entry — run make hermes-reload"
  fi
}

# check_api_server_clean PATTERN MSG: a FAIL line with MSG when the api-server
# profile's config.yaml matches the extended regex PATTERN, for MCP servers
# unattended sessions must not have.
check_api_server_clean() {
  if grep -qsE -- "$1" "$(hermes_profile_config api-server)"; then
    bad "$2"
  fi
}

# check_api_server_lacks_key NAME VALUE MSG: a FAIL line with MSG when the
# api-server profile's .env has the line NAME=VALUE, for read/write keys
# unattended sessions must not hold. VALUE reaches awk through the
# environment, not argv, so ps never shows the key.
check_api_server_lacks_key() {
  local envfile=data/hermes/profiles/api-server/.env
  [[ -n "$2" && -f "$envfile" ]] || return 0
  if ENV_LINE="${1}=${2}" awk '$0 == ENVIRON["ENV_LINE"] { f = 1 } END { exit !f }' "$envfile"; then
    bad "$3"
  fi
}

# instance_is_shared FILE: whether an instance file is another stack's,
# connected by endpoint (is_endpoint in addonspec/instances.py).
instance_is_shared() { [[ "$(jl_get --json "$1" endpoint)" == '"'* ]]; }

# has_shared_instances ID: whether add-on ID stores a shared instance. Hermes
# registers those whether or not the add-on is enabled.
has_shared_instances() {
  local f
  for f in "${DATA_ROOT}/addons/${1}/instances"/*.json; do
    if [[ -f "$f" ]] && instance_is_shared "$f"; then return 0; fi
  done
  return 1
}

# load_instance_plans: the instances-plan lines (addon_manifest.py) of each
# Hermes profile, into INSTANCE_PLANS as "<profile>|<line>", worked out once.
# They are what the bootstrap registers from, with .env's add-on flags. Fails,
# with one WARN per run, when no Python can run them.
INSTANCE_PLANS=""
INSTANCE_PLANS_STATE=""
load_instance_plans() {
  local label plan flag vars=() opts=()
  if [[ -z "$INSTANCE_PLANS_STATE" ]]; then
    INSTANCE_PLANS_STATE=ok
    for flag in TWENTY_MCP_ENABLED TWENTY_LOCAL_ENABLED VIKUNJA_MCP_ENABLED VIKUNJA_LOCAL_ENABLED ACTUAL_MCP_ENABLED; do
      vars+=("${flag}=$(env_get "$flag" 0)")
      opts+=(--env "$flag")
    done
    for label in default api-server browser; do
      if ! plan="$(export "${vars[@]}"; FAST_PYTHON_MODE="${DOCTOR_PY:-}" fast_python --mount "$DATA_ROOT" "${opts[@]}" \
        -I "${ROOT}/scripts/lib/addon_manifest.py" instances-plan "${ROOT}/addons" "${DATA_ROOT}/addons" "$label" \
        < /dev/null 2>/dev/null)"; then
        INSTANCE_PLANS_STATE=failed
        warn "can't work out which add-on instances Hermes should register (needs python3 or the Hermes image)"
        break
      fi
      INSTANCE_PLANS="${INSTANCE_PLANS}$(printf '%s\n' "$plan" | sed "s/^/${label}|/")"$'\n'
    done
  fi
  [[ "$INSTANCE_PLANS_STATE" == ok ]]
}

# check_instance_registered NAME [MODE]: each Hermes profile's config.yaml
# against the plan for server NAME (crm-main): a WARN where an entry is missing
# or left over, a FAIL with the plan's reason when the default profile gets no
# entry because of a fault in the stored instance, and an OK line per entry.
# MODE missing-only leaves out the OK and FAIL lines, no-ok the OK lines, for a
# caller that reports those itself.
check_instance_registered() {
  local name="$1" mode="${2:-}" label cfg line on reason has
  load_instance_plans || return 0
  for label in default api-server browser; do
    line="$(printf '%s' "$INSTANCE_PLANS" | grep -F -- "${label}|${name}|" | head -1 || true)"
    [[ "$line" == "${label}|${name}|"* ]] || continue
    on="$(printf '%s' "$line" | cut -d'|' -f4)"
    reason="$(printf '%s' "$line" | cut -d'|' -f11)"
    cfg="$(hermes_profile_config "$label")"
    has=0
    if grep -qsE -- "^  ${name}:" "$cfg"; then has=1; fi
    if [[ "$on" == 1 ]]; then
      if [[ "$has" == 1 ]]; then
        [[ -n "$mode" ]] || ok "Hermes ${label} profile registers ${name}"
      elif [[ -f "$cfg" ]]; then
        warn "Hermes ${label} profile has no ${name} entry — run make hermes-reload"
      fi
      continue
    fi
    if [[ "$has" == 1 ]]; then
      warn "Hermes ${label} profile still registers ${name} (${reason}) — run make hermes-reload"
    fi
    case "$reason" in
      profile\ * | flag\ * | gate\ *\ is\ set\ *) ;;
      *)
        if [[ "$label" == default && "$mode" != missing-only ]]; then
          bad "${name}: ${reason} — Hermes gets no entry for it"
        fi
        ;;
    esac
  done
}

# check_shared_instances ID PREFIX RW_SECRET [MODE]: add-on ID's shared
# instances, whatever its flag: what each is, its entry in every profile
# (check_instance_registered with MODE), and that api-server doesn't hold its
# read/write credential, secrets/<slug>.RW_SECRET. PREFIX is the server
# name's (crm-). None of them is probed: the endpoint is another stack's.
check_shared_instances() {
  local f slug name rw store="${DATA_ROOT}/addons/${1}"
  for f in "${store}/instances"/*.json; do
    if [[ ! -f "$f" ]] || ! instance_is_shared "$f"; then continue; fi
    slug="$(basename "$f" .json)"
    name="${2}${slug}"
    ok "${name}: shared instance at $(jl_get "$f" endpoint), access $(jl_get "$f" access)"
    check_instance_registered "$name" "${4:-}"
    if [[ -s "${store}/secrets/${slug}.${3}" ]]; then
      rw="$(cat "${store}/secrets/${slug}.${3}")"
      check_api_server_lacks_key "$(printf '%s' "$name" | tr '[:lower:]-' '[:upper:]_')_KEY" "$rw" \
        "api-server holds ${name}'s read/write key — run make hermes-reload (unattended sessions must stay read-only)"
      rw=""
    fi
  done
}
