#!/usr/bin/env python3
"""Keep a profile's cron jobs off mail, Messages, fenced add-ons and the browser.

The bootstrap's fence_mail_from_cron runs this once per profile; the comment
above that function gives the rules. Compose mounts it at
/bootstrap/cron_fence.py in both bootstrap containers, beside
profile_config.py, which it imports.

    cron_fence.py CONFIG ADDON_MANIFEST_PY ADDONS_DIR ADDON_DATA_DIR

Prints one line per change or warning and nothing else; exits 0 unless
CONFIG can't be read or written.
"""

from __future__ import annotations

import atexit
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

MAIL_URLS = ("mail-mcp:8000", "mail-drafts-mcp:8000", "messages-mcp:8000")
BROWSER = "browser"


def origin(url):
    """(scheme, host, port) of a URL, None when it has no host. A connected
    Actual budget's write entry is http://actual-mcp-rw:3000/<slug>/mcp, on
    the host of the fenced http://actual-mcp-rw:3000/mcp."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme.lower())
    except ValueError:
        return None
    if not parts.hostname:
        return None
    return (parts.scheme.lower(), parts.hostname.lower(), port)


def names(value):
    return {str(v) for v in value} if isinstance(value, list) else set()


class HermesToolsets:
    """Hermes' cron toolsets, or configurable None when the lookup failed."""

    def __init__(self, out):
        try:
            from hermes_cli.tools_config import _configurable_keys, _get_platform_tools
            from toolsets import TOOLSETS
        except Exception as exc:  # an upstream rename: keep the old fence, say so
            out.append(f"warning: Hermes toolset lookup unavailable, browser stays in cron: {exc}")
            self.configurable = None
            self.core = ["hermes-cron"]
            return
        self._platform_tools = _get_platform_tools
        self._toolsets = TOOLSETS
        self.configurable = set(_configurable_keys())
        self.core = self.without_browser(["hermes-cron"])

    def without_browser(self, entries):
        """entries minus browser, with each Hermes bundle that includes the browser
        replaced by the toolsets it turns on for cron, browser left out."""
        out = []
        for entry in entries:
            name = str(entry)
            if name == BROWSER:
                continue
            if name in self._toolsets and name not in self.configurable:
                parts = self._platform_tools({"platform_toolsets": {"cron": [name]}}, "cron",
                                             include_default_mcp_servers=False) & self.configurable
                if BROWSER in parts:
                    out += [t for t in sorted(parts - {BROWSER}) if t not in out]
                    continue
            if entry not in out:
                out.append(entry)
        return out


def read_manifests(manifest_py, addons_dir, data_dir, out):
    """(names, urls, plugin toolsets, client-allow urls, known) from the add-on
    manifests; known is False, and the rest empty, when they can't be read."""
    try:
        spec = importlib.util.spec_from_file_location("addon_manifest", manifest_py)
        addon_manifest = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(addon_manifest)
        names_, urls = addon_manifest.cron_fence(Path(addons_dir), data_dir=Path(data_dir))
        toolsets = addon_manifest.cron_fence_toolsets(Path(addons_dir))
        allow_urls = addon_manifest.cron_client_allow(Path(addons_dir))
    except Exception as exc:  # no add-on is registered without the module either
        out.append(f"warning: add-on cron fence unavailable: {exc}")
        return set(), set(), [], [], False
    return set(names_), set(urls), toolsets, allow_urls, True


def fence(cfg_path: Path, manifest_py: str, addons_dir: str, data_dir: str) -> list[str]:
    """Apply the fence to cfg_path and return the lines to log."""
    from profile_config import load, profile_name, save

    out: list[str] = []
    hermes = HermesToolsets(out)
    addon_names, addon_urls, addon_toolsets, allow_urls, fence_known = read_manifests(
        manifest_py, addons_dir, data_dir, out)
    state_path = cfg_path.parent / ".mail-cron-toolsets.json"
    profile = profile_name(cfg_path)

    config = load(cfg_path)
    notes: list[str] = []
    dirty = False

    def finish(after=None):
        if dirty:
            save(cfg_path, config)
        if after:
            after()
        return out + notes

    # Hermes turns a plugin's toolset on for every platform, cron included, unless
    # known_plugin_toolsets.<platform> lists it and platform_toolsets.<platform>
    # doesn't. A fenced add-on's toolset goes into known_plugin_toolsets.cron while
    # its plugin is enabled on this profile, and comes out once it isn't.
    plugins_cfg = config.get("plugins") if isinstance(config.get("plugins"), dict) else {}
    on_plugins = names(plugins_cfg.get("enabled")) - names(plugins_cfg.get("disabled"))
    plugin_ts = {ts for name, ts in addon_toolsets if name in on_plugins}
    idle_ts = {ts for _name, ts in addon_toolsets} - plugin_ts
    known = config.get("known_plugin_toolsets")
    if plugin_ts and known is None:
        known = config["known_plugin_toolsets"] = {}
    if isinstance(known, dict):
        known_cron = known.get("cron") if isinstance(known.get("cron"), list) else []
        want = [t for t in known_cron if t not in idle_ts] + sorted(plugin_ts - names(known_cron))
        if want != known_cron:
            if want:
                known["cron"] = want
            else:
                known.pop("cron", None)
            if not known:
                config.pop("known_plugin_toolsets", None)
            dirty = True
            notes.append(f"plugin toolsets cron jobs on {profile} don't get unless they ask: "
                         f"{', '.join(want) or 'none'}")
    elif plugin_ts:
        notes.append(f"WARNING: known_plugin_toolsets on {profile} is not a mapping; "
                     f"{', '.join(sorted(plugin_ts))} not kept out of cron")

    servers = config.get("mcp_servers") or {}
    enabled = {str(n) for n, s in servers.items()
               if isinstance(s, dict)
               and str(s.get("enabled", True)).lower() not in ("false", "no", "off", "0")}
    addon_origins = {o for o in map(origin, addon_urls) if o}
    mail = {n for n in enabled
            if any(u in str(servers[n].get("url", "")) for u in MAIL_URLS)
            or n in addon_names or origin(str(servers[n].get("url", ""))) in addon_origins}

    # A client's per-entry setting, cron_fence: fenced keeps the server out
    # whatever its address; allowed keeps it in although its address is a fenced
    # add-on's, if that add-on sets permissions.cronClientAllow. Any other value
    # fences it.
    allow_origins = {o for o in map(origin, allow_urls) if o}
    for n in sorted(enabled):
        if "cron_fence" not in servers[n]:
            continue
        mark = servers[n]["cron_fence"]
        url = str(servers[n].get("url", ""))
        if mark == "fenced":
            mail.add(n)
        elif mark != "allowed":
            mail.add(n)
            notes.append(f"WARNING: cron_fence on {n} ({profile}) is not fenced or allowed; it stays out of cron")
        elif n in mail:
            if any(u in url for u in MAIL_URLS):
                why = "it is at a mail or Messages address"
            elif n in addon_names:
                why = "the stack manages this entry"
            elif not fence_known:
                why = "the add-on manifests couldn't be read"
            elif origin(url) not in allow_origins:
                why = "its add-on doesn't let clients allow it in cron"
            else:
                mail.discard(n)
                notes.append(f"{n} on {profile} is not fenced from cron: cron_fence: allowed")
                continue
            notes.append(f"WARNING: cron_fence: allowed refused for {n} on {profile}: {why}; it stays out of cron")
    platform = config.get("platform_toolsets")
    platform = platform if isinstance(platform, dict) else {}
    current = platform.get("cron")
    try:
        managed = json.loads(state_path.read_text()) == current
    except (OSError, ValueError):
        managed = False
    others = sorted(enabled - mail) or ["no_mcp"]

    def server_name(entry):
        """The server a list entry names: Hermes takes mcp-<server> for <server> too."""
        name = str(entry)
        bare = name.removeprefix("mcp-")
        return bare if name not in servers and bare in servers else name

    # A fenced plugin toolset named in a cron list would be on despite known_plugin_toolsets.
    listed_ts = plugin_ts & names(current)

    if not fence_known and managed and current is not None:
        # Without the manifests we can't tell which add-ons to fence; keep the
        # list we wrote last time rather than open cron to them.
        notes.append(f"kept platform_toolsets.cron on {profile} as it was")
        return finish()

    if not mail and hermes.configurable is None:
        if managed and current is not None:
            platform.pop("cron", None)
            config["platform_toolsets"] = platform
            dirty = True
            notes.append(f"removed the cron tool list added for fenced servers ({profile})")
            return finish(lambda: state_path.unlink(missing_ok=True))
        if listed_ts:
            platform["cron"] = [t for t in current if str(t) not in listed_ts]
            config["platform_toolsets"] = platform
            dirty = True
            notes.append(f"took {', '.join(sorted(listed_ts))} out of your platform_toolsets.cron on {profile}")
        return finish()

    fenced = sorted(mail) + ([BROWSER] if hermes.configurable is not None else [])
    if current is None or managed:
        desired = hermes.core + others
    else:
        desired = [t for t in current if server_name(t) not in mail and str(t) not in listed_ts]
        if hermes.configurable is not None:
            desired = hermes.without_browser(desired)
        if not {server_name(t) for t in desired} & (enabled | {"no_mcp"}):
            # Cron jobs would get no MCP server; without patch-cron-own-list-fence.py, all of them.
            desired += others
    if desired == current:
        notes.append(f"cron jobs on {profile} already can't reach {', '.join(fenced)} unless they ask")
        return finish()
    platform["cron"] = desired
    config["platform_toolsets"] = platform
    dirty = True
    if current is None or managed:
        notes.append(f"pinned platform_toolsets.cron on {profile} without {', '.join(fenced)}: "
                     f"{', '.join(desired)}")
        return finish(lambda: state_path.write_text(json.dumps(desired)))
    notes.append(f"took {', '.join(sorted(set(fenced) | listed_ts))} out of your platform_toolsets.cron on {profile}")
    return finish()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 4:
        print("usage: cron_fence.py CONFIG ADDON_MANIFEST_PY ADDONS_DIR ADDON_DATA_DIR", file=sys.stderr)
        return 2
    # Importing Hermes' toolset code writes SOUL.md, auth.lock and a config
    # backup into HERMES_HOME. Every path here comes from argv, so give it a
    # scratch home before the first Hermes import.
    os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="cron-fence-")
    atexit.register(shutil.rmtree, os.environ["HERMES_HOME"], True)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    for line in fence(Path(args[0]), args[1], args[2], args[3]):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
