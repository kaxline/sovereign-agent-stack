"""The add-on instance store under <data_dir>/<short-id>/ and the URLs of its
instances: slugs and files (store_slugs, read_instance), key files
(instance_key_env, key_problem), URL templates (fill_url, instance_url,
endpoint_url) and the per-instance profile binding (bind_problem). The
bootstrap reads the store through here; addon_store writes it on the host.
Imports rules only."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .rules import (
    ACCESS, KEY_TEXT_RE, SECRET_REF_RE, SETTING_REF_RE, SLUG_RE, UNATTENDED_PROFILE,
)


def store_slugs(store: Path) -> tuple[list[str], list[str]]:
    """(slugs, bad file names) of instances/*.json under an add-on's store.
    Names starting with a dot are neither."""
    try:
        files = sorted(p.name for p in (store / "instances").iterdir()
                       if p.name.endswith(".json") and not p.name.startswith("."))
    except OSError:
        return [], []
    good = [f[:-len(".json")] for f in files if SLUG_RE.match(f[:-len(".json")])]
    bad = [f for f in files if not SLUG_RE.match(f[:-len(".json")])]
    return good, bad


def instance_key_env(name: str, suffix: str = "KEY") -> str:
    """crm-sales-eu -> CRM_SALES_EU_KEY, the profile .env key holding an
    instance's key. The bootstrap's addon_instance_key_env does the same. A
    secret header names its key after the secret setting instead
    (caldav-personal, password -> CALDAV_PERSONAL_PASSWORD)."""
    return re.sub(r"[^A-Za-z0-9]", "_", f"{name}_{suffix}").upper()


def instance_header_secret(inst: dict) -> str | None:
    """The secret setting an mcp.instances.headers block names, if any."""
    for template in (inst.get("headers") or {}).values():
        m = SECRET_REF_RE.search(template)
        if m:
            return m.group(1)
    return None


def read_instance(store: Path, slug: str) -> dict | None:
    """instances/<slug>.json under an add-on's store as stored, or None when it
    is missing, unreadable or not a JSON object. No schema defaults."""
    try:
        stored = json.loads((store / "instances" / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return stored if isinstance(stored, dict) else None


def is_endpoint(values) -> bool:
    """Whether stored instance VALUES are an endpoint instance (CR 0044,
    connect --endpoint): one whose endpoint is a string. An ill-typed endpoint
    makes a normal instance, here and in every caller."""
    return isinstance(values, dict) and isinstance(values.get("endpoint"), str)


def instance_with_defaults(store: Path, slug: str, schema: dict) -> dict | None:
    """read_instance() over the schema's defaults, or None as read_instance gives it."""
    stored = read_instance(store, slug)
    if stored is None:
        return None
    values = {k: s["default"] for k, s in schema.items() if isinstance(s, dict) and "default" in s}
    values.update(stored)
    return values


def fill_url(template: str, values: dict, schema: dict) -> str:
    """Fill {setting:<name>} refs. A url setting loses trailing slashes, and
    the literal text after its ref when it already ends with it, so a stored
    https://crm.example.com/mcp in "{setting:url}/mcp" stays .../mcp. When that
    text has a query, a value ending in its path alone loses the path too, so
    the same URL in "{setting:url}/mcp?mode=meta" gives .../mcp?mode=meta."""
    out, pos = [], 0
    for m in SETTING_REF_RE.finditer(template):
        out.append(template[pos:m.start()])
        v = values.get(m.group(1), "")
        # Only a string fills a ref; anything else leaves it empty, so the
        # url check turns the instance off.
        v = v if isinstance(v, str) else ""
        if schema.get(m.group(1), {}).get("type") == "url":
            v = v.rstrip("/")
            nxt = SETTING_REF_RE.search(template, m.end())
            after = template[m.end():nxt.start() if nxt else len(template)].rstrip("/")
            path = after.split("?", 1)[0].rstrip("/")
            for suffix in (after, path):
                if suffix and v.endswith(suffix):
                    v = v[:-len(suffix)].rstrip("/")
                    break
        out.append(v)
        pos = m.end()
    out.append(template[pos:])
    return "".join(out)


def instance_url(template: str, values: dict, schema: dict, level: str, slug: str) -> str:
    """fill_url, then {access} as LEVEL (ro or rw) and {slug}."""
    return fill_url(template, values, schema).replace("{access}", level).replace("{slug}", slug)


def endpoint_url(endpoint: str, template: str) -> str:
    """The URL of an endpoint instance: ENDPOINT without trailing slashes plus
    the ?query of the add-on's url TEMPLATE, if any. The template's path,
    {access} and {slug} are not used; the other stack's listener owns them."""
    query = template.split("?", 1)[1] if "?" in template else ""
    return endpoint.rstrip("/") + (f"?{query}" if query else "")


def bind_problem(bind, profiles: dict, reads: bool) -> str | None:
    """Why `bind` (an instance's per-profile binding) is refused, or None.
    It maps profiles named in mcp.profiles to ro or rw; rw is refused for the
    unattended profile, and an add-on that reads personal data may not name
    it at all. It may raise a profile from ro to rw."""
    if not isinstance(bind, dict):
        return "must map profiles to ro or rw"
    for prof, level in bind.items():
        if prof not in profiles:
            return f"names {prof!r}, which is not in the manifest's mcp.profiles"
        if level not in ACCESS:
            return f"{prof} must be ro or rw"
        if prof == UNATTENDED_PROFILE and reads:
            return f"{UNATTENDED_PROFILE} is refused for an add-on that reads personal data"
        if prof == UNATTENDED_PROFILE and level == "rw":
            return f"{UNATTENDED_PROFILE} may only be ro"
    return None


def key_problem(path: Path) -> str:
    """Why the key file can't be used, or "". Never returns the value."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "missing"
    if not text:
        return "empty"
    if not KEY_TEXT_RE.match(text):
        return "holds a line break or control character"
    return ""
