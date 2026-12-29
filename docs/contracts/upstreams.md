# Upstreams

Every piece of the stack that runs someone else's code with local changes: the Hermes image
and its overlays, the Hermes WebUI image and the vendored MCP adapters. Each entry gives the
pinned version, what is changed, whether the change has gone upstream and the command that re-tests it after a bump.
Images the stack runs unchanged (LightRAG, SearXNG, `mcp-searxng`, Postgres, Neo4j and the rest)
are pinned in the compose files and not listed.

Before a patch to an upstream tool lands, it is filed upstream or the reason it isn't is
recorded. A patch over about 50 lines or touching more than one upstream file needs a decision
first: accept the limitation, contribute upstream, or build the feature in the stack. Most
Hermes overlays predate that rule and exceed it. The **Over cap** column below says `over` when
an overlay's patch script and the modules it installs come to more than about 50 lines together, or
when it edits more than one upstream file, and `under` otherwise. The shared helper
`compose/hermes/overlay_patch.py`, the vault actions' `compose/hermes/vault_prompt_slot.py`,
the alias map `compose/hermes/stack_tool_aliases.py`, which `tool-call-flat-args` and
`tool-eval-trace` both install, and `compose/hermes/gateway_overlay_kit.py`, which
`client-context`, `turn-speaker` and `gateway-liveness` all install, are in no row.

## Vendored adapters

| Adapter | Upstream and pin | Local changes | Upstream | Re-test |
|---|---|---|---|---|
| `compose/actual-mcp` | [giorgiobrullo/actual-mcp](https://github.com/giorgiobrullo/actual-mcp) at `0c73b0d` (1.15.1) | Builds from npm `@actual-app` packages, runs as `node`, ends a session that can't sync instead of serving a stale copy, adds the per-budget launcher and `actual-admin.mjs` | session fix not filed yet | `make actual-mcp-test`, `scripts/test-actual-admin.sh` |
| `compose/gptr-mcp` | [assafelovic/gptr-mcp](https://github.com/assafelovic/gptr-mcp) at `6388477` | Trimmed to the server files, reformatted, three output changes | nothing to file | `scripts/test-gptr-mcp-registration.sh` |
| `compose/lightrag-mcp` | [shemhamforash23/lightrag-mcp](https://github.com/shemhamforash23/lightrag-mcp) `0.1.1` from PyPI (`39ce48e`), patched at build time | Sends the API key as `X-API-Key`, `get_documents` over `/documents/paginated`, `mcp` held below 2 | auth header: upstream issue #15 is open; `get_documents`: not filed | `scripts/test-lightrag-mcp-registration.sh` |
| `compose/search-gate` | the lead-gen project's `search_gate.py` at `85cb2b5` | Listed at the top of `search_gate.py` | not applicable: the stack's own code | `scripts/test-search-gate.py` |

Each adapter directory has a `VENDORED.md` with the full list of changes and what to re-check
on a bump: [actual-mcp](../../compose/actual-mcp/VENDORED.md),
[gptr-mcp](../../compose/gptr-mcp/VENDORED.md),
[lightrag-mcp](../../compose/lightrag-mcp/VENDORED.md).

## Hermes

`nousresearch/hermes-agent` at `v1.1.2` (`HERMES_AGENT_IMAGE_TAG`), unmodified as an image.
The stack changes it at container start: cont-init scripts in `compose/hermes/` run patch
scripts that edit files under `/opt/hermes`, copy modules beside them and install the `bwbroker`
plugin. Each patch anchors on text in the pinned release, so a bump means running the re-test
commands below and `make hermes-image-test`. An overlay whose anchor no longer matches logs a
warning and leaves Hermes unpatched; the container still starts. The `client-gateway` image
is built `FROM` the same Hermes tag (`HERMES_AGENT_IMAGE_TAG`), so a bump rebuilds it, and
`scripts/test-client-gateway-*.py` belong to the bump's re-tests.

The overlays fall into three classes:

- **upstream**: a general fix or feature Hermes could take. A draft in `docs/upstream/` exists or
  is planned; the Upstream column says which. None is filed yet.
- **client API**: the wire shape is something clients rely on whatever agent runs behind the
  stack. The overlay stays as the Hermes implementation. The `client-gateway` service
  (ACP v1) maps two of them: `client-context` (ACP `systemPrompt` becomes `context`) and
  `history-budget` (`_meta` `historyBudget` becomes `history_budget`).
- **adapter**: Hermes-specific behaviour or plumbing that stays in `compose/hermes/`.

`block-native-web-tools` and `11-warmup-uv-cache` have no re-test command.

### Client-facing APIs

| Overlay | Over cap | What it changes | Class | Upstream | Re-test |
|---|---|---|---|---|---|
| `client-context` | over | `context` on session.create/resume/prompt.submit; refuses a mismatched `profile` on prompt.submit (4080-4083); `client_context` capability. | upstream | [draft](../upstream/client-context.md), not filed | `scripts/test-client-context.py` |
| `gateway-liveness` | over | `turn.heartbeat` event, `session.live_status` and `session.live_turns` methods; extends `gateway.capabilities`. | upstream | not drafted | `scripts/test-gateway-liveness.py` |
| `turn-speaker` | over | `speaker {id, display_name}` on prompt.submit; stamped on assistant rows and in the `api_content` sidecar (4084-4086); `turn_speaker` capability. | client API | becomes a client API method | `scripts/test-turn-speaker.py`, `scripts/test-hosted-rooms.py` |
| `history-task-ids` | over | `result: {task_id}` on `kanban_create` rows of the history projection (`session.history`, resume). One upstream file (`tui_gateway/session_history.py`). | client API | [draft](../upstream/history-task-ids.md), not filed | `scripts/test-history-task-ids.py --image` |
| `history-budget` | over | `history_budget` on session.create/resume windows the prompt without archiving rows; `session.context_breakdown` fields; error 4028. | client API | becomes a client API method; [upstream candidate](../upstream/history-budget.md), not filed | `scripts/test-history-budget.py` |
| `mcp-wake` | over | `POST /v1/mcp/servers/{name}/reconnect` wakes a parked MCP server in every gateway process; `mcp_servers.<name>.parked_retry_interval`; parks a server once when another profile just parked it. | client API | becomes a client API method | `scripts/test-mcp-wake.py`, `scripts/test-mcp-parked-retry.sh` |
| `dashboard-handoff` | over | `GET /auth/handoff?code=` one-time sign-in link, HMAC code, off until `HERMES_DASHBOARD_HANDOFF_SECRET` is set; `make dashboard-open`. | client API | becomes a client API method | `scripts/test-dashboard-handoff.py` |
| `cron-gated-sessions` | over | Titles, hides and ends (`cron_skipped`) the session of a cron fire that a gate skipped (since v0.23.6 upstream titles and ends it, `cron_suppressed`, and the overlay only hides it); `prompt.submit` on a resumed `source: cron` session answers 4087 with upstream's read-only text. Appends to two upstream files (`gateway/session_cron.py`, `tui_gateway/server.py`); approved over the cap for Boundary CR 0033. | upstream | gated sessions: [draft](../upstream/cron-gated-sessions.md), not filed; read-only: not filed, upstream already intends it (see the draft) | `scripts/test-cron-gated-sessions.py --image` |
| `mirror-exclude` | over | `mirror_exclude` glob list on `profiles.create` removes keys from the mirrored `.env`; result lists `mirrored.env_excluded`; fails closed. | upstream | not drafted | `scripts/test-mirror-exclude.py` |
| `mcp-trust-details` | over | Structured `mcp: {server, tool, arguments, tool_call_id}` on trust-gate approval entries via a new `details` keyword on `request_elicitation_consent`. | upstream | not drafted | `scripts/test-mcp-trust-details.py` |
| `mcp-read-tools` | under | `mcp_servers.<name>.read_tools` on a `trust: untrusted` entry: a listed tool the server registered runs without the trust prompt; every other tool still asks (Boundary CR 0059 R1). Five lines added to one upstream file (`tools/mcp/policy.py`). | upstream | [draft](../upstream/mcp-read-tools.md), not filed | `scripts/test-mcp-read-tools.py --image` |
| `kanban-guards` | over | Refuses unbuildable worktree/dir workspaces at filing; gives up at once (`retryable: false`) on final workspace errors; creator-comment wrap. | adapter | stays in the adapter | `scripts/test-kanban-guards.py` |
| `kanban-edit` | over | Workspace fields on the dashboard's `PATCH /tasks/{id}`; `kanban_update` and `kanban_archive` tools. | adapter | stays in the adapter | `scripts/test-kanban-edit.py` |
| `kanban-wake` | over | Re-keys `kanban_notify_subs` through the compression lineage so `tui` subscriptions keep receiving events; repairable `gave_up` text. | adapter | stays in the adapter | `scripts/test-kanban-wake.py` |
| `kanban-hold` | over | `hold: true` on the dashboard's `POST /runs/{run_id}/terminate` moves the task to a sticky `blocked` in one transaction, then stops the worker; run outcome `blocked` with `operator_stop`. One upstream file (`plugin_api.py`). | upstream | [draft](../upstream/kanban-terminate-hold.md), not filed | `scripts/test-kanban-hold.py --image` |
| `dashboard-board` | over | Kanban page honours `?task=<id>&board=<slug>`; `?embed=1` hides sidebar and headers. | adapter | stays in the adapter | `scripts/test-dashboard-handoff.py` (covers the same container start; no dedicated board test) |
| `projects-library` | over | Merges the `/opt/projects` folder library into `projects.list` / `projects.tree`; a side patch changes [Hermes WebUI](#hermes-webui). | adapter | stays in the adapter | `python3 scripts/test-projects-library.py` (merge logic and both patches); `python3 scripts/test-project-sources.py` (`make project-sources-test`) covers the host indexer |

### Credential handling

| Overlay | Over cap | What it changes | Class | Upstream | Re-test |
|---|---|---|---|---|---|
| `bitwarden-broker-fill` | over | Routes `browser_vault` fills and `enter_code` of `bwbroker:` handles to the broker's `POST /fill`, after core's origin pre-check, with the focused tab's CDP target id and the name of the browser provider the task's `cdp_url` points at; registers the returned digest entry; adds a `bitwarden` locked/unavailable entry to `browser_vault list`. Inert unless the `bwbroker` backend is enabled. | adapter | stays in the adapter | `scripts/test-bitwarden-fill.py`, `make bitwarden-test` |
| `bitwarden-signin` | over | `browser_vault` actions `sign_in`, `signin_snapshot`, `signin_click`, `signin_type`, `signin_fill`, `signin_finish` and `signin_cancel`, which drive the broker's `/signin/` routes so the broker signs in with its own Chromium and hands the session to the agent's tab. Installs `tools/vault_bitwarden_signin.py` and routes the actions through `page_ops`. Runs after `bitwarden-broker-fill`, whose helpers it calls. One upstream file (`tools/browser_vault_tool.py`). | adapter | stays in the adapter | `scripts/test-bitwarden-fill.py`, `make bitwarden-test` |
| `digest-redaction` | over | Digest scrub in `agent/redact_vault_values.py` (re-exported from `agent/redact.py`; in `agent/redact.py` itself before v0.23.2), so values the gateway never held are still scrubbed from output. Installs the broker's `digest_redaction.py`. `register_vault_redaction_digest` stores the broker's per-fill digest entries per profile and `vault_redaction_base` holds the profile's fingerprint base; `redact_registered_vault_values` scrubs by digest after core's exact pass, and the whole text becomes `«redaction failed»` if that scrub fails; `clear_vault_redaction_values` drops both. Inert until a digest is registered. | adapter | stays in the adapter | `scripts/test-digest-redaction.py` |
| `bwbroker plugin + install` | over | Bundled `bwbroker` login-backend plugin copied into `/opt/hermes/plugins` on every start. | adapter | stays in the adapter | `sh scripts/test-bitwarden-registration.sh --image`, `make bitwarden-test` |
| `vault-create-login` | over | `browser_vault` action `create_login`: on a sign-up form, after the viewer approves the `vault.create_login` server request, generates a password the model never sees, fills every new-password field and stores a `login` item. Installs the prompt in `gateway/session_vault_prompt.py` and in the dashboard socket's own turn loop through `vault_prompt_slot.py`, shared with `vault-capture-secret`, and the request's contract in `tui_gateway/contracts/server_requests.py`. | client API | becomes a client API method | `scripts/test-vault-create-login.py --image`, `scripts/test-vault-prompt-gateway.py --image` |
| `vault-capture-secret` | over | `browser_vault` action `capture_secret`: reads a key the page shows, asks the viewer through the `vault.capture_secret` request, and saves it to the profile `.env` or to `vault/captured.json.enc`, which the client takes with the `vault.take` RPC (`tui_gateway/methods_vault.py`). Adds both contracts and shares the prompt install with `vault-create-login`. | client API | becomes a client API method | `scripts/test-vault-capture-secret.py --image`, `scripts/test-vault-prompt-gateway.py --image` |
| `fabricated-result` | over | Continues a stop turn that claims a write or `<result>` when no tool that can change something has returned successfully since the user's message, or that asks the user for a password in chat. That reply is not stored, and the nudge is hidden from persistence and compaction. | adapter | stays in the adapter | `scripts/test-fabricated-result.py` |
| `skill-key-redaction` | under | Publishes the profile `.env` values of the variables its skills declare (`required_environment_variables`, `setup.collect_secrets`, `prerequisites.env_vars`) to the exact-value redaction (`agent.redact_secret_sources`, origin `skill-keys`) at the start of each scrub, rescanning when the modification time of `.env` or of a skills folder itself changes; a key then shows as `«redacted:secret-source»` in tool output. Hermes's own rules still skip values under 8 characters and plain words or hostnames under a secret-looking name. Not caught: a key the agent's code changes before printing it, and the key of a skill added inside an existing category folder while its key was already in `.env`, until `.env` next changes or the gateway restarts. Two calls added to one upstream file (`agent/redact_secret_sources.py`) plus an installed module (Boundary CR 0057). | upstream | [draft](../upstream/skill-key-redaction.md), not filed | `scripts/test-skill-key-redaction.py --image` |
| `skill-write-surface` | under | With `skills.write_approval` on, `skill_manage` gets a `check_fn` that leaves it out of sessions with no review surface (`_slash_review_surface`: cron, kanban, the api_server and webhook platforms); `skills_list` and `skill_view` stay, and with the gate off nothing changes. One line added to one upstream file (`tools/skill_manager_tool.py`) plus an installed module (Boundary CR 0055 R3). | upstream | [draft](../upstream/skill-write-review.md), not filed | `scripts/test-skill-write-surface.py --image` |

### Local-model and agent-loop behaviour

| Overlay | Over cap | What it changes | Class | Upstream | Re-test |
|---|---|---|---|---|---|
| `text-tool-call-recovery` | over | Parses Python- or XML-style tool calls in assistant text into structured `tool_calls` before dispatch. | adapter | stays in the adapter; upstream closed general content-to-`tool_calls` promotion ([#29115](https://github.com/NousResearch/hermes-agent/issues/29115)) | `scripts/test-text-tool-call-recovery.py --image` |
| `tool-call-flat-args` | over | Normalises weak-model `tool_call` shapes: flat siblings, nested name, short MCP aliases, stringified `calls`. | adapter | stays in the adapter | `scripts/test-text-tool-call-recovery.py --image` |
| `intent-ack-continuation` | under | Lets `looks_like_codex_intermediate_ack` continue a turn past 1,200 characters (up to 4,000) when the reply opens with an ack and `require_workspace` is off. Before v0.23.0 it also stops earlier turns' tool messages from blocking it; v0.23.0 does that upstream (#69778). | upstream | not drafted | `scripts/test-intent-ack.py` |
| `tool-search-visible` | over | `tool_search` also returns already-visible core tools, with a call-directly hint. Does nothing from v1.1.2, where `tool_search` searches them itself. | upstream | not drafted | `scripts/test-text-tool-call-recovery.py --image` |
| `tool-search-always-include` | over | Honors `tools.tool_search.always_include` so stack MCP pins (SearXNG, LightRAG, OpenCode) stay eager. | upstream | not drafted | `scripts/test-text-tool-call-recovery.py --image` |
| `tool-search-keywords` | under | Adds `mcp_servers.<name>.search_keywords` (written from an add-on's `mcp.keywords`) to each matching tool's `tool_search` text, so a query naming the product reaches tools whose descriptions don't. 28 lines added to one upstream file (`tools/tool_search_catalog.py`). | upstream | [draft](../upstream/tool-search-keywords.md), not filed | `scripts/test-tool-search-keywords.py --image` |
| `tool-loop-notes` | over | Queues loop warnings and halt notices on `plugin_live_notes` so they land outside `<untrusted_tool_result>`, whose preamble tells the model not to follow directives inside it. | upstream | not drafted | `scripts/test-tool-loop-notes.py` |
| `tool-loop-replay` | over | Counts, per turn, re-runs of a call (same tool and arguments) that return a result already seen; notes the second and, with the hard stop on, ends the turn on the third (`stale_replay_halt`). Upstream only catches back-to-back repeats and cycles of at most 4 calls; since v0.23.6 it steers those and never halts, so the overlay also records its halt itself. | upstream | not drafted | `scripts/test-tool-loop-replay.py` |
| `guardrail-halt-stream` | under | Streams the guardrail stop note through `_deliver_to_stream_callbacks`, so dashboard gateway clients get it as `message.delta`, not only in `message.complete`. Upstream sends it only to `stream_delta_callback`, which the gateway doesn't set. | upstream | not drafted | `scripts/test-guardrail-halt-stream.py` |
| `compaction-tool-facts` | over | Gives the compaction summarizer the original tool bodies (newest first, 4,000 chars each, 60,000 total) instead of prune stubs, in the summarizer input only; adds a `## Findings` section (each fact with its source URL, and the sources that failed). | upstream | not drafted | `scripts/test-compaction-tool-facts.py` |
| `tool-eval-trace` | over | JSONL turn traces for the [tool-calling eval](../tool-eval.md) (`data/hermes/eval/traces.jsonl`); unwraps the tool names inside `tool_call`, records `content_len` after the text phase, and records a native `web_search` with a query, or `web_extract` with a URL, under the SearXNG tool name. | adapter | stays in the adapter | `scripts/test-tool-eval-trace.py` |
| `block-native-web-tools` | over | Rewrites hallucinated `web_search` / `web_extract` to the SearXNG MCP tools, or returns a terminal error. | adapter | stays in the adapter | `scripts/test-tool-eval-trace.py` checks which native calls the tracer records as rewritten |
| `send-message tools` | over | Synthesises a Signal platform config from `SIGNAL_*` with the adapter disabled (`signal_env.py`, shared with cron delivery); registers `send_message` as an agent-callable tool and keeps it in the schema. | adapter | stays in the adapter | `scripts/test-send-message-tool.py` |
| `cron-scheduler-delivery` | over | (1) Rejects `api_server` cron origins and falls back to home channels. (2) Synthesises Signal config for cron delivery through `signal_env.py`. | adapter | stays in the adapter | `scripts/test-cron-delivery-errors.py` |
| `cron-own-list-fence` | under | A cron job whose own `enabled_toolsets` names no MCP server gets the servers `platform_toolsets.cron` allows, not every enabled one; a saved `platform_toolsets.cron` that names no configured server gives none. Also states that rule in the cron tool's `enabled_toolsets` description. Two upstream files (`cron/scheduler.py`, `tools/cronjob_tools.py`). See [cron-fence.md](../cron-fence.md). | upstream | not filed: [issue 53416](https://github.com/NousResearch/hermes-agent/issues/53416) reports it and [PR 53422](https://github.com/NousResearch/hermes-agent/pull/53422), open, gives such a job no MCP server, which would take SearXNG from a job listing `web` here. Check both on a bump | `scripts/test-cron-own-list-fence.py --image` |
| `remote-cwd-hint` | over | On the ssh terminal backend the prompt's runtime block names the session's folder (`Current working directory: <path>`, the folder set by `session.cwd.set`, else `TERMINAL_CWD`). The value isn't checked on the hermes container, so a folder only `hermes-worker` has is named too, and other remote backends get no line; a stored prompt is reused only while that line matches, and a warm agent rebuilds its prompt after the session moves to another folder (every backend). Three upstream files (`agent/prompt_builder.py`, `agent/conversation_loop.py`, `agent/turn_context.py`) plus an installed module (Boundary CR 0056 R1). | upstream | [draft](../upstream/remote-cwd-hint.md), not filed | `scripts/test-remote-cwd-hint.py --image` |

### Search and browser hints

| Overlay | Over cap | What it changes | Class | Upstream | Re-test |
|---|---|---|---|---|---|
| `web-search-mode` | over | `HERMES_WEB_SEARCH_MODE` serves `searxng_web_search` and `web_url_read` from SearXNG, Hermes' keyless ring, or both ([Search modes](../searxng.md#search-modes)). The default `private` returns upstream's result unchanged. | adapter | stays in the adapter | `scripts/test-web-search-mode.py --image` |
| `blocked-fetch-hint` | over | On 403/429/503, empty JS-only page or bot-check from searxng `web_url_read` (a plain fetch with no JavaScript), queues a note after the `<untrusted_tool_result>` wrapper: open the URL with `browser_exec`, don't retry `web_url_read` on the site, and don't try to get past a CAPTCHA. One note per host per tool batch. | adapter | stays in the adapter | `scripts/test-blocked-fetch-hint.py` |
| `searxng-pause-browser` | over | When upstream's MCP circuit breaker pauses `searxng` (3 failed calls in a row, 60 s), adds to the pause error how to search with `browser_exec` on Bing and not to call searxng tools until the pause ends. Other MCP servers keep upstream's text. | adapter | stays in the adapter | `scripts/test-searxng-pause-browser.py` |
| `browser-unresolvable-host` | over | When a blocked browser URL's hostname has no DNS answer, the error names the host and says the address is probably wrong, instead of "targets a private or internal address". The URL is still blocked, and private targets keep upstream's text. | upstream | not drafted | `scripts/test-browser-unresolvable-host.py` |
| `browser-exec-hint` | over | Adds a `hint` to a `browser_exec` result when the code imported the pre-defined helpers (e.g. `from browser_helpers import …`), printed nothing, or assigned `.value` in `js()`; prints a trailing bare expression's value; points the `next` of `browser_vault` `save_login` at the `fill` action when the save could not fill the page. | adapter | stays in the adapter | `python3 scripts/test-browser-exec-hints.py` |
| `buzz-localhost-proxy` | over | Forwards container `localhost:3000` to `host.docker.internal` so Buzz keeps the community host Desktop uses. | adapter | stays in the adapter | `scripts/test-buzz-sync-gate.sh` (gate only, not the proxy) |

### Platform plumbing

| Overlay | Over cap | What it changes | Class | Upstream | Re-test |
|---|---|---|---|---|---|
| `control-socket-tmp` | over | Binds each gateway's control socket under `/tmp` (`HERMES_CONTROL_SOCKET_IN_TMP=1`) with a pointer file in `$HERMES_HOME`. | upstream | not drafted | `scripts/test-hermes-topology.py` |
| `gateway-compat-proxy` | over | Keeps ports 8643/8644 answering under the multiplexed gateway by forwarding to `/p/<profile>/`; bridges SSE and WebSocket. | adapter | stays in the adapter | `scripts/test-gateway-multiplex.py` |
| `019-pin-profile-gateways` | over | Chooses standalone or multiplex topology; writes `gateway.standalone: true` and `sessions.auto_prune: false` where unset. | adapter | stays in the adapter | `scripts/test-hermes-topology.py`, `scripts/test-gateway-multiplex.py` |
| `007-profile-ownership` | over | Removes orphaned sockets under `profiles/` and chowns the few files not owned by hermes, so the image's `chown -R` walk is skipped. | adapter | stays in the adapter | `scripts/test-profile-ownership.sh` |
| `09-install-worker-key` | under | Installs the SSH key for the `hermes-worker` terminal backend and seeds `known_hosts`. | adapter | stays in the adapter | `scripts/test-terminal-backend-compose.py` |
| `11-warmup-uv-cache` | under | Makes the shared `UV_CACHE_DIR` volume writable by the hermes user. | adapter | stays in the adapter | none |

`compose/hermes/bootstrap-api-profile.sh`, which writes each profile's configuration from the
add-on plans, is the Hermes adapter rather than an overlay; see [agent](agent.md).

## Hermes WebUI

`ghcr.io/nesquena/hermes-webui` at `0.52.797` (`HERMES_WEBUI_IMAGE_TAG`), unmodified as an image.
At every start `compose/hermes/scripts/hermeswebui-entrypoint.sh` adds a patch step to a copy of
the image's init script. The container refuses to start if the init script no longer has the line
that announces the server start. If the patch's own anchor is gone, it logs the miss and WebUI
starts unpatched.

| Overlay | Over cap | What it changes | Class | Upstream | Re-test |
|---|---|---|---|---|---|
| `patch-webui-projects-library` | over | Appends a wrapper to `api/workspace.py` that rebinds `load_workspaces` to merge in the `/opt/projects` folders. Anchors on the stock `def load_workspaces(` line and needs the file's `logger` and `Path` import. | adapter | stays in the adapter | `python3 scripts/test-projects-library.py` (skips when the WebUI image is not local) |
