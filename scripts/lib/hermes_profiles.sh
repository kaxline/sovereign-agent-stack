# shellcheck shell=sh
# Which folders under a Hermes home's profiles/ are profiles, for POSIX sh and
# bash. Source it; it defines functions only. scripts/lib/hermes_profiles.py
# has the same rule for Python and says why it is Hermes' own.
#
# hermes_profile_is_live DIR: whether DIR (HOME/profiles/NAME) is a live named
#   profile by Hermes' rule (hermes_constants.named_profile_is_live, Hermes
#   v1.0): NAME matches ^[a-z0-9][a-z0-9_-]{0,63}$ and is not "default", DIR
#   holds an identity file, and HOME/profiles/.deleted/NAME does not exist.
# hermes_each_live_profile HOME FN: runs FN NAME DIR for each live named
#   profile, by name. The default profile (HOME itself) is the caller's.
# hermes_each_profile_dir HOME FN: runs FN DIR for every folder under
#   HOME/profiles whose name does not start with a dot, profile or not. For
#   housekeeping on folders that are not profiles yet, such as the ownership
#   fix for bind-mount targets; everything else uses the live rule.
#
# The hermes and bootstrap containers mount this file at
# /bootstrap/hermes_profiles.sh. scripts/test-hermes-profiles.py checks it.

HERMES_PROFILE_MARKERS='config.yaml .env SOUL.md profile.yaml auth.json state.db'

hermes_profile_is_live() {
  _hpl_dir="${1%/}"
  _hpl_name="${_hpl_dir##*/}"
  [ -d "$_hpl_dir" ] || return 1
  [ "$_hpl_name" != default ] || return 1
  # Spelled out: a-z in a bracket can match capitals in some locales.
  case "$_hpl_name" in
    '' | [!abcdefghijklmnopqrstuvwxyz0123456789]* | *[!abcdefghijklmnopqrstuvwxyz0123456789_-]*) return 1 ;;
  esac
  [ "${#_hpl_name}" -le 64 ] || return 1
  [ ! -e "${_hpl_dir%/*}/.deleted/${_hpl_name}" ] || return 1
  for _hpl_m in $HERMES_PROFILE_MARKERS; do
    if [ -f "${_hpl_dir}/${_hpl_m}" ] || [ -L "${_hpl_dir}/${_hpl_m}" ]; then
      return 0
    fi
  done
  return 1
}

hermes_each_live_profile() {
  for _hel_dir in "$1"/profiles/*/; do
    _hel_dir="${_hel_dir%/}"
    hermes_profile_is_live "$_hel_dir" || continue
    "$2" "${_hel_dir##*/}" "$_hel_dir"
  done
}

hermes_each_profile_dir() {
  for _hed_dir in "$1"/profiles/*/; do
    [ -d "$_hed_dir" ] || continue
    "$2" "${_hed_dir%/}"
  done
}
