#!/command/with-contenv sh
# Leave nothing under $HERMES_HOME/profiles that the image's 01-hermes-setup
# would chown ("007" sorts before "01"), and give the gateway lock folder to
# hermes.
#
# 01-hermes-setup (/opt/hermes/docker/stage2-hook.sh) runs `chown -R` over
# profiles/ on every boot while anything under it is not owned by hermes. On
# Docker Desktop's virtiofs a socket owned by root cannot be chowned, so the
# walk failed and ran again on every boot; root-owned files reappear too (the
# cron ticker files). The walk takes about 5 s on a quiet machine and took
# 55 s while the rest of the stack was starting, since hermes no longer waits
# for its MCP sidecars.
#
# This step removes sockets left where nothing binds them any more: the
# gateway control socket is on /tmp (HERMES_CONTROL_SOCKET_IN_TMP,
# patch-control-socket-tmp.py) and so are the browser-harness ones
# (BH_RUNTIME_DIR). No process in this container has started yet, so each one
# was left by an earlier container. A socket that outlived a Docker VM restart
# is listed but cannot be stat'ed; it is removed as well. Then it chowns the
# files and directories that are not hermes's, which finds only those few.
set -u

TAG="[007-profile-ownership]"
HOME_DIR="${HERMES_HOME:-/opt/data}"

# valid_id VALUE: stage2-hook.sh's validate_uid_gid.
valid_id() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
    *) [ "$1" -ge 1 ] && [ "$1" -le 65534 ] ;;
  esac
}

# In a new container hermes still has the image's ids here; stage2-hook.sh
# moves it to HERMES_UID and HERMES_GID (or PUID and PGID) right after this
# script. Compare with the ids it is about to get, by its rules, or every file
# is chowned here and chowned back there.
want_uid="${HERMES_UID:-${PUID:-}}"
want_gid="${HERMES_GID:-${PGID:-}}"
valid_id "$want_uid" || want_uid="$(id -u hermes 2>/dev/null)"
valid_id "$want_gid" || want_gid="$(id -g hermes 2>/dev/null)"
OWNER_UID="${PROFILE_OWNER_UID:-$want_uid}"
OWNER_GID="${PROFILE_OWNER_GID:-$want_gid}"

# Every folder under profiles/, profile or not (hermes_each_profile_dir): this
# runs before any profile exists on a fresh install, and a bind-mount target
# such as profiles/browser/memories is not a profile yet.
# shellcheck source=../../scripts/lib/hermes_profiles.sh
. "${HERMES_PROFILES_SH:-/bootstrap/hermes_profiles.sh}"

# listed <path>: the directory has an entry by that name, readable or not
# (a glob reads the directory without stat'ing its entries).
listed() {
  for _entry in "${1%/*}"/* "${1%/*}"/.[!.]*; do
    [ "${_entry##*/}" = "${1##*/}" ] && return 0
  done
  return 1
}

removed=0
clear_sockets() {
  home="$1"
  candidates=""
  [ "${HERMES_CONTROL_SOCKET_IN_TMP:-0}" = 1 ] && candidates="${home}/gateway.sock"
  case "${BH_RUNTIME_DIR:-}" in
    ''|"$HOME_DIR"*) ;;
    *) candidates="${candidates} ${home}/home/.config/browser-harness/runtime/*.sock" ;;
  esac
  for sock in $candidates; do
    if [ -S "$sock" ]; then
      :
    elif [ -e "$sock" ] || ! listed "$sock"; then
      continue  # a regular file, or no entry (an unmatched glob)
    fi
    if rm -f "$sock" 2>/dev/null && ! listed "$sock"; then
      removed=$((removed + 1))
    else
      echo "$TAG warn: cannot remove stale socket ${sock#"$HOME_DIR"/}; delete it under data/hermes on the host"
    fi
  done
}
clear_sockets "$HOME_DIR"
hermes_each_profile_dir "$HOME_DIR" clear_sockets
[ "$removed" -gt 0 ] && echo "$TAG removed ${removed} stale socket(s)"

if [ -n "$OWNER_UID" ] && [ -n "$OWNER_GID" ] && [ -d "$HOME_DIR/profiles" ]; then
  fixed="$(find "$HOME_DIR/profiles" \( -type f -o -type d \) \
    \( ! -uid "$OWNER_UID" -o ! -gid "$OWNER_GID" \) \
    -exec chown "$OWNER_UID:$OWNER_GID" {} + -print 2>/dev/null | wc -l | tr -d ' ')"
  [ "$fixed" -gt 0 ] && echo "$TAG chowned ${fixed} file(s) under profiles/ to hermes"
fi

# Hermes keeps the host gateway's record in ~/.local/state/hermes/gateway-locks
# and ignores it unless the file and its folder are its own
# (gateway/host_rendezvous.py, _record_is_own). With a folder owned by root, a
# gateway can't tell that the running one is standalone, so it refuses to start
# and s6 retries it for as long as the container is up. stage2-hook.sh doesn't
# touch .local. The walk starts at .local and never enters a symlink, so a
# planted one can't point this chown elsewhere; the rest of .local is skipped.
LOCAL_DIR="$HOME_DIR/.local"
if [ -n "$OWNER_UID" ] && [ -n "$OWNER_GID" ] && [ -d "$LOCAL_DIR" ]; then
  fixed="$(find "$LOCAL_DIR" -path "$LOCAL_DIR/*" ! -path "$LOCAL_DIR/state" \
    ! -path "$LOCAL_DIR/state/hermes" ! -path "$LOCAL_DIR/state/hermes/*" -prune -o \
    \( -type f -o -type d \) \( ! -uid "$OWNER_UID" -o ! -gid "$OWNER_GID" \) \
    -exec chown -h "$OWNER_UID:$OWNER_GID" {} + -print 2>/dev/null | wc -l | tr -d ' ')"
  [ "$fixed" -gt 0 ] && echo "$TAG chowned ${fixed} file(s) under .local/state/hermes to hermes"
fi
exit 0
