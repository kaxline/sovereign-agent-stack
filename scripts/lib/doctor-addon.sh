# The generic add-on checks of doctor.sh, read from addons/<short-id>/addon.json.
# doctor.sh sources this after doctor-kit.sh and defines doctor_py before it
# calls anything here; test-doctor-addon.sh stubs doctor_py.
# shellcheck shell=bash

# doctor_addon_basics SHORT_ID NOTE: the flag, profile and service lines of an
# add-on. check_flag_profile and check_flag_set for builtin.flag and
# builtin.profile (NOTE says what Hermes misses when the flag is off), then,
# when docker answers, one line per compose service of the manifest.
# builtin.flag and builtin.profile are read with jl_get, so the flag and
# profile lines work without python3, and must have the form sync-profiles.sh's
# addon_rows accepts. With the flag off and the profile not in
# COMPOSE_PROFILES, the add-on is off and nothing is printed.
# The forms of builtin.flag and builtin.profile that addon_rows accepts. In
# variables because bash 3.2 parses some unquoted regexes in [[ =~ ]]
# differently.
DOCTOR_FLAG_RE='^[A-Z0-9_]+$'
DOCTOR_PROFILE_RE='^[a-z0-9-]+$'

doctor_addon_basics() {
  local id="$1" note="$2" builtin flag profile svc services
  builtin="$(jl_get "${ROOT}/addons/${id}/addon.json" builtin)"
  flag="$(jl_line_get "$builtin" flag)"
  profile="$(jl_line_get "$builtin" profile)"
  [[ "$flag" =~ $DOCTOR_FLAG_RE ]] || flag=""
  [[ "$profile" =~ $DOCTOR_PROFILE_RE ]] || profile=""
  if [[ -z "$flag" || -z "$profile" ]]; then
    warn "can't read ${id}'s flag and profile from addons/${id}/addon.json"
    return 0
  fi
  if ! env_true "$flag" && ! has_profile "$profile"; then
    return 0
  fi
  check_flag_profile "$flag" "$profile"
  check_flag_set "$flag" "$profile" "$note"
  docker info >/dev/null 2>&1 || return 0
  if ! services="$(doctor_py "${ROOT}/scripts/lib/addon_manifest.py" services "${ROOT}/addons" "$id" < /dev/null 2>/dev/null)"; then
    warn "can't list ${id}'s services without python3 or the Hermes image"
    return 0
  fi
  # A manifest may name no services.
  [[ -n "$services" ]] || return 0
  while IFS= read -r svc; do
    if svc_running "$svc"; then
      ok "${svc} container is running"
    else
      warn "${svc} not running — make up with ${profile} in COMPOSE_PROFILES"
    fi
  done <<< "$services"
}
