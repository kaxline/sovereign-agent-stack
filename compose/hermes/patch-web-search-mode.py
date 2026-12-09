#!/usr/bin/env python3
"""Let HERMES_WEB_SEARCH_MODE send the searxng MCP tools to the keyless ring.

Compatibility overlay (not upstream). Copies web_search_mode.py (and the
blocked_fetch_hint.py it imports) into the agent package, and makes
_make_tool_handler (tools/mcp/handlers.py; tools/mcp_tool_handlers.py before v0.23.6) return
web_search_mode.wrap_handler(...) around its handler. wrap_handler leaves
every tool but searxng_web_search and web_url_read alone, and returns
upstream's handler untouched in the default `private` mode. See
web_search_mode.py.

Run scripts/test-web-search-mode.py on Hermes bumps.
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, edit, install

AGENT = ROOT / "agent"
TAG = "[patch-web-search-mode]"
MARKER = "# assistant-stack: web search mode"

DEF_ANCHOR = (
    "def _make_tool_handler(server_name: str, tool_name: str, tool_timeout: float, *, "
    "native_images: bool = False):\n"
)
HELPER = (
    f"{MARKER}\n"
    "def _wrap_web_search_mode(server_name, tool_name, handler):\n"
    "    try:\n"
    "        from agent.web_search_mode import wrap_handler\n"
    "    except Exception:\n"
    "        logger.warning(\"web search mode overlay unavailable; searxng tools use upstream handlers\", exc_info=True)\n"
    "        return handler\n"
    "    return wrap_handler(server_name, tool_name, handler)\n"
    "\n\n"
)
RETURN_ANCHOR = (
    "        return _mcp_result_with_native_images(text, image_paths) if native_images and not "
    "_result_is_error(text) else text\n"
    "    return _handler\n"
)
RETURN_NEW = (
    "        return _mcp_result_with_native_images(text, image_paths) if native_images and not "
    "_result_is_error(text) else text\n"
    "    return _wrap_web_search_mode(server_name, tool_name, _handler)\n"
)
# v0.23.6 moved tools/mcp_tool_handlers.py to tools/mcp/handlers.py (no shim) and renamed its logger.
NEW = ROOT / "tools" / "mcp" / "handlers.py"
HANDLERS = NEW if NEW.is_file() else ROOT / "tools" / "mcp_tool_handlers.py"
NEEDED = ("\nlogger = logging.getLogger(",)


def main() -> None:
    install(BOOTSTRAP / "web_search_mode.py", AGENT / "web_search_mode.py", TAG)
    install(BOOTSTRAP / "blocked_fetch_hint.py", AGENT / "blocked_fetch_hint.py", TAG)
    edit(HANDLERS, [(DEF_ANCHOR, HELPER + DEF_ANCHOR), (RETURN_ANCHOR, RETURN_NEW)],
         MARKER, TAG, requires=NEEDED)


if __name__ == "__main__":
    main()
