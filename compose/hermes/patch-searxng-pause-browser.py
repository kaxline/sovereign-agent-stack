#!/usr/bin/env python3
"""Point the model at browser search while the searxng MCP server is paused.

Compatibility overlay. After 3 failed calls in a row, upstream's MCP circuit
breaker pauses that server for 60 seconds and answers every call with an
error that says to "use a different approach" without naming one. On
2026-11-05 a turn kept calling searxng_web_search through the pause until
same_tool_failure_halt ended it, instead of searching in the browser.

This wraps _check_circuit_breaker (tools/mcp/policy.py from v1.0.0, where
handlers.py and manager.py import it; tools/mcp/handlers.py on v0.23.6;
tools/mcp_tool_handlers.py before that): for the
searxng server only, the pause error also says how to search with
browser_exec and not to call searxng tools until the pause ends. Other MCP
servers keep upstream's text.

Run scripts/test-searxng-pause-browser.py on Hermes bumps.
"""
from __future__ import annotations

from overlay_patch import ROOT, edit

# v0.23.6 moved tools/mcp_tool_handlers.py to tools/mcp/handlers.py without a shim.
_NEW = ROOT / "tools" / "mcp" / "handlers.py"
HANDLERS = _NEW if _NEW.is_file() else ROOT / "tools" / "mcp_tool_handlers.py"
TAG = "[patch-searxng-pause-browser]"
MARKER = "# assistant-stack: searxng pause points at browser search"
ANCHOR = "def _check_circuit_breaker(server_name: str) -> Optional[str]:\n"
REGISTRY_IMPORT = "import invalidate_check_fn_cache, tool_error\n"
# v1.0.0 defines it in tools/mcp/policy.py. Wrapping it there, before handlers.py and
# manager.py import the name, covers both callers.
_POLICY = ROOT / "tools" / "mcp" / "policy.py"
if _POLICY.is_file() and ANCHOR in _POLICY.read_text():
    HANDLERS = _POLICY
    REGISTRY_IMPORT = "from tools.registry import tool_error\n"

WRAPPER = f'''

{MARKER}
_SEARCH_PAUSE_SERVERS = frozenset({{"searxng"}})
_SEARCH_PAUSE_HINT = (
    " While searxng is paused, search in the browser if you have browser_exec: "
    "new_tab('https://www.bing.com/search?q=two+to+six+keywords') (keywords joined with +), "
    "wait_for_load(), then print(page_info()) to read the results, and goto_url(link) to open one. "
    "Don't call searxng tools again until the pause ends."
)
_upstream_check_circuit_breaker = _check_circuit_breaker


def _check_circuit_breaker(server_name: str) -> Optional[str]:
    error = _upstream_check_circuit_breaker(server_name)
    if error is None or server_name not in _SEARCH_PAUSE_SERVERS:
        return error
    try:
        message = json.loads(error)["error"]
    except (ValueError, KeyError, TypeError):
        return error
    return tool_error(message + _SEARCH_PAUSE_HINT)
'''


def main() -> None:
    # The wrapper relies on these upstream names; each must occur once.
    needed = (ANCHOR, "\nimport json\n", REGISTRY_IMPORT)
    edit(HANDLERS, [(n, n) for n in needed], MARKER, TAG, append=WRAPPER)


if __name__ == "__main__":
    main()
