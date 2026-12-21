#!/usr/bin/env bash
# The lint checks .github/workflows/ci.yml runs, at the versions pinned here.
# CI's shellcheck and hadolint jobs call this script, and `make lint` and
# scripts/test-lint.sh run it locally, so a lint failure shows up before a
# push. Both linters run from container images, so the host needs only Docker.
#
#   scripts/lint.sh [shellcheck|hadolint]...    default: both
#
# To move a linter to a new version, change its image here. Nothing else
# names a version.
set -euo pipefail

SHELLCHECK_IMAGE="koalaman/shellcheck-alpine:v0.11.0"
HADOLINT_IMAGE="ghcr.io/hadolint/hadolint:v2.12.0-debian"
# With -x, shellcheck follows every `source`, and a directive that resolves
# to the wrong file can make it loop until it runs out of memory, with no output.
# On a GitHub runner that ends in a runner shutdown 3-5 minutes in.
SHELLCHECK_TIMEOUT=300

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Tracked shell files (or path prefixes ending in /) left out of the direct
# lint, each with its reason. Add a file here with a reason instead of leaving
# it out of the lint unnoticed; scripts/test-lint-coverage.py checks the rest.
SHELLCHECK_BASELINE=(
  # scripts/lib/*.sh are sourced helpers without a shebang. shellcheck -x
  # follows them from the scripts that source them, so they are checked with
  # their callers' context, not alone (alone they fail SC2148, SC2034, SC2329).
  # The pattern matches by prefix.
  'scripts/lib/'
)

# Prints "<sh|bash><TAB><path>" for every tracked *.sh not in the baseline.
# "sh" means the shebang names a POSIX sh (including /command/with-contenv sh,
# which shellcheck cannot resolve); everything else is checked as the file's
# own shebang or `# shellcheck shell=` directive says. The extensionless s6 run
# and finish scripts under compose/hermes/s6/ are listed with the *.sh files.
shellcheck_files() {
  local f first kind skip b
  local sh_shebang='^#!.*[[:space:]/]sh$'
  while IFS= read -r f; do
    skip=0
    for b in ${SHELLCHECK_BASELINE[@]+"${SHELLCHECK_BASELINE[@]}"}; do
      [[ "$f" == "$b"* ]] && skip=1
    done
    [[ $skip -eq 1 ]] && continue
    first="$(head -n 1 "$f")"
    kind=bash
    if [[ "$first" =~ $sh_shebang ]]; then kind="sh"; fi
    printf '%s\t%s\n' "$kind" "$f"
  done < <(git ls-files '*.sh' 'compose/hermes/s6/*/run' 'compose/hermes/s6/*/finish')
}

# Every tracked Dockerfile, in compose/ or elsewhere.
hadolint_files() {
  git ls-files | grep -E '(^|/)Dockerfile$' || true
}

run_shellcheck() {
  # A `# shellcheck source=` directive in scripts/lib resolves against the
  # top-level script's source-path. Under source-path=SCRIPTDIR that is
  # scripts/, so a bare name such as env.sh finds scripts/env.sh instead of
  # scripts/lib/env.sh. scripts/env.sh sources lib/data-root.sh, and that
  # loop hung CI. Name lib files as lib/NAME.
  local bare
  bare="$(grep -nE '^[[:space:]]*# shellcheck source=[^/[:space:]]+$' scripts/lib/*.sh || true)"
  if [[ -n "$bare" ]]; then
    printf '%s\n' "$bare" >&2
    echo "error: name scripts/lib files as source=lib/NAME in shellcheck directives" >&2
    return 1
  fi

  # One shellcheck run per interpreter family, so -s follows the shebang. The
  # list is every tracked *.sh minus the baseline, so a new file is linted
  # without anyone editing this script.
  local bash_files=() sh_files=() f
  while IFS=$'\t' read -r kind f; do
    if [[ "$kind" == sh ]]; then sh_files+=("$f"); else bash_files+=("$f"); fi
  done < <(shellcheck_files)

  docker run --rm -q -v "${ROOT}:/mnt" -w /mnt --entrypoint sh "$SHELLCHECK_IMAGE" -c '
    t="$1"; shift
    rc=0
    n=$1; shift
    # The first $n arguments are bash files, the rest are sh files.
    bash_list=""; sh_list=""; i=0
    for f in "$@"; do
      if [ "$i" -lt "$n" ]; then bash_list="$bash_list $f"; else sh_list="$sh_list $f"; fi
      i=$((i + 1))
    done
    if [ -n "$bash_list" ]; then
      timeout "$t" shellcheck -x -e SC1090,SC1091 $bash_list || rc=$?
    fi
    if [ "$rc" = 143 ]; then
      echo "error: shellcheck -x ran past ${t}s; look for a source directive that loops" >&2
      exit 1
    fi
    [ "$rc" = 0 ] || exit "$rc"
    if [ -n "$sh_list" ]; then
      timeout "$t" shellcheck -x -s sh -e SC1090,SC1091 $sh_list || rc=$?
    fi
    if [ "$rc" = 143 ]; then
      echo "error: shellcheck -x ran past ${t}s; look for a source directive that loops" >&2
      exit 1
    fi
    exit "$rc"
  ' lint "$SHELLCHECK_TIMEOUT" "${#bash_files[@]}" "${bash_files[@]}" "${sh_files[@]}"
}

run_hadolint() {
  local files=() f
  while IFS= read -r f; do
    files+=("$f")
  done < <(hadolint_files)
  docker run --rm -q -v "${ROOT}:/mnt" -w /mnt "$HADOLINT_IMAGE" hadolint \
    --failure-threshold warning \
    --ignore DL3008 --ignore DL3018 --ignore DL3009 \
    "${files[@]}"
}

# For scripts/test-lint-coverage.py: what the shellcheck and hadolint steps
# lint directly, and what the shellcheck baseline leaves out.
if [[ "${1:-}" == "--list-hadolint" ]]; then
  hadolint_files
  exit 0
fi
if [[ "${1:-}" == "--list-shellcheck" ]]; then
  shellcheck_files
  exit 0
fi
if [[ "${1:-}" == "--list-baseline" ]]; then
  printf '%s\n' ${SHELLCHECK_BASELINE[@]+"${SHELLCHECK_BASELINE[@]}"}
  exit 0
fi

checks=("$@")
[[ ${#checks[@]} -gt 0 ]] || checks=(shellcheck hadolint)
for c in "${checks[@]}"; do
  case "$c" in
    shellcheck) echo "== shellcheck (${SHELLCHECK_IMAGE})"; run_shellcheck ;;
    hadolint) echo "== hadolint (${HADOLINT_IMAGE})"; run_hadolint ;;
    *) echo "error: unknown check: ${c} (shellcheck or hadolint)" >&2; exit 2 ;;
  esac
done
