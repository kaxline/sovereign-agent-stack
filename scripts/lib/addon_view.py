"""What `addon.sh instances` prints about an add-on's instances: one dict per
instance with the URLs a client on the stack's host uses (instances_view,
client_url), and whether an instance is served read-write (rw_served).

Host only: the Hermes bootstraps neither mount nor import it, and
addon_manifest does not re-export it. addon_cli imports it."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from addonspec.rules import SETTING_REF_RE
from addonspec.model import mcp_entries, service_gate, truthy
from addonspec.validate import checked_dir, endpoint_auth, share_block
from addonspec.instances import (
    instance_url, instance_with_defaults, is_endpoint, resolve_instance, store_slugs,
)
from addonspec.plans import plan_line


def client_url(url: str, published: dict | None) -> str | None:
    """URL as a client on the stack's host reaches it. `published` maps every
    compose service to {container port: host port} ({} when it publishes
    nothing); None means the service names are unknown. A host in `published`
    is a compose service: it becomes 127.0.0.1 on the published host port, or
    None when that port isn't published. With unknown names, a dotless host
    other than localhost is taken for a compose service and gives None.
    host.docker.internal becomes 127.0.0.1. Any other host is unchanged."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = parts.port
    if host == "host.docker.internal":
        new_host, new_port = "127.0.0.1", port
    elif (host in published if published is not None
          else bool(host) and "." not in host and ":" not in host and host != "localhost"):
        target = port or (443 if parts.scheme == "https" else 80)
        new_port = ((published or {}).get(host) or {}).get(target)
        if new_port is None:
            return None
        new_host = "127.0.0.1"
    else:
        return url
    netloc = new_host + (f":{new_port}" if new_port is not None else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def instances_view(addons_dir: Path, data_dir: Path, sid: str, published: dict,
                   environ=os.environ, manifest: dict | None = None) -> list[dict]:
    """One dict per stored instance of add-on SID, from resolve_instance for
    the default profile (an instance instances-plan leaves out, for a value
    holding | or a newline, is left out here too): slug, on,
    access, trust, url (the instance's own level of urls, None when it has
    none), header, scheme, levels ({"ro", "rw"}: whether that level's key file
    exists) and endpoint, then urls ({"ro", "rw"}).

    `on` uses ENVIRON; the URLs use a copy with the add-on's builtin flag on, so
    an instance that is off only because of the flag keeps its URL. A URL
    without {access} is the same at both levels: client_url of the plan's URL.
    With {access}, each level's URL is the template rendered at that level and
    made host-reachable. When the manifest has share.listen, that is the host
    port published by the level's listen service with the URL's path, and None
    when nothing is published or, for rw, when the instance is not served on the
    read-write server (rw_served). With share.auth, header and scheme come from
    it and a level is true when its token file exists (and, for rw, the
    instance is served there). An endpoint instance's access is its stored one,
    and its header, scheme and levels come from endpoint_auth and the member's
    stored credentials. Key and token values are never read. A bad instance
    file name is warned about on stderr.

    MANIFEST is SID's valid manifest when the caller has loaded it already;
    otherwise the manifests in ADDONS_DIR are loaded and checked once."""
    if manifest is None:
        for path, m, errors in checked_dir(addons_dir):
            if path.parent.name == sid and not errors:
                manifest = m
    mcp = next((e for e in mcp_entries(manifest) if "instances" in e), None) if manifest else None
    if mcp is None:
        return []
    inst = mcp["instances"]
    schema = manifest["instances"]["settings"]
    store = Path(data_dir) / sid
    flag_on = {**environ, manifest["builtin"]["flag"]: "1"}
    slugs, bad = store_slugs(store)
    for f in bad:
        print(f"warning: {sid}: skipping instance file {f}: a slug is lowercase letters, "
              "digits and -, starting with a letter", file=sys.stderr)
    secrets = (inst.get("auth") or {}).get("secret") or {}
    share = share_block(manifest) or {}
    share_auth = share.get("auth")
    listen = share.get("listen")
    has_access = "{access}" in inst["url"]
    access_setting = SETTING_REF_RE.fullmatch(inst["access"]).group(1) if "access" in inst else None
    out = []
    for slug in slugs:
        row = resolve_instance(manifest, mcp, store, slug, "default", environ)
        if plan_line(row.plan_fields(), None) is None:
            continue
        url_row = resolve_instance(manifest, mcp, store, slug, "default", flag_on)
        if plan_line(url_row.plan_fields(), None) is None:
            url_row = row
        values = instance_with_defaults(store, slug, schema) or {}
        endpoint_inst = is_endpoint(values)
        access = values.get("access" if endpoint_inst else access_setting) \
            if (endpoint_inst or access_setting) else None
        raw_url = url_row.url
        served_rw = rw_served(values, mcp["profiles"])
        own = "ro"
        if has_access and not endpoint_inst:
            bound = (values["bind"].get("default") if isinstance(values.get("bind"), dict)
                     else mcp["profiles"].get("default"))
            own = "rw" if bound == "rw" and access != "read" else "ro"
            urls = {lv: (_level_url(inst["url"], values, schema, lv, slug, published, manifest, listen)
                         if _listener_on(manifest, listen, lv, environ) else None)
                    for lv in ("ro", "rw")}
            if listen and not served_rw:
                urls["rw"] = None
        else:
            one = client_url(raw_url, published) if raw_url else None
            urls = {"ro": one, "rw": one}
        if endpoint_inst:
            # The member's own credentials for the other stack's listener.
            e_auth = endpoint_auth(manifest, inst) or {"header": "", "scheme": "", "secret": {}}
            header, scheme = e_auth["header"], e_auth["scheme"]
            levels = {lv: lv in e_auth["secret"]
                      and (store / "secrets" / f"{slug}.{e_auth['secret'][lv]}").is_file()
                      for lv in ("ro", "rw")}
        elif share_auth:
            header, scheme = share_auth["header"], share_auth["scheme"]
            levels = {lv: (store / share_auth["tokens"][lv]).is_file() and (lv == "ro" or served_rw)
                      and _listener_on(manifest, listen, lv, environ)
                      for lv in ("ro", "rw")}
        else:
            header, scheme = row.header, row.scheme
            levels = {lv: bool(secrets.get(lv)) and (store / "secrets" / f"{slug}.{secrets[lv]}").is_file()
                      for lv in ("ro", "rw")}
        out.append({
            "slug": slug, "on": row.on,
            "access": access if isinstance(access, str) else "",
            "trust": "untrusted" if row.trust == "untrusted" else "trusted",
            "url": urls[own] if raw_url else None, "header": header, "scheme": scheme,
            "levels": levels,
            "endpoint": endpoint_inst,
            "urls": urls})
    return out


def rw_served(values: dict, profiles: dict) -> bool:
    """Whether an instance is served on the read-write server: some profile
    binds it rw (its bind, or mcp.profiles without one) or its `share` is rw."""
    if values.get("share") == "rw":
        return True
    bind = values.get("bind") if isinstance(values.get("bind"), dict) else profiles
    return "rw" in bind.values()


def _listener_on(manifest, listen, level, environ) -> bool:
    """False when LEVEL's `share.listen` service is gated and its gate flag is
    off in ENVIRON (the real environment, as host_ports_view reads it: the
    add-on's own flag doesn't matter). A level with no listener is on."""
    key = (listen or {}).get(level)
    if key is None:
        return True
    gate = service_gate(manifest["services"][key])
    return not gate or truthy(environ.get(gate))


def _level_url(template, values, schema, level, slug, published, manifest, listen) -> str | None:
    """One level's host-reachable URL of an instance whose url has {access}."""
    url = instance_url(template, values, schema, level, slug)
    key = (listen or {}).get(level)
    if key is None:
        return client_url(url, published)
    svc = manifest["services"][key]
    port = ((published or {}).get(svc["compose"]) or {}).get(svc["port"])
    if port is None:
        return None
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, f"127.0.0.1:{port}", parts.path, parts.query, parts.fragment))
