#!/usr/bin/env bash
# scripts/lib/data-root.sh's expand_user_path, and scripts/data-dir.sh show,
# set and migrate (with and without --remove-source) on a synthetic stack with
# a fake docker.
#
#   bash scripts/test-data-dir-sh.sh
# shellcheck disable=SC2088  # literal ~ paths are what these tests feed in
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# Resolved, so paths compare equal after data-dir.sh's pwd -P (macOS /var).
tmp="$(cd "$tmp" && pwd -P)"
stack="${tmp}/stack"
home="${tmp}/home"
mkdir -p "${stack}/scripts/lib" "${stack}/data/hermes" "${tmp}/bin" "$home"
cp "${ROOT}/scripts/data-dir.sh" "${stack}/scripts/"
cp "${ROOT}/scripts/lib/env.sh" "${ROOT}/scripts/lib/data-root.sh" "${stack}/scripts/lib/"
cp -R "${ROOT}/scripts/seed" "${stack}/scripts/"
printf 'state\n' > "${stack}/data/hermes/state.txt"

# --- expand_user_path ---
check_expand() { # IN WANT
  got="$(ROOT=/repo HOME=/home/u bash -c '. "$1" && expand_user_path "$2"' sh "${stack}/scripts/lib/data-root.sh" "$1")"
  [ "$got" = "$2" ] || fail "expand_user_path $1: got $got, want $2"
}
check_expand '~' /home/u
check_expand '~/' /home/u
check_expand '~/x' /home/u/x
check_expand '~/x/' /home/u/x
check_expand ./data /repo/data
check_expand data/sub /repo/data/sub
check_expand /abs/path/ /abs/path
check_expand / /
check_expand '~other/x' '/repo/~other/x'
[ ! -e /repo ] || fail "expand_user_path test needs /repo to not exist"
printf 'ok: expand_user_path\n'

# --- resolve_data_root_path with no argument: environment, then .env ---
mkdir -p "${tmp}/env-root" "${tmp}/dotenv-root"
printf 'ASSISTANT_DATA_ROOT=%s\n' "${tmp}/dotenv-root" > "${stack}/.env"
resolve_root() { # ENV... : resolve_data_root_path from a cwd that is not ROOT
  # shellcheck disable=SC2016  # expands in the inner bash
  (cd "$tmp" && env "$@" ROOT="$stack" bash -c '. "$1" && resolve_data_root_path' sh "${stack}/scripts/lib/data-root.sh")
}
got="$(resolve_root -u ASSISTANT_DATA_ROOT)"
[ "$got" = "${tmp}/dotenv-root" ] || fail "unset: got $got, want .env's root"
got="$(resolve_root ASSISTANT_DATA_ROOT="${tmp}/env-root")"
[ "$got" = "${tmp}/env-root" ] || fail "exported: got $got, want the exported root"
printf '' > "${stack}/.env"
got="$(resolve_root -u ASSISTANT_DATA_ROOT)"
[ "$got" = "${stack}/data" ] || fail "no key: got $got, want ./data"
# The Makefile macro follows the same order.
mk() { # MAKE_ENV... : DATA_ROOT from the Makefile's resolve_data_root, run in the stack
  # shellcheck disable=SC2016  # make syntax, not shell
  printf 'include %s\nshow:\n\t@$(resolve_data_root); echo "$$DATA_ROOT"\n' "${tmp}/defs.mk" > "${tmp}/show.mk"
  (cd "$stack" && env "$@" make -s -f "${tmp}/show.mk" show)
}
sed -n '/^define resolve_data_root/,/^endef/p' "${ROOT}/Makefile" > "${tmp}/defs.mk"
printf 'ASSISTANT_DATA_ROOT=%s\n' "${tmp}/dotenv-root" > "${stack}/.env"
[ "$(mk -u ASSISTANT_DATA_ROOT)" = "${tmp}/dotenv-root" ] || fail "Makefile, unset: got $(mk -u ASSISTANT_DATA_ROOT)"
[ "$(mk ASSISTANT_DATA_ROOT="${tmp}/env-root")" = "${tmp}/env-root" ] || fail "Makefile, exported: got $(mk ASSISTANT_DATA_ROOT="${tmp}/env-root")"
rm -f "${stack}/.env" "${tmp}/defs.mk" "${tmp}/show.mk"
# No script patches the order inline; doctor-kit.sh reads the cwd .env as the
# other doctor keys do.
inline="$(grep -rln 'ASSISTANT_DATA_ROOT:-' "${ROOT}/scripts" --include='*.sh' | grep -v -e '/lib/data-root.sh$' -e '/lib/doctor-kit.sh$' -e '/test-' || true)"
[ -z "$inline" ] || fail "inline \${ASSISTANT_DATA_ROOT:-...} in: ${inline}"
printf 'ok: resolve_data_root_path honours an exported ASSISTANT_DATA_ROOT\n'

# Fake docker: `compose ps --status running --services` prints $FAKE_RUNNING.
cat > "${tmp}/bin/docker" << 'EOF'
#!/bin/sh
case "$*" in
  "compose ps --status running --services") cat "${FAKE_RUNNING}" ;;
  *) exit 1 ;;
esac
EOF
chmod +x "${tmp}/bin/docker"
: > "${tmp}/running"

out="${tmp}/out"
dd() { # ARGS...: run data-dir.sh in the stack; fails the test on a non-zero exit
  (cd "$stack" && env HOME="$home" PATH="${tmp}/bin:${PATH}" FAKE_RUNNING="${tmp}/running" \
    bash scripts/data-dir.sh "$@") > "$out" 2>&1 || fail "data-dir.sh $* exited non-zero ($(cat "$out"))"
}
dd_fails() { # ARGS...: data-dir.sh must exit non-zero
  if (cd "$stack" && env HOME="$home" PATH="${tmp}/bin:${PATH}" FAKE_RUNNING="${tmp}/running" \
    bash scripts/data-dir.sh "$@") > "$out" 2>&1; then
    fail "data-dir.sh $* should have failed ($(cat "$out"))"
  fi
}
has() { grep -qF -- "$2" "$out" || fail "$1 (output: $(cat "$out"))"; }
env_root() { sed -n 's/^ASSISTANT_DATA_ROOT=//p' "${stack}/.env"; }

# --- show ---
printf 'ASSISTANT_DATA_ROOT=~/ud\n' > "${stack}/.env"
mkdir -p "${home}/ud/projects"
dd show
has "show resolves ~/" "ASSISTANT_DATA_ROOT (resolved): ${home}/ud"
has "show prints the value as configured" "Configured value:              ~/ud"
has "show marks a present subdir" "  ok           projects  ${home}/ud/projects"
has "show marks a missing subdir" "  missing      voice  ${home}/ud/voice"
has "show finds hermes state" "  ok           hermes  ${stack}/data/hermes"
printf 'ok: show\n'

# --- set ---
dd set '~/new'
[ "$(env_root)" = "${home}/new" ] || fail "set wrote ASSISTANT_DATA_ROOT=$(env_root)"
for d in projects voice memory/notes inputs rag_storage corpora; do
  [ -d "${home}/new/${d}" ] || fail "set did not create ${d}"
done
[ -f "${home}/new/memory/INDEX.md" ] || fail "set did not seed memory/INDEX.md"
printf 'ok: set ~/new\n'

dd set ./rel
[ "$(env_root)" = "${stack}/rel" ] || fail "set ./rel wrote $(env_root)"
printf 'ok: set ./rel\n'

dd_fails set ./data/hermes
has "set refuses data/hermes" "must not be ./data/hermes"
printf 'ok: set refuses data/hermes\n'

# --- migrate <to>, keeping the source ---
printf 'ASSISTANT_DATA_ROOT=./data\n' > "${stack}/.env"
mkdir -p "${stack}/data/memory" "${stack}/data/projects/p" "${stack}/data/addons/gptr"
printf 'm\n' > "${stack}/data/memory/m.md"
printf 'p\n' > "${stack}/data/projects/p/f.txt"
dd migrate '~/moved'
[ "$(env_root)" = "${home}/moved" ] || fail "migrate wrote $(env_root)"
[ "$(cat "${home}/moved/memory/m.md")" = m ] || fail "migrate did not copy memory/m.md"
[ "$(cat "${home}/moved/projects/p/f.txt")" = p ] || fail "migrate did not copy projects/p"
[ -f "${stack}/data/memory/m.md" ] || fail "migrate without --remove-source removed the source"
has "migrate says the source is left" "Source copies left in place under ${stack}/data"
has "migrate prints the rm hint" "Or: rm -rf ${stack}/data/projects ${stack}/data/voice ${stack}/data/memory ${stack}/data/inputs ${stack}/data/rag_storage ${stack}/data/corpora"
has "migrate names the folders it left" "Not copied, still under ${stack}/data: addons"
[ ! -e "${home}/moved/addons" ] || fail "migrate copied addons/"
printf 'ok: migrate keeps the source\n'

# --- migrate <from> <to> --remove-source ---
dd migrate ./data '~/moved2' --remove-source
[ "$(env_root)" = "${home}/moved2" ] || fail "migrate --remove-source wrote $(env_root)"
[ "$(cat "${home}/moved2/memory/m.md")" = m ] || fail "migrate --remove-source did not copy memory"
for d in projects voice memory inputs rag_storage corpora; do
  [ ! -e "${stack}/data/${d}" ] || fail "migrate --remove-source left data/${d}"
done
[ "$(cat "${stack}/data/hermes/state.txt")" = state ] || fail "migrate --remove-source touched data/hermes"
printf 'ok: migrate --remove-source\n'

# --- migrate <to> takes its source from an exported ASSISTANT_DATA_ROOT ---
printf 'ASSISTANT_DATA_ROOT=%s\n' "${home}/env-a" > "${stack}/.env"
mkdir -p "${home}/env-a/memory" "${home}/exp-b/memory"
printf 'a\n' > "${home}/env-a/memory/m.md"
printf 'b\n' > "${home}/exp-b/memory/m.md"
(export ASSISTANT_DATA_ROOT="${home}/exp-b"; dd migrate '~/moved4') || exit 1
[ "$(cat "${home}/moved4/memory/m.md")" = b ] || fail "migrate <to> copied from the .env root, not the exported one"
printf 'ok: migrate <to> honours an exported ASSISTANT_DATA_ROOT\n'

# --- migrate refusals ---
printf 'hermes\n' > "${tmp}/running"
dd_fails migrate '~/moved2' '~/moved3'
has "migrate refuses while hermes runs" "Stop the stack before migrating; it is running (hermes)"
# Any running service counts, not only the ones that once had a list.
printf 'hermes-worker\nsignal-cli\n' > "${tmp}/running"
dd_fails migrate '~/moved2' '~/moved3'
has "migrate refuses while hermes-worker runs" "it is running (hermes-worker signal-cli)"
[ ! -e "${home}/moved3" ] || fail "refused migrate created the destination"
dd migrate --force '~/moved2' '~/moved3'
has "migrate --force warns" "WARNING: migrating while the stack is running (hermes-worker signal-cli)"
[ "$(env_root)" = "${home}/moved3" ] || fail "migrate --force did not retarget: $(env_root)"
: > "${tmp}/running"
dd_fails migrate '~/moved2' '~/moved2/inner'
has "migrate refuses nested roots" "must not nest"
printf 'ok: migrate refusals\n'
