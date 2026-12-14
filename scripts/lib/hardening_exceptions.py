"""Services that run without the `hardened` block (read-only root, no
capabilities, no-new-privileges), with the reason for each.

scripts/test-compose-hardening.py asserts that every service in the rendered
config either has the block or is listed here, and that nothing listed here has
it (so a hardened service leaves the list). The same reason sits in a comment
beside the service in its compose file. "Observed" means the image was run as a
throwaway container with --read-only --cap-drop ALL --security-opt
no-new-privileges and a /tmp tmpfs on 2026-12-14. "Untested" means it was not
run that way.
"""

EXCEPTIONS = {
    # Hermes runs under s6-overlay as root: cont-init scripts patch the image
    # and write /etc, /opt and /run, and the worker key install needs root.
    "hermes": "s6-overlay as root; cont-init overlays write the image filesystem (untested)",
    "hermes-webui": "entrypoint patches and writes the image filesystem as root (untested)",
    "hermes-worker": "sshd needs root, setuid and /run writes (untested)",
    "hermes-api-bootstrap": "one-shot that writes profile files into /opt/data; not a long-lived service (untested)",
    "hermes-browser-bootstrap": "extends hermes-api-bootstrap; same reason",
    "db-provision": "one-shot psql provisioning from the postgres image (untested)",
    # Databases and stores whose entrypoints chown and chmod their data
    # directories as root before dropping to their own user.
    "postgres-db": "observed: entrypoint chmods /run/postgresql and chowns the data directory, which fail read-only and without CHOWN",
    "twenty-db": "observed: postgres entrypoint chmods /run/postgresql and switches user, which fail read-only and without capabilities",
    "twenty-redis": "observed: entrypoint's setpriv user switch fails without SETUID/SETGID",
    "neo4j": "observed: entrypoint chowns /var/lib/neo4j, which fails read-only and without CHOWN",
    "valkey": "redis-compatible entrypoint drops root; the redis image failed read-only without SETUID (valkey untested)",
    "lightrag": "upstream image writes its working directory and caches; needs a run with a real config (untested)",
    "ollama": "writes /root/.ollama and runs as root (untested)",
    "ollama-pull": "one-shot ollama client (untested)",
    # Upstream web apps that write at start.
    "searxng": "observed: entrypoint copies a template to /etc/searxng/settings.yml when missing and caches under /var/cache",
    "actual-server": "observed: migrations mkdir under /app and /data; needs a run with a data volume (untested with one)",
    "vikunja": "writes /app/vikunja/files and its database path; the observed run stopped on config before that (untested)",
    "vikunja-proxy": "nginx: entrypoint renders templates into /etc/nginx/conf.d, which fails read-only (observed on nginx 1.30)",
    "vaultwarden": "writes /data and its rocket temp files; needs a run with a data volume (untested)",
    "vaultwarden-tls": "nginx: entrypoint renders templates into /etc/nginx/conf.d, which fails read-only (observed on nginx 1.30)",
    "twenty-server": "writes .local-storage and generated config under /app (untested)",
    "twenty-worker": "same image as twenty-server (untested)",
    "n8n": "writes /home/node/.n8n and runs as node with a root entrypoint (untested)",
    "n8n-import": "one-shot n8n CLI import (untested)",
    "gpt-researcher": "upstream API server writes outputs/ and logs/ under /usr/src/app; only n8n uses it (untested)",
    "opencode": "OpenCode writes its config, state and git worktrees under the home and workspace paths (untested)",
    "signal-cli": "observed: --version runs read-only, but the daemon writes /var/lib/signal-cli and the JVM needs an exec /tmp; already runs as a non-root user (untested as a daemon)",
}
