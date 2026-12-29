"""The connection check for a Home Assistant home, run by scripts/lib/addon_probe.py.

It refuses an old version and an administrator's token, and counts what write
access includes. Each request is sent once, because Home Assistant can ban an
address after failed logins. No name from the home goes into a result or a
message.
"""

import json
import re
import secrets
from urllib.parse import urlsplit

import hermes_yaml

MINIMUM = (2026, 12, 2)
# An outside server's text, so only a version's shape is accepted and repeated.
VERSION = re.compile(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})[0-9A-Za-z.+-]{0,32}", re.ASCII)
LIVE_CONTEXT = "homeassistant__GetLiveContext"
DOORS = ("door", "garage", "gate")
# The counts leave these out, since nothing says what one of them moves.
WIDER = "Write access covers everything exposed; a switch, scene or group can also move a door."
EXPOSE = "Choose what to expose in Home Assistant under Settings > Voice assistants > Expose."


def check(server, values):
    address = urlsplit(values["url"])
    # "?" and "#" by character: urlsplit drops them when nothing follows.
    if address.path not in ("", "/") or "?" in values["url"] or "#" in values["url"] or "@" in address.netloc:
        raise server.refuse("bad_input", "Use the address of Home Assistant alone, such as "
                            "http://192.0.2.10:8123, with no path, query or user name.")
    try:
        return examine(server)
    except Exception as exc:
        name = getattr(exc, "name", None)
        if name == "no_mcp":
            raise server.refuse(name, "Home Assistant has no MCP server at this address. Add the Model Context "
                                "Protocol Server integration under Settings > Devices & services.") from None
        if name == "server_unreachable" and (address.hostname or "").rstrip(".").endswith(".local"):
            raise server.refuse(name, f"{exc.message} A .local name may not resolve inside a container. Use Home "
                                "Assistant's IP address, and give it a fixed one in your router.") from None
        raise


def examine(server):
    version = supported_version(server)
    tools = server.tools()
    # Listed even when nothing is exposed. A list without it can't be trusted for the script count either.
    if LIVE_CONTEXT not in tools:
        raise server.refuse("check_failed", "Home Assistant's MCP server didn't list the tools this check needs.")
    scripts = sum(tool.startswith("script__") for tool in tools)
    refuse_administrator(server)
    entries = exposed(server)
    entities = len(entries)
    locks = sum(entry["domain"] == "lock" for entry in entries)
    covers = [entry.get("attributes", {}).get("device_class") for entry in entries if entry["domain"] == "cover"]
    doors = sum(kind in DOORS for kind in covers)
    return {
        "result": {"version": version, "entities": entities, "note": note(version, entities, scripts)},
        "write_includes": [
            {"key": "locks", "label": "locks", "count": locks},
            {"key": "doors", "label": "doors, garage doors or gates", "count": doors},
            # A garage door with no class set lands here.
            {"key": "covers_other", "label": "other covers (blinds, or no type set)", "count": len(covers) - doors},
            {"key": "scripts", "label": "scripts, which can do anything they were written to do", "count": scripts},
        ],
    }


def supported_version(server):
    config = server.get("api/config")
    version = config.get("version") if isinstance(config, dict) else None
    found = VERSION.fullmatch(version) if isinstance(version, str) else None
    if not found:
        raise server.refuse("check_failed", "Home Assistant didn't report a version this check can read.")
    if tuple(map(int, found.groups())) < MINIMUM:
        raise server.refuse("old_version", f"Home Assistant {version} is too old. Update it to "
                            f"{'.'.join(map(str, MINIMUM))} or later.")
    return version


def refuse_administrator(server):
    # An id no install has: a normal user is refused before it is looked up.
    status = server.post(f"api/mcp/{secrets.token_hex(16)}", {})
    if status == 404:
        raise server.refuse("admin_token", "This token belongs to an administrator. Make a user that isn't an "
                            "administrator, and create a long-lived access token for it.")
    if status != 403:
        raise server.refuse("check_failed", "Couldn't tell whether the token belongs to an administrator: "
                            f"Home Assistant answered with status {status}.")


def exposed(server):
    """The live context's entries, each with a domain; none when nothing is
    exposed. A reply that can't be read is a failure, because counting it as
    zero would understate what write access includes."""
    text = server.call(LIVE_CONTEXT, allow_error=True)
    unreadable = server.refuse("check_failed", "Couldn't read which entities are exposed to Assist, so what "
                               "write access includes is unknown.")
    try:
        reply = json.loads(text)
        # Home Assistant answers with this error when no entity is exposed.
        if "expose entities" in reply.get("error", ""):
            return []
        lead, _, body = reply["result"].partition("\n")
        entries = hermes_yaml.safe_load(body) if lead.startswith("Live Context:") else None
    except Exception:
        raise unreadable from None
    if not (isinstance(entries, list) and entries
            and all(isinstance(entry, dict) and isinstance(entry.get("domain"), str)
                    and isinstance(entry.get("attributes", {}), dict) for entry in entries)):
        raise unreadable
    return entries


def note(version, entities, scripts):
    """What a terminal prints after "Connected."."""
    start = f"Home Assistant {version}; "
    things = f"{entities} {'entity' if entities == 1 else 'entities'}"
    runnable = f"{scripts} {'script' if scripts == 1 else 'scripts'}"
    if entities and scripts:
        return f"{start}{things} and {runnable} are exposed to Assist. {WIDER}"
    if entities:
        return f"{start}{things} {'is' if entities == 1 else 'are'} exposed to Assist. {WIDER}"
    if scripts:
        return f"{start}{runnable} {'is' if scripts == 1 else 'are'} exposed to Assist and no entities are."
    return f"{start}nothing is exposed to Assist yet. {EXPOSE}"
