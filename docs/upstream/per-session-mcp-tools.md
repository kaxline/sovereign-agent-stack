# Upstream proposal: one chat's MCP tools

**Status: draft. Not filed.** Nothing here has been posted to GitHub. Filing either issue needs explicit approval in chat.

Two issues, from Boundary CR 0054. Neither is built in the stack: both are over the fork cap (R2 touches 2-3 upstream files, R1 3-4 files and 150+ lines), and Keith chose upstream only on 2026-12-10.

## Before filing

Checked on 2026-12-10 against `nousresearch/hermes-agent:v0.23.6` only, not upstream `main`, by reading the source; neither proposal was prototyped. Re-check the file paths and search upstream issues for "tools/call _meta session id" and "tools.configure per session" first.

## Issue 1

**Title:** Name the Hermes session and turn in each MCP `tools/call`

An MCP server shared by every session of a profile can't tell which chat a call came from. `_call_tool_racing_stdio_death` (`tools/mcp/handlers.py`) calls `server.session.call_tool(tool_name, arguments=args)`, and `_meta` carries only the progress token. The connection, its headers and the identity header belong to the server connection, which all sessions share. A server that keeps per-chat state (undo for the files a call changed, a per-chat refusal, an audit log naming the chat) has to guess from timing.

Proposed: when `mcp_servers.<name>.send_session_meta: true`, send `params._meta["hermes/session_id"]` and `params._meta["hermes/turn_id"]` on every `tools/call`. The MCP SDK in the image already takes `meta=` on `ClientSession.call_tool`. The session id would be the one the gateway gave the client (`session.create`) and the `session_id` of the call's `tool.start` event. Two things to settle:

- The handler runs on the MCP event loop thread, so the ids must be captured in the sync tool handler (`_make_tool_handler`) and passed down, not read from context variables on that thread.
- The turn id lives on the agent (`agent._current_turn_id`, set in `agent/turn_context.py`), which the tool handler doesn't receive. We haven't checked that it equals the `turn_id` the gateway sends in `message.start`.

## Issue 2

**Title:** Turn tools off for one session without changing `config.yaml`

`tools.configure` with a `session_id` (`_configure_session_tools`, `tui_gateway/methods_tools.py`) writes `server:tool` targets to `mcp_servers.<server>.tools.exclude` (`_apply_mcp_change`, `hermes_cli/tools_config_mcp.py`) and toolset names to `platform_toolsets.cli`, then saves `config.yaml` and rebuilds that session's agent. The change applies to every chat on the profile, so turning a tool off in one chat turns it off in new chats too.

Proposed: `tools.configure` with `scope: "session"` keeps the exclusions with the session (persisted, so a resumed session keeps them after a restart), applies them when the session's agent is built, and leaves `config.yaml` alone. `tools.list` and `tools.show` with that `session_id` reflect them.

Acceptance from the requesting client: with sessions A and B on one profile, `tools.configure {session_id: A, scope: "session", action: "disable", names: ["boundary:host_run"]}` leaves `config.yaml` unchanged; `tools.show` for A has no `mcp__boundary__host_run` and for B still has it; A keeps the exclusion after the gateway restarts and A is resumed.
