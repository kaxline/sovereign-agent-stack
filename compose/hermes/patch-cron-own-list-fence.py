#!/usr/bin/env python3
"""Keep a cron job's own tool list inside the cron fence.

A job whose enabled_toolsets names no MCP server, and has no no_mcp, gets every
enabled server from Hermes, fenced ones included. With this overlay it gets the
servers platform_toolsets.cron allows, as a job with no list does. A saved
platform_toolsets.cron that names no configured server (its only one was
removed) gives none instead of all. A profile with no such list is unchanged.

The cron tool's description of enabled_toolsets gets the same rule. v1.0.0
doesn't state one there and is left alone. The fence is written first, so a
reworded description can't keep it off.

The rules are in docs/cron-fence.md. If the anchors move, Hermes starts
unpatched with the gap open, and make doctor reports it.
Re-test on Hermes bumps: scripts/test-cron-own-list-fence.py --image.
"""
from __future__ import annotations

from overlay_patch import ROOT, edit

TARGET = ROOT / "cron" / "scheduler.py"
TAG = "[patch-cron-own-list-fence]"
MARKER = "# assistant-stack: cron own list fence"

MERGE_DEF = "def _merge_mcp_into_per_job_toolsets(per_job: list[str], cfg: dict) -> list[str]:\n"
HELPER = f'''{MARKER}
def _cron_platform_tools(cfg: dict) -> set[str]:
    """The cron platform's toolsets; a saved list that names no MCP server gives none, not all."""
    from tools.toolsets import _coerce_platform_toolsets_value, _get_platform_tools
    saved = _coerce_platform_toolsets_value((cfg.get("platform_toolsets") or {{}}).get("cron"), "cron")
    return _get_platform_tools(cfg, "cron", include_default_mcp_servers=not isinstance(saved, list))


'''
MERGE_ALL = "    for name in sorted(enabled_mcp):\n        if name not in result:\n"
MERGE_FENCED = "    for name in sorted(enabled_mcp & _cron_platform_tools(cfg)):\n        if name not in result:\n"
DEFAULT = '        return sorted(_get_platform_tools(cfg or {}, "cron"))\n'
DEFAULT_FENCED = "        return sorted(_cron_platform_tools(cfg or {}))\n"

TOOL = ROOT / "tools" / "cronjob_tools.py"
OLD_RULE = ('A non-empty list also gets all enabled MCP servers unless it names some (only those) '
            'or includes \\"no_mcp\\" (none).')
NEW_RULE = ('A non-empty list that names no MCP server also gets the servers cron jobs get by default, not all of them. '
            'Naming any gives only those, so name every one the prompt needs; \\"no_mcp\\" gives none.')


def main() -> None:
    edit(TARGET, [(MERGE_DEF, HELPER + MERGE_DEF), (MERGE_ALL, MERGE_FENCED), (DEFAULT, DEFAULT_FENCED)],
         MARKER, TAG)
    if "all enabled MCP servers" in TOOL.read_text(encoding="utf-8"):
        edit(TOOL, [(OLD_RULE, NEW_RULE)], NEW_RULE, TAG)


if __name__ == "__main__":
    main()
