# The container engine behind the docker CLI, for stack scripts.
# Source from repo-root scripts:  source "${ROOT}/scripts/lib/engine.sh"
#
# scripts/ssh-listener.sh and scripts/install.sh run on hosts with no stack,
# so they carry their own copies of the Podman and Docker Desktop checks below.

# Prints one of docker-desktop, docker-engine, podman-machine, podman-rootful,
# podman-rootless, or unknown when the engine doesn't answer or can't be told.
#
# Podman is either the docker command itself (podman-docker's shim says
# "podman" in --version) or the server behind the Docker CLI (its version lists
# a "Podman Engine" component). Its kind comes from `podman info`: a remote
# service (host.serviceIsRemote, Podman 4 and later) or any Podman on macOS is
# podman-machine, else host.security.rootless picks rootless or rootful. A
# Linux client on a remote Podman connection also reports podman-machine.
# The Docker CLI on a Podman socket with no podman command on Linux is unknown.
#
# Docker Desktop reports "Docker Desktop" as its OperatingSystem in
# `docker info`; any other Docker server is docker-engine.
engine_kind() {
  local cli=docker os rootless remote client server
  os="$(uname -s)"
  # Captured, not piped into grep -q: under pipefail an early grep exit could
  # fail the pipe.
  client="$(docker --version 2> /dev/null)" || client=""
  server="$(docker version --format '{{range .Server.Components}}{{.Name}} {{end}}' 2> /dev/null)" \
    || server=""
  if [[ "$client" == *[Pp]odman* ]]; then
    :
  elif [[ "$server" == *[Pp]odman* ]]; then
    if command -v podman > /dev/null 2>&1; then
      cli=podman
    elif [[ "$os" == Darwin ]]; then
      echo podman-machine
      return
    else
      echo unknown
      return
    fi
  else
    case "$(docker info --format '{{.OperatingSystem}}' 2> /dev/null)" in
      "") echo unknown ;;
      *"Docker Desktop"*) echo docker-desktop ;;
      *) echo docker-engine ;;
    esac
    return
  fi
  rootless="$("$cli" info --format '{{.Host.Security.Rootless}}' 2> /dev/null)" || rootless=""
  if [[ -z "$rootless" ]]; then
    echo unknown
    return
  fi
  remote="$("$cli" info --format '{{.Host.ServiceIsRemote}}' 2> /dev/null)" || remote=false
  if [[ "$remote" == true || "$os" == Darwin ]]; then
    echo podman-machine
  elif [[ "$rootless" == true ]]; then
    echo podman-rootless
  elif [[ "$rootless" == false ]]; then
    echo podman-rootful
  else
    echo unknown
  fi
}

# Docker Compose's version against the stack's floor. Prints the version (or
# what `docker compose version --short` printed) and returns 0 at
# COMPOSE_TESTED or later; 1 below COMPOSE_MIN, which lacks `include:` and
# `depends_on: required:`; 2 in between, which may work but was never run;
# 3 when compose doesn't answer or its version can't be read.
# docs/extending.md#host-tools states the floor.
COMPOSE_MIN=2.20.0
COMPOSE_TESTED=2.38.2
compose_floor() {
  local v
  v="$(docker compose version --short 2> /dev/null)" || return 3
  v="${v#v}"
  v="${v%%[-+]*}"
  echo "$v"
  [[ "$v" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || return 3
  if _version_lt "$v" "$COMPOSE_MIN"; then return 1; fi
  if _version_lt "$v" "$COMPOSE_TESTED"; then return 2; fi
  return 0
}

# The Docker Engine's version against the stack's floor. Prints the version and
# returns 0 at ENGINE_MIN or later; 1 below it, where `docker compose up` refuses
# the health checks' start_interval; 3 with nothing printed when the engine
# doesn't answer, its version can't be read, or it is Podman, which reports its
# own version number behind Docker's socket.
# docs/extending.md#host-tools states the floor.
ENGINE_MIN=25.0.0
engine_floor() {
  local client out v
  client="$(docker --version 2> /dev/null)" || return 3
  out="$(docker version --format '{{.Server.Version}}{{range .Server.Components}} {{.Name}}{{end}}' 2> /dev/null)" \
    || return 3
  if [[ "${client} ${out}" == *[Pp]odman* ]]; then return 3; fi
  v="${out%% *}"
  v="${v#v}"
  v="${v%%[-+]*}"
  [[ "$v" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || return 3
  echo "$v"
  if _version_lt "$v" "$ENGINE_MIN"; then return 1; fi
  return 0
}

# _version_lt A B: true when dotted version A sorts before B.
_version_lt() {
  local IFS=. i
  local -a a b
  read -ra a <<< "$1"
  read -ra b <<< "$2"
  for i in 0 1 2; do
    if ((${a[i]:-0} < ${b[i]:-0})); then return 0; fi
    if ((${a[i]:-0} > ${b[i]:-0})); then return 1; fi
  done
  return 1
}
