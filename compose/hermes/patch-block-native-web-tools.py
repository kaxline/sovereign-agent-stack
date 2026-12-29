#!/usr/bin/env python3
"""Rewrite hallucinated native web_search / web_extract to MCP SearXNG.

disabling agent.disabled_toolsets: [web] removes those tools from the model
schema, but Hermes still dispatches handle_function_call for names the model
invents. Refusing them caused retry loops (WebUI sessions burned dozens of
turns on "disabled on this stack"). When args are mappable, rewrite to the
MCP tools this stack actually exposes; otherwise return a terminal error that
does not invite another web_search/web_extract attempt.
"""
from __future__ import annotations

from overlay_patch import ROOT, edit, one_of

# v0.23.6 moved handle_function_call from model_tools.py (now a shim) to tools/calls.py.
TARGET = ROOT / "tools" / "calls.py"
if not TARGET.is_file():
    TARGET = ROOT / "model_tools.py"
TAG = "[patch-block-native-web-tools]"
MARKER = "# assistant-stack: rewrite native web tools to mcp"

NEEDLE = '''    function_args = coerce_tool_args(function_name, function_args)
    if not isinstance(function_args, dict):
        function_args = {}
    trace = list(tool_request_middleware_trace or [])
'''

PATCH = '''    function_args = coerce_tool_args(function_name, function_args)
    if not isinstance(function_args, dict):
        function_args = {}
    trace = list(tool_request_middleware_trace or [])

    # assistant-stack: rewrite native web tools to mcp
    # Hallucinated native web_* names are common with weaker tool-callers.
    # Rewrite to MCP when args allow; never execute native web on this stack.
    if function_name in {"web_search", "web_extract"}:
        _rewrite_name = None
        _rewrite_args = {}
        if function_name == "web_search":
            _q = function_args.get("query") or function_args.get("q")
            if isinstance(_q, str) and _q.strip():
                _rewrite_name = "mcp__searxng__searxng_web_search"
                _rewrite_args = {"query": _q.strip()}
                for _src in ("num_results", "limit", "max_results"):
                    if _src in function_args and "num_results" not in _rewrite_args:
                        _rewrite_args["num_results"] = function_args[_src]
        else:
            _url = function_args.get("url")
            if not _url:
                _maybe = function_args.get("query") or function_args.get("q")
                if isinstance(_maybe, str) and _maybe.strip().startswith(("http://", "https://")):
                    _url = _maybe.strip()
            if isinstance(_url, str) and _url.strip():
                _rewrite_name = "mcp__searxng__web_url_read"
                _rewrite_args = {"url": _url.strip()}
        if _rewrite_name:
            return handle_function_call(
                function_name=_rewrite_name,
                function_args=_rewrite_args,
                task_id=task_id,
                tool_call_id=tool_call_id,
                session_id=session_id,
                turn_id=turn_id,
                api_request_id=api_request_id,
                user_task=user_task,
                enabled_tools=enabled_tools,
                skip_pre_tool_call_hook=skip_pre_tool_call_hook,
                skip_tool_request_middleware=skip_tool_request_middleware,
                skip_tool_execution_middleware=skip_tool_execution_middleware,
                tool_request_middleware_trace=list(trace),
                enabled_toolsets=enabled_toolsets,
                disabled_toolsets=disabled_toolsets,
                CONVERSATION_ID_ARG
            )
        return tool_error(
            f"{function_name} is not available on this stack (native web "
            "toolset disabled). Call mcp__searxng__searxng_web_search with "
            "{query: ...} or mcp__searxng__web_url_read with {url: ...}. "
            "Do not call web_search or web_extract again this turn."
        )
'''


# v0.23.6 added a conversation_id parameter to handle_function_call; pass it on.
PATCH = PATCH.replace("                CONVERSATION_ID_ARG\n", "                conversation_id=conversation_id,\n"
                      if TARGET.name == "calls.py" else "")


# v1.1.2 also re-judges approvals.tools when the coercion changed the arguments. The rewritten
# call leaves tool_policy_checked at its default, so the policy judges the MCP tool too.
_COERCE = "    function_args = coerce_tool_args(function_name, function_args)\n"
_COERCE_V112 = _COERCE + """    # The caller cleared the args it passed; a coercion rewrite here must be judged again.
    tool_policy_checked = tool_policy_checked and function_args == received_args
"""


def main() -> None:
    edit(TARGET, [one_of((NEEDLE, PATCH),
                         (NEEDLE.replace(_COERCE, _COERCE_V112), PATCH.replace(_COERCE, _COERCE_V112)))],
         MARKER, TAG)


if __name__ == "__main__":
    main()
