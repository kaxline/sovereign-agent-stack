# Python for stack scripts: in the Hermes image (stack_python), or a host python3 check.
# Source from repo-root scripts:  source "${ROOT}/scripts/lib/python.sh"

# True when python3 on PATH runs and is 3.9 or later.
python3_usable() {
  command -v python3 >/dev/null 2>&1 \
    && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}

# Fails unless a working python3 >= 3.9 is on PATH. Runs the interpreter
# instead of trusting command -v: on a Mac without the Command Line Tools,
# /usr/bin/python3 is a stub that opens an install dialog and exits non-zero.
require_python3() {
  local hint="Install Python 3.9+ (macOS: xcode-select --install, or brew install python)"
  if ! command -v python3 >/dev/null 2>&1; then
    printf 'error: python3 not found. %s\n' "$hint" >&2
    exit 1
  fi
  if ! python3_usable; then
    printf 'error: python3 is missing, a stub, or older than 3.9 (%s). %s\n' \
      "$(command -v python3)" "$hint" >&2
    exit 1
  fi
}

# shellcheck source=lib/env.sh
declare -F env_get_file > /dev/null || source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

# This checkout, whatever ROOT a caller points at (tests use a temp ROOT).
STACK_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# compose_files [DIR]: docker-compose.yml under DIR (default this checkout),
# then each addons/<id>/compose.yml it includes, one path per line. The shell
# twin of compose_text.compose_files.
compose_files() {
  local dir="${1:-$STACK_REPO}" f
  printf '%s\n' "${dir}/docker-compose.yml"
  for f in "${dir}"/addons/*/compose.yml; do
    if [[ -f "$f" ]]; then printf '%s\n' "$f"; fi
  done
}

# The default tag of a compose image variable, read from the compose files so
# it has one source: compose_image_default HERMES_AGENT_IMAGE_TAG
compose_image_default() {
  local files=() f
  while IFS= read -r f; do files+=("$f"); done < <(compose_files)
  sed -n "s/.*\${$1:-\([^}]*\)}.*/\1/p" "${files[@]}" | head -1
}

# The pinned Hermes image: HERMES_AGENT_IMAGE_TAG from the environment or .env,
# else compose's default.
stack_hermes_image() {
  local tag="${HERMES_AGENT_IMAGE_TAG:-}"
  if [[ -z "$tag" && -f "${ROOT:?}/.env" ]]; then
    tag="$(env_get_file "${ROOT}/.env" HERMES_AGENT_IMAGE_TAG)"
  fi
  printf 'nousresearch/hermes-agent:%s\n' "${tag:-$(compose_image_default HERMES_AGENT_IMAGE_TAG)}"
}

# A network the running compose SERVICE is on, so a one-shot container can
# reach it by service name.
stack_network_of() {
  local cid net
  cid="$(docker compose ps -q "$1" 2>/dev/null | head -1)"
  [[ -n "$cid" ]] || { printf 'error: %s is not running\n' "$1" >&2; return 1; }
  net="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}' "$cid" | sed '/^$/d' | head -1)"
  [[ -n "$net" ]] || { printf 'error: %s is on no network\n' "$1" >&2; return 1; }
  printf '%s\n' "$net"
}

# stack_container [--network-of SERVICE] [--mount PATH]... [--env NAME]... IMAGE CMD [ARGS...]
#
# Runs CMD in a throwaway container as the host user, so the host needs only
# bash and the container engine. The repo is mounted at its own host path and
# the current directory is kept, so absolute paths under the repo work as
# they are. --mount adds another host path the same way (a data dir outside
# the repo, say). --env NAME passes that variable's value through without
# putting it on the command line. stdin is attached, for scripts read from it.
stack_container() {
  local root="${ROOT:?}" net="" mounts=() envs=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --network-of) net="$(stack_network_of "$2")" || return 1; shift 2 ;;
      --mount) mkdir -p "$2"; mounts+=(-v "$2:$2"); shift 2 ;;
      --env) envs+=(-e "$2"); shift 2 ;;
      *) break ;;
    esac
  done
  local image="$1" cmd="$2"
  shift 2
  local netargs=()
  [[ -n "$net" ]] && netargs=(--network "$net")
  # bash 3.2 treats an empty "${a[@]}" as unbound under set -u.
  docker run --rm -i --user "$(id -u):$(id -g)" -e HOME=/tmp \
    ${netargs[@]+"${netargs[@]}"} ${envs[@]+"${envs[@]}"} \
    -v "$root:$root" ${mounts[@]+"${mounts[@]}"} -w "$(pwd)" \
    --entrypoint "$cmd" "$image" "$@"
}

# host_ca_bundle: the system CA bundle for the python3 on PATH, printed only
# when that Python's OpenSSL has no CA file and no non-empty CA folder of its
# own and neither SSL_CERT_FILE nor SSL_CERT_DIR is set. The python.org macOS
# build is one: it trusts nothing until its Install Certificates step has run,
# so every https request fails CERTIFICATE_VERIFY_FAILED (Boundary CR 0062 R1).
# HOST_CA_PROBE prints yes or no, so a probe that fails can't read as "no".
HOST_CA_PROBE='
import os, ssl
p = ssl.get_default_verify_paths()
has_dir = bool(p.capath) and any(os.scandir(p.capath))
print("yes" if p.cafile or has_dir else "no")'
host_ca_bundle() {
  [[ -z "${SSL_CERT_FILE:-}" && -z "${SSL_CERT_DIR:-}" ]] || return 0
  [[ "$(python3 -I -c "$HOST_CA_PROBE" < /dev/null 2> /dev/null)" != yes ]] || return 0
  local f
  if [[ "$(uname -s)" == Darwin ]]; then
    set -- /etc/ssl/cert.pem
  else
    set -- /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem
  fi
  for f in "$@"; do
    if [[ -s "$f" ]]; then
      printf '%s\n' "$f"
      return 0
    fi
  done
}

# stack_python [stack_container options] ARGS...
#
# python3 from the pinned Hermes image, which every install already pulls.
# Pass `-` to read the script from stdin, or a script path under the repo.
# STACK_PYTHON=host runs the host's python3 instead (tests, development, and
# clients that run the scripts on the host). That Python gets SSL_CERT_FILE
# set to the system bundle when it has no CA bundle of its own (host_ca_bundle).
stack_python() {
  if [[ "${STACK_PYTHON:-}" == host ]]; then
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --network-of|--mount|--env) shift 2 ;;
        *) break ;;
      esac
    done
    require_python3
    local ca
    ca="$(host_ca_bundle)"
    if [[ -n "$ca" ]]; then
      SSL_CERT_FILE="$ca" python3 "$@"
    else
      python3 "$@"
    fi
    return
  fi
  local opts=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --network-of|--mount|--env) opts+=("$1" "$2"); shift 2 ;;
      *) break ;;
    esac
  done
  stack_container ${opts[@]+"${opts[@]}"} "$(stack_hermes_image)" python3 "$@"
}

# stack_python_store [stack_python options] ARGS...
#
# stack_python for a program that reads the add-on store: mounts DATA_ROOT,
# and ADDONS when it is outside the repo, and passes them on as
# ASSISTANT_DATA_ROOT and ADDONS_DIR. The caller sets ROOT, DATA_ROOT and
# ADDONS, and sources lib/data-root.sh (path_is_inside).
stack_python_store() {
  local opts=(--mount "${DATA_ROOT:?}")
  path_is_inside "${ADDONS:?}" "${ROOT:?}" || opts+=(--mount "$ADDONS")
  ASSISTANT_DATA_ROOT="$DATA_ROOT" ADDONS_DIR="$ADDONS" \
    stack_python "${opts[@]}" --env ASSISTANT_DATA_ROOT --env ADDONS_DIR "$@"
}

# addon_cli ARGS...: scripts/lib/addon_cli.py through stack_python_store.
# stdin passes through. It takes no lock.
addon_cli() {
  stack_python_store "${ROOT}/scripts/lib/addon_cli.py" \
    --addons-dir "$ADDONS" --data-root "$DATA_ROOT" "$@"
}

# fast_python_mode: how fast_python runs python3. host when a usable python3 is
# on PATH (no container start, and no bind mounts to read through: the
# project-index checks walk whole source trees), else image when the pinned
# Hermes image is pulled, else none. STACK_PYTHON=host or STACK_PYTHON=image
# forces one.
fast_python_mode() {
  case "${STACK_PYTHON:-}" in
    host | image) printf '%s\n' "$STACK_PYTHON" ;;
    *)
      if python3_usable; then
        echo host
      elif docker image inspect "$(stack_hermes_image)" >/dev/null 2>&1; then
        echo image
      else
        echo none
      fi
      ;;
  esac
}

# fast_python [stack_container options] ARGS...: python3 as fast_python_mode
# picks it. With mode none it runs nothing and returns 1. Set FAST_PYTHON_MODE
# to reuse a mode already worked out.
fast_python() {
  case "${FAST_PYTHON_MODE:-$(fast_python_mode)}" in
    image) STACK_PYTHON='' stack_python "$@" ;;
    host) STACK_PYTHON=host stack_python "$@" ;;
    *) return 1 ;;
  esac
}
