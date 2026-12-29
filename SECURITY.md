# Security Policy

## Supported versions

This is a **local development** stack. It is not hardened for internet-facing deployment.

| Component | Exposure | Auth |
|---|---|---|
| Hermes dashboard | `127.0.0.1:9119` | HTTP basic auth (`HERMES_DASHBOARD_PASSWORD`) |
| Hermes WebUI | `127.0.0.1:8787` | Relies on loopback bind + gateway API key |
| Hermes API | `127.0.0.1:8643` | Bearer token (`compose/hermes/api-server.env`) |
| Hermes gateway | `127.0.0.1:8642` (`HERMES_GATEWAY_PORT`); listens only under `HERMES_GATEWAY_TOPOLOGY=multiplex` | Per-profile bearer keys on `/p/<profile>/`; the default profile's `API_SERVER_KEY` in `data/hermes/.env` reaches its full toolset |
| Hermes browser gateway | compose-internal `:8644` | Bearer token (`compose/hermes/browser.env`) |
| SearXNG | `127.0.0.1:8080` | Shared secret (`searxng/settings.local.yml`) |
| LightRAG | `127.0.0.1:9621` | API key (`LIGHTRAG_API_KEY`) |
| Neo4j | `127.0.0.1:7474` (Bolt `127.0.0.1:7687`) | Username/password |
| n8n | `127.0.0.1:5678` | Owner account (first login) |
| OpenCode | `127.0.0.1:4096` | HTTP basic auth |
| opencode-mcp (optional) | compose-internal `:8000` | None — keep unpublished; Hermes-only |
| GPT Researcher | `127.0.0.1:8000` | None (loopback-only) |
| Ollama (optional) | `127.0.0.1:11434` (`OLLAMA_HOST_PORT`) | None (loopback-only) |
| llm-proxy inference | compose-internal `:4000` | Placeholder `local-llm`; real keys stay on this service |
| llm-proxy admin | `127.0.0.1:4001` | Bearer `LLM_PROXY_ADMIN_TOKEN`; updates stay in memory |
| postgres-db (optional) | compose-internal `:5432` on the internal `db` network | Per-role passwords (`DB_*_PASSWORD`); no host publish |
| sql-mcp-ro / sql-mcp-rw (optional) | compose-internal `:8000` on the internal `db` network | None at the MCP layer; Postgres roles `agent_ro` / `agent_rw` bound what each can do |
| caldav-mcp (optional) | compose-internal `:8080` | Per-request CalDAV credentials from Hermes MCP headers; no host publish |
| vikunja-proxy (optional) | `127.0.0.1:3456` | `/login-local` signs any local caller in as the managed account (by design); refuses non-localhost host names and cross-site fetches |
| twenty-server (optional) | `127.0.0.1:3000` (`TWENTY_PORT`) | Twenty accounts; its MCP takes an API key bearer ([docs/crm.md](docs/crm.md)) |
| actual-server (optional) | `127.0.0.1:5006` (`ACTUAL_PORT`) | The server password in `<data root>/addons/actual/secrets/server_password`; actual-mcp-ro / actual-mcp-rw have no auth and share the `budget` network only with `hermes`, actual-server and the two share fronts |
| actual-mcp-ro-share / actual-mcp-rw-share (optional) | `127.0.0.1:5007` (`ACTUAL_MCP_RO_PORT`) and `127.0.0.1:5008` (`ACTUAL_MCP_RW_PORT`) | Bearer token in `<data root>/addons/actual/share/ro.token` or `rw.token`, compared in constant time; they forward to actual-mcp-ro / actual-mcp-rw on the `budget` network ([docs/budget.md](docs/budget.md)) |
| home-assistant (optional) | no port and no container; `hermes` connects out to the address you give | The long-lived access token of a non-administrator user ([docs/home-assistant.md](docs/home-assistant.md)) |
| detector (optional) | `127.0.0.1:8790` (`DETECTOR_PORT`); compose-internal `:8000` for detector-mcp | Bearer token in `<data root>/addons/detector/secrets/http_token` on the published port; none on the internal one |
| client-gateway (optional) | `127.0.0.1:8650` (`CLIENT_GATEWAY_PORT`) | Bearer `CLIENT_API_TOKEN` on the WebSocket upgrade, and, when the client sends an `Origin` header, one listed in `CLIENT_API_ALLOWED_ORIGINS` |
| vikunja (optional) | compose-internal `:3456`; also on the internal `db` network | Vikunja accounts (sign-up off by default); MCP needs a scoped API token |
| signal-cli (optional) | compose-internal `:8080` | None — HTTP JSON-RPC has no auth; keep unpublished |
| web-browser (optional) | compose-internal `:9222` (CDP) on the internal `browser` network; the noVNC viewer on `127.0.0.1:6080` (`WEB_BROWSER_VIEWER_PORT`) | One token per CDP client (`agent`, `credentials`) compared in constant time; refuses an `Origin` header, whole-jar cookie and storage reads, and `file:`/browser-internal URLs. The viewer asks for the password in `data/web-browser/secrets/viewer` (`make web-browser-viewer` prints both) and does not start when that file is empty |
| bitwarden-broker (optional) | `:8099` on the internal `credentials` network, which only `hermes` joins; Unix socket in a tmpfs only it mounts; reaches Bitwarden's servers and the host on `bitwarden-egress`, which only it joins | A bearer token from `broker-api/api-token`, which `hermes` mounts read-only, so agent code in `hermes` can call the API; no route returns a password, code or session key. The socket takes manual unlocks and locks and answers `/health`; only the broker mounts it |
| bitwarden-setup (optional, one-shot) | no port; its own network plus the internal `vault` network | Your master password in a hidden prompt, held for one run; listens on no port, shares only the internal `vault` network and no volume with `hermes` |
| vaultwarden (optional) | `127.0.0.1:8222` (`VAULTWARDEN_PORT`) as `https://vaultwarden.localhost:8222`, HTTPS through `vaultwarden-tls` with the local CA; Vaultwarden itself only on the internal `vault-backend` network | Vaultwarden accounts, sign-ups off; admin page behind a generated token. `hermes` and the broker cannot reach it directly |
| vaultwarden-tls (optional) | compose-internal `:443` as `vaultwarden.vault.internal` on the internal `vault` network | TLS from a private CA that the broker, `bitwarden-setup` and the user's browser trust, name-constrained to `vaultwarden.vault.internal` and `vaultwarden.localhost`; sets `X-Real-IP` from the connecting address so Vaultwarden's login rate limit can't be bypassed |

## Reporting vulnerabilities

If you discover a security issue in this repository, please open a private advisory or contact the maintainers directly. Do not open public issues for undisclosed vulnerabilities.

## Local-dev defaults

`./scripts/setup.sh` generates random passwords and API keys. Treat them as secrets on your machine.

**Do not:**

- Expose n8n, SearXNG, GPT Researcher, or Hermes to the public internet without authentication and rate limiting.
- Commit `.env`, `compose/hermes/api-server.env`, `compose/hermes/browser.env`, `compose/postgres/services/*.env` (includes Vikunja's database login), `n8n/demo-data/credentials/*.json`, `searxng/settings.local.yml`, `opencode/opencode.local.json`, `docker-compose.override.yml`, or anything under `data/`.
- Reuse one `API_SERVER_KEY` across Hermes profiles. Keys are scoped per profile and a shared key fails closed, so give `compose/hermes/api-server.env` and `compose/hermes/browser.env` distinct values.
- Point `OPENCODE_WORKSPACE_HOST` at `$HOME` or `/` — OpenCode and Hermes have full read/write access to coding roots.
- Use `make coding-root-add DIR=...` to grant broad parents lightly; prefer the specific repo path. Never add `/` or `$HOME` alone (the script refuses those).
- Use `make context-root-add DIR=...` the same way: read-only notes mounts still expose everything under that path to Hermes. Never add `/` or `$HOME` alone.
- Publish the signal-cli HTTP port to the LAN. The daemon has no authentication; anyone who can reach it can send as your linked Signal account. This stack keeps it compose-internal only.
- Publish the caldav-mcp HTTP port. Calendar credentials travel as MCP headers from Hermes; keep the sidecar compose-internal.
- Publish `postgres-db` or the `sql-mcp-*` ports, or attach other services to the `db` network without a reason. The SQL MCP sidecars have no authentication of their own; network membership is what keeps them Hermes-only. If you must reach Postgres from the host, bind `127.0.0.1` in `docker-compose.override.yml`.
- Put `DB_DATA_DIR` in a cloud-synced folder.
- Add a Bitwarden account with `SCOPE=all` (`make vault-add`, stored as `scope` on the account). The agent can then fill every login in that vault, and code it runs in the browser can read each filled password. Keep the scope to one folder or collection (`make doctor` warns about `all`).
- Add your personal account with `UNLOCK=stored` (`make vault-add`, stored as `unlock` on the account) unless you accept that the broker holds the key to your whole vault; the `folder:` scope only limits what it lists and fills. Prefer `collection:` with a separate member account. See [docs/bitwarden.md](docs/bitwarden.md#unlock).
- Publish the Vaultwarden port beyond `127.0.0.1`. The web vault holds what you store in local mode, with no other copy unless you back it up (`scripts/vault.sh backup DIR`).

**Do:**

- Keep the root `.env` on the host. Compose interpolates `${VAR}` from it and does not mount the file into containers. Each service lists the environment keys it reads. A new secret in `.env` stays out of every container until that service's list includes it. The Hermes dashboard password remains in the `hermes` process environment because the dashboard and the agent share that container.
- Run Hermes shell and file tools on `hermes-worker` (`HERMES_TERMINAL_BACKEND=ssh`, the default). That container has no secrets, no host port, and no `data/hermes` mount. The SSH private key lives only on `hermes`, outside `/opt/data`. `terminal.env_passthrough` is unset and the worker ignores forwarded environment. `/opt/projects` stays read-only on `hermes` so the in-process project library can list it; writes go to the worker. `bot_desktop.placement` is `gateway`, so the browser stays in `hermes`. Move leftover coding or context binds in `docker-compose.override.yml` from `hermes` to `hermes-worker` (`make ensure-local` does this for roots listed in `.env`). See [docs/hermes.md](docs/hermes.md).
- Treat `HERMES_TERMINAL_BACKEND=local` as an escape hatch for debugging or a machine that cannot run the extra container. It does not start the worker, and it mounts the workspace read-write on `hermes`. That container also holds the dashboard password and profile secrets, so the shell is no longer isolated from them. Switch back to `ssh` when you are done.
- Send model calls through `llm-proxy`. LightRAG, GPT Researcher, OpenCode, and Hermes use the placeholder `local-llm`. `LLM_BINDING_API_KEY`, `LIGHTRAG_LLM_BINDING_API_KEY`, and `EMBEDDING_BINDING_API_KEY` are interpolated only into the proxy. The inference port is not published. The admin API is on `127.0.0.1` and keeps pushed keys in memory only.
- Treat a cloud fallback upstream (`LLM_PROXY_FALLBACKS_FILE` or `fallbacks` in an admin push) as consent to send prompts to that provider. With a local primary, every request made while the local server is down goes there. Keep the fallbacks file outside `.env`, as you would a key file.
- Publish host ports on `127.0.0.1` only. Every port in the table above is bound that way. A LAN client needs an SSH tunnel.
- Shadow every secret under `OPENCODE_WORKSPACE_HOST` (and any `CODING_EXTRA_ROOTS`) if you mount a parent folder of many projects. A parent mount exposes each project's `.env` to the agent; mounting `compose/opencode/blank` read-only over each one leaves it reading an empty file and unable to overwrite the real one. Keep those machine-specific mounts in `docker-compose.override.yml` (gitignored). See [docs/opencode.md](docs/opencode.md).
- Re-run setup or rotate secrets if you suspect leakage.
- Set a strong `HERMES_DASHBOARD_PASSWORD`. As of agent 0.20.0 the dashboard will not bind a non-loopback interface without an auth provider, so basic auth has to be there for the healthcheck to pass. Move to OAuth (`hermes dashboard register`) if Hermes is reachable beyond localhost.
- Keep the Hermes LightRAG MCP allowlist as a security boundary for unattended API sessions (five read-oriented tools). The bootstrap drops unfiltered clone duplicates so nothing routes around it.
- Keep CalDAV calendars off unattended sessions. The `caldav` add-on reads personal data, so the manifest rules keep `caldav-<slug>` off `api-server` and out of cron toolsets. Account passwords live in the add-on store, `data/addons/caldav/secrets/` (mode 600). Bootstrap writes `${CALDAV_<SLUG>_PASSWORD}` into the MCP headers and the secret into each profile's `.env` under `data/hermes/`. The password is still in that tree — treat it like a password store — but config dumps no longer include it. See [docs/calendar.md](docs/calendar.md).
- Treat a Home Assistant token as control of the home, even for one connected read-only. Home Assistant doesn't enforce read-only: a normal user's token reaches every entity through the REST API, exposed or not. The token is in the `hermes` container (`data/hermes/.env` and the `browser` profile's `.env`), where `browser_exec` code runs, as does the shell under `HERMES_TERMINAL_BACKEND=local`. A web page that got the agent to run code there could unlock a door. With write access, everything exposed to Assist is controllable with no approval prompt, including what you expose later. A cron job whose own `enabled_toolsets` names no MCP server gets every home on its profile. Over `http` the token crosses the network unencrypted. Deleting the token in Home Assistant ends its access. See [docs/home-assistant.md](docs/home-assistant.md#security).
- Keep Hermes' Vikunja access split by token scope. `make todo-init` mints a read-only token (list/read scopes only) for `api-server` and a read/write token without account, webhook, sharing, or team scopes for the dashboard and WebUI. Vikunja enforces the scopes server-side and `make doctor` fails if `api-server` holds an instance's read/write token. The tokens and the generated account password sit in the add-on store, `data/addons/vikunja/secrets/` (mode 600), and the bootstrap copies each profile's token into that profile's `.env` under `data/hermes/` as `TODOS_<SLUG>_KEY` (same caveat as the CalDAV credentials). Revoke them in Vikunja under Settings → API Tokens. The web app itself has no password to type: `vikunja-proxy` signs in anything that reaches `127.0.0.1:3456` with the login map in `data/addons/vikunja/proxy/login-map.conf`, which that container mounts read-only. Don't publish that port beyond loopback. `todo.sh key create` makes a per-person token (`member:<name>:ro|rw`) and `key revoke` refuses any other token. See [docs/todo.md](docs/todo.md).
- Keep the shared database's boundaries in Postgres grants. `agent_ro` (Hermes `api-server`) can only `SELECT`; `agent_rw` (dashboard, WebUI) can also create and write in schema `agent`; each integration's `svc_<slug>` role writes only its own schema. `db-provision` re-asserts these on every start, the bootstrap keeps `api-server` off `sql-mcp-rw`, and `make doctor` probes that `agent_ro` is denied writes. The `db` network is internal and excludes `hermes-worker`, so the agent's shell cannot reach Postgres or the sidecars. This split bounds what the model's SQL tool can do. It is not a sandbox against code running inside the `hermes` container, which is on the `db` network (same caveat as the CalDAV credentials in `data/hermes`). Service passwords live in gitignored `compose/postgres/services/*.env`; `make db-backup` dumps are mode 600 and contain your data. See [docs/database.md](docs/database.md).
- Keep OpenCode / `coding_*` MCP **off** the Hermes `api-server` profile. Coding tools mutate host repos; they are registered only on default + browser when `OPENCODE_MCP_ENABLED=1`.
- Enable SearXNG rate limiting (`--profile searxng-prod`) if the instance is shared on a LAN.
- Treat `SIGNAL_CLI_DATA_DIR` (linked session data) like a password, and keep `SIGNAL_ALLOWED_USERS` tight when Signal is enabled.
- Keep only logins you are willing to have the agent use in its Bitwarden folder or collection, and keep weak passwords out of it. The broker writes the value into the page, which code the agent writes can read; origin binding and digest redaction keep it off the wrong pages and out of model output. Whoever holds a fill's redaction entry (gateway memory, any caller of the broker's `/fill`) can test guesses offline, so a short or guessable password is recoverable from it; fingerprints are truncated to 20 bits so the entry alone does not determine a long random one. The add-on's absence from `api-server` and cron covers the vault tools; code the agent runs in `hermes` (`browser_exec`) can call the broker API on any profile and in cron. Treat `data/addons/bitwarden/` (`BITWARDEN_HOST_DATA_DIR`) and `scripts/vault.sh backup` folders like a password store. See [docs/bitwarden.md](docs/bitwarden.md#what-the-agent-can-and-cannot-see).

## Dependency updates

Container images are pinned to version tags in the compose files (`docker-compose.yml` and `addons/<id>/compose.yml`) and `.env.example`. Bump deliberately, re-run `make doctor`, and monitor upstream CVEs for production-like deployments.
