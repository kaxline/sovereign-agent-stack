#!/usr/bin/env python3
"""Make tool_search also surface already-visible core tools.

Local models (e.g. Qwen via LM Studio) often call tool_search for capabilities
that are already in the primary tool list. Upstream tool_search only scans the
deferred MCP/plugin catalog, so queries like "send_message" / "Signal" return
empty and the model wrongly concludes the tool does not exist.

When a query matches a visible/core tool, return those hits with an explicit
call-directly hint.
"""
from __future__ import annotations

from overlay_patch import ROOT, edit

# v0.23.6 moved tools.tool_search to tools.deferral and left a generated shim behind.
TARGET = ROOT / "tools" / "deferral.py"
if not TARGET.is_file():
    TARGET = ROOT / "tools" / "tool_search.py"
TAG = "[patch-tool-search-visible]"
MARKER = "# assistant-stack: also search visible/core tools"

# v0.22 multi-query dispatch.
OLD = '''    catalog = build_catalog(_deferrable_in(current_tool_defs))
    remote_entries: list[list[CatalogEntry]] = [[] for _ in queries]
    hosted_failure: Optional[str] = None
    if connections_in_scope(current_tool_defs):
        remote_entries, hosted_failure = connector_entries_by_group(
            queries, connector_search=connector_search, call=call)
    results: list[dict[str, Any]] = []
    tools_map: dict[str, dict[str, Any]] = {}
    available_sources = _available_source_summary(catalog)
    for position, query in enumerate(queries):
        corpus = catalog + remote_entries[position]
        hits = search_catalog(corpus, query, limit=limit)
        for h in hits:
            tools_map.setdefault(h.name, _shared_tool_record(h))
        matches = [h.name for h in hits]
        group: dict[str, Any] = {"query": query, "matches": matches}
        if not matches and available_sources:
            group["available_sources"] = available_sources
            group["hint"] = (
                "This query returned no lexical matches, but the sources above "
                "are connected and their tools remain available. Retry "
                "tool_search with the service name plus a concrete action or "
                "object before concluding the capability is unavailable.")
        results.append(group)
'''

NEW = '''    catalog = build_catalog(_deferrable_in(current_tool_defs))
    visible_catalog = build_catalog(_visible_in(current_tool_defs))
    remote_entries: list[list[CatalogEntry]] = [[] for _ in queries]
    hosted_failure: Optional[str] = None
    if connections_in_scope(current_tool_defs):
        remote_entries, hosted_failure = connector_entries_by_group(
            queries, connector_search=connector_search, call=call)
    results: list[dict[str, Any]] = []
    tools_map: dict[str, dict[str, Any]] = {}
    available_sources = _available_source_summary(catalog)
    for position, query in enumerate(queries):
        corpus = catalog + remote_entries[position]
        hits = search_catalog(corpus, query, limit=limit)
        for h in hits:
            tools_map.setdefault(h.name, _shared_tool_record(h))
        matches = [h.name for h in hits]
        group: dict[str, Any] = {"query": query, "matches": matches}
        # assistant-stack: also search visible/core tools
        visible_hits = search_catalog(visible_catalog, query, limit=limit)
        q_lower = query.lower()
        if any(k in q_lower for k in ("send_message", "signal", "telegram", "discord", "slack")):
            for h in list(visible_hits):
                if h.name == "send_message":
                    visible_hits = [h] + [x for x in visible_hits if x.name != "send_message"]
                    break
        if visible_hits:
            for h in visible_hits:
                tools_map.setdefault(h.name, {
                    **_shared_tool_record(h),
                    "hint": "Already in your active tool list — call it directly (do not use tool_call).",
                })
            group["already_available"] = [h.name for h in visible_hits]
            if not matches:
                group["hint"] = (
                    "Matched tools that are already visible in this session. "
                    "Call them directly by name; tool_search only discovers deferred MCP/plugin tools."
                )
        elif not matches and available_sources:
            group["available_sources"] = available_sources
            group["hint"] = (
                "This query returned no lexical matches, but the sources above "
                "are connected and their tools remain available. Retry "
                "tool_search with the service name plus a concrete action or "
                "object before concluding the capability is unavailable. "
                "Also check tools already in your active list (for example "
                "send_message) and call those directly.")
        results.append(group)
'''

HELPER_NEEDLE = '''def _deferrable_in(tool_defs: list[dict[str, Any]]) -> list[dict[str, Any]]:
'''

HELPER_INSERT = '''def _visible_in(tool_defs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """assistant-stack: tools already in the model-facing (non-deferred) list."""
    return classify_tools(tool_defs, load_config_readonly().effective_defer_tools)[0]


def _deferrable_in(tool_defs: list[dict[str, Any]]) -> list[dict[str, Any]]:
'''


# v1.1.2 searches the loaded tools itself and answers "Already loaded. Call the tool directly."
UPSTREAM_SEARCHES_LOADED = "    loaded = build_catalog(visible)\n"


def main() -> None:
    if TARGET.is_file() and UPSTREAM_SEARCHES_LOADED in TARGET.read_text(encoding="utf-8"):
        print(f"{TAG} nothing to do: this Hermes searches the loaded tools itself")
        return
    edit(TARGET, [(HELPER_NEEDLE, HELPER_INSERT), (OLD, NEW)], MARKER, TAG)


if __name__ == "__main__":
    main()
