#!/usr/bin/env python3
"""Index mcp_servers.<name>.search_keywords in tool_search.

Hermes v0.23.2 builds each deferred tool's search text from its name, its
server's name, its description and its parameter names. A server whose tools
never say the product name is unreachable by it: Vikunja's tools never say
"Vikunja", so `vikunja create project` found only find_action.

The bootstrap writes search_keywords from an add-on manifest's mcp.keywords
(compose/hermes/bootstrap-api-profile.sh). It is either a list of words for
every tool of the server, or a mapping from a tool-name glob ("*" for all,
"projects_*") to words. Hermes's MCP config loader ignores the key.
Re-test on Hermes bumps: scripts/test-tool-search-keywords.py --image.
"""
from __future__ import annotations

from overlay_patch import ROOT, edit, one_of

TARGET = ROOT / "tools" / "tool_search_catalog.py"
TAG = "[patch-tool-search-keywords]"
MARKER = "# assistant-stack: mcp search keywords"

OLD_BUILD = '''    catalog: list[CatalogEntry] = []
    for td in tool_defs:
'''
NEW_BUILD = '''    catalog: list[CatalogEntry] = []
    keywords = _mcp_search_keywords()  # assistant-stack: mcp search keywords
    for td in tool_defs:
'''

# v1.1.2 scores a per-entry search_hint above the description, so the keywords join it.
OLD_BUILD_V112 = '''    catalog = []
    hints: dict[str, dict[str, str]] = {}
    for td in tool_defs:
'''
NEW_BUILD_V112 = '''    catalog = []
    keywords = _mcp_search_keywords()  # assistant-stack: mcp search keywords
    hints: dict[str, dict[str, str]] = {}
    for td in tool_defs:
'''
OLD_HINT_V112 = "                                    search_hint=hint))\n"
NEW_HINT_V112 = "                                    search_hint=hint + _keywords_for(keywords, source_name, name)))\n"

OLD_TOKENS = "source_name=source_name, _tokens=_tokenize(_entry_search_text(td, source_label))))"
NEW_TOKENS = ("source_name=source_name, _tokens=_tokenize(\n"
              "                _entry_search_text(td, source_label) + _keywords_for(keywords, source_name, name))))")

HELPERS = '''def _mcp_search_keywords() -> dict[str, Any]:
    """assistant-stack: mcp_servers.<name>.search_keywords from config.yaml, by server."""
    try:
        from hermes_cli.config import load_config_readonly
        servers = load_config_readonly().get("mcp_servers") or {}
        return {k: v.get("search_keywords") for k, v in servers.items()
                if isinstance(v, dict) and v.get("search_keywords")}
    except Exception:
        return {}


def _keywords_for(keywords: dict[str, Any], source_name: str, name: str) -> str:
    """assistant-stack: the words a server's search_keywords give one of its tools."""
    raw = keywords.get(source_name.removeprefix("mcp-")) if source_name.startswith("mcp-") else None
    if isinstance(raw, (list, tuple)):
        raw = {"*": raw}
    if not isinstance(raw, dict):
        return ""
    import fnmatch
    bare = name.rsplit("__", 1)[-1]  # mcp__todos_main__projects_create -> projects_create
    words = [w for pattern, ws in raw.items() if fnmatch.fnmatchcase(bare, str(pattern))
             for w in (ws if isinstance(ws, (list, tuple)) else [ws])]
    return " " + " ".join(str(w) for w in words) if words else ""


def build_catalog('''


def main() -> None:
    edit(TARGET, [("def build_catalog(", HELPERS), one_of((OLD_BUILD, NEW_BUILD), (OLD_BUILD_V112, NEW_BUILD_V112)),
                  one_of((OLD_TOKENS, NEW_TOKENS), (OLD_HINT_V112, NEW_HINT_V112))],
         MARKER, TAG)


if __name__ == "__main__":
    main()
