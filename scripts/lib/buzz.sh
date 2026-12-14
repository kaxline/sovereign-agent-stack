# Buzz checkout helpers. Source from repo-root scripts after ROOT is set and
# die is defined:  source "${ROOT}/scripts/lib/buzz.sh"
# shellcheck shell=bash

# shellcheck source=lib/data-root.sh
declare -F resolve_dir_path > /dev/null || source "$(dirname "${BASH_SOURCE[0]}")/data-root.sh"

# buzz_local_dir: BUZZ_LOCAL_DIR_PATH from .env, expanded and resolved. Calls
# die when it is unset or not an existing path.
buzz_local_dir() {
  local raw dir
  raw="$(env_get BUZZ_LOCAL_DIR_PATH)"
  [[ -n "$raw" ]] || die "BUZZ_LOCAL_DIR_PATH is unset — add it to .env (path to your Buzz checkout)"
  dir="$(resolve_dir_path "$raw")"
  [[ -d "$dir" ]] || die "BUZZ_LOCAL_DIR_PATH does not exist: ${dir}"
  printf '%s\n' "$dir"
}

# buzz_relay_port [URL]: the TCP port in URL (default: BUZZ_RELAY_URL from
# .env), or 3000 when it names none. Same rule as
# compose/hermes/s6/buzz-localhost-proxy/run, which runs in the hermes container
# without this file; change them together.
buzz_relay_port() {
  local url
  if [[ $# -gt 0 ]]; then url="$1"; else url="$(env_get BUZZ_RELAY_URL)"; fi
  if [[ "$url" =~ :([0-9]+)(/|$) ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
  else
    printf '3000\n'
  fi
}

# BUZZ_KEY_PLACEHOLDER is what sync-buzz-profile.sh seeds before
# agent-attach-buzz.sh writes a real key.
BUZZ_KEY_PLACEHOLDER="CHANGE_ME"

# buzz_key_state FILE: prints how FILE sets BUZZ_PRIVATE_KEY. "missing" when
# FILE or the line is absent, "placeholder" when the value (quotes stripped) is
# empty or CHANGE_ME, else "set".
buzz_key_state() {
  local file="$1" val
  if [[ ! -f "$file" ]] || ! grep -q '^BUZZ_PRIVATE_KEY=' "$file"; then
    printf 'missing\n'
    return 0
  fi
  val="$(env_get_file "$file" BUZZ_PRIVATE_KEY)"
  if [[ -z "$val" || "$val" == "$BUZZ_KEY_PLACEHOLDER" ]]; then
    printf 'placeholder\n'
  else
    printf 'set\n'
  fi
}
