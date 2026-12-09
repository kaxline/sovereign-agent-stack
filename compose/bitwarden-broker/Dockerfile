# Bitwarden broker: the bw native build plus the stdlib broker package.
# Also the image for bitwarden-setup.
# python3-cryptography and python3-argon2 are for bitwarden-setup's local mode
# (setup/vw_register.py, setup/tls.py and the admin token).
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS bw

# Digests are GitHub's asset digests for the cli-v${BW_CLI_VERSION} release
# (gh api repos/bitwarden/clients/releases/tags/cli-v<version>). Change all
# three together.
ARG BW_CLI_VERSION=2026.11.1
ARG BW_SHA256_ARM64=6e85ed7939414a768a58aa40fff53e2ba79584bb7de73e47b97b206bfb532497
ARG BW_SHA256_X64=4c074b8d7a4365075d6628a224f65f29e6797d806b0896850973997464346622
ARG TARGETARCH

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/*

# The x64 asset carries no architecture in its name. From 2026.11.0 the
# commercial-license zips (the build used before) carry a `bit` prefix.
WORKDIR /tmp
RUN set -eu; \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      arm64) asset="bw-bit-linux-arm64-${BW_CLI_VERSION}.zip"; sum="${BW_SHA256_ARM64}" ;; \
      amd64) asset="bw-bit-linux-${BW_CLI_VERSION}.zip"; sum="${BW_SHA256_X64}" ;; \
      *) echo "no bw build for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o "$asset" "https://github.com/bitwarden/clients/releases/download/cli-v${BW_CLI_VERSION}/${asset}"; \
    echo "${sum}  ${asset}" | sha256sum -c -; \
    unzip -q "$asset" bw; \
    install -m 0755 bw /usr/local/bin/bw

FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

ARG BW_CLI_VERSION=2026.11.1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates python3 python3-websockets \
       python3-cryptography python3-argon2 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=bw /usr/local/bin/bw /usr/local/bin/bw
RUN v="$(bw --version)"; echo "$v" >&2; test "$v" = "${BW_CLI_VERSION}"

COPY --chmod=0755 entrypoint.sh /app/entrypoint.sh
COPY broker /app/broker
COPY setup /app/setup

# The root filesystem is read-only at run time; /tmp and /run/bitwarden-sync
# are tmpfs mounts. Compose runs both services as HERMES_UID:HERMES_GID, which
# need no passwd entry: HOME is /tmp.
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
USER 1000:1000

ENTRYPOINT ["/app/entrypoint.sh"]
