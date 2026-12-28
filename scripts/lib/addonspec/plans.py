"""The plans the Hermes bootstraps read: mcp_plan, instances_plan, vault_plan,
mcp_urls, mcp_keywords and service_names, and the cron fence family
(cron_fence, cron_fence_toolsets, cron_client_allow). Line formats are the
adapter contract in docs/contracts/agent.md and docs/contracts/tools.md.
Imports rules, model, validate and instances.

cron_fence() lists the MCP server names and URLs the bootstrap's
fence_mail_from_cron keeps out of platform_toolsets.cron: every MCP entry of
every add-on whose permissions.cron is not true. With cron "ro" the add-on's name is not fenced and
only its URLs other than the ro service's are, so a cron job keeps the ro
entry and loses the rw one. An invalid manifest is fenced by whatever MCP
name it carries, so a broken manifest can't open cron. An mcp.instances entry
is fenced by the name and URL of each instance in the store (<data_dir>/<add-on
directory>), and a URL without placeholders by itself, except with cron "ro", where the entries stay in cron with the
key of the profile the job runs on; only api-server is held to the ro key. cron_fence_toolsets()
does the same for the plugin toolsets of add-ons with a vaultBackend.
cron_client_allow() lists the URLs of add-ons with permissions.cronClientAllow
true, where the fence lets a client's entry marked cron_fence: allowed stay in
cron (an mcp.instances URL only without placeholders)."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .rules import SLUG_RE, TOOL_RE
from .model import (
    entry_params, is_str_list, mcp_entries, raw_instance_template, raw_mcp_list, truthy,
    pins, without_write_tools,
)
from .validate import checked_dir
from .instances import (
    endpoint_url, instance_header_secret, instance_url, instance_with_defaults,
    instance_key_suffix, is_endpoint, resolve_instance, store_slugs,
)



def plan_line(fields: list[str], where: str | None) -> str | None:
    """FIELDS joined with |, or None when a value holds | or a newline, which
    would split the line. WHERE names what is skipped in a warning on stderr;
    None skips without one."""
    if any("|" in f or "\n" in f for f in fields):
        if where is not None:
            print(f"warning: skipping {where}: a value contains | or a newline", file=sys.stderr)
        return None
    return "|".join(fields)

def _mcp_url(manifest: dict, mcp: dict, environ) -> str:
    """The entry's service URL, which mcp.env.url may override."""
    svc = manifest["services"][mcp["service"]]
    override = environ.get(mcp.get("env", {}).get("url", ""), "")
    return override or f"http://{svc['compose']}:{svc['port']}{mcp['path']}"


def _raw_mcp_urls(manifest, environ) -> list[tuple[dict, list[str]]]:
    """(raw mcp entry, URLs) for each entry of a manifest that failed
    validation and still names a URL. Reads the manifest defensively: nothing
    is assumed about its shape, and a value that is not usable is skipped."""
    out = []
    if not isinstance(manifest, dict):
        return out
    services = manifest.get("services")
    if not isinstance(services, dict):
        return out
    for entry in raw_mcp_list(manifest):
        if not isinstance(entry, dict):
            continue
        try:
            path = entry.get("path")
            svc = entry.get("service")
            if not isinstance(path, str):
                continue

            def build(key) -> str:
                s = services[key]
                host, port = s["compose"], s["port"]
                if not isinstance(host, str) or not isinstance(port, (int, str)) or not host:
                    raise ValueError("bad service")
                return f"http://{host}:{port}{path}"

            if isinstance(svc, dict):
                urls = [build(key) for key in svc.values()]
            elif isinstance(svc, str):
                env = entry.get("env")
                var = env.get("url") if isinstance(env, dict) else None
                override = environ.get(var, "") if isinstance(var, str) else ""
                urls = [override or build(svc)]
            else:
                continue
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        urls = sorted({u for u in urls if "|" not in u and "\n" not in u and " " not in u})
        if urls:
            out.append((entry, urls))
    return out


def cron_fence(addons_dir: Path, environ=os.environ,
               data_dir: Path | None = None) -> tuple[list[str], list[str]]:
    """data_dir holds each add-on's store (<data_dir>/<short id>/instances); an
    mcp.instances entry is fenced by the names of the instances found there."""
    names, urls = [], []
    for path, manifest, errors in checked_dir(addons_dir):
        if errors:
            for entry in raw_mcp_list(manifest):
                name = entry.get("name") if isinstance(entry, dict) else None
                if isinstance(name, str) and name:
                    names.append(name)
                template = raw_instance_template(entry)
                if template and data_dir is not None:
                    names.extend(template.replace("{slug}", s)
                                 for s in store_slugs(Path(data_dir) / path.parent.name)[0])
            continue
        cron = manifest.get("permissions", {}).get("cron")
        if data_dir is not None:
            # A shared (endpoint) instance never reaches cron, by name or URL,
            # whatever the add-on's cron setting and flag say.
            for mcp in mcp_entries(manifest):
                if "instances" not in mcp:
                    continue
                store = Path(data_dir) / path.parent.name
                for s in store_slugs(store)[0]:
                    stored = instance_with_defaults(store, s, manifest["instances"]["settings"])
                    if is_endpoint(stored):
                        names.append(mcp["instances"]["name"].replace("{slug}", s))
                        urls.append(endpoint_url(stored["endpoint"], mcp["instances"]["url"]))
        if cron is True:
            continue
        for mcp in mcp_entries(manifest):
            if "instances" in mcp:
                # cron "ro": the entries stay in cron with the level of the
                # profile the job runs on. With {access} in the URL, each
                # instance's rw URL is fenced, so a job never gets write tools.
                # With keys and no {access}, a profile mapped to ro gets only
                # the ro key (instances_plan).
                #
                # Otherwise each instance's name and URL are fenced, so an
                # entry a client adds under its own name at the add-on's
                # server is fenced too. A URL without placeholders (CalDAV's
                # caldav-mcp) is the same for every instance and is fenced
                # whether or not the store has any.
                inst = mcp["instances"]
                if cron != "ro" and "{" not in inst["url"]:
                    urls.append(inst["url"])
                if data_dir is None:
                    continue
                store = Path(data_dir) / path.parent.name
                if cron != "ro":
                    names.extend(inst["name"].replace("{slug}", s) for s in store_slugs(store)[0])
                    if "{" in inst["url"]:
                        schema = manifest["instances"]["settings"]
                        for s in store_slugs(store)[0]:
                            values = instance_with_defaults(store, s, schema) or {}
                            urls.extend(instance_url(inst["url"], values, schema, level, s)
                                        for level in ("ro", "rw"))
                elif "{access}" in inst["url"]:
                    schema = manifest["instances"]["settings"]
                    for s in store_slugs(store)[0]:
                        values = instance_with_defaults(store, s, schema) or {}
                        urls.append(instance_url(inst["url"], values, schema, "rw", s))
                continue
            urls.append(_mcp_url(manifest, mcp, environ))
            if cron != "ro":
                names.append(mcp["name"])
    return sorted(set(names)), sorted(set(urls))


def cron_fence_toolsets(addons_dir: Path) -> list[tuple[str, str]]:
    """(vaultBackend.name, vaultBackend.toolset) for each add-on whose plugin toolset stays out of cron."""
    out = set()
    for path, manifest, errors in checked_dir(addons_dir):
        vb = manifest.get("vaultBackend") if isinstance(manifest, dict) else None
        name = vb.get("name") if isinstance(vb, dict) else None
        toolset = vb.get("toolset") if isinstance(vb, dict) else None
        if not (isinstance(name, str) and name and isinstance(toolset, str) and toolset):
            continue
        valid = not errors
        if valid and manifest.get("permissions", {}).get("cron") is True:
            continue
        out.add((name, toolset))
    return sorted(out)


def cron_client_allow(addons_dir: Path, environ=os.environ) -> list[str]:
    """URLs at which a client's MCP entry marked cron_fence: allowed may stay
    in cron: those of each valid add-on with permissions.cronClientAllow true.
    An mcp.instances URL counts only without placeholders."""
    urls = set()
    for _path, manifest, errors in checked_dir(addons_dir):
        perms = manifest.get("permissions", {}) if not errors else {}
        if perms.get("cronClientAllow") is not True or perms.get("cron", False) is not False:
            continue
        for mcp in mcp_entries(manifest):
            if "instances" in mcp:
                if "{" not in mcp["instances"]["url"]:
                    urls.add(mcp["instances"]["url"])
            else:
                urls.add(_mcp_url(manifest, mcp, environ))
    return sorted(urls)


def mcp_plan(addons_dir: Path, profile: str, environ=os.environ) -> list[str]:
    lines = []
    drops = []  # (position in lines, name, title, urls) of fail-closed drop-only lines
    managed = set()  # URLs a valid manifest registers or manages on this profile
    for path, manifest, errors in checked_dir(addons_dir):
        if errors:
            for e in errors:
                print(f"warning: skipping {path.parent.name}: {e}", file=sys.stderr)
            # Fail closed: an invalid manifest still has its URLs dropped from
            # the profile, so a stale entry or an unfiltered clone does not
            # outlive the manifest that would have filtered it.
            for entry, urls in _raw_mcp_urls(manifest, environ):
                name = entry.get("name") if isinstance(entry.get("name"), str) else path.parent.name
                title = entry.get("title") if isinstance(entry.get("title"), str) else name
                drops.append((len(lines), name, title, urls))
                lines.append(None)
            continue
        for mcp in mcp_entries(manifest):
            if "instances" in mcp:
                continue  # instances_plan lists these, one line per instance
            url = _mcp_url(manifest, mcp, environ)
            timeout, connect, flag = entry_params(manifest, mcp, environ)
            enabled = "1" if truthy(environ.get(flag)) else "0"
            access = mcp["profiles"].get(profile, "")
            tools, pinned = mcp["tools"], pins(mcp)
            if access == "ro":
                # A read-only profile never sees a write tool, listed or pinned.
                tools, pinned = without_write_tools(mcp, tools), without_write_tools(mcp, pinned)
            fields = [mcp["name"], mcp.get("title", manifest["title"]), enabled, access, url, timeout, connect,
                      mcp["transport"], " ".join(tools), " ".join(pinned), url]
            line = plan_line(fields, path.parent.name)
            if line is None:
                continue
            managed.add(url.rstrip("/"))
            lines.append(line)
    # An invalid manifest's drop-only line must not undo a valid add-on's
    # registration at the same URL: leave out the URLs a valid manifest manages.
    for pos, name, title, urls in drops:
        urls = [u for u in urls if u.rstrip("/") not in managed]
        if urls:
            fields = [name, title, "0", "", urls[0], "0", "0", "http", "", "", " ".join(urls)]
            line = plan_line(fields, None)
            if line is not None:
                lines[pos] = line
    return [l for l in lines if l is not None]


def mcp_keywords(addons_dir: Path, name: str) -> dict | None:
    """mcp.keywords of the valid entry named *name*, or None. An entry with
    instances matches each instance's server name: its prefix plus a slug."""
    for _path, manifest, errors in checked_dir(addons_dir):
        if errors:
            continue
        for mcp in mcp_entries(manifest):
            if not mcp.get("keywords"):
                continue
            if "instances" in mcp:
                prefix = mcp["instances"]["name"].split("{slug}")[0]
                if name.startswith(prefix) and SLUG_RE.match(name[len(prefix):]):
                    return mcp["keywords"]
            elif mcp.get("name") == name:
                return mcp["keywords"]
    return None


def service_names(addons_dir: Path, short: str) -> tuple[list[str], str]:
    """(compose names of services.*, in manifest order; problem). The problem
    is empty unless the add-on's manifest is missing or invalid."""
    for path, manifest, errors in checked_dir(addons_dir):
        if path.parent.name != short:
            continue
        if errors:
            return [], f"{path}: {errors[0]}"
        return [svc["compose"] for svc in (manifest.get("services") or {}).values()], ""
    return [], f"no manifest for add-on {short!r} in {addons_dir}"


def mcp_urls(addons_dir: Path, environ=os.environ) -> list[str]:
    urls = []
    for _path, manifest, errors in checked_dir(addons_dir):
        if errors:
            for _entry, raw_urls in _raw_mcp_urls(manifest, environ):
                for u in raw_urls:
                    if u not in urls:
                        urls.append(u)
            continue
        for mcp in mcp_entries(manifest):
            if "instances" in mcp:
                # Each instance's URL comes from its store, unless the template
                # has no placeholder (CalDAV): then every instance shares it.
                u = mcp["instances"]["url"]
                if "{" not in u and u not in urls:
                    urls.append(u)
                continue
            u = _mcp_url(manifest, mcp, environ)
            if u not in urls:
                urls.append(u)
    return urls


def instances_plan(addons_dir: Path, data_dir: Path, profile: str, environ=os.environ) -> list[str]:
    """One line per instance of each add-on with mcp.instances, after a line for
    the add-on itself:

        name|title|on|url|keyenv|keyfile|timeout|connect|pins|reason|header|scheme|tools|headers|trust

    The add-on's line has name "<prefix>*", on set from its flag, pins the
    names to unpin once no entry with the prefix is left, reason the flag's
    name, and keyenv, for an entry with a secret header, the suffix of its
    instances' key names (PASSWORD for CalDAV), so the bootstrap can drop a
    removed instance's key; it is empty otherwise. An instance line is on (1) when the flag is on, the profile is
    in the instance's `bind` (mcp.profiles when it has none), the url is
    http(s), the gate (if any) lets it through, the access setting (if any) is
    read or write and the key file it needs (if any) holds one line. Otherwise
    on is 0 and reason starts with flag, profile, bind, file, url, gate, access
    or key. The profile's level is ro or rw from bind or mcp.profiles; an
    access setting of read caps it at ro. The level picks the key and fills
    {access} in the url. tools is the entry's tool list, less writeTools at ro;
    an entry without auth has empty keyenv, keyfile, header and scheme.
    keyfile is a path under data_dir; key values are never printed.

    headers is empty unless the entry has mcp.instances.headers. Then it is a
    JSON object of the filled headers, with the secret as ${<keyenv>}, and
    keyenv and keyfile name the secret's key as for auth; header and scheme
    stay empty. A header that is exactly {setting:<optional setting>} is left
    out when the setting is empty. An instance whose other header would be
    empty or hold a control character is off with reason header.

    An endpoint instance (connect --endpoint) uses endpoint_auth for its
    header, scheme and key, ignores mcp.instances.headers, and its stored
    `access` caps the level in place of the access setting.

    trust is `untrusted` when the instance's stored trust is untrusted and
    empty otherwise (trusted, unset, and the add-on's own line), so the
    adapter asks before each call only on an untrusted instance (Hermes
    v1.0.0 ignores readOnlyHint there).

    An invalid manifest still gives its add-on line, off, when its
    mcp.instances.name is readable, so the bootstrap drops its entries."""
    data_dir = Path(data_dir)
    lines = []

    def emit(fields: list[str], where: str) -> None:
        line = plan_line(fields, where)
        if line is not None:
            lines.append(line)

    for path, manifest, errors in checked_dir(addons_dir):
        sid_dir = path.parent.name
        if errors:
            for e in errors:
                print(f"warning: skipping {sid_dir}: {e}", file=sys.stderr)
            for entry in raw_mcp_list(manifest):
                template = raw_instance_template(entry)
                if template:
                    # pins()'s default, on an entry whose shape isn't known; TOOL_RE drops *.
                    pinned = entry.get("pin", entry.get("tools"))
                    pinned = [p for p in pinned if TOOL_RE.match(p)] if is_str_list(pinned) else []
                    emit([template.split("{slug}")[0] + "*", sid_dir, "0", "", "", "", "", "",
                          " ".join(pinned), "invalid manifest", "", "", "", "", ""], sid_dir)
            continue
        for mcp in mcp_entries(manifest):
            if "instances" not in mcp:
                continue
            inst = mcp["instances"]
            template = inst["name"]
            title = mcp.get("title", manifest["title"])
            timeout, connect, flag = entry_params(manifest, mcp, environ)
            flag_on = truthy(environ.get(flag))
            auth = inst.get("auth")
            header_secret = instance_header_secret(inst)
            key_suffix = instance_key_suffix(auth, header_secret)
            emit([template.split("{slug}")[0] + "*", title, "1" if flag_on else "0", "",
                  re.sub(r"[^A-Za-z0-9]", "_", key_suffix) if header_secret else "", "", timeout,
                  connect, " ".join(pins(mcp)), flag, "", "", "", "", ""], sid_dir)

            store = data_dir / sid_dir
            slugs, bad = store_slugs(store)
            for f in bad:
                print(f"warning: {sid_dir}: skipping instance file {f}: a slug is lowercase letters, "
                      "digits and -, starting with a letter", file=sys.stderr)
            for slug in slugs:
                emit(resolve_instance(manifest, mcp, store, slug, profile, environ).plan_fields(),
                     f"{sid_dir}/{slug}")
    return lines


def vault_plan(addons_dir: Path, profile: str, environ=os.environ) -> list[str]:
    lines = []
    for path, manifest, errors in checked_dir(addons_dir):
        if errors:
            for e in errors:
                print(f"warning: skipping {path.parent.name}: {e}", file=sys.stderr)
            continue
        vb = manifest.get("vaultBackend")
        if not vb:
            continue
        enabled = "1" if truthy(environ.get(manifest["builtin"]["flag"])) else "0"
        fields = [vb["name"], enabled, vb["profiles"].get(profile, ""), vb["plugin"],
                  " ".join(vb["tools"])]
        line = plan_line(fields, path.parent.name)
        if line is not None:
            lines.append(line)
    return lines
