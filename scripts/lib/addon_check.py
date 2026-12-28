"""The host side of the connection check: the request scripts/lib/addon_probe.py
reads, and what addon.sh takes from the line it prints. addon_cli.py runs both.
The request holds secrets, so it goes only to the probe's stdin."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import addon_manifest as am
import addon_store as store

SCRIPT_DIR = "/stack/addons"  # where addon-connect.sh mounts the add-ons


def checked_entry(manifest: dict) -> dict | None:
    """The mcp.instances entry a check runs against, or None when there is
    nothing to check: no such entry, or a connect hook, which replaces the
    check."""
    if "connect" in (manifest.get("instances") or {}):
        return None
    return next((e for e in am.mcp_entries(manifest) if "instances" in e), None)


def _service_off(manifest: dict, url: str, flags: dict) -> bool:
    """Whether URL points at one of the add-on's own services and that service
    isn't running: the add-on or the service's gate is off."""
    host = urlsplit(url).hostname
    for spec in (manifest.get("services") or {}).values():
        if spec["compose"] != host:
            continue
        gate = am.service_gate(spec)
        if flags.get(manifest["builtin"]["flag"]) != "1" or (gate and flags.get(gate) != "1"):
            return True
    return False


def _text_problem(value: str) -> str:
    """Why VALUE can't be sent as a header value, or "". Never holds VALUE."""
    if not am.KEY_TEXT_RE.match(value):
        return "holds a line break or control character"
    if not value.isascii():
        return "holds a character that isn't ASCII"
    if value != value.strip():
        return "starts or ends with a space"
    return ""


def _sendable(name: str, value: str) -> None:
    """Raises store.InputError naming setting NAME when VALUE can't be sent."""
    problem = _text_problem(value)
    if problem:
        raise store.InputError(f"{name}: {problem}", name)


def _level(inst: dict, schema: dict, values: dict, secrets: dict, level: str, slug: str) -> dict | None:
    """One level's {"url", "headers"} as the bootstrap would fill them, or None
    when the entry has a key per level and LEVEL's key isn't given."""
    auth = inst.get("auth")
    key = ""
    if auth:
        key = secrets.get(auth["secret"][level], "")
        if not key:
            return None
        _sendable(auth["secret"][level], key)
    url = am.instance_url(inst["url"], values, schema, level, slug)
    problem = am.url_problem(url)
    if problem:
        raise store.InputError(problem, "url")
    name = am.instance_header_secret(inst)
    secret = secrets.get(name, "") if name else ""
    if name:
        if not secret:
            raise store.InputError(f"{name}: required", name)
        _sendable(name, secret)
    headers = am.fill_headers(inst, schema, values, secret)
    if isinstance(headers, str):
        raise store.InputError(f"header {headers} is empty or holds a control character")
    for header, value in headers.items():
        # The secret passed above, so a setting in the template is at fault.
        if _text_problem(value):
            for setting in am.SETTING_REF_RE.findall(inst["headers"][header]):
                _sendable(setting, str(values.get(setting, "")))
            raise store.InputError(f"header {header} {_text_problem(value)}")
    if auth:
        headers[auth["header"]] = f"{auth['scheme']} {key}".strip()
    return {"url": url, "headers": headers}


def request(manifest: dict, slug: str, values: dict, secrets: dict, flags: dict) -> dict | None:
    """The probe's request for one instance of MANIFEST, which checked_entry()
    accepts: VALUES its non-secret settings, SECRETS {setting: value}, FLAGS
    the .env flags. None when the add-on's own service is off. Raises
    store.InputError, naming the setting, for a URL, header or key that can't
    be sent."""
    inst = checked_entry(manifest)["instances"]
    spec = manifest["instances"]
    schema = spec["settings"]
    filled = {k: s["default"] for k, s in schema.items() if "default" in s and s["type"] != "secret"}
    filled.update(values)
    levels = {}
    for level in ("ro", "rw"):
        found = _level(inst, schema, filled, secrets, level, slug)
        if found:
            levels[level] = found
    if not levels:
        raise store.InputError("no key given")
    if any(_service_off(manifest, entry["url"], flags) for entry in levels.values()):
        return None
    # Without a key pair, levels that don't differ are one: ro.
    if not inst.get("auth") and levels["ro"] == levels["rw"]:
        del levels["rw"]
    sid = am.short_id(manifest["id"])
    check = spec.get("check") or {}
    base = filled.get("url")
    return {"id": sid, "slug": slug, "base": base if isinstance(base, str) else "",
            "values": filled, "levels": levels,
            "check": check if "tool" in check else None,
            "script": f"{SCRIPT_DIR}/{sid}/{check['script']}" if "script" in check else None,
            "errors": sorted(am.SHARED_ERRORS) + spec.get("errors", [])}


def _include(item) -> bool:
    return (isinstance(item, dict) and isinstance(item.get("key"), str) and isinstance(item.get("label"), str)
            and type(item.get("count")) is int and item["count"] >= 0)


def reply(manifest: dict, text: str, status: int, clean_line, clean_result) -> tuple[str, str, str, str]:
    """(error code, message, result, writeIncludes) from the probe's stdout
    TEXT and its container's exit STATUS. The code is empty on success; result
    and writeIncludes are JSON, empty when there is none. The line is untrusted:
    strings go through CLEAN_LINE and the result through CLEAN_RESULT, as a
    hook's do."""
    line = None
    for raw in text.splitlines():
        try:
            found = json.loads(raw)
        except ValueError:
            continue
        if isinstance(found, dict) and found.get("phase") in ("done", "error"):
            line = found
    failed = ("command_failed", "the check's container failed without a result", "", "")
    if line is None:
        return failed
    if line["phase"] == "error":
        name, message = line.get("error"), line.get("message")
        own = (manifest.get("instances") or {}).get("errors", [])
        if not (isinstance(name, str) and (name in am.SHARED_ERRORS or name in own)):
            return "command_failed", "the check reported an unknown error", "", ""
        return name, clean_line(message) if isinstance(message, str) else "", "", ""
    if status != 0:
        return failed
    includes = line.get("writeIncludes", [])
    if not (isinstance(includes, list) and all(_include(i) for i in includes)):
        return "command_failed", "the check returned counts in an unknown shape", "", ""
    includes = [{"key": clean_line(i["key"]), "label": clean_line(i["label"]), "count": i["count"]}
                for i in includes]
    result = clean_result(line.get("result"))
    return ("", "", json.dumps(result, separators=(",", ":")) if result else "",
            json.dumps(includes, separators=(",", ":")) if includes else "")
