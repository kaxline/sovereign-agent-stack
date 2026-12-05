# ACP pin

The gateway serves ACP v1. What it is built and tested against:

| What | Version | Checked |
|---|---|---|
| ACP schema (`schema/acp-v1.json`, `schema/acp-v1-meta.json`) | v1.31.0 (2026-11-10), stable | 2026-11-12 |
| Transport | Streamable HTTP & WebSocket RFD, revision 2026-10-30, WebSocket profile only | 2026-11-12 |
| TypeScript SDK (Boundary) | `@agentclientprotocol/sdk` 2.6.0, `experimental/ws-client` with the `ws` package | 2026-11-12 |
| Python SDK | `agent-client-protocol` 1.0.0 (schema v1.23.0); not used by the gateway | 2026-11-12 |
| Hermes | `nousresearch/hermes-agent:v0.23.1`, legacy protocol on the dashboard's `/api/ws` | 2026-11-12 |

The schema files are copied unchanged from the ACP repository's release assets. To move the pin,
replace both files, update this table, and run `scripts/test-client-gateway-*.py`.

Transport choices that follow the RFD: the server sends `Acp-Connection-Id` on the 101 response;
one JSON-RPC message per text frame; sessions are routed by `sessionId` in the body, with no
`Acp-Session-Id` header on WebSocket.

Drafts implemented early under `_io.github.kaxline.stack/` names are listed in `schema/stack.json`
as they land, each with the RFD it mirrors.

## Stack extensions

`schema/stack.json` describes the extensions the gateway sends and accepts: the
`_io.github.kaxline.stack/tool.generating` notification, the error `data` object, and the
`_meta["io.github.kaxline.stack"]` objects on session setup params and responses, prompt
responses and `session/list` rows. Only `tool.generating` is listed in `x-methods`, so it is the
only one `client_gateway/validate.py` checks, and only the test client checks it (the gateway
validates incoming request params, and only when `CLIENT_GATEWAY_VALIDATE=1`, which is off in
production). The other definitions are documentation only.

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
