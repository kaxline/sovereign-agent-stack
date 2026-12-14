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
import re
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
    raw = manifest.get("mcp")
    if not isinstance(services, dict):
        return out
    for entry in raw if isinstance(raw, list) else [raw]:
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
            raw = manifest.get("mcp") if isinstance(manifest, dict) else None
            for entry in raw if isinstance(raw, list) else [raw]:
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
            env = mcp.get("env", {})
            url = _mcp_url(manifest, mcp, environ)
            timeout = environ.get(env.get("timeout", ""), "") or str(mcp["timeout"])
            connect = environ.get(env.get("connectTimeout", ""), "") or str(mcp["connectTimeout"])
            flag = mcp["when"]["gate"] if "when" in mcp else manifest["builtin"]["flag"]
            enabled = "1" if truthy(environ.get(flag)) else "0"
            access = mcp["profiles"].get(profile, "")
            tools, pins = mcp["tools"], mcp.get("pin", [])
            if access == "ro":
                # A read-only profile never sees a write tool, listed or pinned.
                write = set(mcp.get("writeTools", []))
                tools = [t for t in tools if t not in write]
                pins = [t for t in pins if t not in write]
            fields = [mcp["name"], mcp.get("title", manifest["title"]), enabled, access, url, timeout, connect,
                      mcp["transport"], " ".join(tools), " ".join(pins), url]
            if any("|" in f or "\n" in f for f in fields):
                print(f"warning: skipping {path.parent.name}: a value contains | or a newline",
                      file=sys.stderr)
                continue
            managed.add(url.rstrip("/"))
            lines.append("|".join(fields))
    # An invalid manifest's drop-only line must not undo a valid add-on's
    # registration at the same URL: leave out the URLs a valid manifest manages.
    for pos, name, title, urls in drops:
        urls = [u for u in urls if u.rstrip("/") not in managed]
        if urls:
            fields = [name, title, "0", "", urls[0], "0", "0", "http", "", "", " ".join(urls)]
            if not any("|" in f or "\n" in f for f in fields):
                lines[pos] = "|".join(fields)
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
    stay empty. An instance whose header would be empty or hold a control
    character is off with reason header.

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
        if any("|" in f or "\n" in f for f in fields):
            print(f"warning: skipping {where}: a value contains | or a newline", file=sys.stderr)
            return
        lines.append("|".join(fields))

    for path, manifest, errors in checked_dir(addons_dir):
        sid_dir = path.parent.name
        if errors:
            for e in errors:
                print(f"warning: skipping {sid_dir}: {e}", file=sys.stderr)
            for entry in raw_mcp_list(manifest):
                template = raw_instance_template(entry)
                if template:
                    pins = entry.get("pin") if isinstance(entry, dict) else None
                    pins = [p for p in pins if TOOL_RE.match(p)] if is_str_list(pins) else []
                    emit([template.split("{slug}")[0] + "*", sid_dir, "0", "", "", "", "", "",
                          " ".join(pins), "invalid manifest", "", "", "", "", ""], sid_dir)
            continue
        for mcp in mcp_entries(manifest):
            if "instances" not in mcp:
                continue
            inst = mcp["instances"]
            template = inst["name"]
            title = mcp.get("title", manifest["title"])
            env = mcp.get("env", {})
            timeout = environ.get(env.get("timeout", ""), "") or str(mcp["timeout"])
            connect = environ.get(env.get("connectTimeout", ""), "") or str(mcp["connectTimeout"])
            flag = mcp["when"]["gate"] if "when" in mcp else manifest["builtin"]["flag"]
            flag_on = truthy(environ.get(flag))
            default_level = mcp["profiles"].get(profile, "")
            auth = inst.get("auth")
            header_secret = instance_header_secret(inst)
            key_suffix = "KEY" if auth else (header_secret.upper() if header_secret else "")
            reads = bool(manifest.get("permissions", {}).get("reads"))
            emit([template.split("{slug}")[0] + "*", title, "1" if flag_on else "0", "",
                  re.sub(r"[^A-Za-z0-9]", "_", key_suffix) if header_secret else "", "", timeout,
                  connect, " ".join(mcp.get("pin", [])), flag, "", "", "", "", ""], sid_dir)

            schema = manifest["instances"]["settings"]
            store = data_dir / sid_dir
            slugs, bad = store_slugs(store)
            for f in bad:
                print(f"warning: {sid_dir}: skipping instance file {f}: a slug is lowercase letters, "
                      "digits and -, starting with a letter", file=sys.stderr)
            access_setting = (SETTING_REF_RE.fullmatch(inst["access"]).group(1)
                              if "access" in inst else None)
            gate = inst.get("gate")
            for slug in slugs:
                name = template.replace("{slug}", slug)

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

                def line(on: str, url="", keyfile="", pins="", reason="", tools="", headers="") -> None:
                    emit([name, title, on, url, keyenv, keyfile,
                          timeout, connect, pins, reason, i_header, i_scheme, tools, headers,
                          "untrusted" if values and values.get("trust") == "untrusted" else ""],
                         f"{sid_dir}/{slug}")

                if not flag_on and not endpoint_inst:
                    line("0", reason=f"flag {flag} is off")
                    continue
                if values is None:
                    line("0", reason=f"file instances/{slug}.json is not a JSON object")
                    continue
                if (endpoint_inst and profile == UNATTENDED_PROFILE
                        and not (isinstance(values.get("bind"), dict) and profile in values["bind"])):
                    line("0", reason=f"profile {profile} is not served by a shared instance "
                                     "unless its bind names it")
                    continue
                if "bind" in values:
                    problem = bind_problem(values["bind"], mcp["profiles"], reads)
                    if problem:
                        line("0", reason=f"bind {problem}")
                        continue
                    level = values["bind"].get(profile, "")
                    if not level:
                        line("0", reason="profile not in the instance's bind")
                        continue
                else:
                    level = default_level
                    if not level:
                        line("0", reason="profile not in the manifest's mcp.profiles")
                        continue

                use = level
                # An endpoint instance's own `access` is what the share allows
                # (connect --endpoint stores it), whatever the add-on's setting.
                access_field = "access" if endpoint_inst else access_setting
                if access_field is not None:
                    access = values.get(access_field)
                    if not isinstance(access, str) or access not in INSTANCE_ACCESS_LEVELS:
                        line("0", reason=f"access {access_field} must be read or write")
                        continue
                    if access == "read":
                        use = "ro"
                if endpoint_inst:
                    url = endpoint_url(values["endpoint"], inst["url"])
                else:
                    url = instance_url(inst["url"], values, schema, use, slug)
                if not re.match(r"^https?://[^\s|]+\Z", url):
                    line("0", reason="url must start with http:// or https://")
                    continue
                if "@" in url.split("://", 1)[1].split("/", 1)[0]:
                    line("0", reason="url must not carry a user name or password")
                    continue
                if gate and not endpoint_inst:
                    gated = values.get(gate["setting"])
                    if not isinstance(gated, bool):
                        line("0", url=url, reason=f"gate {gate['setting']} must be true or false")
                        continue
                    if gated and not truthy(environ.get(gate["flag"])):
                        line("0", url=url, reason=f"gate {gate['setting']} is set and {gate['flag']} is off")
                        continue
                filled = ""
                if "headers" in inst and not endpoint_inst:
                    filled_map, empty = {}, ""
                    for hname, htemplate in inst["headers"].items():
                        value = SETTING_REF_RE.sub(
                            lambda m: values.get(m.group(1)) if isinstance(values.get(m.group(1)), str) else "",
                            htemplate)
                        value = SECRET_REF_RE.sub(lambda m: "${" + keyenv + "}", value)
                        if not value or not KEY_TEXT_RE.match(value):
                            empty = hname
                            break
                        filled_map[hname] = value
                    if empty:
                        line("0", url=url, reason=f"header {empty} is empty or holds a control character")
                        continue
                    filled = json.dumps(filled_map, ensure_ascii=False, separators=(",", ":"))
                keyfile = ""
                if header_secret and not endpoint_inst:
                    keyfile = store / "secrets" / f"{slug}.{header_secret}"
                    problem = key_problem(keyfile)
                    if problem:
                        line("0", url=url, reason=f"key {header_secret} is {problem}")
                        continue
                if i_auth:
                    secret = i_auth["secret"][use]
                    keyfile = store / "secrets" / f"{slug}.{secret}"
                    problem = key_problem(keyfile)
                    if problem:
                        why = (f"{access_field} is {values.get(access_field)}"
                               if level == "rw" and access_field is not None
                               else "this profile is read-only")
                        line("0", url=url, reason=f"key {secret} is {problem}; {why}")
                        continue
                pins, tools = mcp.get("pin", []), mcp["tools"]
                if use == "ro":
                    write = set(mcp.get("writeTools", []))
                    pins = [t for t in pins if t not in write]
                    tools = [t for t in tools if t not in write]
                line("1", url=url, keyfile=str(keyfile) if keyfile else "", pins=" ".join(pins),
                     tools=" ".join(tools), headers=filled)
    return lines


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
        if any("|" in f or "\n" in f for f in fields):
            print(f"warning: skipping {path.parent.name}: a value contains | or a newline",
                  file=sys.stderr)
            continue
        lines.append("|".join(fields))
    return lines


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
