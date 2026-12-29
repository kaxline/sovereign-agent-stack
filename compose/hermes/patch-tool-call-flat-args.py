#!/usr/bin/env python3
"""Normalize weak-model tool_call argument shapes for deferred MCP tools.

Fixes observed in WebUI sessions:

1. Flat siblings: tool_call({name, query}) instead of arguments={query}, in a
   ``calls`` entry, beside ``calls``, or in the legacy single shape
2. Nested name: tool_call({calls: [{arguments: {name, url}}]}) with no name on
   the entry. ``arguments`` may be a dict or a JSON string. The name is taken
   out of ``arguments`` before upstream's "requires a 'name'" check, so the
   bridge-tool refusal still applies to it.
3. Short MCP aliases: tool_call({name: "web_url_read", ...}) instead of
   mcp__searxng__web_url_read (not deferrable under the short name)

These are stack-wide compatibility shims: correct calls are unchanged.

A stringified ``calls`` (tool_call({calls: "[{...}]"})) is parsed upstream
(#114484) in every tag the overlays support (v0.22.7, v0.23.1, v0.23.2, v0.23.6), so
this overlay no longer edits that check. scripts/test-text-tool-call-recovery.py
covers every shape above.
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, edit, install

# normalize_tool_call_entries: session_rules.tool_call_entries from v1.1.2, tools.deferral from
# v0.23.6, tools.tool_search_validation before that. Each move left an import or a shim behind.
TARGET = next((p for p in (ROOT / "session_rules" / "tool_call_entries.py", ROOT / "tools" / "deferral.py")
               if p.is_file()), ROOT / "tools" / "tool_search_validation.py")
MARKER = "# assistant-stack: tool_call arg shape fixes"
TAG = "[patch-tool-call-flat-args]"

ALIASES_SRC = BOOTSTRAP / "stack_tool_aliases.py"
ALIASES_DST = ROOT / "tools" / "stack_tool_aliases.py"

STACK_ALIASES = '''
from tools.stack_tool_aliases import STACK_TOOL_ALIASES as _STACK_TOOL_ALIASES
'''

# Insert just before entries.append in normalize_tool_call_entries.
OLD_APPEND = '''        if not isinstance(raw_args, dict):
            return [], f"tool_call calls[{position}].arguments must be an object"
        entries.append({"name": name, "arguments": raw_args})
'''

NEW_APPEND = '''        if not isinstance(raw_args, dict):
            return [], f"tool_call calls[{position}].arguments must be an object"
        # assistant-stack: tool_call arg shape fixes
        if not raw_args and isinstance(raw, dict):
            _flat = {
                k: v for k, v in raw.items()
                if k not in ("name", "arguments")
            }
            if _flat:
                raw_args = _flat
        if not raw_args and isinstance(args, dict) and position == 0:
            _flat = {
                k: v for k, v in args.items()
                if k not in ("name", "arguments", "calls")
            }
            if _flat:
                raw_args = _flat
        name = _STACK_TOOL_ALIASES.get(name, name)
        entries.append({"name": name, "arguments": raw_args})
'''

# Also tolerate legacy single-shape with flat siblings when name is present
# but arguments missing — upstream already does args.get("arguments").
OLD_LEGACY_SINGLE = '''        if not str(args.get("name") or "").strip():
            return [], "tool_call requires 'calls' (an array of {name, arguments})"
        raw_calls = [{"name": args.get("name"), "arguments": args.get("arguments")}]
'''

NEW_LEGACY_SINGLE = '''        if not str(args.get("name") or "").strip():
            return [], "tool_call requires 'calls' (an array of {name, arguments})"
        # assistant-stack: tool_call arg shape fixes (legacy single)
        _legacy_args = args.get("arguments")
        if _legacy_args is None:
            _legacy_args = {
                k: v for k, v in args.items()
                if k not in ("name", "arguments", "calls")
            } or {}
        raw_calls = [{"name": args.get("name"), "arguments": _legacy_args}]
'''

# Take a name nested in the entry's arguments before upstream refuses the entry.
OLD_NAME_CHECK = '''        name = str(raw.get("name") or "").strip()
        if not name:
            return [], f"tool_call calls[{position}] requires a 'name'"
'''

NEW_NAME_CHECK = '''        name = str(raw.get("name") or "").strip()
        # assistant-stack: tool_call nested name
        _nested = raw.get("arguments") if not name else None
        if isinstance(_nested, str):
            try:
                _nested = json.loads(_nested)
            except json.JSONDecodeError:
                _nested = None
        if isinstance(_nested, dict) and str(_nested.get("name") or "").strip():
            name = str(_nested["name"]).strip()
            raw = {**raw, "arguments": {k: v for k, v in _nested.items() if k != "name"}}
        if not name:
            return [], f"tool_call calls[{position}] requires a 'name'"
'''

def main() -> None:
    install(ALIASES_SRC, ALIASES_DST, TAG)
    anchor = "def normalize_tool_call_entries("
    edit(TARGET, [(anchor, STACK_ALIASES + "\n" + anchor), (OLD_APPEND, NEW_APPEND),
                  (OLD_LEGACY_SINGLE, NEW_LEGACY_SINGLE), (OLD_NAME_CHECK, NEW_NAME_CHECK)],
         MARKER, TAG)


if __name__ == "__main__":
    main()
