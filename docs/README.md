# Documentation

Per-service setup, usage, and verification guides. See the [project README](../README.md) for the product pitch, profiles, quick start, and security highlights.

| Doc | Profile / service | What it covers |
|---|---|---|
| [SearXNG](searxng.md) | `core` — `searxng`, `mcp-searxng` | Local meta-search for quick lookups |
| [GPT Researcher](gpt-researcher.md) | `automation` — `gpt-researcher`, `gptr-mcp` | Multi-step web research and reports |
| [n8n workflows](n8n.md) | `automation` | Starter workflows and HTTP patterns |
| [Knowledge bases](knowledge-bases.md) | `rag` — LightRAG + Neo4j | Corpora, ingest, hot-workspace switching |
| [OpenCode](opencode.md) | `coding` | Coding agent + Hermes `coding_*` delegation |
| [Model defaults](model-defaults.md) | `core` — `llm-proxy` | Per-model sampling settings, tested examples |
| [Hermes Agent](hermes.md) | `core` | Gateway, dashboard, API, skills, MCP, [model suitability](hermes.md#model-suitability-agentic-tool-use), [chat tone](hermes.md#conversational-tone-soulmd) |
| [Calendar](calendar.md) | `calendar` — `caldav-mcp` | CalDAV calendars (iCloud, Nextcloud, …), multi-account |
| [Shared database](database.md) | `db` — `postgres-db`, `sql-mcp-ro`, `sql-mcp-rw` | Schema per integration, agent roles, SQL MCP, backups |
| [Email](email.md) | `email` — `email-mcp` (+ `email-indexer`); `email-drafts` — `email-drafts-mcp` (+ `email-outbox`); `mail` — `mail-mcp` (+ host indexer); `mail-drafts` — `mail-drafts-mcp` (+ host helper) | Read-only search over IMAP accounts in containers, or over Apple Mail indexed on the host, and drafts saved for you to send; design and synthetic tests |
| [Email aliases](email-aliases.md) | `email-alias` — `alias-mcp` | A separate SimpleLogin or addy.io alias for each site the agent signs up to, with tools to list and turn them off |
| [AI text detector](detector.md) | `detector` — `detector`; `detector-agent` — `detector-mcp` | Pangram or GPTZero scores for a passage, from Boundary over a 127.0.0.1 port with a token, or as an agent tool when turned on |
| [Home Assistant](home-assistant.md) | `home-assistant`, no container | Your own Home Assistant, one server per home: current state, and control if you choose write access |
| [Messages from iMessage](messages.md) | `messages` — `messages-mcp` (+ host app) | iMessage/SMS history indexed on the host, read-only tools, alerts that fire a triage job; design and synthetic tests |
| [Todo lists](todo.md) | `todo` — `vikunja` (+ shared Postgres) | Vikunja web app + MCP, read-only token for unattended sessions |
| [CRM](crm.md) | `crm` — `twenty-server`, `twenty-worker`, `twenty-db`, `twenty-redis`; or a remote Twenty | Twenty web app + MCP per workspace, single or multi-workspace, read-only key for unattended sessions |
| [Bitwarden](bitwarden.md) | `bitwarden` — `bitwarden-broker`; `vault` — `vaultwarden`, `vaultwarden-tls` | Browser logins from Bitwarden cloud, self-hosted or a local Vaultwarden, filled by a broker; access requests |
| [Budget](budget.md) | `budget` — `actual-mcp-rw`, `actual-mcp-ro`; `budget-local` — `actual-server`; or a remote Actual server | Actual Budget MCP with a read/write and a read-only instance, read-only access for unattended sessions |
| [Signal](signal.md) | `signal` (+ `core`) | Linked-device messaging, WebUI send, cron delivery |
| [Buzz](buzz.md) | `core` (optional) | Messaging transport for independent agents |
| [Cron fence](cron-fence.md) | `core` / Hermes | Which tools unattended cron jobs get, and how the bootstraps fence each profile |
| [Independent agents](agents.md) | `core` | Multi-role Hermes profiles, three memory tiers, registry |
| [Hermes WebUI](hermes-webui.md) | `core` | Chat UI via lean browser gateway |
| [Tool-calling eval](tool-eval.md) | `core` | Prompt pack + JSONL traces to score WebUI tool use |
| [Projects](projects.md) | `core` / Hermes | Briefs, `sources.yaml`, INDEX, context roots, WebUI prefill |
| [User data directory](data-dir.md) | host | Relocate projects / voice / memory / LightRAG inputs outside the repo |
| [Writing in your voice](writing-voice.md) | `core` / Hermes | Drafting artifacts in your style (not chat tone) |
| [Memory](memory.md) | `core` / Hermes | Built-in USER.md, session search, curated notes |
| [Moving chat history](sessions.md) | `core` / Hermes | Export sessions from every profile and import them into another install |
| [SSH listener](ssh-listener.md) | host, apart from the stack | SSH to a host behind NAT or with port 22 closed, over HyperDHT, for allowed client keys |
| [Extending the stack](extending.md) | downstream | Second copies, overlay mounts, worker mounts, model key rotation |
| [Contracts](contracts/README.md) | downstream | Each category's interface and current implementation, for swapping one out |
| [Releasing](releasing.md) | maintainers | Version tags and the changelog |
| [Upstream proposals](upstream/client-context.md) | maintainers | Drafts for moving gateway overlays into Hermes ([history budget](upstream/history-budget.md)); not filed |
