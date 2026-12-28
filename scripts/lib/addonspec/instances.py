"""The add-on instance store under <data_dir>/<short-id>/ and the URLs of its
instances: slugs and files (store_slugs, read_instance), key files
(instance_key_env, key_problem), URL templates (fill_url, instance_url,
endpoint_url), the per-instance profile binding (bind_problem), and
resolve_instance(), which decides one instance's registration for a profile.
The bootstrap reads the store through here; addon_store writes it on the host.
Imports rules, model and validate."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from .rules import (
    ACCESS, INSTANCE_ACCESS_LEVELS, KEY_TEXT_RE, SECRET_REF_RE, SETTING_REF_RE, SLUG_RE,
    UNATTENDED_PROFILE,
)
from .model import entry_params, pins, truthy, without_write_tools
from .validate import endpoint_auth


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
    instance's key. The bootstrap's addon_instance_key_env does the same
    (test-addon-manifests.py runs both on the same names). A
    secret header names its key after the secret setting instead
    (caldav-personal, password -> CALDAV_PERSONAL_PASSWORD)."""
    return re.sub(r"[^A-Za-z0-9]", "_", f"{name}_{suffix}").upper()


def instance_key_suffix(auth: dict | None, header_secret: str | None) -> str:
    """The suffix of an instance's key name: KEY for an entry with auth, the
    secret setting's name for a secret header, "" for neither (no key)."""
    return "KEY" if auth else (header_secret.upper() if header_secret else "")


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


@dataclass(frozen=True)
class InstanceRow:
    """One instance as instances-plan resolves it for a profile. The fields are
    the plan line's (instances_plan() describes them), with `on` a bool and
    pins and tools as tuples."""
    name: str
    title: str
    on: bool
    url: str = ""
    keyenv: str = ""
    keyfile: str = ""
    timeout: str = ""
    connect: str = ""
    pins: tuple[str, ...] = ()
    reason: str = ""
    header: str = ""
    scheme: str = ""
    tools: tuple[str, ...] = ()
    headers: str = ""
    trust: str = ""

    def plan_fields(self) -> list[str]:
        """The row as the fields of an instances-plan line, in order."""
        return [self.name, self.title, "1" if self.on else "0", self.url, self.keyenv,
                self.keyfile, self.timeout, self.connect, " ".join(self.pins), self.reason,
                self.header, self.scheme, " ".join(self.tools), self.headers, self.trust]


def url_problem(url: str) -> str | None:
    """Why URL, a filled instance URL, is refused, or None."""
    if not re.match(r"^https?://[^\s|]+\Z", url):
        return "url must start with http:// or https://"
    try:
        urlsplit(url).port  # raises for a port that isn't a number up to 65535
    except ValueError:
        return "url has a host or port that can't be parsed"
    if "@" in url.split("://", 1)[1].split("/", 1)[0]:
        return "url must not carry a user name or password"
    return None


def fill_headers(inst: dict, schema: dict, values: dict, secret: str) -> dict[str, str] | str:
    """The mcp.instances.headers of INST filled from VALUES, with SECRET for
    each {secret:...} ref, or the name of the first header that comes out empty
    or holds a control character. A header that is only an optional setting
    left empty is left out."""
    filled = {}
    for name, template in (inst.get("headers") or {}).items():
        bare = SETTING_REF_RE.fullmatch(template)
        if bare and schema.get(bare.group(1), {}).get("optional") and not values.get(bare.group(1)):
            continue
        value = SETTING_REF_RE.sub(
            lambda m: values.get(m.group(1)) if isinstance(values.get(m.group(1)), str) else "",
            template)
        value = SECRET_REF_RE.sub(lambda m: secret, value)
        if not value or not KEY_TEXT_RE.match(value):
            return name
        filled[name] = value
    return filled


def resolve_instance(manifest: dict, mcp: dict, store: Path, slug: str, profile: str,
                     environ=os.environ) -> InstanceRow:
    """Instance SLUG of the mcp.instances entry MCP of valid MANIFEST, whose
    store is STORE, as PROFILE gets it: on with its url, key and tools, or off
    with the reason. The checks run in the order instances_plan() lists them."""
    inst = mcp["instances"]
    title = mcp.get("title", manifest["title"])
    timeout, connect, flag = entry_params(manifest, mcp, environ)
    flag_on = truthy(environ.get(flag))
    auth = inst.get("auth")
    header_secret = instance_header_secret(inst)
    key_suffix = instance_key_suffix(auth, header_secret)
    reads = bool(manifest.get("permissions", {}).get("reads"))
    schema = manifest["instances"]["settings"]
    access_setting = (SETTING_REF_RE.fullmatch(inst["access"]).group(1)
                      if "access" in inst else None)
    gate = inst.get("gate")
    name = inst["name"].replace("{slug}", slug)

    values = instance_with_defaults(store, slug, schema)
    # An endpoint instance registers whether or not the add-on is
    # enabled; disconnect is its off switch. It sends the
    # credential endpoint_auth names, which for an add-on with
    # share.auth (Actual) is not its own instances' auth.
    endpoint_inst = is_endpoint(values)
    i_auth = endpoint_auth(manifest, inst) if endpoint_inst else auth
    i_header, i_scheme = (i_auth["header"], i_auth["scheme"]) if i_auth else ("", "")
    i_suffix = "KEY" if i_auth else key_suffix
    keyenv = instance_key_env(name, i_suffix) if i_suffix else ""
    off = InstanceRow(name, title, False, keyenv=keyenv, timeout=timeout, connect=connect,
                      header=i_header, scheme=i_scheme,
                      trust="untrusted" if values and values.get("trust") == "untrusted" else "")

    if not flag_on and not endpoint_inst:
        return replace(off, reason=f"flag {flag} is off")
    if values is None:
        return replace(off, reason=f"file instances/{slug}.json is not a JSON object")
    if (endpoint_inst and profile == UNATTENDED_PROFILE
            and not (isinstance(values.get("bind"), dict) and profile in values["bind"])):
        return replace(off, reason=f"profile {profile} is not served by a shared instance "
                                    "unless its bind names it")
    if "bind" in values:
        problem = bind_problem(values["bind"], mcp["profiles"], reads)
        if problem:
            return replace(off, reason=f"bind {problem}")
        level = values["bind"].get(profile, "")
        if not level:
            return replace(off, reason="profile not in the instance's bind")
    else:
        level = mcp["profiles"].get(profile, "")
        if not level:
            return replace(off, reason="profile not in the manifest's mcp.profiles")

    use = level
    # An endpoint instance's own `access` is what the share allows
    # (connect --endpoint stores it), whatever the add-on's setting.
    access_field = "access" if endpoint_inst else access_setting
    if access_field is not None:
        access = values.get(access_field)
        if not isinstance(access, str) or access not in INSTANCE_ACCESS_LEVELS:
            return replace(off, reason=f"access {access_field} must be read or write")
        if access == "read":
            use = "ro"
    if endpoint_inst:
        url = endpoint_url(values["endpoint"], inst["url"])
    else:
        url = instance_url(inst["url"], values, schema, use, slug)
    problem = url_problem(url)
    if problem:
        return replace(off, reason=problem)
    off = replace(off, url=url)
    if gate and not endpoint_inst:
        gated = values.get(gate["setting"])
        if not isinstance(gated, bool):
            return replace(off, reason=f"gate {gate['setting']} must be true or false")
        if gated and not truthy(environ.get(gate["flag"])):
            return replace(off, reason=f"gate {gate['setting']} is set and {gate['flag']} is off")
    filled = ""
    if "headers" in inst and not endpoint_inst:
        filled_map = fill_headers(inst, schema, values, "${" + keyenv + "}")
        if isinstance(filled_map, str):
            return replace(off, reason=f"header {filled_map} is empty or holds a control character")
        filled = json.dumps(filled_map, ensure_ascii=False, separators=(",", ":"))
    keyfile = ""
    if header_secret and not endpoint_inst:
        keyfile = store / "secrets" / f"{slug}.{header_secret}"
        problem = key_problem(keyfile)
        if problem:
            return replace(off, reason=f"key {header_secret} is {problem}")
    if i_auth:
        secret = i_auth["secret"][use]
        keyfile = store / "secrets" / f"{slug}.{secret}"
        problem = key_problem(keyfile)
        if problem:
            why = (f"{access_field} is {values.get(access_field)}"
                   if level == "rw" and access_field is not None
                   else "this profile is read-only")
            return replace(off, reason=f"key {secret} is {problem}; {why}")
    pinned, tools = pins(mcp), mcp["tools"]
    if use == "ro":
        pinned, tools = without_write_tools(mcp, pinned), without_write_tools(mcp, tools)
    return replace(off, on=True, keyfile=str(keyfile) if keyfile else "", pins=tuple(pinned),
                   tools=tuple(tools), headers=filled)
