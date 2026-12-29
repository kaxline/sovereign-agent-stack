# The stack's browser provider: Debian's Chromium, headful on an Xvfb display,
# behind the CDP gateway in gateway/ (docs/contracts/browser.md). The viewer is
# x11vnc on the same display behind noVNC, so a person can sign in to a site
# once or finish a CAPTCHA the agent stopped at.
#
# Same base digest as compose/bitwarden-broker (a manifest list: arm64 and
# amd64). Debian's chromium is a security-supported package, so the Chromium
# version follows the base image rather than a pin of ours. So does websockets:
# trixie's python3-websockets is 15.0.1, and gateway/server.py is written for
# the (connection, request) handshake of websockets 14 and later.
#
# The gateway stage is the CDP gateway alone. scripts/test-web-browser-gateway.py
# builds it (--target gateway) to run its proxy checks when the full image is
# not built, and the full image starts from it, so the checks see the same
# python3, websockets and gateway code.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS gateway

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-websockets \
    && rm -rf /var/lib/apt/lists/*

COPY gateway /app/gateway

# The web_browser_profile volume's mount point. An empty volume takes its owner
# and mode from this directory; without it Docker makes the volume root's at
# 0755 and Chromium can't write its profile. Mode 1777 because HERMES_UID is
# chosen at run time; the volume is mounted in this container only.
RUN install -d -m 1777 /profile

FROM gateway

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       ca-certificates chromium chromium-sandbox fonts-liberation novnc websockify x11vnc xvfb \
    && rm -rf /var/lib/apt/lists/*

COPY --chmod=0755 entrypoint.sh /app/entrypoint.sh

# The root filesystem is read-only at run time. /tmp is a tmpfs; the Chromium
# profile is the web_browser_profile volume at /profile. Compose runs the
# service as HERMES_UID:HERMES_GID, which needs no passwd entry.
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    WEB_BROWSER_CHROMIUM=/usr/bin/chromium \
    WEB_BROWSER_PROFILE_DIR=/profile \
    WEB_BROWSER_SECRETS_DIR=/run/secrets \
    WEB_BROWSER_DISPLAY=:99
WORKDIR /app
USER 1000:1000

ENTRYPOINT ["/app/entrypoint.sh"]
