# Upstream proposal: search keywords for an MCP server's tools

**Status: draft. Not filed.** Nothing here has been posted to GitHub. Filing the issue needs explicit approval in chat.

The stack works around this with `compose/hermes/patch-tool-search-keywords.py`, which reads `mcp_servers.<name>.search_keywords`, and the bootstrap writes that key from an add-on manifest's `mcp.keywords`. Once upstream offers a way to add words to a server's search text, delete the overlay, its `compose/hermes/overlays.list` line, and `scripts/test-tool-search-keywords.py` with its line in `scripts/tests.manifest`, and point the bootstrap at the upstream key.

## Before filing

Checked on 2026-12-02 against `nousresearch/hermes-agent:v0.23.2` only, not upstream `main`. Re-check the line numbers. Searches of upstream issues for "tool_search keywords", "tool_search mcp description" and "tool search server name" found nothing. #145816 (closed by its author) describes the rarest-token gate below.

## Issue text

**Title:** tool_search can't find an MCP server's tools by the product name when their descriptions don't say it

`build_catalog` (`tools/tool_search_catalog.py:101`) indexes a deferred tool's name words, its server's name (`_listing_group_label`), its description and its top-level parameter names. A server whose descriptions never name the product, registered under a generic key, is unreachable by the product name. `search_catalog` then admits only documents that carry the query's rarest token (`_gate_token`), so one word the tool lacks removes it outright.

Seen with Vikunja's MCP server (2.8.0) registered as `todos` (now `todos-main`): the only tool whose description says "Vikunja" is `find_action`, so `vikunja create project` returns `find_action` alone, and `create a new list in vikunja` returns nothing, because no tool carries "new". `create project` alone ranks `projects_create` first.

Proposed: an optional per-server `search_keywords` in `mcp_servers.<name>`, either a list of words for every tool or a map from a tool-name glob to words, appended to each matching tool's search text. The server key stays the operator's choice and the descriptions stay the server's. The stack's version is about 30 lines in `tools/tool_search_catalog.py`: `build_catalog` reads the map from `load_config_readonly()` once per build and appends the words after `_entry_search_text`.
