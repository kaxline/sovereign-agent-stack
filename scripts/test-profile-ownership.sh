#!/bin/sh
# What 007-profile-ownership removes and chowns in a Hermes home.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
script="${ROOT}/compose/hermes/007-profile-ownership.sh"

# Short base: a Unix socket path is limited to about 104 bytes, and macOS's
# default TMPDIR is long.
tmp="$(mktemp -d /tmp/css.XXXXXX)"
trap 'rm -rf "$tmp"' EXIT

# sock <path>: bind a Unix socket at path and leave it behind.
sock() {
  mkdir -p "$(dirname "$1")"
  python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$1"
}

setup() {
  rm -rf "${tmp}/h"
  rt=home/.config/browser-harness/runtime
  sock "${tmp}/h/gateway.sock"
  sock "${tmp}/h/profiles/se/gateway.sock"
  sock "${tmp}/h/profiles/browser/${rt}/bu-default.sock"
  sock "${tmp}/h/${rt}/bu-job.sock"
  sock "${tmp}/h/profiles/browser/other.sock"
  printf 'x\n' > "${tmp}/h/profiles/browser/${rt}/notes.sock"
  printf '/tmp/hermes-gw-1/control.sock\n' > "${tmp}/h/gateway.sock.path"
}

# Stub chown: records its arguments, one per line. There is no hermes user
# here, so the chown pass runs only where a test names an owner.
mkdir -p "${tmp}/bin"
printf '#!/bin/sh\nprintf "%%s\\n" "$@" >> "%s/chowned"\n' "$tmp" > "${tmp}/bin/chown"
chmod +x "${tmp}/bin/chown"

# run [VAR=value...]: prints the script's output.
run() {
  : > "${tmp}/chowned"
  env -i PATH="${tmp}/bin:$PATH" HERMES_HOME="${tmp}/h" HERMES_PROFILES_SH="${ROOT}/scripts/lib/hermes_profiles.sh" "$@" sh "$script"
}

setup
out="$(run HERMES_CONTROL_SOCKET_IN_TMP=1 BH_RUNTIME_DIR=/tmp/browser-harness)"
for gone in gateway.sock profiles/se/gateway.sock \
  profiles/browser/home/.config/browser-harness/runtime/bu-default.sock \
  home/.config/browser-harness/runtime/bu-job.sock; do
  [ ! -e "${tmp}/h/${gone}" ] || fail "${gone} was not removed"
done
[ -S "${tmp}/h/profiles/browser/other.sock" ] || fail "a socket at another path was removed"
[ -f "${tmp}/h/profiles/browser/home/.config/browser-harness/runtime/notes.sock" ] || fail "a regular file was removed"
[ -f "${tmp}/h/gateway.sock.path" ] || fail "the control socket pointer was removed"
[ "$out" = "[007-profile-ownership] removed 4 stale socket(s)" ] || fail "unexpected log: $out"

# Each path is cleared only while its socket lives on /tmp.
setup
out="$(run)"
[ -z "$out" ] || fail "nothing should be removed without the env: $out"
[ -S "${tmp}/h/profiles/se/gateway.sock" ] || fail "control socket removed without HERMES_CONTROL_SOCKET_IN_TMP=1"
[ -S "${tmp}/h/${rt}/bu-job.sock" ] || fail "browser-harness socket removed without BH_RUNTIME_DIR"
out="$(run BH_RUNTIME_DIR="${tmp}/h/bh")"
[ -S "${tmp}/h/${rt}/bu-job.sock" ] || fail "browser-harness socket removed while BH_RUNTIME_DIR is in the home"

# Chown pass: an owner nothing here has, so every file and directory under
# profiles/ is foreign. Sockets are left to the removal above.
setup
out="$(run PROFILE_OWNER_UID=99999 PROFILE_OWNER_GID=99999)"
grep -qx '99999:99999' "${tmp}/chowned" || fail "chown not called with the owner"
grep -q "/profiles/browser/${rt}/notes.sock$" "${tmp}/chowned" || fail "a foreign regular file was not chowned"
grep -qx "${tmp}/h/profiles/se" "${tmp}/chowned" || fail "a foreign directory was not chowned"
if grep -q 'other.sock$' "${tmp}/chowned"; then fail "a socket was passed to chown"; fi
if grep -qx "${tmp}/h/gateway.sock.path" "${tmp}/chowned"; then fail "only profiles/ is chowned"; fi
case "$out" in
  *"chowned "*" file(s) under profiles/ to hermes"*) ;;
  *) fail "no chown log line: $out" ;;
esac

# Already owned: nothing to chown, nothing logged. The owner is read from the
# tree, since macOS gives files under /tmp the folder's group.
owner="$(python3 -c 'import os, sys; s = os.stat(sys.argv[1]); print(s.st_uid, s.st_gid)' "${tmp}/h/profiles")"
out="$(run PROFILE_OWNER_UID="${owner% *}" PROFILE_OWNER_GID="${owner#* }")"
[ ! -s "${tmp}/chowned" ] || fail "chowned files that were already owned: $(tr '\n' ' ' < "${tmp}/chowned")"
[ -z "$out" ] || fail "unexpected log with nothing to do: $out"

# The gateway lock folder: its files and parents are chowned, the rest of
# .local isn't, and a symlink on the way is not followed.
locks=.local/state/hermes/gateway-locks
mkdir -p "${tmp}/h/${locks}" "${tmp}/h/.local/state/other" "${tmp}/h/.local/share/uv"
: > "${tmp}/h/${locks}/host-gateway.json"
out="$(run PROFILE_OWNER_UID=99999 PROFILE_OWNER_GID=99999)"
for path in .local .local/state .local/state/hermes "$locks" "${locks}/host-gateway.json"; do
  grep -qx "${tmp}/h/${path}" "${tmp}/chowned" || fail "${path} was not chowned"
done
if grep -qE '/(other|share|uv)$' "${tmp}/chowned"; then fail "chowned outside .local/state/hermes"; fi
case "$out" in
  *"chowned 5 file(s) under .local/state/hermes to hermes"*) ;;
  *) fail "no lock folder log line: $out" ;;
esac
out="$(run PROFILE_OWNER_UID="${owner% *}" PROFILE_OWNER_GID="${owner#* }")"
[ -z "$out" ] || fail "unexpected log for a lock folder with the right owner: $out"
mkdir -p "${tmp}/outside/hermes"
: > "${tmp}/outside/hermes/victim"
rm -rf "${tmp}/h/.local/state"
ln -s "${tmp}/outside" "${tmp}/h/.local/state"
run PROFILE_OWNER_UID=99999 PROFILE_OWNER_GID=99999 > /dev/null
if grep -qE 'outside|victim|/\.local/state' "${tmp}/chowned"; then fail "followed a symlink out of the home"; fi
rm -rf "${tmp}/h/.local"

# Without PROFILE_OWNER_*, the owner is the one stage2 is about to give hermes:
# HERMES_UID, else PUID, and HERMES_GID, else PGID. A stub id answers for the
# image's hermes, which still has its build ids when this step runs.
# shellcheck disable=SC2016 # the stub expands $1, not this script
printf '#!/bin/sh\ncase "$1" in -u) echo 10000 ;; -g) echo 10001 ;; esac\n' > "${tmp}/bin/id"
chmod +x "${tmp}/bin/id"
# expect_owner UID:GID [VAR=value...]
expect_owner() {
  _want="$1"
  shift
  run "$@" > /dev/null
  grep -qx "$_want" "${tmp}/chowned" || fail "expected owner ${_want} with '$*', got: $(head -1 "${tmp}/chowned")"
}
expect_owner 99998:99997 PROFILE_OWNER_UID=99998 PROFILE_OWNER_GID=99997 HERMES_UID=4001 HERMES_GID=4002
expect_owner 4001:4002 HERMES_UID=4001 HERMES_GID=4002
expect_owner 4001:4002 HERMES_UID=4001 HERMES_GID=4002 PUID=4003 PGID=4004
expect_owner 4003:4004 PUID=4003 PGID=4004
expect_owner 4003:4004 HERMES_UID= HERMES_GID= PUID=4003 PGID=4004
expect_owner 4001:10001 HERMES_UID=4001
expect_owner 10000:10001
for bad in 0 65535 -1 501x 'a b'; do
  expect_owner 10000:10001 HERMES_UID="$bad" HERMES_GID="$bad"
done
# As stage2 does: an invalid HERMES_UID is not replaced by PUID.
expect_owner 10000:10001 HERMES_UID=0 HERMES_GID=0 PUID=4003 PGID=4004

# A new container on a folder that already has the right owner changes nothing.
out="$(run HERMES_UID="${owner% *}" HERMES_GID="${owner#* }")"
if [ "${owner% *}" -ge 1 ] && [ "${owner#* }" -ge 1 ]; then
  [ ! -s "${tmp}/chowned" ] || fail "a new container re-owned files HERMES_UID already owns"
  [ -z "$out" ] || fail "unexpected log for an unchanged folder: $out"
fi

printf 'OK profile ownership\n'
