#!/usr/bin/env python3
"""Read and check add-on manifests (addons/<short-id>/addon.json).

Standard library only: the Hermes bootstrap containers run this with the
image's python3, mounted at /bootstrap/addon_manifest.py.

    addon_manifest.py validate <addons-dir>
        Check every manifest as a built-in add-on. Prints one line per problem
        and exits 1 if there are any.
    addon_manifest.py mcp-urls <addons-dir>
        Print every MCP URL of every valid built-in add-on, one per line,
        whatever the flag or `profiles` say (mcp.env.url applies).
        For tuning entries that already exist; registers nothing. An
        mcp.instances entry is listed only when its url has no placeholder
        (CalDAV); instances-plan gives each instance's.
    addon_manifest.py mcp-keywords <addons-dir> <name>
        Print the mcp.keywords of the valid entry named <name> as one line of
        JSON, or nothing when it has none. The bootstrap writes it to
        mcp_servers.<name>.search_keywords for tool_search
        (compose/hermes/patch-tool-search-keywords.py).
    addon_manifest.py mcp-plan <addons-dir> <profile>
        For each entry of each add-on's `mcp` block (one object, or a list of
        objects), print one line, in list order, that the bootstrap's
        register_addon_mcp_servers reads, fields separated by "|":
        name|title|enabled|access|url|timeout|connect_timeout|transport|tools|pins|all_urls
        `title` is the entry's own "title", else the manifest's. `enabled` is 1
        or 0 from the flag in the environment: the entry's `when.gate` flag when
        it has one, else builtin.flag. `access`
        is rw, ro, or empty when the profile gets no entry. Tools, pins and
        all_urls are space-separated; `all_urls` lists every URL the entry can
        register, so the bootstrap can drop the ones this profile must not
        have. Invalid manifests are reported on stderr and skipped. For a
        profile whose access is ro, tools and pins leave out the manifest's
        writeTools.
    addon_manifest.py instances-plan <addons-dir> <data-dir> <profile>
        For each add-on with an mcp.instances entry, print a line for the
        add-on and one per instance in its store under <data-dir>, fields
        separated by "|":
        name|title|on|url|keyenv|keyfile|timeout|connect|pins|reason|header|scheme|tools|headers|trust
        The bootstrap registers the instances that are on for <profile>;
        instances_plan() has the fields. Key values are never printed.
    addon_manifest.py services <addons-dir> <short-id>
        Print the compose name of each of the add-on's services, one per line,
        in manifest order. Exits 1 with a message when the manifest is missing
        or invalid.
    addon_manifest.py vault-plan <addons-dir> <profile>
        For each add-on with a `vaultBackend` block, print one line the
        bootstrap reads, fields separated by "|":
        name|enabled|access|plugin|tools
        `enabled` and `access` are as for mcp-plan. `plugin` is the repo-relative
        directory of the Hermes plugin. Tools are space-separated. Invalid
        manifests, and values containing | or a newline, are reported on stderr
        and skipped.

A built-in manifest may list `gates`, each {flag, profile, seed}: one more
sync-profiles.sh row, so a second flag can switch on part of an add-on. An
`mcp` entry or a `services` entry names one with "when": {"gate": FLAG}.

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
cron (an mcp.instances URL only without placeholders).

Settings (and the schema of `instances`, {name, settings}) take the types in
SETTING_TYPES. A setting with neither `default` nor `optional: true` is
required; a secret setting may not have a default; a bool setting may name a
`flag`, which must be a gate flag. Names that map to the same
ADDON_<SHORT>_<NAME> key (differing only by case, - or _) are refused. Two
`mcp` entries may not point at the same service. An `mcp` entry with `instances`
(built-in only) registers one server per add-on instance and has no `service`,
`path` or `name`: {name: "<prefix>{slug}", url: a template with
{setting:<url or string setting>}, {access} (ro or rw, the level the profile
gets) and {slug}, access?: "{setting:<choice setting offering only read and
write>}" that caps the level, auth?: {header, scheme, secret: {ro, rw}} naming
secret instance settings, headers?: {<header>: a template with
{setting:<url or string setting>} and at most one {secret:<secret setting>}
across all headers}, in place of auth, gate?: {setting: a bool instance
setting, flag: builtin.flag or a gate}}. Without auth or a secret header the
entry takes no key. With headers the url may be the same for every instance. An instance file
may hold `bind`, the stack's per-instance binding: a map from profile to ro or
rw that replaces mcp.profiles for that instance (bind_problem() has the
rules). The name's prefix may not
be a core server name or prefix. The entry keeps transport, timeout,
connectTimeout, env, tools, pin, writeTools and profiles. mcp-plan skips it;
instances-plan (instances_plan()) lists one line per instance in the add-on's
store for the bootstrap to register. `services.<name>.mounts` and
`commands` are checked as validate() describes them. mcp.auth was removed in
0.3.21; mcp.instances.auth replaces it. `data.volumes` lists the
compose volume names `scripts/addon.sh disable --purge` removes;
scripts/test-addon-manifests.py checks they exist in docker-compose.yml.
`data.schemas` lists the shared-Postgres schemas it drops, with their
svc_<schema> roles (needs uses postgres; no two add-ons may share one).
`web` ({service, path}) is the page a person opens: addon.sh list resolves
it to a URL on the port compose publishes for that service's `port`.
`gateway` ({platform, sync}) marks a Hermes chat platform; addon.sh runs
its sync script when the flags change (_validate_gateway()).

Other modules call share_auth_secrets() (the auth secret map of an
mcp.instances entry), key_problem() (why a key file can't be used),
value_fits_type() (whether a value fits a setting type), SHORT_ID_RE (an
add-on's short id), and, for the instance store, SLUG_RE, store_slugs() (the slugs and bad file names under instances/),
read_instance() (one instances/<slug>.json, None when unreadable) and
is_endpoint() (whether an instance's stored values make it an endpoint).

The manifest format is documented in addons/README.md and
docs/contracts/tools.md. Only built-in
add-ons (manifests in addons/) are accepted; packaged add-ons and feeds are
design only. A service is a one-shot when another compose service depends on
it with condition service_completed_successfully (compose_text.compose_oneshots()).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# The bootstraps load this file from /bootstrap, beside addonspec/.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from addonspec.rules import (  # noqa: E402
    MANIFEST_VERSION, CORE_MCP_NAMES, CORE_VAULT_NAMES, READ_CLASSES, CRON_CLIENT_REFUSED_READS,
    STACK_SERVICES, SETTING_TYPES, STACK_INSTANCE_FIELDS, RESERVED_SETTINGS, SHARE_LEVELS,
    SHARE_METHODS, SHARE_KEY_COMMANDS, MOUNT_PATHS, MOUNT_MODES, DATE_RE, TRANSPORTS, ACCESS,
    UNATTENDED_PROFILE, STORE_FIELDS, GENERATE_ENCODINGS, REQUIRED, TOP_LEVEL_FIELDS,
    SERVICE_FIELDS, MCP_FIELDS, SETTING_FIELDS, HOST_FIELDS, ID_PART, ID_RE, SHORT_ID_RE,
    SEMVER_RE, NAME_RE, VAULT_NAME_RE, TOOL_RE, KEYWORD_GLOB_RE, KEYWORD_RE, ENV_RE,
    COMPOSE_NAME_RE, HOOK_SCRIPT_RE, ERROR_NAME_RE, SCHEMA_RE, RESERVED_SCHEMAS, URL_PATH_RE,
    QUERY_NAME_RE, DATA_PATH_RE, SHARED_ERRORS, HOOK_NAMES, INSTANCE_HOOKS, REMOVED_FIELDS,
    REMOVED_SERVICE_FIELDS, SHARE_TOKEN_PATH_RE, ENDPOINT_SECRETS, SETTING_REF_RE,
    SECRET_REF_RE, HEADER_RE, INSTANCE_ACCESS_LEVELS, SLUG_RE, KEY_TEXT_RE,
)
from addonspec.model import (  # noqa: E402
    short_id, canonical, is_str_list, truthy, mcp_entries, hook, share_auth_secrets,
    generated_env, data_schemas, data_volumes, value_fits_type, raw_mcp_list,
    raw_instance_template, service_gate, setting_for_flag,
)
from addonspec.validate import (  # noqa: E402
    validate, listen_setting, share_block, endpoint_auth, load_dir, dir_conflicts, checked_dir,
    check_builtin_file,
)
from addonspec.instances import (  # noqa: E402
    store_slugs, instance_key_env, instance_header_secret, read_instance, is_endpoint,
    instance_with_defaults, fill_url, instance_url, endpoint_url, bind_problem, key_problem,
    InstanceRow, resolve_instance,
)
from addonspec.plans import (  # noqa: E402
    cron_fence, cron_fence_toolsets, cron_client_allow, mcp_plan, mcp_keywords, service_names,
    mcp_urls, instances_plan, vault_plan,
)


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
                   environ=os.environ) -> list[dict]:
    """One dict per stored instance of add-on SID, from the default profile's
    instances-plan line (an instance with no plan line is left out): slug, on,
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
    stored credentials. Key and token values are never read."""
    manifest = None
    for path, m, errors in checked_dir(addons_dir):
        if path.parent.name == sid and not errors:
            manifest = m
    mcp = next((e for e in mcp_entries(manifest) if "instances" in e), None) if manifest else None
    if mcp is None:
        return []
    inst = mcp["instances"]
    schema = manifest["instances"]["settings"]
    store = Path(data_dir) / sid
    rows, url_rows = {}, {}
    flag_on = {**environ, manifest["builtin"]["flag"]: "1"}
    for target, env in ((rows, environ), (url_rows, flag_on)):
        for line in instances_plan(addons_dir, data_dir, "default", env):
            fields = line.split("|")
            target[fields[0]] = fields
    secrets = (inst.get("auth") or {}).get("secret") or {}
    share = share_block(manifest) or {}
    share_auth = share.get("auth")
    listen = share.get("listen")
    has_access = "{access}" in inst["url"]
    access_setting = SETTING_REF_RE.fullmatch(inst["access"]).group(1) if "access" in inst else None
    out = []
    for slug in store_slugs(store)[0]:
        fields = rows.get(inst["name"].replace("{slug}", slug))
        if fields is None:
            continue
        values = instance_with_defaults(store, slug, schema) or {}
        endpoint_inst = is_endpoint(values)
        access = values.get("access" if endpoint_inst else access_setting) \
            if (endpoint_inst or access_setting) else None
        raw_url = url_rows.get(fields[0], fields)[3]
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
            header, scheme = fields[10], fields[11]
            levels = {lv: bool(secrets.get(lv)) and (store / "secrets" / f"{slug}.{secrets[lv]}").is_file()
                      for lv in ("ro", "rw")}
        out.append({
            "slug": slug, "on": fields[2] == "1",
            "access": access if isinstance(access, str) else "",
            "trust": "untrusted" if fields[14] == "untrusted" else "trusted",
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


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "validate":
        bad = 0
        for path, manifest, errors in checked_dir(Path(argv[1])):
            for e in errors:
                print(f"{path}: {e}")
                bad += 1
        return 1 if bad else 0
    if len(argv) == 2 and argv[0] == "mcp-urls":
        for u in mcp_urls(Path(argv[1])):
            print(u)
        return 0
    if len(argv) == 3 and argv[0] == "mcp-plan":
        for line in mcp_plan(Path(argv[1]), argv[2]):
            print(line)
        return 0
    if len(argv) == 3 and argv[0] == "mcp-keywords":
        keywords = mcp_keywords(Path(argv[1]), argv[2])
        if keywords:
            print(json.dumps(keywords, sort_keys=True))
        return 0
    if len(argv) == 4 and argv[0] == "instances-plan":
        for line in instances_plan(Path(argv[1]), Path(argv[2]), argv[3]):
            print(line)
        return 0
    if len(argv) == 3 and argv[0] == "services":
        names, problem = service_names(Path(argv[1]), argv[2])
        if problem:
            print(problem, file=sys.stderr)
            return 1
        for name in names:
            print(name)
        return 0
    if len(argv) == 3 and argv[0] == "vault-plan":
        for line in vault_plan(Path(argv[1]), argv[2]):
            print(line)
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
