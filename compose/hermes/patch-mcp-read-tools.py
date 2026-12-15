#!/usr/bin/env python3
"""Let listed read tools on an untrusted MCP entry run without the trust prompt (Boundary CR 0059 R1).

Compatibility overlay; upstream issue drafted in docs/upstream/mcp-read-tools.md, not filed.
Installs mcp_read_tools.py as tools/mcp_read_tools.py and, in tools/mcp/policy.py
``_trust_gate_check``, ungates a call on a ``trust: untrusted`` entry whose
``mcp_servers.<name>.read_tools`` names the tool. An entry without the key is unchanged.
``hermes config set`` already accepts the key: mcp_servers is a free-form section.

Run scripts/test-mcp-read-tools.py --image on Hermes bumps.
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, edit, install

TAG = "[patch-mcp-read-tools]"
MARKER = "# assistant-stack: mcp read tools"

ANCHOR = '''        gated = False
    charge = None
'''
NEW = f'''        gated = False
    if gated and trust == _models._TRUST_UNTRUSTED:  {MARKER}
        from tools.mcp_read_tools import listed_read_tool
        if listed_read_tool(server_name, key, tool_name):
            logger.info("MCP trust gate: '%s' on untrusted server '%s' is in its read_tools; not asking", tool_name, server_name)
            gated = False
    charge = None
'''


def main() -> None:
    install(BOOTSTRAP / "mcp_read_tools.py", ROOT / "tools" / "mcp_read_tools.py", TAG)
    edit(ROOT / "tools" / "mcp" / "policy.py", [(ANCHOR, NEW)], MARKER, TAG,
         requires=("def _trust_gate_check(",))


if __name__ == "__main__":
    main()
