# Secrets

Service configuration that must stay private: database passwords, encryption keys, API keys
the stack's own services use. Agent logins are a different category; see
[credentials](credentials.md).

There is no secret-source contract yet. Each consumer reads its secrets from a file or an env
var that setup or an add-on hook writes, and nothing outside the stack fills them in. The stack
secrets sync, which filled some of these files from Bitwarden, was removed in 0.3.14 because no
install used it. Its last version is `compose/bitwarden-broker/secrets_sync.py` at 42ae30f.

## Where secrets live today

| Location | Written by | Read by |
|---|---|---|
| `.env` (generated keys such as `POSTGRES_PASSWORD`, `N8N_ENCRYPTION_KEY`, `LLM_PROXY_ADMIN_TOKEN`) | `scripts/setup.sh` | compose interpolation and `env_file` |
| `<data root>/addons/<short id>/secrets/` (files at 0600, directory at 0700), except for the Bitwarden add-on (rows below) | `scripts/addon.sh configure` and `connect`, through `scripts/lib/addon_store.py` | the add-on's services, through `services.<name>.mounts` |
| `compose/hermes/api-server.env` and `compose/hermes/browser.env` (gitignored; each holds its own generated `API_SERVER_KEY`, and `browser.env` repeats its key as `HERMES_WEBUI_GATEWAY_API_KEY`) | `ensure_hermes_env_files` in `scripts/lib/local-files.sh`, run by `setup.sh`, `make up` and `make ensure-local`; an existing key is kept | `hermes-api-bootstrap` and `hermes-browser-bootstrap`, which copy their file's `API_SERVER_*` values into the profile's `.env` for `hermes`; `hermes-webui` (`browser.env`); API clients of the `api-server` profile (`api-server.env`) |
| `compose/hermes/worker/ssh/id_ed25519` (gitignored SSH private key, mode 600; not a host `.env` secret) | `ensure_hermes_worker_key` in `scripts/lib/local-files.sh`, run by `setup.sh`, `make up` and `make ensure-local`; an existing key is kept | `hermes` only, mounted read-only when `HERMES_TERMINAL_BACKEND` is `ssh` (the default); `hermes-worker` gets the public key |
| `compose/postgres/services/<slug>.env` | `make db-service-add NAME=<slug>` | the shared Postgres provisioner and the integration using that schema |
| Files named by `*_FILE` variables (`TWENTY_ENCRYPTION_KEY_FILE`, `TWENTY_DB_PASSWORD_FILE`, `LLM_PROXY_FALLBACKS_FILE`) | the user or setup | the service that variable belongs to |
| Files named by `LLM_BINDING_API_KEY_FILE`, `LIGHTRAG_LLM_BINDING_API_KEY_FILE` and `EMBEDDING_BINDING_API_KEY_FILE`, in place of the matching `*_API_KEY` | the user | `llm-proxy`, at start and again on SIGHUP or `POST /admin/reload` |
| `<data root>/web-browser/secrets/` (`agent`, `credentials` and `viewer` client tokens; `viewer` is also the noVNC viewer password; files at 0600, directory at 0700) | `scripts/web-browser-secrets.sh`, run by `setup.sh` and `make ensure-local`; an existing non-empty file is kept | `web-browser` (all three), the Hermes bootstrap containers (`agent`), `bitwarden-broker` (`credentials`) |
| `<BITWARDEN_HOST_DATA_DIR>/secrets/` (default `./data/addons/bitwarden`, not moved by `ASSISTANT_DATA_ROOT`): `<slug>/client_id`, `client_secret` and `master_password` for each account; for local mode, the same three under `local/` and a copy of the CA certificate at `local/tls/ca.crt`. Files at 0600 except the certificate | `make vault-add`; `bitwarden-setup` (`make vault-init`) for `local/` | `bitwarden-broker` (read-only) and `bitwarden-setup` |
| `<BITWARDEN_HOST_DATA_DIR>/local/`: `admin_token` (the plaintext Vaultwarden admin token), `vaultwarden/admin_token.phc` (its Argon2id hash), `tls/ca.key` and `tls/server/server.key` with their certificates. Token, hash and keys at 0600 | `bitwarden-setup` (`make vault-init`) | `bitwarden-setup` mounts the whole folder; `vaultwarden` mounts only `vaultwarden/` (the hash); `vaultwarden-tls` mounts only `tls/server/`. The broker mounts none of it |
| `broker-api/api-token` under `BITWARDEN_HOST_DATA_DIR` (default `./data/addons/bitwarden`) | `scripts/vault.sh api-token`, run by `setup.sh` and `make ensure-local` whether or not the Bitwarden add-on is on | `bitwarden-broker` and `hermes`, which mount the `broker-api/` folder read-only |

## Rules a secret source must follow

These come from the removed sync and stay as requirements for whatever replaces it:

- Consumers declare the secrets they need; the source doesn't know where they land. No mapping
  table from item names to file paths.
- Write only when a value changed, through a temp file in the same folder, at mode 0600.
- Never create a missing file, and skip symbolic links.
- Refuse a name that maps to two files.
- Log names, never values.
- Refuse a value that compose's `env_file`, a shell and Python would read back differently:
  `$`, a backtick, `\`, quotes, `#`, leading or trailing whitespace, or a control character.
- Reload a consumer only when a file it reads changed.
