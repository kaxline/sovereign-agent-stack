# Upstream proposal: read tools named in config on an untrusted MCP entry

**Status: draft. Not filed.** Nothing here has been posted to GitHub. Filing the issue needs explicit approval in chat.

The stack works around this with `compose/hermes/mcp_read_tools.py` and `patch-mcp-read-tools.py` (Boundary CR 0059 R1). Once upstream honours a config list of read tools, delete both, their mounts in `docker-compose.yml` and their line in `compose/hermes/overlays.list`, and delete `scripts/test-mcp-read-tools.py` with its line in `scripts/tests.manifest` (or keep both as a check on upstream's behaviour if the key name matches).

## Before filing

Checked on 2026-12-15 against `nousresearch/hermes-agent:v1.0.0` only, not upstream `main`. Re-check the file paths and search upstream issues for "untrusted readOnlyHint read tools" first.

## Issue text

**Title:** Untrusted MCP servers ask before every read; let the config name the read tools

Since v1.0.0, `_trust_gate_check` in `tools/mcp/policy.py` gates every call on an entry that isn't `trust: full` (`gated = trust != _TRUST_FULL`), and `_tool_is_read_only` returns False for any untrusted server, so `readOnlyHint` no longer exempts reads. The reason is sound: an untrusted server could mark a write as a read.

The cost falls on clients that register servers they didn't write but whose tools they know, calendars being the common case. An agent that looks at a week, then an event, then free time raises three prompts, and users learn to approve without reading, which weakens the prompts on changes. In a cron run (`approvals.cron_mode: deny`, the default) every read is declined unless the user answered **always** for that tool beforehand. `trust: full` would remove the prompt from the writes too.

Proposed: an optional `mcp_servers.<name>.read_tools: [tool, ...]`, honoured only with `trust: untrusted`. A call to a listed tool runs without the trust prompt; every other tool on the entry asks as now. The list comes from config the user or their client wrote, not from the server, so it keeps the reason for ignoring `readOnlyHint`. Names that match no discovered tool are ignored, and a value that isn't a list of strings counts as none. `hermes config set` already accepts the key, since `mcp_servers` is a free-form section.

The stack's overlay adds five lines to `_trust_gate_check`, after the remembered-grant check: when the entry is untrusted and the tool is listed, `gated = False`. A spend limit still applies. It reads the list from the same config `_raw_server_entry_trust` reads (managed config first when it sets `trust`, so a user's file can't widen an admin's untrusted entry), on each gated call, through the signature-cached `read_config_doc_readonly`. Upstream would more naturally record the list at discovery next to `trust_levels` in `_record_tool_trust_metadata` and `_record_scope_trust` (`tools/mcp/handlers.py`), so an adopting profile's own list applies, as its own `trust` does.

Open question for upstream: whether a listed tool should also count as `SAFE_READ_ONLY` in `classify_retry_safety`. The overlay leaves retries unchanged.

Reproduction on v1.0.0, through the dashboard dispatcher with a stub model and a stdio MCP server offering `caldav_get_events` and `caldav_create_event`, registered with `trust: untrusted`: a turn that calls `caldav_get_events` sends an `approval` request, and with `HERMES_CRON_SESSION=1` the same call is declined.
