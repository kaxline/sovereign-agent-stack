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
