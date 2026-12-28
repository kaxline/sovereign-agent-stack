"""Accessors over a parsed add-on manifest: the values other code reads out of
it, and the readers that tolerate a manifest that failed validation
(raw_mcp_list, raw_instance_template). Imports only rules."""

from __future__ import annotations

import datetime
import json

from .rules import ANY_TOOL, DATE_RE, HOOK_NAMES, INSTANCE_HOOKS, NAME_RE


def short_id(manifest_id: str) -> str:
    return manifest_id.rsplit(".", 1)[-1]


def canonical(manifest: dict) -> str:
    """The only layout allowed in the repo. sync-profiles.sh reads the
    `builtin` block with awk, which needs a fixed layout."""
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def is_str_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def share_auth_secrets(entries: list) -> dict | None:
    """The `mcp.instances.auth.secret` map of the first entry that has one."""
    for entry in entries:
        inst = entry.get("instances") if isinstance(entry, dict) else None
        auth = inst.get("auth") if isinstance(inst, dict) else None
        secret = auth.get("secret") if isinstance(auth, dict) else None
        if isinstance(secret, dict) and secret:
            return secret
    return None


def service_gate(spec):
    when = spec.get("when") if isinstance(spec, dict) else None
    gate = when.get("gate") if isinstance(when, dict) else None
    return gate if isinstance(gate, str) else None


def setting_for_flag(settings, flag) -> str | None:
    """The bool setting whose flag is FLAG, or None."""
    for name, spec in sorted((settings or {}).items() if isinstance(settings, dict) else []):
        if isinstance(spec, dict) and spec.get("type") == "bool" and spec.get("flag") == flag:
            return name
    return None


def generated_env(manifest: dict) -> list[str]:
    """`generate` as "ENV:encoding:bytes" strings, for plan-enable."""
    return [f"{g['env']}:{g['encoding']}:{g['bytes']}" for g in manifest.get("generate", [])]


def data_schemas(manifest: dict) -> list[str]:
    """Shared-Postgres schemas the add-on's data lives in (data.schemas)."""
    data = manifest.get("data")
    if isinstance(data, dict) and is_str_list(data.get("schemas")):
        return list(data["schemas"])
    return []


def data_volumes(manifest: dict) -> list[str]:
    """Compose volume names the add-on's data lives in (data.volumes)."""
    data = manifest.get("data")
    if isinstance(data, dict) and isinstance(data.get("volumes"), list):
        return list(data["volumes"])
    return []


def hook(manifest: dict, name: str) -> dict | None:
    """The hook `name` (prepare, init, connect or disconnect), or None."""
    if name not in INSTANCE_HOOKS and name not in HOOK_NAMES:
        return None
    where = manifest.get("instances") if name in INSTANCE_HOOKS else manifest.get("hooks")
    found = where.get(name) if isinstance(where, dict) else None
    return found if isinstance(found, dict) else None


def value_fits_type(t: str, value) -> bool:
    """Whether value has the Python type a setting of type t holds."""
    if t in ("string", "url", "path", "secret"):
        return isinstance(value, str)
    if t in ("int", "port"):
        return isinstance(value, int) and not isinstance(value, bool) and (
            t == "int" or 0 < value < 65536)
    if t == "bool":
        return isinstance(value, bool)
    if t == "list":
        return is_str_list(value)
    if t == "date":
        if not (isinstance(value, str) and DATE_RE.match(value)):
            return False
        try:
            datetime.date.fromisoformat(value)
        except ValueError:
            return False
        return True
    return True


def raw_mcp_list(manifest) -> list:
    raw = manifest.get("mcp") if isinstance(manifest, dict) else None
    return raw if isinstance(raw, list) else [raw]


def truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def mcp_entries(manifest: dict) -> list[dict]:
    """The manifest's mcp entries: `[mcp]` for an object, the list as is."""
    mcp = manifest.get("mcp")
    if isinstance(mcp, list):
        return mcp
    return [mcp] if mcp else []


def raw_instance_template(entry) -> str | None:
    """mcp.instances.name of an entry in a manifest that may be invalid, when it
    has the {slug}-after-a-prefix shape."""
    inst = entry.get("instances") if isinstance(entry, dict) else None
    name = inst.get("name") if isinstance(inst, dict) else None
    if not (isinstance(name, str) and name.count("{slug}") == 1 and not name.startswith("{slug}")
            and NAME_RE.match(name.replace("{slug}", "x"))):
        return None
    return name


def entry_params(manifest: dict, mcp: dict, environ) -> tuple[str, str, str]:
    """(timeout, connect timeout, flag) of MCP, an entry of valid MANIFEST: the
    timeouts from the env vars its mcp.env names when ENVIRON sets them, else
    its own; the flag is its when.gate, else builtin.flag."""
    env = mcp.get("env", {})
    timeout = environ.get(env.get("timeout", ""), "") or str(mcp["timeout"])
    connect = environ.get(env.get("connectTimeout", ""), "") or str(mcp.get("connectTimeout", ""))
    flag = mcp["when"]["gate"] if "when" in mcp else manifest["builtin"]["flag"]
    return timeout, connect, flag


def without_write_tools(mcp: dict, names: list[str]) -> list[str]:
    """NAMES less the entry's writeTools: what a read-only profile may list or pin."""
    write = set(mcp.get("writeTools", []))
    return [t for t in names if t not in write]


def pins(mcp: dict) -> list[str]:
    """The entry's pinned tools: mcp.pin, else every name in mcp.tools but *."""
    if "pin" in mcp:
        return list(mcp["pin"])
    return [t for t in mcp.get("tools", []) if t != ANY_TOOL]


def permissions(manifest: dict) -> dict:
    """The permissions block of a valid manifest, with cron and sends False
    when left out."""
    block = dict(manifest.get("permissions") or {})
    block.setdefault("cron", False)
    block.setdefault("sends", False)
    return block
