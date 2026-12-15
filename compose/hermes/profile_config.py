#!/usr/bin/env python3
"""Read and write a Hermes profile's config.yaml for the bootstrap.

Runs inside the pinned Hermes image, which ships ruamel only, through
/opt/hermes/hermes_yaml. Compose mounts this file at /bootstrap/profile_config.py
in both bootstrap containers, and scripts/lib/hermes-yaml.sh mounts it for
host-side edits.

As a module, for the bootstrap's Python heredocs:

    sys.path.insert(0, "/bootstrap")
    from profile_config import load, save, walk

As a command:

    profile_config.py list --policy exact|superset|merge CONFIG DOTTED [ITEM...]
    profile_config.py platform-disabled CONFIG PLATFORM [--name NAME]
    profile_config.py has CONFIG DOTTED
    profile_config.py set-scalar [--json] [--existing] CONFIG DOTTED VALUE
    profile_config.py unset CONFIG DOTTED [DOTTED...]
    profile_config.py mcp-entry [--header NAME=VALUE]... [--headers JSON] CONFIG KEY URL TIMEOUT [TOOL...]
    profile_config.py mcp-drop-url CONFIG URL [--keep KEY]

Options go before the positional arguments: argparse reads a command's
positionals in one run. set-scalar, unset, mcp-entry and mcp-drop-url print
one line when they change the file and nothing when it already holds what
was asked; has prints nothing and answers with its exit status.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

HERMES_DIR = "/opt/hermes"
if HERMES_DIR not in sys.path:
    sys.path.insert(0, HERMES_DIR)

import hermes_yaml  # noqa: E402
from utils import atomic_yaml_write  # noqa: E402


def load(path: str | Path, *, merge_duplicates: bool = False) -> Any:
    """The parsed file, or {} when it is empty. Raises FileNotFoundError.

    merge_duplicates reads a file with repeated mapping keys (older setup runs
    appended a second platforms: block) by merging them, where hermes_yaml
    refuses the file.
    """
    raw = Path(path).read_text()
    if merge_duplicates:
        return _merging_yaml().load(raw) or {}
    return hermes_yaml.safe_load(raw) or {}


def save(path: str | Path, data: Any) -> None:
    """Write atomically, as Hermes does (temp file, fsync, replace)."""
    atomic_yaml_write(path, data)


def walk(data: dict, dotted: str, *, create: bool = True) -> tuple[dict | None, str]:
    """(parent mapping, leaf key) for a dotted key.

    With create, a missing or non-mapping step becomes {}; without it the
    parent is None when a step is missing.
    """
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            if not create:
                return None, parts[-1]
            child = {}
            node[part] = child
        node = child
    return node, parts[-1]


def profile_name(cfg_path: str | Path) -> str:
    """The profile a config.yaml belongs to: its directory under profiles/, else 'default'."""
    parent = Path(cfg_path).parent
    return parent.name if parent.parent.name == "profiles" else "default"


def profile_label(cfg_path: str | Path, dotted: str) -> str:
    """'<dotted> (<profile>)': one key is written to several profiles."""
    return f"{dotted} ({profile_name(cfg_path)})"


def _merge(a: Any, b: Any) -> Any:
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = _merge(out[k], v) if k in out else v
        return out
    return b


def _merging_yaml():
    from ruamel.yaml import YAML
    from ruamel.yaml.constructor import SafeConstructor

    class MergingConstructor(SafeConstructor):
        def construct_mapping(self, node, deep=False):
            self.flatten_mapping(node)
            out = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=True)
                value = self.construct_object(value_node, deep=True)
                out[key] = _merge(out[key], value) if key in out else value
            return out

    y = YAML(typ="safe", pure=True)
    y.Constructor = MergingConstructor
    return y


def set_list(cfg_path: str, dotted: str, desired: list[str], policy: str) -> str:
    """Make the list at dotted hold desired; returns the log line.

    Every key routed here must be a list, so a scalar found there is replaced.
    exact replaces any list that differs (keys the stack owns outright).
    superset leaves a longer list that covers desired alone and warns about
    any other real list. merge appends the missing items and keeps the rest;
    a non-empty scalar becomes the list's first item.
    """
    config = load(cfg_path)
    node, leaf = walk(config, dotted)
    current = node.get(leaf)
    label = profile_label(cfg_path, dotted)

    if policy == "merge":
        if isinstance(current, str) and current.strip():
            current = [current]
        elif not isinstance(current, list):
            current = []
        if all(item in current for item in desired):
            return f"{label} already includes {', '.join(desired)}"
        merged = list(current)
        added = []
        for item in desired:
            if item not in merged:
                merged.append(item)
                added.append(item)
        node[leaf] = merged
        save(cfg_path, config)
        return f"{'Setting' if not current else 'Adding ' + ', '.join(added) + ' to'} {label}"

    if current == desired:
        return f"{label} already set"
    if current == [] or not isinstance(current, list):
        node[leaf] = list(desired)
        save(cfg_path, config)
        return f"{'Setting' if current in (None, []) else 'Repairing'} {label}"
    if policy == "exact":
        node[leaf] = list(desired)
        save(cfg_path, config)
        dropped = [item for item in current if item not in desired]
        return f"Replacing {label}" + (f" (dropped {', '.join(map(str, dropped))})" if dropped else "")
    # Exact membership, not substring: '/opt/skills-backup' must not satisfy
    # a requirement for '/opt/skills'.
    if all(item in current for item in desired):
        return f"{label} already includes {', '.join(desired)}"
    return f"WARNING: {label} is {current!r} - not overwriting"


def set_platform_disabled(cfg_path: str, platform: str, name: str = "") -> str | None:
    """Pin platforms.<platform>.enabled=false; None when the file is missing.

    A file with duplicate top-level keys is rewritten even when the value is
    already false, so the duplicates go away.
    """
    path = Path(cfg_path)
    if not path.is_file():
        return None
    raw = path.read_text()
    data = load(path, merge_duplicates=True)
    dupes = bool(raw.strip()) and len(_merging_yaml().compose(raw).value) != len(data)
    platforms = data.get("platforms")
    if not isinstance(platforms, dict):
        platforms = {}
    entry = platforms.get(platform)
    if not isinstance(entry, dict):
        entry = {}
    suffix = f" on {name}" if name else ""
    if entry.get("enabled") is False and not dupes:
        return f"platforms.{platform}.enabled already false{suffix}"
    entry["enabled"] = False
    platforms[platform] = entry
    data["platforms"] = platforms
    save(path, data)
    return f"pinned platforms.{platform}.enabled=false{suffix}"


def has_value(cfg_path: str, dotted: str) -> bool:
    """True when the file exists and holds a non-null value at dotted."""
    try:
        node: Any = load(cfg_path)
    except FileNotFoundError:
        return False
    for part in dotted.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node is not None


def set_scalar(cfg_path: str, dotted: str, value: Any, *, existing: bool = False) -> str | None:
    """Set dotted to value; None when nothing changed.

    existing leaves the file alone when the file or a parent mapping is
    missing (a key on an MCP entry that isn't registered); without it missing
    parents are created and a missing file raises FileNotFoundError.
    """
    try:
        config = load(cfg_path)
    except FileNotFoundError:
        if existing:
            return None
        raise
    node, leaf = walk(config, dotted, create=not existing)
    if node is None or (leaf in node and node[leaf] == value):
        return None
    node[leaf] = value
    save(cfg_path, config)
    shown = "" if isinstance(value, (list, dict)) else f"={value}"
    return f"Set {profile_label(cfg_path, dotted + shown)}"


def unset(cfg_path: str, dotted_keys: list[str]) -> str | None:
    """Remove each dotted key that is present; None when none was (or no file)."""
    try:
        config = load(cfg_path)
    except FileNotFoundError:
        return None
    removed = []
    for dotted in dotted_keys:
        node, leaf = walk(config, dotted, create=False)
        if isinstance(node, dict) and leaf in node:
            del node[leaf]
            removed.append(dotted)
    if not removed:
        return None
    save(cfg_path, config)
    return f"Removed {', '.join(removed)} ({profile_name(cfg_path)})"


def mcp_entry(cfg_path: str, key: str, url: str, timeout: str, *, header: dict[str, str] | None = None,
              headers: dict[str, str] | None = None, tools: list[str] | None = None) -> str | None:
    """Write mcp_servers.<key>: url, timeout and headers, keeping its other keys.

    header sets those headers and keeps the entry's others; headers replaces
    them all. tools, when given, becomes tools.include. connect_timeout is
    removed: Hermes v1.0.0 deprecated it. Raises FileNotFoundError.
    """
    config = load(cfg_path)
    servers = config.get("mcp_servers")
    if not isinstance(servers, dict):
        servers = config["mcp_servers"] = {}
    before = copy.deepcopy(servers.get(key))
    entry = servers.get(key)
    if not isinstance(entry, dict):
        entry = servers[key] = {}
    entry["url"] = url
    entry["timeout"] = int(timeout) if str(timeout).isdigit() else timeout
    entry.pop("connect_timeout", None)
    if headers is not None:
        entry["headers"] = dict(headers)
    if header:
        current = entry.get("headers")
        entry["headers"] = {**(current if isinstance(current, dict) else {}), **header}
    if tools:
        block = entry.get("tools")
        entry["tools"] = {**(block if isinstance(block, dict) else {}), "include": list(tools)}
    if entry == before:
        return None
    save(cfg_path, config)
    return f"Wrote mcp_servers.{key} ({len(tools)} tools)" if tools else f"Wrote mcp_servers.{key}"


def mcp_drop_url(cfg_path: str, url: str, keep: str = "") -> str | None:
    """Remove every mcp_servers entry at url (trailing slash ignored) but keep."""
    try:
        config = load(cfg_path)
    except FileNotFoundError:
        return None
    servers = config.get("mcp_servers")
    if not isinstance(servers, dict):
        return None
    target = url.rstrip("/")
    removed = sorted(k for k, entry in servers.items()
                     if k != keep and isinstance(entry, dict)
                     and str(entry.get("url", "")).rstrip("/") == target)
    if not removed:
        return None
    for k in removed:
        del servers[k]
    save(cfg_path, config)
    return f"Removed MCP server(s) {', '.join(removed)} pointing at {url}"


def _header_arg(raw: str) -> tuple[str, str]:
    name, sep, value = raw.partition("=")
    if not sep or not name:
        raise argparse.ArgumentTypeError(f"--header takes NAME=VALUE, not {raw!r}")
    return name, value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="profile_config.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_list = sub.add_parser("list")
    p_list.add_argument("--policy", choices=("exact", "superset", "merge"), required=True)
    p_list.add_argument("config")
    p_list.add_argument("dotted")
    p_list.add_argument("items", nargs="*")
    p_plat = sub.add_parser("platform-disabled")
    p_plat.add_argument("config")
    p_plat.add_argument("platform")
    p_plat.add_argument("--name", default="")
    p_has = sub.add_parser("has")
    p_has.add_argument("config")
    p_has.add_argument("dotted")
    p_set = sub.add_parser("set-scalar")
    p_set.add_argument("--json", action="store_true", help="VALUE is JSON")
    p_set.add_argument("--existing", action="store_true",
                       help="only where the file and every parent mapping exist")
    p_set.add_argument("config")
    p_set.add_argument("dotted")
    p_set.add_argument("value")
    p_unset = sub.add_parser("unset")
    p_unset.add_argument("config")
    p_unset.add_argument("dotted", nargs="+")
    p_mcp = sub.add_parser("mcp-entry")
    p_mcp.add_argument("config")
    p_mcp.add_argument("key")
    p_mcp.add_argument("url")
    p_mcp.add_argument("timeout")
    p_mcp.add_argument("--header", type=_header_arg, action="append", default=[])
    p_mcp.add_argument("--headers", type=json.loads)
    p_mcp.add_argument("tools", nargs="*")
    p_drop = sub.add_parser("mcp-drop-url")
    p_drop.add_argument("config")
    p_drop.add_argument("url")
    p_drop.add_argument("--keep", default="")
    args = parser.parse_args(argv)

    if args.cmd == "has":
        return 0 if has_value(args.config, args.dotted) else 1
    try:
        if args.cmd == "list":
            line = set_list(args.config, args.dotted, args.items, args.policy)
        elif args.cmd == "platform-disabled":
            line = set_platform_disabled(args.config, args.platform, args.name)
        elif args.cmd == "set-scalar":
            value = json.loads(args.value) if args.json else args.value
            line = set_scalar(args.config, args.dotted, value, existing=args.existing)
        elif args.cmd == "unset":
            line = unset(args.config, args.dotted)
        elif args.cmd == "mcp-entry":
            line = mcp_entry(args.config, args.key, args.url, args.timeout, header=dict(args.header),
                             headers=args.headers, tools=args.tools)
        else:
            line = mcp_drop_url(args.config, args.url, args.keep)
    except FileNotFoundError:
        print(f"ERROR: {args.config} not found")
        return 1
    if line:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
