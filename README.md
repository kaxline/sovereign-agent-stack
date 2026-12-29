# Local Agent Stack

A Docker Compose stack that runs a **capable AI agent on your own machine**, private by default, with no cloud service needed for inference. It wires together chat, web search, knowledge graphs, workflow automation, and coding agents. A desktop launcher for non-technical users is on the roadmap.

## Quick start

```bash
./scripts/setup.sh          # secrets, data/, COMPOSE_PROFILES=core
make doctor                 # Docker, ports, model server from inside a container
# Start a host model server (OpenAI-compatible or Ollama) — or use --ollama
make up
```

Open **[http://localhost:8787](http://localhost:8787)** (Hermes WebUI). Dashboard: [http://localhost:9119](http://localhost:9119).

Zero-config demo (CPU Ollama in Docker):

```bash
./scripts/setup.sh --ollama
make up
docker compose run --rm ollama-pull
```

On Apple Silicon, Docker cannot reach the GPU. Prefer a **host** model server (LM Studio, host Ollama, llama.cpp, …) if you care about speed; the `ollama` profile exists as a self-contained demo path.

## Architecture

```mermaid
flowchart TB
  subgraph host [Host]
    LLM["Model server (OpenAI-compatible or Ollama)"]
    Desktop["Desktop launcher roadmap"]
  end
  subgraph core [core profile]
    Hermes[hermes]
    WebUI[hermes-webui]
    Searx[searxng]
    McpSearx[mcp-searxng]
  end
  subgraph rag [rag profile]
    LightRAG[lightrag]
    Neo4j[neo4j]
    LragMcp[lightrag-mcp]
  end
  subgraph calendar [calendar profile]
    CaldavMcp[caldav-mcp]
  end
  subgraph todo [todo profile]
    Vikunja[vikunja]
    PgDb[postgres-db]
  end
  subgraph tools [automation / coding]
    N8n[n8n]
    OpenCode[opencode]
    Gptr[gpt-researcher]
  end
  Desktop -.-> core
  LLM --> Hermes
  LLM --> LightRAG
  Hermes --> McpSearx
  Hermes --> LragMcp
  Hermes --> CaldavMcp
  Hermes --> Vikunja
  Vikunja --> PgDb
  WebUI --> Hermes
```

The diagram shows the core and the first add-ons. The [Profiles](#profiles) table lists every profile.

## Profiles

Each optional service has a switch in `.env`, its `*_ENABLED` flag. `make up`
(through `make ensure-local`) adds the service's profile to `COMPOSE_PROFILES`
when the flag is `1` and removes it when the flag is `0`, and Hermes registers
the service's tools from the same flag. `make services` lists every flag and
whether its profile is on.

| Profile | Flag | What you get |
|---|---|---|
| **`core`** (default) | | Hermes agent, Hermes WebUI, SearXNG, mcp-searxng |
| **`rag`** | `LIGHTRAG_MCP_ENABLED` | LightRAG + Neo4j knowledge graph + MCP sidecar |
| **`neo4j`** | `NEO4J_ENABLED` | Neo4j alone, without LightRAG. `rag` starts it too |
| **`calendar`** | `CALDAV_MCP_ENABLED` | CalDAV calendars via caldav-mcp (multi-account) |
| **`automation`** | `AUTOMATION_ENABLED` | n8n + GPT Researcher |
| **`research`** | `GPTR_MCP_ENABLED` | GPT Researcher deep research as Hermes tools, without n8n ([docs/gpt-researcher.md](docs/gpt-researcher.md)) |
| **`coding`** | `OPENCODE_MCP_ENABLED` | OpenCode AI coding agent + Hermes coding delegation (opencode-mcp). On by default: setup writes `OPENCODE_MCP_ENABLED=1`; set it to `0` to leave it out ([docs/opencode.md](docs/opencode.md)) |
| **`db`** | `SQL_MCP_ENABLED` | Shared Postgres for integrations and the agent + SQL MCP (read-only on the API profile) |
| **`todo`** | `VIKUNJA_LOCAL_ENABLED` | Bundled Vikunja todo lists (web app + built-in MCP), stored in the shared Postgres |
| **`todo-mcp`** | `VIKUNJA_MCP_ENABLED` | Registers each Vikunja instance, bundled or remote, with Hermes; starts nothing ([docs/todo.md](docs/todo.md)) |
| **`crm`** | `TWENTY_LOCAL_ENABLED` | Local Twenty CRM (web app + built-in MCP), about 1.8 GiB of RAM. Remote Twenty workspaces need only `TWENTY_MCP_ENABLED` ([docs/crm.md](docs/crm.md)) |
| **`crm-mcp`** | `TWENTY_MCP_ENABLED` | Registers each Twenty workspace, local or remote, with Hermes; starts nothing ([docs/crm.md](docs/crm.md)) |
| **`budget`** | `ACTUAL_MCP_ENABLED` | Actual Budget files as Hermes tools, read-only until a budget is bound for writes ([docs/budget.md](docs/budget.md)) |
| **`budget-local`** | `ACTUAL_LOCAL_ENABLED` | A local Actual Budget server for the `budget` add-on |
| **`budget-share`** | `ACTUAL_HOST_PORTS_ENABLED` | Publishes the `budget` add-on's two MCP servers on loopback ports, each behind a bearer token, set with `addon.sh configure actual` ([docs/budget.md](docs/budget.md)) |
| **`email`** | `EMAIL_ENABLED` | Read-only search over IMAP accounts, indexed in a container ([docs/email.md](docs/email.md)) |
| **`email-drafts`** | `EMAIL_DRAFTS_ENABLED` | Hermes queues drafts that are saved to the account's Drafts mailbox over IMAP; nothing is sent |
| **`email-alias`** | `EMAIL_ALIAS_ENABLED` | Hermes makes a separate SimpleLogin or addy.io alias for each site it signs up to ([docs/email-aliases.md](docs/email-aliases.md)) |
| **`home-assistant`** | `HOME_ASSISTANT_ENABLED` | Your own Home Assistant as Hermes tools, read-only unless you choose write access; starts nothing ([docs/home-assistant.md](docs/home-assistant.md)) |
| **`mail`** | `MAIL_MCP_ENABLED` | Read-only search over Apple Mail, indexed on the host |
| **`mail-drafts`** | `MAIL_DRAFTS_ENABLED` | Hermes queues drafts for Mail's Drafts folder |
| **`messages`** | `MESSAGES_MCP_ENABLED` | Read-only iMessage/SMS history, indexed on the host |
| **`bitwarden`** | `BITWARDEN_ENABLED` | Browser sign-ins with logins from Bitwarden, filled by a broker so the gateway never holds the password ([docs/bitwarden.md](docs/bitwarden.md)) |
| **`vault`** | `BITWARDEN_LOCAL_ENABLED` | A local Vaultwarden for the Bitwarden add-on, set up by `make vault-init` |
| **`signal`** | `HERMES_SIGNAL_ENABLED` | signal-cli daemon for Hermes ([docs/signal.md](docs/signal.md)) |
| **`buzz`** | `HERMES_BUZZ_ENABLED` | Hermes joins a Buzz community; no extra container ([docs/buzz.md](docs/buzz.md)) |
| **`detector`** | `DETECTOR_ENABLED` | AI-writing scores from Pangram or GPTZero for Boundary; each check costs money on the provider account ([docs/detector.md](docs/detector.md)) |
| **`detector-agent`** | `DETECTOR_AGENT_ENABLED` | The detector's `check_text` tool for Hermes |
| **`web-browser`** | `WEB_BROWSER_ENABLED` | A headful Chromium the default and `browser` profiles drive, with a noVNC viewer for signing in ([docs/hermes.md](docs/hermes.md#browser-tools)) |
| **`ollama`** | `OLLAMA_ENABLED` | Bundled Ollama + demo model pull |
| **`searxng-prod`** | `SEARXNG_PROD_ENABLED` | Valkey + rate limiting for SearXNG |
| **`search-gate`** | `SEARCH_GATE_ENABLED` | One SearXNG engine at a time ([docs/searxng.md](docs/searxng.md#search-gate)) |
| **`client-gateway`** | none; add it to `COMPOSE_PROFILES` | ACP over a WebSocket for Boundary and other ACP clients ([compose/client-gateway/ACP.md](compose/client-gateway/ACP.md)) |

`bitwarden-tools` is internal: scripts start it.

`./scripts/setup.sh --rag --calendar` sets the flags and runs any first-time
setup a service needs (secrets, config files), so use it the first time you
turn a service on. After that, flip the flag and run `make up`.

The sync removes a profile only if it added that profile itself, which it
records in `COMPOSE_PROFILES_MANAGED`. A profile you wrote into
`COMPOSE_PROFILES` by hand while its flag is `0` keeps running, and `make up`
prints a warning until you set the flag or remove the profile. Profiles with no
flag, such as `core` or one from your own override file, are never changed.

## Security model (what the extra wiring buys you)

- **Localhost binds** for SearXNG, GPT Researcher, and the Hermes dashboard/API/WebUI. Nothing is LAN-exposed by default.
- **Hermes LightRAG MCP allowlist:** unattended API sessions get five read-oriented tools out of seventeen, and the bootstrap **drops unfiltered clone duplicates** so a `--clone`d profile cannot route around the allowlist.
- **CalDAV calendars stay attended:** calendar is personal data, so `caldav-<slug>` is registered on the dashboard and WebUI profiles only, never on the unattended API profile or in cron jobs. Account passwords live in the add-on store under `data/addons/caldav/secrets/` and are referenced from Hermes MCP headers under `data/hermes/`.
- **Home Assistant is read-only by choice of tools, not by token:** a read-only home gets no control tools, but Home Assistant has no read-only token, so code that runs in `hermes` can use the token to control devices. The API profile gets no home. See [docs/home-assistant.md](docs/home-assistant.md#security).
- **Vikunja token scopes:** unattended API sessions get a read-only Vikunja token (12 list/read tools); the dashboard and WebUI get read/write. Vikunja enforces the scopes itself. The web app needs no password: a loopback-only proxy signs you in (`make todo-open`).
- **Per-profile API keys** for the Hermes `api-server` and `browser` gateways. Sharing one key fails closed.
- **OpenCode secret shadowing:** mount `compose/opencode/blank` over project `.env` files via gitignored `docker-compose.override.yml`.
- Setup writes secrets into **gitignored** overlays (`searxng/settings.local.yml`, Hermes `*.env`) and leaves tracked templates alone.

See [SECURITY.md](SECURITY.md).

## Prerequisites

- Docker Compose v2 (Linux, macOS, Windows/WSL2)
- bash and the base system's tools. Setup needs no host `python3` or `node`; `make` runs the shortcuts in [Commands](#commands). See [docs/extending.md](docs/extending.md#host-tools)
- A model server: any OpenAI-compatible API on the host (LM Studio, llama.cpp, vLLM, …), host Ollama, or the `ollama` profile

> **#1 gotcha:** inside a container, `localhost` is the container. Reach the host as `host.docker.internal`. The host server must listen beyond localhost (LM Studio: **Serve on Local Network**; Ollama: `OLLAMA_HOST=0.0.0.0`).

**Recommended:** 16 GB RAM when running a local 7–35B model beside the stack.

## Docs

| Doc | Topic |
|---|---|
| [docs/](docs/README.md) | Per-service guides |
| [Hermes](docs/hermes.md) | Agent gateway, skills, MCP |
| [Model defaults](docs/model-defaults.md) | Per-model sampling settings added by `llm-proxy` |
| [Calendar](docs/calendar.md) | CalDAV calendars via caldav-mcp (`calendar`) |
| [Shared database](docs/database.md) | Postgres schema-per-integration + SQL MCP (`db`) |
| [Todo lists](docs/todo.md) | Vikunja web app + MCP (`todo`) |
| [CRM](docs/crm.md) | Twenty, local (`crm`) or remote, + MCP |
| [Home Assistant](docs/home-assistant.md) | See and control your home (`home-assistant`) |
| [Bitwarden](docs/bitwarden.md) | Browser logins from Bitwarden (`bitwarden`, `vault`) |
| [Hermes WebUI](docs/hermes-webui.md) | Chat UI + lean gateway mode |
| [Knowledge bases](docs/knowledge-bases.md) | Corpora, ingest, hot-workspace switching (`rag`) |
| [Projects](docs/projects.md) | Briefs, `sources.yaml`, INDEX, context roots |
| [n8n workflows](docs/n8n.md) | Workflows that call the stack (with `automation`) |
| [Writing voice](docs/writing-voice.md) | Drafting artifacts in your style (not chat tone) |
| [Memory](docs/memory.md) | Built-in USER.md, session search, curated notes |
| [Independent agents](docs/agents.md) | Multi-role Hermes profiles, shared vs private memory |
| [User data directory](docs/data-dir.md) | Relocate projects / voice / memory / LightRAG inputs |
| [Releasing](docs/releasing.md) | Version tags and the changelog |

## Commands

```bash
make setup / ./scripts/setup.sh
make doctor
make model-use MODEL=…          # or FROM_LMSTUDIO=1 (interactive menu), YES=1, PRESET=…
make model-sync                 # re-apply LLM_MODEL from .env to Hermes and OpenCode
make model-defaults-add EXAMPLE=…  # per-model sampling settings (docs/model-defaults.md)
make up / make down / make ps
make logs
make data-dir-show / data-dir-set DIR=… / data-dir-migrate DIR=…
make hermes-reload             # re-apply Hermes config (both bootstraps + recreate hermes)
make hermes-recreate           # recreate hermes only (new profiles or gateways)
make hermes-upgrade AGENT=v… WEBUI=…
make clean   # destroys volumes + repo ./data/ (not an external ASSISTANT_DATA_ROOT)
```

## Roadmap

- Desktop app that launches and manages this Docker setup for non-technical users
- Harden first-run UX (`make doctor` coverage, guided model install)

## License

MIT — see [LICENSE](LICENSE).

The MIT license covers this repository's own files. The services it starts are
upstream images pulled at run time under their own licenses; none is copied
into or redistributed with this repo. For example, the optional `todo` profile
runs [Vikunja](https://github.com/go-vikunja/vikunja), which is AGPL-3.0, from
the unmodified `vikunja/vikunja` image. The stack talks to it only over its
HTTP API and does not patch it. See [docs/todo.md](docs/todo.md#license).
The optional `crm` profile runs [Twenty](https://github.com/twentyhq/twenty)
the same way: AGPL-3.0 with some commercially licensed files, pulled unmodified
as `twentycrm/twenty`. See [docs/crm.md](docs/crm.md#license).
