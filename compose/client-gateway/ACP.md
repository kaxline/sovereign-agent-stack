# ACP pin

The gateway serves ACP v1. What it is built and tested against:

| What | Version | Checked |
|---|---|---|
| ACP schema (`schema/acp-v1.json`, `schema/acp-v1-meta.json`) | v1.31.0 (2026-11-10), stable | 2026-11-12 |
| Transport | Streamable HTTP & WebSocket RFD, revision 2026-10-30, WebSocket profile only | 2026-11-12 |
| TypeScript SDK (Boundary) | `@agentclientprotocol/sdk` 2.6.0, `experimental/ws-client` with the `ws` package | 2026-11-12 |
| Python SDK | `agent-client-protocol` 1.0.0 (schema v1.23.0); not used by the gateway | 2026-11-12 |
| Hermes | `nousresearch/hermes-agent:v1.0.0`, legacy protocol on the dashboard's `/api/ws` (`dashboard.sessions: legacy`) | 2026-12-11 |

The schema files are copied unchanged from the ACP repository's release assets. To move the pin,
replace both files, update this table and `ACP_SCHEMA_VERSION` in `client_gateway/connection.py`,
and run `scripts/test-client-gateway-*.py`.

`initialize` reports `agentInfo.version` as `<gateway>+acp.<schema>`, currently
`1.0.0+acp.1.31.0`. The first part is `GATEWAY_VERSION` in `client_gateway/connection.py`, bumped
by hand when a gateway change is one a client could notice; the second is the schema pin above.
Compose passes the gateway no stack tag, so the version names the gateway build, not the stack
release.

Transport choices that follow the RFD: the server sends `Acp-Connection-Id` on the 101 response;
one JSON-RPC message per text frame; sessions are routed by `sessionId` in the body, with no
`Acp-Session-Id` header on WebSocket.

Drafts implemented early under `_io.github.kaxline.stack/` names are listed in `schema/stack.json`
as they land, each with the RFD it mirrors.

## Stack extensions

`schema/stack.json` describes the extensions the gateway sends and accepts: the
`_io.github.kaxline.stack/tool.generating` notification, the error `data` object, the
`stack:context` prompt resource, and the `_meta["io.github.kaxline.stack"]` objects on session
setup params and responses, prompt responses and `session/list` rows. Only `tool.generating` is listed in `x-methods`, so it is the
only one `client_gateway/validate.py` checks, and only the test client checks it (the gateway
validates incoming request params, and only when `CLIENT_GATEWAY_VALIDATE=1`, which is off in
production). The other definitions are documentation only.

`initialize` lists the extension methods the gateway sends in
`agentCapabilities._meta["io.github.kaxline.stack"].extensions`: an object that maps each method
name, without the `_io.github.kaxline.stack/` prefix, to a version integer. Today that is
`{"tool.generating": 1}`. A client that wants a notification checks for its key; a missing key means
an older gateway that never sends it. New keys are added without a protocol change, so ignore keys
you don't know. A test keeps the keys in step with `x-methods`.

## Client context

A client can give the model context that is not part of the user's message, at two levels.

`systemPrompt` on `session/new`, `session/load` and `session/resume` is session context. Only
`mode: "append"` with `text` blocks is accepted. The gateway joins the blocks with a blank line
and sends the result to Hermes as `context` on `session.create` or `session.resume`, which appends
it to the system prompt without storing it. Blank text clears it. A load or resume without
`systemPrompt` leaves a live Hermes session's context as it is, and a session Hermes has to rebuild
starts with none. The gateway does not resend it when it resumes a session on its own, so send it
again on `session/load` or `session/resume`.

A `resource` block in `session/prompt` whose `uri` is `stack:context` is turn context
(`StackContextResource` in `schema/stack.json`). Its `text` goes to Hermes as `context` on
`prompt.submit` instead of into the prompt text, and applies to that turn. With more than one such
block, the last wins.

Each is limited to 16,000 characters; longer text answers `context_invalid`. A prompt with turn
context cannot be queued: while Hermes still reports a turn running it answers
`context_while_busy`. That can happen just after the previous turn's response, so send it again.
`context_unsupported` means Hermes runs the session's turns on an isolated compute host, where it
takes neither kind of context; the error comes from `session/prompt`.

## Session lifetime

A session stays open while a connection watches it (`session/new`, `session/load` or
`session/resume` on that connection) or a turn runs on it. `session/close` from its last watcher
closes it at once and interrupts a running turn. A connection that drops without `session/close`
(app quit, network loss) does not interrupt its turns: they run to the end with nobody watching,
Hermes gets a deny for their approval requests and a cancel for their clarify requests, and
their prompt answers go nowhere. Once a session has no watcher and no running turn, the gateway closes it and its Hermes
runtime, either at the drop or when its last turn ends. A client that reconnects with
`session/resume` or `session/load` while the turn still runs gets its remaining updates and
requests; the client is attached before the gateway calls Hermes, so a request raised during the
call reaches it. After the session closes, `session/load` or `session/resume` opens it again.

Hermes can also ask the user for something ACP has no method for: a `secret` or `sudo` password,
or a vault action (`vault.unlock_prompt`, `vault.save_login`, `vault.code`, `vault.create_login`,
`vault.capture_secret`). A client never sees these. The gateway answers each with an empty value,
which Hermes treats as the user declining, so a login or secret step the model asked for is skipped
and the turn goes on. The vault prompt slot (Boundary CR 0050) makes `browser_vault` `create_login`
and `capture_secret` send their `vault.*` requests over this socket, so they reach the gateway
and are declined here; the user is not asked in the ACP chat. `approval` and `clarify` requests are
the ones a client answers, through `session/request_permission` and `elicitation/create`.

## Slow clients

Every frame to a client, responses and notifications, waits in one queue per connection that the
gateway writes to the socket in order. Frames that answer the client's own request (responses,
error replies and a `session/load` replay) wait for room in the queue, so a long replay reaches the
client whole. Updates and requests from a session go to each watcher's queue without waiting for
any socket, so a client that stops reading does not hold up the other watchers or the turn. When
one of those finds 1024 frames waiting in a connection's queue, the gateway closes the socket with
code 1008 and reason `client too slow`, and treats it as a dropped connection: it stops watching its
sessions, its requests other than `session/prompt` are cancelled, its turns keep running, and
permission requests waiting on it count as unanswered. A client that reconnects and loads the
session gets its history with `session/load`.

## Errors

Clients branch on `data["io.github.kaxline.stack"].reason` (`StackErrorData` in
`schema/stack.json`). Parse errors, frames that are not JSON-RPC 2.0 objects and cancelled
requests (-32800) carry no `data`.

| Reason | Code | Sent when |
|---|---|---|
| `invalid_request` | -32600 | A request's `id`, `method` or `params` has the wrong type. |
| `duplicate_request_id` | -32600 | The `id` belongs to a request still in progress. |
| `method_not_found` | -32601 | The gateway does not serve the method. |
| `invalid_params` | -32602 | A param is missing or has the wrong type, or fails schema validation when `CLIENT_GATEWAY_VALIDATE=1`. |
| `session_not_open` | -32002 | `session/prompt` for a session this connection has not opened with `session/new`, `load` or `resume`. |
| `session_not_found` | -32002 | Hermes has no stored session with that id. |
| `session_busy` | -32602 | Hermes refused `session/delete` or `session/prompt` because the session is busy. |
| `session_read_only` | -32602 | `session/prompt` on a cron session, which can be loaded but takes no prompts. |
| `system_prompt_mode_unsupported` | -32602 | `systemPrompt.mode` is not `append`. |
| `system_prompt_invalid` | -32602 | `systemPrompt.content` has a block that is not `text`. |
| `prompt_content_unsupported` | -32602 | The prompt has a binary resource or a block type the gateway does not take, such as an image. |
| `context_invalid` | -32602 | `systemPrompt` or `stack:context` text is over 16,000 characters, or Hermes rejected the context. |
| `context_while_busy` | -32602 | A prompt with `stack:context` arrived while a turn was running. |
| `context_unsupported` | -32602 | Client context on a session that runs on an isolated compute host. |
| `history_budget_invalid` | -32602 | `historyBudget` is not a positive integer. 0 does not mean no budget: leave the field out. |
| `profile_mismatch` | -32602 | Hermes refused a `profile` that differs from the session's. The gateway sends no `profile` on `prompt.submit`, where Hermes makes this check. |
| `rewind_invalid` | -32602 | Hermes rejected a rewind. The gateway sends no rewind parameters, and this applies to the three `rewind_` reasons below too. |
| `rewind_target_not_found` | -32602 | See `rewind_invalid`. |
| `rewind_stale` | -32602 | See `rewind_invalid`. |
| `rewind_empties_session` | -32602 | See `rewind_invalid`. |
| `turn_failed` | -32603 | The turn ended with an error. `failureReason` holds Hermes' reason when the turn completed with status `error`. |
| `runtime_restarted` | -32603 | The gateway lost its Hermes connection while the turn was running or queued. |
| `runtime_unavailable` | -32603 | Hermes is not reachable. |
| `runtime_timeout` | -32603 | Hermes did not answer a call in time. |
| `runtime_busy` | -32603 | Hermes has no free session slot. `runtime_code` holds its code. |
| `runtime_error` | -32603 | Any other Hermes error, with its code in `runtime_code`. |
| `internal_error` | -32603 | The gateway raised an unexpected exception, named in `type`. |

`_meta["io.github.kaxline.stack"].cwd.reason` on a `session/new` response uses the same reasons.
`mcpServers.skipped[].reason` is `mcp_server_not_registered` when the profile has no enabled
server of that name, or `mcp_lookup_failed` when Hermes did not answer the lookup, in which case
every requested server is skipped and none is known to be missing.

## session/list

`session/list` returns one page of the identity's sessions with no `nextCursor`. The gateway does
not read the request's `cwd` or `cursor`, so every call returns the same list whatever they say.
It asks Hermes for 200 sessions and then drops every row whose stored source is not empty or
`"boundary"`, so the reply can hold fewer than 200 sessions while more exist, and a client cannot
page to them.

The source comes from `_meta["io.github.kaxline.stack"].source` on `session/new` (default
`"boundary"`). A session created with any other source is never listed but still loads and resumes
by `sessionId`. Resume always sends Hermes the source `"boundary"`, whatever the session was
created with.
