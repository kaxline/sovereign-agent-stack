#!/usr/bin/env python3
"""Warn about Hermes cron jobs that can read mail or messages alongside other tools.

    python3 scripts/check-mail-cron.py [--hermes-home data/hermes]

Cron runs unattended. A job that can read mail (untrusted text) and also
reach the web, a browser, a shell or another MCP server could be steered by a
message into leaking mail. The same goes for iMessage history (the messages
MCP). Only an allowlist of mail and/or messages alone is safe; see
docs/email.md and docs/messages.md. This mirrors the rule for a job's tools in
Hermes with patch-cron-own-list-fence.py (docs/cron-fence.md): a job gets the
MCP servers its `enabled_toolsets` names, and none with `no_mcp` or an empty
list. With no list, or one that names no server, it gets those on the profile's
`platform_toolsets.cron` (the bootstrap writes one without mail; see
fence_mail_from_cron), or every enabled server when the profile has no such list.

    python3 scripts/check-mail-cron.py --own-lists [--hermes-home data/hermes]

lists instead the jobs whose own list names no server, with the enabled servers
each doesn't get because of that rule, and exits 0. upgrades/v0.3.27.sh uses it.

Reads each profile's config.yaml (MCP server names only) and cron/jobs.json
(names and tool settings only, never prompts). Prints one line per risky job
and exits 1 if there are any, 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from hermes_profiles import live_homes  # noqa: E402

# MCP servers that serve other people's text. A job may read any of them, but
# nothing else beside them.
READERS = {"mail-mcp:8000": "mail", "email-mcp:8000": "mail", "messages-mcp:8000": "messages"}
SAFE_NATIVE: set[str] = set()  # native toolsets allowed beside them: none


def mcp_servers(config: Path) -> dict[str, dict]:
    """{name: {"url": str, "enabled": bool}} from the top-level mcp_servers block."""
    servers: dict[str, dict] = {}
    try:
        lines = config.read_text().splitlines()
    except OSError:
        return servers
    inside = False
    current = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            inside = line.rstrip() == "mcp_servers:"
            current = None
            continue
        if not inside:
            continue
        m = re.match(r"^  ([^\s:#][^:]*):\s*$", line)
        if m:
            current = m.group(1).strip().strip("'\"")
            servers[current] = {"url": "", "enabled": True}
            continue
        m = re.match(r"^    (url|enabled):\s*(.*?)\s*$", line)
        if m and current:
            value = m.group(2).strip("'\"")
            if m.group(1) == "url":
                servers[current]["url"] = value
            else:
                servers[current]["enabled"] = value.lower() not in ("false", "no", "off", "0")
    return servers


def cron_list(config: Path) -> list[str] | None:
    """platform_toolsets.cron as a list, or None when it isn't set (an empty key too, as in Hermes)."""
    try:
        lines = config.read_text().splitlines()
    except OSError:
        return None
    section = key = None
    items: list[str] | None = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            section = line.rstrip().rstrip(":")
            key = None
            continue
        if section != "platform_toolsets":
            continue
        m = re.match(r"^  ([^\s:-][^:]*):\s*(.*?)\s*$", line)
        if m:
            key = m.group(1).strip()
            if key == "cron" and m.group(2) not in ("", "null", "~"):
                flow = m.group(2)
                if flow.startswith("["):
                    return [t.strip().strip("'\"") for t in flow.strip("[]").split(",") if t.strip()]
            continue
        m = re.match(r"^\s+-\s*(.+?)\s*$", line)
        if m and key == "cron":
            items = [*(items or []), m.group(1).strip("'\"")]
    return items


def bare_names(names: list, servers: set[str]) -> list[str]:
    """names with mcp-<server>, Hermes's other spelling, as <server>."""
    out = []
    for name in map(str, names):
        bare = name[4:] if name.startswith("mcp-") else name
        out.append(bare if name not in servers and bare in servers else name)
    return out


def cron_default(servers: dict[str, dict], platform: list[str] | None) -> set[str]:
    """The MCP servers a job that names none gets."""
    enabled = {n for n, s in servers.items() if s["enabled"]}
    if platform is None:
        return enabled
    listed = bare_names(platform, set(servers))
    return set() if "no_mcp" in listed else enabled & set(listed)


def names_no_server(job: dict, servers: dict[str, dict]) -> bool:
    """Whether the job has its own list, and it leaves the choice of MCP servers open."""
    own = job.get("enabled_toolsets")
    return bool(own) and "no_mcp" not in own and not set(bare_names(own, set(servers))) & set(servers)


def effective(job: dict, servers: dict[str, dict],
              platform: list[str] | None = None) -> tuple[set[str], set[str] | None]:
    """(MCP servers, native toolsets or None for "the profile's defaults") for one job."""
    own = job.get("enabled_toolsets")
    toolsets = platform if own is None else own
    native = None
    if toolsets is not None:
        native = set(bare_names(toolsets, set(servers))) - set(servers) - {"no_mcp"}
    if own is None or names_no_server(job, servers):
        return cron_default(servers, platform), native
    if "no_mcp" in own:
        return set(), native
    return {n for n in bare_names(own, set(servers)) if n in servers and servers[n]["enabled"]}, native


def agent_jobs(path: Path) -> list[dict]:
    """The profile's cron jobs that run an agent; none when there is no jobs.json to read."""
    try:
        data = json.loads((path / "cron" / "jobs.json").read_text())
    except (OSError, ValueError):
        return []
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    return [j for j in jobs if isinstance(j, dict) and not j.get("no_agent")] if isinstance(jobs, list) else []


def label_of(label: str, job: dict) -> str:
    paused = "" if job.get("enabled", True) else " (paused)"
    return f"{label}: cron job {job.get('id')} '{job.get('name')}'{paused}"


def own_lists(home: Path) -> list[str]:
    """One line per job whose own list names no server and that misses servers for it."""
    lines = []
    for label, path in live_homes(home):
        servers = mcp_servers(path / "config.yaml")
        enabled = {n for n, s in servers.items() if s["enabled"]}
        missing = sorted(enabled - cron_default(servers, cron_list(path / "config.yaml")))
        lines += [f"{label_of(label, job)}: {', '.join(missing)}"
                  for job in agent_jobs(path) if missing and names_no_server(job, servers)]
    return lines


def check(home: Path) -> list[str]:
    problems = []
    for label, path in live_homes(home):
        servers = mcp_servers(path / "config.yaml")
        enabled_mcp = {n for n, s in servers.items() if s["enabled"]}
        kind = {n: READERS[urlsplit(servers[n]["url"]).netloc] for n in enabled_mcp
                if urlsplit(servers[n]["url"]).netloc in READERS}
        readers = set(kind)
        if not readers:
            continue
        platform = cron_list(path / "config.yaml")
        for job in agent_jobs(path):
            mcp, native = effective(job, servers, platform)
            if not mcp & readers:
                continue
            others = sorted(mcp - readers)
            if native is None:
                others.append("the profile's default tools")
            else:
                others += sorted(native - SAFE_NATIVE)
            if others:
                reads = " and ".join(sorted({kind[n] for n in mcp & readers}))
                problems.append(f"{label_of(label, job)} can read {reads} alongside {', '.join(others)}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hermes-home", default="data/hermes", type=Path)
    parser.add_argument("--own-lists", action="store_true")
    args = parser.parse_args()
    if args.own_lists:
        for line in own_lists(args.hermes_home):
            print(line)
        return 0
    problems = check(args.hermes_home)
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
