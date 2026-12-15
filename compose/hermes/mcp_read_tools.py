"""Read tools named on an untrusted MCP entry, which the trust gate lets run (Boundary CR 0059 R1).

Installed into the agent package by patch-mcp-read-tools.py. Hermes v1.0.0 asks before every
call on an entry with ``trust: untrusted`` and ignores the server's ``readOnlyHint``, since the
server could mark a write as a read. ``mcp_servers.<name>.read_tools`` comes from the config the
user's client wrote instead: a call to a listed tool skips the trust prompt (a spend limit still
applies), and every other tool on the entry still asks.

The list is read from the same config the gate reads ``trust`` from, on each gated call (the
parse is cached by file signature). Where an admin's managed entry sets ``trust``, only its list
counts. A name must also be a tool the server registered; anything else in the list is ignored,
and a list that isn't a list of strings counts as empty. A failed read asks, as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def entry_read_tools(native: Any, managed: Any) -> frozenset[str]:
    """The entry that sets ``trust`` decides, so the user's file never widens a managed entry."""
    entry = managed if isinstance(managed, dict) and "trust" in managed else native
    value = entry.get("read_tools") if isinstance(entry, dict) else None
    return frozenset(item for item in value if isinstance(item, str)) if isinstance(value, list) else frozenset()


def listed_read_tool(server_name: str, key: Any, tool_name: str) -> bool:
    from hermes_cli.config_backend import ConfigBackendUnavailable, read_config_doc_readonly
    from hermes_cli.managed_scope import load_managed_config
    from hermes_constants import get_hermes_home
    from tools.mcp.models import _key_scope, _resolve_server_key, get_runtime_store

    if tool_name not in get_runtime_store().tool_read_only_hints.get(_resolve_server_key(server_name), {}):
        return False

    def entry(doc: Any) -> Any:
        servers = doc.get("mcp_servers") if isinstance(doc, dict) else None
        return servers.get(server_name) if isinstance(servers, dict) else None

    scope = _key_scope(key)
    home = Path(scope) if scope and Path(scope).is_absolute() else get_hermes_home()
    try:
        try:
            native = entry(read_config_doc_readonly(home / "config.yaml"))
        except FileNotFoundError:
            native = None
        managed = entry(load_managed_config(strict=True))
    except (Exception, ConfigBackendUnavailable):  # any read failure keeps the prompt
        return False
    return tool_name in entry_read_tools(native, managed)
