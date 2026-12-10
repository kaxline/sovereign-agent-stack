# Knowledge bases (corpora)

LightRAG + Neo4j give you GraphRAG over markdown (and other docs). This stack keeps **one hot corpus** at a time (`WORKSPACE` in `.env`). You can keep **dozens of cold corpora** on disk and switch with a CLI.

Requires the **`rag`** compose profile (`./scripts/setup.sh --rag`).

LightRAG is a built-in add-on (`addons/lightrag/addon.json`). Switch it on or off with:

```bash
./scripts/addon.sh enable lightrag    # LIGHTRAG_MCP_ENABLED=1, rag profile on, starts lightrag and lightrag-mcp, reloads Hermes
./scripts/addon.sh disable lightrag   # flag 0, rag profile off, stops lightrag, lightrag-mcp and an unused neo4j, reloads Hermes
```

`disable` also stops Neo4j when nothing else keeps it running: Neo4j stays up only while `NEO4J_ENABLED` is on or another active profile starts it. `disable` keeps `rag_storage/`, `inputs/` and the graph data (the `neo4j_data` volume). `llm` is not a compose service, so `disable` does not touch it. `enable` and `disable` do not change `WORKSPACE`; use `make corpus-use` for that. `./scripts/addon.sh list --json` shows `lightrag` with its state.

## Quick path

```bash
# Create a cold corpus (dirs + registry row; does not switch)
make corpus-create SLUG=demo-a

# Drop files into the inputs folder ($ASSISTANT_DATA_ROOT, default ./data)
cp ~/notes/*.md "$ASSISTANT_DATA_ROOT/inputs/demo-a/"
# or: cp ~/notes/*.md data/inputs/demo-a/   when using the default root

# Make it hot (rewrites WORKSPACE, recreates LightRAG; recreates Hermes if slug changed)
make corpus-use SLUG=demo-a

# Ingest whatever is under inputs/<active>/
make corpus-ingest

# Chat: LightRAG WebUI, or Hermes with "Use LightRAG to …"
# http://localhost:9621/webui/
```

Same commands via `./scripts/corpus.sh <create|use|list|ingest|destroy> …`.

## Layout

| Path | Role |
|---|---|
| `$ASSISTANT_DATA_ROOT/inputs/<slug>/` | Drop zone for source files (MD, PDF, DOCX, TXT, …) |
| `$ASSISTANT_DATA_ROOT/rag_storage/<slug>/` | LightRAG vectors / KV for that workspace |
| `$ASSISTANT_DATA_ROOT/corpora/registry.json` | Slug metadata (embedding model/dim, created_at) |
| `.env` `WORKSPACE` | **Active** corpus LightRAG is serving |

Default `ASSISTANT_DATA_ROOT` is `./data`. Relocate with [User data directory](data-dir.md).

Neo4j stays shared. LightRAG isolates workspaces with a per-slug node label plus the storage dirs above. Do **not** set `NEO4J_WORKSPACE` or `POSTGRES_WORKSPACE` in `.env` — those overrides collapse every corpus into one namespace.

## Commands

| Make target | Behavior |
|---|---|
| `make corpus-create SLUG=…` | Create dirs + registry; seed `getting-started.md`; **no** switch |
| `make corpus-use SLUG=…` | Set hot `WORKSPACE`; recreate `lightrag` + `lightrag-mcp`; recreate `hermes` only when the slug changes |
| `make corpus-list` | List corpora; `*` marks active |
| `make corpus-ingest` | `POST /documents/scan` for the **active** corpus (optional `SLUG=` must match active), then waits up to 30 minutes until the scan finishes and its documents are processed; prints progress per document status, and "no new files" when the scan found none |
| `make corpus-destroy SLUG=…` | Delete dirs + Neo4j label nodes + registry row; **refuses** if active |

Existing installs: the first `list`/`create` **backfills** the current `WORKSPACE` into the registry if `$ASSISTANT_DATA_ROOT/inputs/<WORKSPACE>/` already exists.

## Switching

Only one corpus is queryable at a time. Switching is intentional and a few seconds:

1. `make corpus-use SLUG=other`
2. Wait for LightRAG health (the script polls `/health`)
3. Hermes’ `HERMES_ENVIRONMENT_HINT` names the new `WORKSPACE` so KB-first prompting stays accurate

There is no cross-corpus query. n8n’s LightRAG scan/query workflows always hit whichever workspace is currently hot.

## Chat

- **LightRAG WebUI** (`http://localhost:9621/webui/`): queries only the hot corpus. Sign in as `admin` with `LIGHTRAG_WEBUI_PASSWORD` from `.env`.
- **Hermes**: with `LIGHTRAG_MCP_ENABLED=1`, ask it to use LightRAG (e.g. “Use LightRAG to summarize my knowledge base” for catalog, or “what does the KB say about X?” for content). Prefer LightRAG before web search (`query_document` for content, `get_documents` for catalog / empty); if the KB is empty, say so rather than inventing. For a quick external fact use one MCP `searxng_web_search` (not parallel variants); for deep research use `gptr`, not a spray of SearXNG calls — see [Hermes routing](hermes.md#optional-internal-integrations) and [SearXNG](searxng.md#agent-routing-hermes--webui).

## Embedding dimension

`EMBEDDING_DIM` in `.env` must match the embedding model **and** the dim recorded for that corpus in the registry. `corpus use` and `make doctor` refuse or warn on mismatch. LightRAG also records each workspace's embedding model and dimension in `rag_storage/<slug>/kv_workspace_config.json` on its first start with that workspace, and refuses to start when they change against stored vectors. To start a corpus over with another model, create a new corpus rather than editing `.env`.

## Destroy

```bash
make corpus-use SLUG=keep-me   # switch away first
make corpus-destroy SLUG=old-corpus
# type the slug to confirm
```

## Neo4j password mismatch

Neo4j sets its admin password once, when the `neo4j_data` volume is first created. If `NEO4J_PASSWORD` in `.env` changes after that, or the volume came from another install, Neo4j's healthcheck fails on auth and LightRAG never starts. `make doctor` reports it and names the fix:

```bash
make neo4j-reset-password
```

It stops `neo4j`, starts a temporary container on the same volume with auth off, sets the password of `NEO4J_USERNAME` (default `neo4j`) to `NEO4J_PASSWORD`, then starts `neo4j` again and waits for its healthcheck. The graph data is kept.

## Related

- [Projects](projects.md) — file context (`INDEX.md` + two files) before you graduate a tree to ingest
- [n8n workflows](n8n.md) — scan/query HTTP patterns against the hot workspace
- [Hermes Agent](hermes.md) — LightRAG MCP allowlist and “use LightRAG…” prompting
- [Hermes WebUI](hermes-webui.md) — chat UI
