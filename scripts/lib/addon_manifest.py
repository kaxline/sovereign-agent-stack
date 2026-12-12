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
it with condition service_completed_successfully (compose_oneshots()).
"""

from __future__ import annotations

import datetime
import fnmatch
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

MANIFEST_VERSION = 1

# Names core still registers itself. An add-on may not take one, and no
# per-instance prefix may cover one.
CORE_MCP_NAMES = {"searxng"}
# Names of the login backends core ships; an add-on's vaultBackend may not take one.
CORE_VAULT_NAMES = {"vault", "op", "bw"}

READ_CLASSES = {"mail", "messages", "contacts", "calendar", "projects", "memory", "sessions",
                "credentials"}
# An add-on reading these may not let a client allow its entries in cron
# (permissions.cronClientAllow): text from them could steer an unattended job.
CRON_CLIENT_REFUSED_READS = {"mail", "messages", "credentials"}
STACK_SERVICES = {"llm", "search", "storage", "postgres", "neo4j", "redis", "secrets", "scheduler"}
SETTING_TYPES = {"string", "int", "bool", "choice", "port", "secret", "url", "path", "list", "date"}
# Instance fields the stack owns and stores beside an instance's settings
# (instances/<slug>.json): bind (profiles), trust and endpoint (CR 0044).
STACK_INSTANCE_FIELDS = {"bind", "trust", "endpoint", "share"}
# Setting names the stack fills in itself; a schema may not declare them.
RESERVED_SETTINGS = {"slug"} | STACK_INSTANCE_FIELDS
# share (CR 0044 R1): the levels an instance may be shared at, and the HTTP
# methods a provider's gateway may forward to its MCP endpoint.
SHARE_LEVELS = {"read", "write"}
SHARE_METHODS = {"POST", "GET", "DELETE"}
SHARE_KEY_COMMANDS = {"create", "revoke", "list"}
# services.<name>.mounts keys and the fixed container path each one names.
MOUNT_PATHS = {"secrets": "/run/addon/secrets", "config": "/run/addon/config",
               "instances": "/run/addon/instances"}
MOUNT_MODES = {"ro", "rw"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
TRANSPORTS = {"sse", "http"}
ACCESS = {"ro", "rw"}
UNATTENDED_PROFILE = "api-server"

# Keys of the optional `store` block (display facts for Boundary's add-on store).
STORE_FIELDS = {"dataLeaves"}
# generate[].encoding: how addon.sh enable writes a generated secret.
GENERATE_ENCODINGS = {"hex", "base64"}

REQUIRED = ("manifestVersion", "id", "version", "title", "tagline", "description",
            "publisher", "minStackVersion", "services", "permissions")
# Every top-level key validate() knows. REMOVED_FIELDS keys get their own error.
TOP_LEVEL_FIELDS = set(REQUIRED) | {
    "maxStackVersion", "postInstallMessage", "builtin", "gates", "uses", "mcp", "vaultBackend",
    "settings", "instances", "commands", "hooks", "data", "web", "backup", "generate", "share",
    "store", "gateway", "host"}
SERVICE_FIELDS = {"compose", "image", "when", "port", "mounts"}
MCP_FIELDS = {"title", "when", "service", "path", "name", "instances", "transport", "timeout",
              "connectTimeout", "tools", "pin", "writeTools", "keywords", "profiles", "env",
              # removed; _validate_mcp names the replacement
              "auth", "unmanaged"}
SETTING_FIELDS = {"type", "label", "optional", "options", "default", "transient", "flag", "min"}
# `host`: a part that runs on the host instead of in Docker. Nothing installs it;
# addon.sh list --json reports its platform.
HOST_FIELDS = {"platform", "install", "uninstall", "grants", "grantTarget", "check"}

# An add-on id: a lowercase name, then dot-separated parts. The last part is
# the short id (short_id()), which names the add-on's directory; addon_store,
# addon_cli and scripts/addon-dirs.sh check it with SHORT_ID_RE's rule, and
# scripts/test-slug-rules.sh holds the copies to one list.
ID_PART = r"[a-z0-9][a-z0-9-]*"
ID_RE = re.compile(rf"^[a-z][a-z0-9-]*(\.{ID_PART})+\Z")
SHORT_ID_RE = re.compile(rf"^{ID_PART}\Z")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?\Z")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]*\Z")
VAULT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*\Z")
TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]+\Z")
KEYWORD_GLOB_RE = re.compile(r"^[A-Za-z0-9_.*?-]+\Z")
KEYWORD_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\Z")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]*\Z")
COMPOSE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
HOOK_SCRIPT_RE = re.compile(r"^scripts/[a-z0-9-]+\.sh\Z")
ERROR_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*\Z")
# A shared-Postgres schema (data.schemas): what scripts/db.sh service-add
# takes as a slug. The role is svc_<slug>. Same rule as db_slug_ok in
# scripts/lib/env.sh; scripts/test-db-slug.sh keeps them in step.
SCHEMA_RE = re.compile(r"^[a-z][a-z0-9_]{0,57}\Z")
RESERVED_SCHEMAS = {"agent", "public", "information_schema"}
# mcp.path, web.path and share.forward.path: an absolute URL path, no query or fragment.
URL_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/-]*\Z")
# share.forward.query: a query parameter name.
QUERY_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\Z")
# data.paths[].default: ./data/ then one or more segments, none empty, "." or "..".
DATA_PATH_RE = re.compile(r"^\./data(?:/(?!\.{1,2}(?:/|\Z))[^\s/]+)+\Z")
# Error names every add-on's instance hooks share (spec, "instances.connect").
SHARED_ERRORS = {"bad_slug", "exists", "not_found", "login_refused", "token_expired", "no_access",
                 "timeout", "server_unreachable"}
# prepare runs on the host on every enable, before any service starts (an
# add-on's schema in the shared Postgres, a bind-mount directory); init runs
# once, after the services start.
HOOK_NAMES = ("prepare", "init")
INSTANCE_HOOKS = ("connect", "disconnect")
# Fields removed in 0.3.14. A manifest that still has one is refused with a
# pointer, rather than having the field silently ignored.
REMOVED_FIELDS = {
    "onToggle": "onToggle was removed in 0.3.14",
}
REMOVED_SERVICE_FIELDS = {
    "oneshot": "oneshot was removed in 0.3.14; a service is a one-shot when another compose "
               "service depends on it with condition service_completed_successfully",
    "volumes": "services.<name>.volumes was removed in 0.3.14; use data.volumes",
}


def short_id(manifest_id: str) -> str:
    return manifest_id.rsplit(".", 1)[-1]


def canonical(manifest: dict) -> str:
    """The only layout allowed in the repo. sync-profiles.sh reads the
    `builtin` block with awk, which needs a fixed layout."""
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def _is_str_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _unknown(obj: dict, allowed, where: str) -> list[str]:
    """The error for keys of OBJ outside ALLOWED, or none."""
    extra = set(obj) - set(allowed)
    return [f"{where} has unknown fields: {', '.join(sorted(extra))}"] if extra else []


_AUTO = object()


def _find_repo() -> Path | None:
    """The repo root this file sits in (scripts/lib/..), or None where it
    doesn't, such as the bootstrap containers."""
    root = Path(__file__).resolve().parent.parent.parent
    return root if (root / "docker-compose.yml").is_file() else None


def validate(manifest, repo=_AUTO) -> list[str]:
    """Return every problem with built-in add-on `manifest`.

    `repo` is the repo root, for the checks that read it: a hook script must
    exist, and a data path must be a bind-mount source in docker-compose.yml,
    or the parent of one on whole path segments (`./data/twenty` for
    `${V:-./data/twenty}/storage`). By default it is the root this file sits
    in; with None, or where that root has no docker-compose.yml, those two
    checks are skipped."""
    if repo is _AUTO:
        repo = _find_repo()
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    errors: list[str] = []
    err = errors.append

    for key in REQUIRED:
        # A gateway add-on (a Hermes chat platform) may run no container of its own.
        if key not in manifest and not (key == "services" and "gateway" in manifest):
            err(f"missing required field {key!r}")
    if manifest.get("manifestVersion", MANIFEST_VERSION) != MANIFEST_VERSION:
        err(f"manifestVersion must be {MANIFEST_VERSION}")
    mid = manifest.get("id", "")
    if "id" in manifest and not (isinstance(mid, str) and ID_RE.match(mid)):
        err("id must be reverse-domain, e.g. io.example.gptr")
    for key in ("version", "minStackVersion", "maxStackVersion"):
        if key in manifest and not (isinstance(manifest[key], str) and SEMVER_RE.match(manifest[key])):
            err(f"{key} must be semver")
    for key in ("title", "tagline", "description"):
        if key in manifest and not (isinstance(manifest[key], str) and manifest[key].strip()):
            err(f"{key} must be a non-empty string")
    if "postInstallMessage" in manifest and not (isinstance(manifest["postInstallMessage"], str)
                                                 and manifest["postInstallMessage"].strip()):
        err("postInstallMessage must be a non-empty string")
    pub = manifest.get("publisher")
    if "publisher" in manifest and not (isinstance(pub, dict) and isinstance(pub.get("name"), str)
                                        and isinstance(pub.get("url"), str)):
        err("publisher must be {name, url}")

    for key, why in REMOVED_FIELDS.items():
        if key in manifest:
            err(why)
    errors.extend(_unknown(manifest, TOP_LEVEL_FIELDS | set(REMOVED_FIELDS), "manifest"))
    if "host" in manifest:
        errors.extend(_validate_host(manifest["host"]))

    builtin = manifest.get("builtin")
    if not isinstance(builtin, dict):
        err("a built-in add-on needs a builtin block {flag, profile, seed}")
    else:
        if not (isinstance(builtin.get("flag"), str) and ENV_RE.match(builtin["flag"])):
            err("builtin.flag must be an env var name")
        if not (isinstance(builtin.get("profile"), str) and NAME_RE.match(builtin["profile"])):
            err("builtin.profile must be a compose profile name")
        if not isinstance(builtin.get("seed"), bool):
            err("builtin.seed must be true or false")
        errors.extend(_unknown(builtin, {"flag", "profile", "seed"}, "builtin"))

    gates = manifest.get("gates")
    gate_flags: set[str] = set()
    if gates is not None:
        if not (isinstance(gates, list) and gates):
            err("gates must be a non-empty list of {flag, profile, seed}")
        else:
            for i, g in enumerate(gates):
                if not isinstance(g, dict):
                    err(f"gates[{i}] must be an object {{flag, profile, seed}}")
                    continue
                if not (isinstance(g.get("flag"), str) and ENV_RE.match(g["flag"])):
                    err(f"gates[{i}].flag must be an env var name")
                elif g["flag"] in gate_flags or (isinstance(builtin, dict) and g["flag"] == builtin.get("flag")):
                    err(f"gates[{i}].flag {g['flag']!r} is already used by this add-on")
                else:
                    gate_flags.add(g["flag"])
                if not (isinstance(g.get("profile"), str) and NAME_RE.match(g["profile"])):
                    err(f"gates[{i}].profile must be a compose profile name")
                if not isinstance(g.get("seed"), bool):
                    err(f"gates[{i}].seed must be true or false")
                unknown = _unknown(g, {"flag", "profile", "seed"}, f"gates[{i}]")
                errors.extend(unknown)
                if not unknown and list(g) != ["flag", "profile", "seed"] and set(g) == {"flag", "profile", "seed"}:
                    err(f"gates keys must be in the order flag, profile, seed (gates[{i}]); sync-profiles.sh reads them line by line")

    services = manifest.get("services")
    if "services" in manifest:
        if not (isinstance(services, dict) and services):
            err("services must name at least one service")
            services = {}
        for name, svc in services.items():
            if not NAME_RE.match(name):
                err(f"services.{name}: name must be lowercase letters, digits and -")
            if not isinstance(svc, dict):
                err(f"services.{name} must be an object")
                continue
            errors.extend(_unknown(svc, SERVICE_FIELDS | set(REMOVED_SERVICE_FIELDS), f"services.{name}"))
            if not (isinstance(svc.get("compose"), str) and svc["compose"]):
                err(f"services.{name}.compose must name the compose service")
            if "image" in svc:
                err(f"services.{name}: a built-in add-on keeps its image in docker-compose.yml")
            for key, why in REMOVED_SERVICE_FIELDS.items():
                if key in svc:
                    err(f"services.{name}: {why}")
            if "when" in svc:
                errors.extend(_validate_when(svc["when"], gate_flags, f"services.{name}.when"))
            if "port" in svc and not (isinstance(svc["port"], int) and 0 < svc["port"] < 65536):
                err(f"services.{name}.port must be a port number")
    else:
        services = {}

    uses = manifest.get("uses", [])
    if not _is_str_list(uses):
        err("uses must be a list of stack service names")
        uses = []
    for u in uses:
        if u not in STACK_SERVICES:
            err(f"uses: unknown stack service {u!r}")

    perms = manifest.get("permissions")
    if "permissions" in manifest and not isinstance(perms, dict):
        err("permissions must be an object")
    perms = perms if isinstance(perms, dict) else {}
    reads = perms.get("reads", [])
    if not _is_str_list(reads):
        err("permissions.reads must be a list")
        reads = []
    for r in reads:
        if r not in READ_CLASSES:
            err(f"permissions.reads: unknown class {r!r}")
    if not _is_str_list(perms.get("writes", [])):
        err("permissions.writes must be a list")
    else:
        for w in perms.get("writes", []):
            if not w.startswith("external:"):
                err(f"permissions.writes: {w!r} must be external:<what>")
    for key in ("sends", "exposesToAgent"):
        if key in perms and not isinstance(perms[key], bool):
            err(f"permissions.{key} must be true or false")
    if "cron" in perms and not (isinstance(perms["cron"], bool) or perms["cron"] == "ro"):
        err('permissions.cron must be true, false or "ro"')
    if "cronClientAllow" in perms:
        if not isinstance(perms["cronClientAllow"], bool):
            err("permissions.cronClientAllow must be true or false")
        elif perms["cronClientAllow"]:
            if perms.get("cron", False) is not False:
                err("permissions.cronClientAllow needs permissions.cron false")
            if perms.get("sends") is True:
                err("permissions.cronClientAllow is refused on an add-on that sends")
            unsafe = sorted(set(reads) & CRON_CLIENT_REFUSED_READS)
            if unsafe:
                err(f"permissions.cronClientAllow is refused on an add-on that reads {', '.join(unsafe)}")
    egress = perms.get("egress", [])
    if not _is_str_list(egress):
        err("permissions.egress must be a list")
    sends = perms.get("sends", False) is True
    cron = perms.get("cron", False) in (True, "ro")
    errors.extend(_validate_store(manifest.get("store"),
                                  internet=_is_str_list(egress) and "internet" in egress))

    gateway = manifest.get("gateway")
    if gateway is not None:
        errors.extend(_validate_gateway(gateway, repo))
    if reads:
        # A chat platform's job is to receive and send; with no mcp entry the
        # agent gets no tool over the store it reads.
        if sends and not (gateway is not None and manifest.get("mcp") is None):
            err("an add-on that reads personal data may not send; ship the send path as its own add-on "
                "(a gateway add-on with no mcp entry may)")
        if cron:
            err("an add-on that reads personal data needs permissions.cron false")
    if {"postgres", "neo4j"} & set(uses) and perms.get("exposesToAgent") is not True:
        err("uses postgres or neo4j, so permissions.exposesToAgent must be true")

    mcp = manifest.get("mcp")
    if mcp is not None:
        if isinstance(mcp, list) and not mcp:
            err("mcp must be an object or a non-empty list of objects")
        entries = mcp if isinstance(mcp, list) else [mcp]
        for entry in entries:
            errors.extend(_validate_mcp(entry, services, bool(reads), gate_flags,
                                        manifest.get("instances"),
                                        builtin.get("flag") if isinstance(builtin, dict) else None))
            inst_entry = entry.get("instances") if isinstance(entry, dict) else None
            if perms.get("cron") == "ro" and not (
                    isinstance(inst_entry, dict) and (
                        # cron follows the profile it runs on; the fence drops the rw URL
                        (isinstance(inst_entry.get("url"), str) and "{access}" in inst_entry["url"])
                        or (isinstance(inst_entry.get("auth"), dict)
                            and isinstance(inst_entry["auth"].get("secret"), dict)
                            and "ro" in inst_entry["auth"]["secret"]))):
                err('permissions.cron "ro" needs an mcp.instances entry with an {access} URL '
                    'or an ro key: cron ro needs an ro service')
        # Two entries may share a name when no profile gets both: each profile
        # then has one entry under that name (SQL: sql-mcp-ro on api-server,
        # sql-mcp-rw elsewhere). An entry not on a profile drops its URL there,
        # which never touches the other entry's registration.
        named = [e for e in entries if isinstance(e, dict) and isinstance(e.get("name"), str)]
        for i, a in enumerate(named):
            for b in named[i + 1:]:
                if a["name"] != b["name"]:
                    continue
                pa, pb = a.get("profiles"), b.get("profiles")
                if not (isinstance(pa, dict) and isinstance(pb, dict)) or set(pa) & set(pb):
                    err(f"mcp entries named {a['name']!r} share a profile; a name may repeat "
                        "only on entries whose mcp.profiles don't overlap")
        # The bootstrap drops stale entries by URL, so two entries on one
        # service would drop each other's live registration.
        keys = [_mcp_service_keys(e) for e in entries]
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                for shared in sorted(keys[i] & keys[j]):
                    err(f"mcp entries {i} and {j} share service {shared!r}; each entry needs its own")

    vault = manifest.get("vaultBackend")
    if vault is not None:
        errors.extend(_validate_vault_backend(vault, bool(reads)))

    # A setting's flag names a gate: configure must not be able to switch
    # builtin.flag, which only enable and disable write.
    flags = set(gate_flags)
    settings = manifest.get("settings", {})
    if not isinstance(settings, dict):
        err("settings must be an object")
        settings = {}
    errors.extend(_validate_settings(settings, reads=bool(reads), flags=flags,
                                     in_instance=False))

    instances = manifest.get("instances")
    if instances is not None:
        if not isinstance(instances, dict):
            err("instances must be an object {name, settings}")
        else:
            iname = instances.get("name")
            if not (isinstance(iname, str) and NAME_RE.match(iname)):
                err("instances.name must be lowercase letters, digits and -")
            isettings = instances.get("settings")
            if not (isinstance(isettings, dict) and isettings):
                err("instances.settings must declare at least one setting")
            else:
                errors.extend(_validate_settings(isettings, reads=bool(reads),
                                                 flags=flags, in_instance=True,
                                                 has_connect="connect" in instances))
            errors.extend(_unknown(instances, {"name", "settings", *INSTANCE_HOOKS, "errors", "optional"}, "instances"))
            if "optional" in instances and not isinstance(instances["optional"], bool):
                err("instances.optional must be true or false")
            if ("connect" in instances) != ("disconnect" in instances):
                err("instances.connect and instances.disconnect come as a pair")
            if "errors" in instances:
                names = instances["errors"]
                if not (_is_str_list(names) and all(ERROR_NAME_RE.match(n) for n in names)
                        and len(set(names)) == len(names)):
                    err("instances.errors must be a list of distinct names of lowercase letters, "
                        "digits, _ and -")
                else:
                    for n in names:
                        if n in SHARED_ERRORS:
                            err(f"instances.errors: {n!r} is a shared name; list only your own")

    mcp_services: set[str] = set()
    for entry in mcp_entries(manifest) if isinstance(mcp, (dict, list)) else []:
        mcp_services |= _mcp_service_keys(entry)
    for name, svc in services.items():
        if not isinstance(svc, dict) or "mounts" not in svc:
            continue
        mounts = svc["mounts"]
        if not (isinstance(mounts, dict) and mounts and set(mounts) <= set(MOUNT_PATHS)
                and all(isinstance(v, str) and v in MOUNT_MODES for v in mounts.values())):
            err(f"services.{name}.mounts must map secrets, config and/or instances to ro or rw")
        elif "secrets" in mounts and name in mcp_services:
            err(f"services.{name} holds secrets, so no mcp entry may point at it")

    commands = manifest.get("commands")
    if commands is not None:
        if not isinstance(commands, dict):
            err("commands must be an object of name to {service, instance, argv}")
            commands = {}
        for cname, cmd in commands.items():
            if not NAME_RE.match(cname):
                err(f"commands.{cname}: name must be lowercase letters, digits and -")
            if not isinstance(cmd, dict):
                err(f"commands.{cname} must be an object {{service, instance, argv}}")
                continue
            if not (isinstance(cmd.get("service"), str) and cmd["service"] in services):
                err(f"commands.{cname}.service must name one of services")
            elif reads and cmd["service"] in mcp_services:
                err(f"commands.{cname}: command runs in an MCP service, which an add-on "
                    "that reads personal data may not do")
            if not isinstance(cmd.get("instance"), bool):
                err(f"commands.{cname}.instance must be true or false")
            argv = cmd.get("argv")
            if not (_is_str_list(argv) and argv):
                err(f"commands.{cname}.argv must be a non-empty list of strings")
            errors.extend(_unknown(cmd, {"service", "instance", "argv"}, f"commands.{cname}"))

    hook_commands = commands if isinstance(commands, dict) else {}
    hooks = manifest.get("hooks")
    if hooks is not None:
        if not isinstance(hooks, dict):
            err(f"hooks must be an object of {', '.join(HOOK_NAMES)} to a hook")
        else:
            errors.extend(_unknown(hooks, set(HOOK_NAMES), "hooks"))
            for hname in HOOK_NAMES:
                if hname in hooks:
                    errors.extend(_validate_hook(hooks[hname], f"hooks.{hname}",
                                                 hook_commands, repo))
            if isinstance(hooks.get("prepare"), dict) and "script" not in hooks["prepare"]:
                err("hooks.prepare must be a script: it runs before the add-on's services exist")
    if isinstance(instances, dict):
        for hname in INSTANCE_HOOKS:
            if hname in instances:
                errors.extend(_validate_hook(instances[hname], f"instances.{hname}",
                                             hook_commands, repo))

    if "data" in manifest:
        errors.extend(_validate_data(manifest["data"], repo))
        if data_schemas(manifest) and "postgres" not in uses:
            err("data.schemas lives in the shared Postgres, so uses must include postgres")

    if "web" in manifest:
        errors.extend(_validate_web(manifest["web"], services))

    if "backup" in manifest:
        errors.extend(_validate_backup(manifest["backup"]))

    if "generate" in manifest:
        errors.extend(_validate_generate(manifest["generate"]))

    if "share" in manifest:
        errors.extend(_validate_share(manifest["share"],
                                      mcp_entries(manifest) if isinstance(mcp, (dict, list)) else [],
                                      repo, manifest.get("services"), manifest.get("settings")))

    return errors



def share_auth_secrets(entries: list) -> dict | None:
    """The `mcp.instances.auth.secret` map of the first entry that has one."""
    for entry in entries:
        inst = entry.get("instances") if isinstance(entry, dict) else None
        auth = inst.get("auth") if isinstance(inst, dict) else None
        secret = auth.get("secret") if isinstance(auth, dict) else None
        if isinstance(secret, dict) and secret:
            return secret
    return None


def _validate_share(share, entries: list, repo, services=None, settings=None) -> list[str]:
    """`share` (CR 0044 R1): whether and how a provider's gateway may share one
    instance with a Circle. {levels, forward, memberKeys?, handout?}.

    levels maps read (required) and write to a key of mcp.instances.auth.secret,
    so an add-on without instance auth can't declare one yet. forward lists what
    the gateway may pass on: methods (POST, and GET and DELETE for servers that
    keep sessions), a path relative to the instance's MCP endpoint, the query
    parameters kept and the headers passed each way. memberKeys names host
    scripts Boundary runs directly to create, revoke and list one person's
    credential; they are not hooks, so a token never goes through the hook
    pipeline.

    An add-on whose mcp.instances has no auth declares share.auth instead:
    {header, scheme, tokens: {LEVEL: path}}, one token file per level under
    the add-on's data folder, keyed by the values of share.levels. share.listen
    ({LEVEL: key of services}) names the service whose published host port
    serves each level. Every listen service is gated on one flag that a bool
    setting owns (CR 0053): that setting turns the listeners on, and
    listen_setting() names it."""
    if not isinstance(share, dict):
        return ["share must be an object {levels, forward, memberKeys, handout}"]
    errors: list[str] = []
    err = errors.append
    errors.extend(_unknown(share, {"levels", "forward", "memberKeys", "handout", "auth", "listen"}, "share"))
    secrets = share_auth_secrets(entries)
    if "auth" in share:
        if secrets is not None:
            err("share.auth is refused when mcp.instances has auth: the levels name its secrets")
        errors.extend(_validate_share_auth(share["auth"], share.get("levels")))
    elif secrets is None:
        err("share needs an mcp entry with instances.auth or a share.auth: each level names its credential")
    if "listen" in share:
        errors.extend(_validate_share_listen(share["listen"], services, settings))
    levels = share.get("levels")
    if not (isinstance(levels, dict) and levels):
        err("share.levels must map read (and optionally write) to an mcp.instances.auth.secret key")
    else:
        if set(levels) - SHARE_LEVELS:
            err("share.levels may offer read and write only")
        if "read" not in levels:
            err("share.levels must offer read")
        if secrets is not None and "auth" not in share:
            for level in sorted(set(levels) & SHARE_LEVELS):
                if not (isinstance(levels[level], str) and levels[level] in secrets):
                    err(f"share.levels.{level} must be {' or '.join(sorted(secrets))}, "
                        "a key of mcp.instances.auth.secret")
    errors.extend(_validate_share_forward(share.get("forward")))
    if "memberKeys" in share:
        keys = share["memberKeys"]
        if not isinstance(keys, dict):
            err("share.memberKeys must be an object {create, revoke, list} of host script argv")
        else:
            errors.extend(_unknown(keys, SHARE_KEY_COMMANDS, "share.memberKeys"))
            if not {"create", "revoke"} <= set(keys):
                err("share.memberKeys needs create and revoke")
            for name in sorted(set(keys) & SHARE_KEY_COMMANDS):
                errors.extend(_validate_script(keys[name], f"share.memberKeys.{name}", repo))
    if "handout" in share and not isinstance(share["handout"], bool):
        err("share.handout must be true or false")
    return errors


SHARE_TOKEN_PATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\Z")


def _validate_share_auth(auth, levels) -> list[str]:
    if not isinstance(auth, dict):
        return ["share.auth must be an object {header, scheme, tokens}"]
    errors: list[str] = []
    err = errors.append
    errors.extend(_unknown(auth, {"header", "scheme", "tokens"}, "share.auth"))
    if not (isinstance(auth.get("header"), str) and HEADER_RE.match(auth["header"])):
        err("share.auth.header must be an HTTP header name")
    if not (isinstance(auth.get("scheme"), str) and auth["scheme"] and "|" not in auth["scheme"]
            and KEY_TEXT_RE.match(auth["scheme"])):
        err("share.auth.scheme must be a non-empty word such as Bearer")
    tokens = auth.get("tokens")
    if not (isinstance(tokens, dict) and tokens):
        err("share.auth.tokens must map each level to a token file path under the add-on's data folder")
        return errors
    if isinstance(levels, dict):
        want = {v for v in levels.values() if isinstance(v, str)}
        if set(tokens) != want:
            err(f"share.auth.tokens must have exactly the share.levels values: {', '.join(sorted(want))}")
    for level, path in sorted(tokens.items()):
        if not (isinstance(path, str) and SHARE_TOKEN_PATH_RE.match(path)
                and ".." not in path.split("/")):
            err(f"share.auth.tokens.{level} must be a relative path under the add-on's data folder, "
                "without .. segments")
    return errors


def _validate_share_listen(listen, services, settings) -> list[str]:
    if not (isinstance(listen, dict) and listen):
        return ["share.listen must map ro and rw to a key of services"]
    errors: list[str] = []
    if set(listen) - {"ro", "rw"}:
        errors.append("share.listen may name ro and rw only")
    for level, key in sorted(listen.items()):
        if not (isinstance(key, str) and isinstance(services, dict) and key in services):
            errors.append(f"share.listen.{level} must be a key of services")
    if errors:
        return errors
    gates = {_service_gate(services[key]) for key in listen.values()}
    if None in gates or len(gates) != 1:
        return ["share.listen services must all be gated on one flag (when.gate), "
                "so one setting turns the listeners on"]
    if _listen_setting(settings, gates.pop()) is None:
        errors.append("share.listen services' gate flag must be the flag of a bool setting, "
                      "the setting that turns the listeners on")
    return errors


def _service_gate(spec):
    when = spec.get("when") if isinstance(spec, dict) else None
    gate = when.get("gate") if isinstance(when, dict) else None
    return gate if isinstance(gate, str) else None


def _listen_setting(settings, flag) -> str | None:
    """The bool setting whose flag is FLAG, or None."""
    for name, spec in sorted((settings or {}).items() if isinstance(settings, dict) else []):
        if isinstance(spec, dict) and spec.get("type") == "bool" and spec.get("flag") == flag:
            return name
    return None


def listen_setting(manifest: dict) -> str | None:
    """The add-on setting that turns its share listeners on (CR 0053): the
    bool setting owning the flag every share.listen service is gated on.
    None when the share block is invalid or has no listen."""
    share = share_block(manifest)
    listen = share.get("listen") if share else None
    if not listen:
        return None
    return _listen_setting(manifest.get("settings"), _service_gate(manifest["services"][next(iter(listen.values()))]))


def _validate_share_forward(forward) -> list[str]:
    if not isinstance(forward, dict):
        return ["share.forward must be an object {methods, path, query, headers}"]
    errors: list[str] = []
    err = errors.append
    errors.extend(_unknown(forward, {"methods", "path", "query", "headers"}, "share.forward"))
    methods = forward.get("methods")
    if not (_is_str_list(methods) and methods):
        err("share.forward.methods must be a non-empty list")
    else:
        if set(methods) - SHARE_METHODS:
            err("share.forward.methods may be POST, GET and DELETE")
        if "POST" not in methods:
            err("share.forward.methods must include POST")
        if len(set(methods)) != len(methods):
            err("share.forward.methods lists a method twice")
    path = forward.get("path")
    if not (isinstance(path, str) and (path == "" or (
            URL_PATH_RE.match(path) and ".." not in path.split("/")))):
        err("share.forward.path must be empty or a path from / under the MCP endpoint, "
            "without .. segments")
    query = forward.get("query")
    if not (_is_str_list(query) and all(QUERY_NAME_RE.match(q) for q in query)):
        err("share.forward.query must be a list of query parameter names")
    headers = forward.get("headers")
    if not (isinstance(headers, dict) and set(headers) == {"request", "response"}):
        err("share.forward.headers must be {request, response}, each a list of header names")
    else:
        for side in ("request", "response"):
            names = headers[side]
            if not (_is_str_list(names) and all(HEADER_RE.match(h) for h in names)):
                err(f"share.forward.headers.{side} must be a list of HTTP header names")
    return errors


def share_block(manifest: dict) -> dict | None:
    """The manifest's share block when it is valid, else None."""
    share = manifest.get("share")
    if not isinstance(share, dict):
        return None
    if _validate_share(share, mcp_entries(manifest) if isinstance(manifest.get("mcp"), (dict, list)) else [],
                       None, manifest.get("services"), manifest.get("settings")):
        return None
    return share


# Secret names of an endpoint instance's credentials when the add-on's own
# instances keep theirs elsewhere (share.auth: Actual's tokens are the
# provider's, under share/). Stack-chosen; no add-on setting has these names.
ENDPOINT_SECRETS = {"ro": "endpoint_ro", "rw": "endpoint_rw"}


def endpoint_auth(manifest: dict, inst: dict) -> dict | None:
    """{header, scheme, secret: {ro, rw}} an endpoint instance (connect
    --endpoint) sends to the other stack's listener, or None when MANIFEST
    can't be shared. With mcp.instances.auth (INST's) that is it, as for the
    add-on's own instances (Twenty). With share.auth instead, the header and
    scheme are share.auth's and the credentials are stored under
    ENDPOINT_SECRETS (Actual)."""
    share = share_block(manifest)
    if share is None:
        return None
    auth = inst.get("auth")
    if isinstance(auth, dict) and isinstance(auth.get("secret"), dict):
        return auth
    if isinstance(share.get("auth"), dict):
        return {"header": share["auth"]["header"], "scheme": share["auth"]["scheme"],
                "secret": dict(ENDPOINT_SECRETS)}
    return None


def _validate_host(host) -> list[str]:
    """`host`: {platform, install, uninstall, grants, grantTarget, check}, all
    optional. platform is a lowercase name such as macos; grants lists the
    permissions a person gives the host part; the rest are text shown to them."""
    if not isinstance(host, dict):
        return ["host must be an object {platform, install, uninstall, grants, grantTarget, check}"]
    errors = _unknown(host, HOST_FIELDS, "host")
    if "platform" in host and not (isinstance(host["platform"], str) and NAME_RE.match(host["platform"])):
        errors.append("host.platform must be lowercase letters, digits and -, such as macos")
    for key in ("install", "uninstall", "grantTarget", "check"):
        if key in host and not (isinstance(host[key], str) and host[key].strip()):
            errors.append(f"host.{key} must be a non-empty string")
    grants = host.get("grants")
    if "grants" in host and not (_is_str_list(grants) and all(g.strip() for g in grants)):
        errors.append("host.grants must be a list of non-empty strings")
    return errors


def _validate_store(store, *, internet: bool) -> list[str]:
    """The optional `store` block of display facts (Boundary CR 0027). Only
    `dataLeaves` is defined so far; an add-on whose egress includes `internet`
    must say in it what leaves this Mac and where it goes."""
    if store is None:
        return ["permissions.egress includes internet, so store.dataLeaves must say what leaves this Mac"] if internet else []
    if not isinstance(store, dict):
        return ["store must be an object"]
    errors = []
    errors.extend(_unknown(store, STORE_FIELDS, "store"))
    leaves = store.get("dataLeaves")
    if "dataLeaves" in store and not (isinstance(leaves, str) and leaves.strip()):
        errors.append("store.dataLeaves must be a non-empty string")
    elif internet and "dataLeaves" not in store:
        errors.append("permissions.egress includes internet, so store.dataLeaves must say what leaves this Mac")
    return errors


def _validate_script(argv, where: str, repo) -> list[str]:
    """A repo-relative host script and its arguments."""
    if not (_is_str_list(argv) and argv):
        return [f"{where} must be a non-empty list of strings"]
    errors: list[str] = []
    if not HOOK_SCRIPT_RE.match(argv[0]):
        errors.append(f"{where}[0] must be scripts/<name>.sh with lowercase letters, digits and -")
    elif repo is not None and not (Path(repo) / argv[0]).is_file():
        errors.append(f"{where}[0]: {argv[0]} does not exist in the repo")
    if not all(a and "\n" not in a and "\r" not in a for a in argv):
        errors.append(f"{where} items must be non-empty strings without line breaks")
    return errors


def _validate_gateway(gateway, repo) -> list[str]:
    """`gateway`: {platform, sync}. platform is the Hermes gateway platform the
    add-on switches (platforms.<platform> in a profile's config.yaml); sync is
    the host script (no arguments) that seeds or clears it from the flags in
    .env."""
    if not isinstance(gateway, dict):
        return ["gateway must be an object {platform, sync}"]
    errors: list[str] = []
    errors.extend(_unknown(gateway, {"platform", "sync"}, "gateway"))
    if not (isinstance(gateway.get("platform"), str) and NAME_RE.match(gateway["platform"])):
        errors.append("gateway.platform must be a Hermes platform name: lowercase letters, digits and -")
    sync = gateway.get("sync")
    if not (isinstance(sync, str) and HOOK_SCRIPT_RE.match(sync)):
        errors.append("gateway.sync must be scripts/<name>.sh with lowercase letters, digits and -")
    elif repo is not None and not (Path(repo) / sync).is_file():
        errors.append(f"gateway.sync: {sync} does not exist in the repo")
    return errors


def _validate_hook(hook_, where: str, commands: dict, repo) -> list[str]:
    if not isinstance(hook_, dict):
        return [f'{where} must be {{"command": NAME}} or {{"script": [argv]}}']
    if set(hook_) not in ({"command"}, {"script"}):
        return [f"{where} must have exactly one of command or script"]
    if "script" in hook_:
        return _validate_script(hook_["script"], f"{where}.script", repo)
    name = hook_["command"]
    cmd = commands.get(name) if isinstance(name, str) else None
    if not isinstance(cmd, dict):
        return [f"{where}.command must name one of commands"]
    if cmd.get("instance") is not False:
        return [f"{where}.command: {name!r} takes an instance, and a hook has none"]
    return []


def _bind_sources(compose_text: str) -> set[str]:
    """Sources of the short-syntax volume entries (`- SRC:DEST[:mode]`) in a compose file."""
    found = set()
    for m in re.finditer(r"^\s+-\s+[\"']?((?:\$\{[^}]*\}|[^:\s$\"'])+):", compose_text, re.M):
        found.add(m.group(1))
    return found


def _validate_data(data, repo) -> list[str]:
    if not isinstance(data, dict):
        return ["data must be an object {paths, volumes, schemas}"]
    errors: list[str] = []
    err = errors.append
    errors.extend(_unknown(data, {"paths", "volumes", "schemas"}, "data"))
    if "volumes" in data:
        vols = data["volumes"]
        if not (_is_str_list(vols) and vols and all(COMPOSE_NAME_RE.match(v) for v in vols)
                and len(set(vols)) == len(vols)):
            err("data.volumes must be a non-empty list of distinct compose volume names")
    if "schemas" in data:
        schemas = data["schemas"]
        if not (_is_str_list(schemas) and schemas and len(set(schemas)) == len(schemas)
                and all(SCHEMA_RE.match(v) and v not in RESERVED_SCHEMAS
                        and not v.startswith("pg_") for v in schemas)):
            err("data.schemas must be a non-empty list of distinct schema names "
                "([a-z][a-z0-9_]{0,57}, not agent, public, information_schema or pg_*)")
    if "paths" in data:
        paths = data["paths"]
        if not (isinstance(paths, list) and paths):
            err("data.paths must be a non-empty list of {env, default}")
            paths = []
        bound = None
        if repo is not None:
            compose = Path(repo) / "docker-compose.yml"
            if compose.is_file():
                bound = _bind_sources(compose.read_text(encoding="utf-8"))
            else:
                err("data.paths: the repo has no docker-compose.yml to check against")
        for i, p in enumerate(paths):
            at = f"data.paths[{i}]"
            if not isinstance(p, dict):
                err(f"{at} must be an object {{env, default}}")
                continue
            errors.extend(_unknown(p, {"env", "default"}, f"{at}"))
            default = p.get("default")
            env = p.get("env")
            if "env" in p and not (isinstance(env, str) and ENV_RE.match(env)):
                err(f"{at}.env must be an env var name")
                env = None
            if not (isinstance(default, str) and DATA_PATH_RE.match(default)
                    and ".." not in default.split("/")):
                err(f"{at}.default must be ./data/<path> with no .. segment")
            elif bound is not None:
                forms = [default] + ([f"${{{env}:-{default}}}"] if env is not None else [])
                if not any(b == f or b.startswith(f + "/") for b in bound for f in forms):
                    err(f"{at}.default {default!r} is not a bind mount source, or the parent of one, "
                        "in docker-compose.yml")
    return errors



def _validate_generate(generate) -> list[str]:
    """`generate`: .env secrets `addon.sh enable` writes when .env has none
    (Boundary CR 0043). Each entry is {env, encoding, bytes}."""
    if not isinstance(generate, list) or not generate:
        return ["generate must be a non-empty list of {env, encoding, bytes}"]
    errors: list[str] = []
    seen: set[str] = set()
    for i, entry in enumerate(generate):
        at = f"generate[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{at} must be an object {{env, encoding, bytes}}")
            continue
        env = entry.get("env")
        if not (isinstance(env, str) and ENV_RE.match(env)):
            errors.append(f"{at}.env must be an env var name")
        elif env in seen:
            errors.append(f"{at}.env {env} is listed twice")
        else:
            seen.add(env)
        if entry.get("encoding") not in GENERATE_ENCODINGS:
            errors.append(f"{at}.encoding must be hex or base64")
        size = entry.get("bytes")
        if not (isinstance(size, int) and not isinstance(size, bool) and 16 <= size <= 64):
            errors.append(f"{at}.bytes must be an integer from 16 to 64")
        errors.extend(_unknown(entry, {"env", "encoding", "bytes"}, f"{at}"))
    return errors


def generated_env(manifest: dict) -> list[str]:
    """`generate` as "ENV:encoding:bytes" strings, for plan-enable."""
    return [f"{g['env']}:{g['encoding']}:{g['bytes']}" for g in manifest.get("generate", [])]


def _validate_backup(backup) -> list[str]:
    if not isinstance(backup, dict):
        return ["backup must be an object {secrets, recommended}"]
    errors: list[str] = []
    for key in ("secrets", "recommended"):
        if key in backup and not (_is_str_list(backup[key])
                                  and all(ENV_RE.match(v) for v in backup[key])):
            errors.append(f"backup.{key} must be a list of env var names")
    errors.extend(_unknown(backup, {"secrets", "recommended"}, "backup"))
    return errors


def _validate_web(web, services) -> list[str]:
    """`web`: {service, path}, the page a person opens. service names one of
    services with a `port`; addon.sh list resolves the host port compose
    publishes for it."""
    if not isinstance(web, dict):
        return ["web must be an object {service, path}"]
    errors: list[str] = []
    errors.extend(_unknown(web, {"service", "path"}, "web"))
    svc = web.get("service")
    if not (isinstance(svc, str) and isinstance(services, dict) and isinstance(services.get(svc), dict)
            and "port" in services[svc]):
        errors.append("web.service must name one of services that has a port")
    path = web.get("path")
    if not (isinstance(path, str) and URL_PATH_RE.match(path)):
        errors.append("web.path must be an absolute URL path (/ then letters, digits, . _ ~ / -)")
    return errors


def data_schemas(manifest: dict) -> list[str]:
    """Shared-Postgres schemas the add-on's data lives in (data.schemas)."""
    data = manifest.get("data")
    if isinstance(data, dict) and _is_str_list(data.get("schemas")):
        return list(data["schemas"])
    return []


def data_volumes(manifest: dict) -> list[str]:
    """Compose volume names the add-on's data lives in (data.volumes)."""
    data = manifest.get("data")
    if isinstance(data, dict) and isinstance(data.get("volumes"), list):
        return list(data["volumes"])
    return []


def compose_hermes_user(compose_text: str) -> set[str]:
    """Compose services under `services:` whose `user:` names HERMES_UID: they
    run as the Hermes user, so on Linux HERMES_UID and HERMES_GID must be the
    caller's ids for the files they share with the host. Reads the service's
    own `user:` line at four spaces' indent, not one from a YAML merge key."""
    found: set[str] = set()
    in_services = False
    current = None
    for line in compose_text.splitlines():
        if re.match(r"^\S", line):
            in_services = line.rstrip() == "services:"
            current = None
            continue
        if not in_services:
            continue
        m = re.match(r"^  ([A-Za-z0-9][A-Za-z0-9_.-]*):\s*$", line)
        if m:
            current = m.group(1)
            continue
        if current and re.match(r"^    user:.*\bHERMES_UID\b", line):
            found.add(current)
    return found


def compose_oneshots(compose_text: str) -> set[str]:
    """Compose services that another service depends on with condition
    service_completed_successfully: they run to completion, so addon.sh starts
    them with --exit-code-from and lists them before the long-running ones.

    Reads the long form only, written out in the depending service:
        depends_on:
          <name>:
            condition: service_completed_successfully
    A depends_on that comes in through a YAML merge key is not seen."""
    found: set[str] = set()
    dep_indent = None  # indent of the current depends_on: line
    name_indent = None
    current = None
    for line in compose_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if dep_indent is not None and indent <= dep_indent:
            dep_indent = name_indent = current = None
        if dep_indent is None:
            if stripped == "depends_on:":
                dep_indent = indent
            continue
        if name_indent is None or indent <= name_indent:
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*):\s*$", stripped)
            name_indent, current = (indent, m.group(1)) if m else (indent, None)
            continue
        if current and re.match(r"^condition:\s*[\"']?service_completed_successfully[\"']?\s*$",
                                stripped):
            found.add(current)
    return found


def hook(manifest: dict, name: str) -> dict | None:
    """The hook `name` (init, connect, disconnect), or None."""
    where = manifest.get("instances") if name in INSTANCE_HOOKS else manifest.get("hooks")
    if name not in INSTANCE_HOOKS and name not in HOOK_NAMES:
        return None
    found = where.get(name) if isinstance(where, dict) else None
    return found if isinstance(found, dict) else None


def _validate_settings(settings: dict, *, reads: bool, flags: set[str],
                       in_instance: bool, has_connect: bool = False) -> list[str]:
    """Check a settings schema (top-level, or an instance's). A setting with
    neither `default` nor `optional: true` is required. Messages name the
    setting, never a value."""
    errors: list[str] = []
    err = errors.append
    where = "instances.settings" if in_instance else "settings"
    env_names: dict[str, str] = {}
    for name, s in settings.items():
        at = f"{where}.{name}"
        if name in RESERVED_SETTINGS:
            err(f"{at}: {name!r} is reserved")
        # addon_store keys settings.env (and names secret files) by this form.
        key = name.upper().replace("-", "_")
        if key in env_names:
            err(f"{at}: same settings.env key as {env_names[key]!r}; names may not differ only "
                "by case, - or _")
        else:
            env_names[key] = name
        if not isinstance(s, dict) or not (isinstance(s.get("type"), str) and s["type"] in SETTING_TYPES):
            err(f"{at}.type must be one of {', '.join(sorted(SETTING_TYPES))}")
            continue
        t = s["type"]
        errors.extend(_unknown(s, SETTING_FIELDS, at))
        if "min" in s:
            if t != "int" or not value_fits_type("int", s["min"]):
                err(f"{at}.min is an integer, for int settings only")
            elif value_fits_type("int", s.get("default")) and s["default"] < s["min"]:
                err(f"{at}.default is below its min")
        if "label" in s and not (isinstance(s["label"], str) and s["label"].strip()):
            err(f"{at}.label must be a non-empty string")
        if "optional" in s and not isinstance(s["optional"], bool):
            err(f"{at}.optional must be true or false")
        if t == "choice":
            opts = s.get("options")
            if not (_is_str_list(opts) and opts):
                err(f"{at}.options must be a non-empty list")
            elif "default" in s and s["default"] not in opts:
                err(f"{at}.default is not one of its options")
        if t == "path" and reads and "default" in s:
            err(f"{at}: a path setting in an add-on that reads personal data may not have a default")
        if t == "secret" and "default" in s:
            err(f"{at}: a secret setting may not have a default")
        if "transient" in s:
            if not isinstance(s["transient"], bool):
                err(f"{at}.transient must be true or false")
            elif s["transient"]:
                if not in_instance or t != "secret":
                    err(f"{at}.transient is for secret settings inside instances.settings only")
                elif not has_connect:
                    err(f"{at}.transient needs instances.connect, which receives the value")
        if "default" in s and t != "choice" and not value_fits_type(t, s["default"]):
            err(f"{at}.default does not match type {t}")
        if "flag" in s:
            if in_instance:
                err(f"{at}.flag is refused inside an instance")
            elif t != "bool":
                err(f"{at}.flag is for bool settings only")
            elif not (isinstance(s["flag"], str) and ENV_RE.match(s["flag"])):
                err(f"{at}.flag must be an env var name")
            elif s["flag"] not in flags:
                err(f"{at}.flag must name a flag listed in gates")
    return errors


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
        return _is_str_list(value)
    if t == "date":
        if not (isinstance(value, str) and DATE_RE.match(value)):
            return False
        try:
            datetime.date.fromisoformat(value)
        except ValueError:
            return False
        return True
    return True


def _mcp_service_keys(entry) -> set[str]:
    """The service keys an mcp entry points at: a string key, or the values
    of an access-level map."""
    svc = entry.get("service") if isinstance(entry, dict) else None
    if isinstance(svc, str):
        return {svc}
    if isinstance(svc, dict):
        return {v for v in svc.values() if isinstance(v, str)}
    return set()


def _validate_when(when, gate_flags: set[str], where: str) -> list[str]:
    if not (isinstance(when, dict) and set(when) == {"gate"}):
        return [f'{where} must be {{"gate": FLAG}}']
    if when["gate"] not in gate_flags:
        return [f"{where}.gate {when['gate']!r} is not a flag listed in gates"]
    return []


def _validate_mcp_keywords(keywords, tools: list[str]) -> list[str]:
    """mcp.keywords: {tool-name glob: [word, ...]}, indexed by tool_search."""
    if not (isinstance(keywords, dict) and keywords):
        return ["mcp.keywords must map a tool-name glob to a list of words"]
    errors = []
    for glob, words in keywords.items():
        if not KEYWORD_GLOB_RE.match(glob):
            errors.append(f"mcp.keywords glob {glob!r} may hold only tool-name characters, * and ?")
        elif not any(fnmatch.fnmatchcase(t, glob) for t in tools):
            errors.append(f"mcp.keywords glob {glob!r} matches none of mcp.tools")
        if not (_is_str_list(words) and words and all(KEYWORD_RE.match(w) for w in words)):
            errors.append(f"mcp.keywords.{glob} must list lowercase words (letters, digits, -)")
    return errors


def _validate_mcp(mcp, services: dict, reads: bool,
                  gate_flags: set[str] = frozenset(), instances=None,
                  builtin_flag: str | None = None) -> list[str]:
    errors: list[str] = []
    err = errors.append
    if not isinstance(mcp, dict):
        return ["mcp must be an object"]
    errors.extend(_unknown(mcp, MCP_FIELDS, "mcp"))
    per_instance = "instances" in mcp
    if "title" in mcp and not (isinstance(mcp["title"], str) and mcp["title"].strip()):
        err("mcp.title must be a non-empty string")
    if "when" in mcp:
        errors.extend(_validate_when(mcp["when"], gate_flags, "mcp.when"))
    svc = mcp.get("service")
    if per_instance:
        # The URL and the server names come from mcp.instances.
        keys = []
        for key in ("service", "path", "name"):
            if key in mcp:
                err(f"mcp.instances replaces mcp.{key}; an entry has one or the other")
        errors.extend(_validate_mcp_instances(mcp["instances"], instances,
                                              gate_flags, builtin_flag))
    elif isinstance(svc, str):
        keys = [svc]
    elif isinstance(svc, dict):
        keys = []
        err("the mcp.service {ro, rw} map was removed in 0.3.15; use mcp.instances with "
            "{access} in its url")
    else:
        keys = []
        err("mcp.service must name one of services")
    for key in keys:
        if key not in services:
            err("mcp.service must name one of services")
        elif "port" not in services[key]:
            err(f"services.{key}.port is needed to build the MCP URL")
    if mcp.get("transport") not in TRANSPORTS:
        err(f"mcp.transport must be one of {', '.join(sorted(TRANSPORTS))}")
    if not per_instance:
        name = mcp.get("name")
        if not (isinstance(mcp.get("path"), str) and URL_PATH_RE.match(mcp["path"])):
            err("mcp.path must be an absolute URL path")
        if not (isinstance(name, str) and NAME_RE.match(name)):
            err("mcp.name must be lowercase letters, digits and -")
        elif name in CORE_MCP_NAMES:
            err(f"mcp.name {name!r} collides with a server core registers")
    for key in ("timeout", "connectTimeout"):
        if not (isinstance(mcp.get(key), int) and mcp[key] > 0):
            err(f"mcp.{key} must be a positive number of seconds")
    tools = mcp.get("tools")
    if not (_is_str_list(tools) and tools and all(TOOL_RE.match(t) for t in tools)):
        err("mcp.tools must list the tools Hermes may use")
        tools = []
    for key in ("pin", "writeTools"):
        value = mcp.get(key, [])
        if not _is_str_list(value):
            err(f"mcp.{key} must be a list")
            continue
        stray = [t for t in value if t not in tools]
        if stray:
            err(f"mcp.{key} names tools not in mcp.tools: {', '.join(stray)}")
    if "keywords" in mcp:
        errors.extend(_validate_mcp_keywords(mcp["keywords"], tools or []))
    profiles = mcp.get("profiles")
    if not (isinstance(profiles, dict) and profiles):
        err("mcp.profiles must map at least one Hermes profile to ro or rw")
        profiles = {}
    for prof, level in profiles.items():
        if level not in ACCESS:
            err(f"mcp.profiles.{prof} must be ro or rw")
    if reads and UNATTENDED_PROFILE in profiles:
        err(f"an add-on that reads personal data may not be on {UNATTENDED_PROFILE}")
    if "auth" in mcp:
        err("mcp.auth was removed in 0.3.21; use mcp.instances.auth")
    if "unmanaged" in mcp:
        err("mcp.unmanaged was removed in 0.3.14; the bootstrap manages every profile in mcp.profiles")
    env = mcp.get("env", {})
    if env:
        if isinstance(env, dict) and "access" in env:
            err("mcp.env.access was removed in 0.3.15")
        elif not isinstance(env, dict) or set(env) - {"url", "timeout", "connectTimeout"} \
                or not all(isinstance(v, str) and ENV_RE.match(v) for v in env.values()):
            err("mcp.env maps url, timeout and connectTimeout to env var names")
    return errors


SETTING_REF_RE = re.compile(r"\{setting:([^{}:]+)\}")
SECRET_REF_RE = re.compile(r"\{secret:([^{}:]+)\}")
HEADER_RE = re.compile(r"^[A-Za-z0-9-]+\Z")
# The options an instance's access setting may offer, and the level each maps to.
INSTANCE_ACCESS_LEVELS = {"read": "ro", "write": "rw"}


def _validate_mcp_instances(inst, instances, gate_flags: set[str],
                            builtin_flag: str | None) -> list[str]:
    """Check mcp.instances: {name, url, access?, auth?, headers?, gate?}. Every
    {setting:<name>} and {secret:<name>} refers to a setting in the top-level
    instances.settings."""
    errors: list[str] = []
    err = errors.append
    if not isinstance(inst, dict):
        return ["mcp.instances must be an object"]
    errors.extend(_unknown(inst, {"name", "url", "access", "auth", "headers", "gate"}, "mcp.instances"))
    settings = instances.get("settings") if isinstance(instances, dict) else None
    if not isinstance(settings, dict):
        err("mcp.instances needs a top-level instances block with settings")
        settings = {}

    def setting_type(name) -> str | None:
        s = settings.get(name) if isinstance(name, str) else None
        return s.get("type") if isinstance(s, dict) else None

    name = inst.get("name")
    if not (isinstance(name, str) and name.count("{slug}") == 1 and not name.startswith("{slug}")
            and NAME_RE.match(name.replace("{slug}", "x"))):
        err("mcp.instances.name must be lowercase letters, digits and - with {slug} once, "
            "after a prefix such as crm-")
    else:
        prefix = name.split("{slug}")[0]
        # The bootstrap drops every entry whose name starts with the prefix and
        # has no instance, so no core name may start with it either.
        if (prefix.rstrip("-") in CORE_MCP_NAMES
                or any(n.startswith(prefix) for n in CORE_MCP_NAMES)):
            err(f"mcp.instances.name prefix {prefix!r} collides with a server core registers")

    headers = inst.get("headers")
    header_refs = False  # a header names a setting, so instances can share one URL
    if "headers" not in inst:
        pass
    elif not (isinstance(headers, dict) and headers):
        err("mcp.instances.headers must map header names to templates")
    else:
        if "auth" in inst:
            err("mcp.instances may have auth or headers, not both")
        seen, secrets = set(), []
        for hname, template in headers.items():
            if not HEADER_RE.match(hname) or hname.lower() in seen:
                err(f"mcp.instances.headers: {hname!r} must be an HTTP header name, once")
            seen.add(hname.lower())
            if not (isinstance(template, str) and template):
                err(f"mcp.instances.headers.{hname} must be a non-empty string")
                continue
            srefs = SETTING_REF_RE.findall(template)
            xrefs = SECRET_REF_RE.findall(template)
            rest = SECRET_REF_RE.sub("", SETTING_REF_RE.sub("", template))
            if "{" in rest or "}" in rest:
                err(f"mcp.instances.headers.{hname}: the only placeholders are "
                    "{setting:<name>} and {secret:<name>}")
                continue
            for ref in srefs:
                if setting_type(ref) not in ("url", "string"):
                    err(f"mcp.instances.headers.{hname}: {ref!r} is not a url or string instance setting")
            for ref in xrefs:
                spec = settings.get(ref)
                if setting_type(ref) != "secret" or (isinstance(spec, dict) and spec.get("transient")):
                    err(f"mcp.instances.headers.{hname}: {ref!r} is not a stored secret instance setting")
            secrets.extend(xrefs)
            header_refs = header_refs or bool(srefs or xrefs)
        if len(secrets) > 1:
            err("mcp.instances.headers may name one {secret:<name>} in all")

    url = inst.get("url")
    refs = SETTING_REF_RE.findall(url) if isinstance(url, str) else []
    rest = SETTING_REF_RE.sub("", url) if isinstance(url, str) else ""
    rest = rest.replace("{access}", "").replace("{slug}", "")
    if not (isinstance(url, str) and url and "{" not in rest and "}" not in rest
            and (refs or "{slug}" in url or header_refs)):
        err("mcp.instances.url must be a string whose only placeholders are {setting:<name>}, "
            "{access} and {slug}, with {slug} or a setting so each instance has its own URL, "
            "unless headers name a setting")
    else:
        for ref in refs:
            if setting_type(ref) not in ("url", "string"):
                err(f"mcp.instances.url: {ref!r} is not a url or string instance setting")

    access = inst.get("access")
    m = SETTING_REF_RE.fullmatch(access) if isinstance(access, str) else None
    if "access" not in inst:
        pass
    elif not m:
        err("mcp.instances.access must be {setting:<name>} naming a choice instance setting")
    elif setting_type(m.group(1)) != "choice":
        err(f"mcp.instances.access: {m.group(1)!r} is not a choice instance setting")
    else:
        options = settings[m.group(1)].get("options")
        if not isinstance(options, list) or any(
                not isinstance(o, str) or o not in INSTANCE_ACCESS_LEVELS for o in options):
            err(f"mcp.instances.access: {m.group(1)!r} may offer only "
                f"{' and '.join(INSTANCE_ACCESS_LEVELS)}")

    auth = inst.get("auth")
    if "auth" not in inst:
        pass
    elif not isinstance(auth, dict):
        err("mcp.instances.auth must be {header, scheme, secret}")
    else:
        errors.extend(_unknown(auth, {"header", "scheme", "secret"}, "mcp.instances.auth"))
        if not (isinstance(auth.get("header"), str) and HEADER_RE.match(auth["header"])):
            err("mcp.instances.auth.header must be an HTTP header name")
        if not (isinstance(auth.get("scheme"), str) and HEADER_RE.match(auth["scheme"])):
            err("mcp.instances.auth.scheme must be a word such as Bearer")
        secret = auth.get("secret")
        if not (isinstance(secret, dict) and set(secret) == ACCESS):
            err("mcp.instances.auth.secret must map ro and rw to secret instance settings")
        else:
            for level in sorted(ACCESS):
                if setting_type(secret[level]) != "secret":
                    err(f"mcp.instances.auth.secret.{level} must name a secret instance setting")

    gate = inst.get("gate")
    if gate is not None:
        if not (isinstance(gate, dict) and set(gate) == {"setting", "flag"}):
            err("mcp.instances.gate must be {setting, flag}")
        else:
            if setting_type(gate["setting"]) != "bool":
                err("mcp.instances.gate.setting must name a bool instance setting")
            if gate["flag"] != builtin_flag and gate["flag"] not in gate_flags:
                err("mcp.instances.gate.flag must be builtin.flag or a flag listed in gates")
    return errors


def _validate_vault_backend(vb, reads: bool) -> list[str]:
    errors: list[str] = []
    err = errors.append
    if not isinstance(vb, dict):
        errors.append("vaultBackend must be an object")
        return errors
    name = vb.get("name")
    if not (isinstance(name, str) and VAULT_NAME_RE.match(name)):
        err("vaultBackend.name must be lowercase letters, digits and _")
    elif name in CORE_VAULT_NAMES:
        err(f"vaultBackend.name is reserved: {name!r} belongs to a backend core ships")
    plugin = vb.get("plugin")
    if not (isinstance(plugin, str) and plugin and not plugin.startswith("/")
            and ".." not in plugin.split("/") and "\\" not in plugin):
        err("vaultBackend.plugin must be a relative directory path without ..")
    toolset = vb.get("toolset")
    if not (isinstance(toolset, str) and VAULT_NAME_RE.match(toolset)):
        err("vaultBackend.toolset must name the plugin's toolset in lowercase letters, digits and _")
    tools = vb.get("tools")
    if not (_is_str_list(tools) and tools and all(TOOL_RE.match(t) for t in tools)):
        err("vaultBackend.tools must list the tools the plugin registers")
    profiles = vb.get("profiles")
    if not (isinstance(profiles, dict) and profiles):
        err("vaultBackend.profiles must map at least one Hermes profile to ro or rw")
        profiles = {}
    for prof, level in profiles.items():
        if level not in ACCESS:
            err(f"vaultBackend.profiles.{prof} must be ro or rw")
    if reads and UNATTENDED_PROFILE in profiles:
        err(f"an add-on that reads personal data may not be on {UNATTENDED_PROFILE}")
    errors.extend(_unknown(vb, {"name", "plugin", "toolset", "tools", "profiles"}, "vaultBackend"))
    return errors


def load_dir(addons_dir: Path) -> list[tuple[Path, object, str | None]]:
    """(path, manifest or None, parse error or None) for each addon.json."""
    out = []
    for path in sorted(Path(addons_dir).glob("*/addon.json")):
        try:
            out.append((path, json.loads(path.read_text(encoding="utf-8")), None))
        except (OSError, ValueError) as exc:
            out.append((path, None, f"cannot parse: {exc}"))
    return out


def _raw_mcp_list(manifest) -> list:
    raw = manifest.get("mcp") if isinstance(manifest, dict) else None
    return raw if isinstance(raw, list) else [raw]


def dir_conflicts(loaded) -> dict[Path, list[str]]:
    """Errors that only show across the manifests of one addons dir, by path.
    Two add-ons may not declare the same mcp.name or the same data.schemas
    entry, so remove --delete-data never drops another add-on's schema. The bootstrap drops every
    entry under an mcp.instances prefix that isn't a
    live instance, so an mcp.name under another add-on's prefix (or its own)
    would be written and then removed on every start, two prefixes where
    one starts with the other would remove each other's entries, and two
    add-ons may not register the same MCP server name. Read from
    the raw manifests, so an invalid one still counts."""
    names, prefixes, schemas = [], [], {}
    for path, manifest, _parse_error in loaded:
        if isinstance(manifest, dict):
            for schema in data_schemas(manifest):
                schemas.setdefault(schema, []).append(path)
        for entry in _raw_mcp_list(manifest):
            name = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(name, str) and name:
                names.append((path, name))
            template = _raw_instance_template(entry)
            if template:
                prefixes.append((path, template.split("{slug}")[0]))
    out: dict[Path, list[str]] = {}
    owners: dict[str, list[Path]] = {}
    for path, name in names:
        if path not in owners.setdefault(name, []):
            owners[name].append(path)
    for name, paths in sorted(owners.items()):
        if len(paths) > 1:
            msg = f"mcp.name {name!r} is used by more than one add-on: {', '.join(p.parent.name for p in paths)}"
            for p in paths:
                out.setdefault(p, []).append(msg)
    for schema, paths in sorted(schemas.items()):
        if len(paths) > 1:
            msg = f"data.schemas {schema!r} is declared by more than one add-on: {', '.join(p.parent.name for p in paths)}"
            for p in paths:
                out.setdefault(p, []).append(msg)
    for path, name in names:
        for other, prefix in prefixes:
            if name.startswith(prefix):
                out.setdefault(path, []).append(
                    f"mcp.name {name!r} starts with {other.parent.name}'s instance prefix {prefix!r}")
    for i, (pa, a) in enumerate(prefixes):
        for pb, b in prefixes[i + 1:]:
            if a.startswith(b) or b.startswith(a):
                msg = (f"instance prefix {a!r} ({pa.parent.name}) and {b!r} ({pb.parent.name}) "
                       "overlap; one would drop the other's entries")
                out.setdefault(pa, []).append(msg)
                if pb != pa:
                    out.setdefault(pb, []).append(msg)
    return out


def checked_dir(addons_dir: Path) -> list[tuple[Path, object, list[str]]]:
    """(path, manifest or None, errors) for each addon.json: check_builtin_file
    plus dir_conflicts. Every reader of a built-in addons dir uses this."""
    loaded = load_dir(addons_dir)
    conflicts = dir_conflicts(loaded)
    return [(path, manifest, check_builtin_file(path, manifest, parse_error) + conflicts.get(path, []))
            for path, manifest, parse_error in loaded]


def check_builtin_file(path: Path, manifest, parse_error: str | None) -> list[str]:
    """validate() plus the repo-only rules: canonical layout, dir name."""
    if parse_error:
        return [parse_error]
    errors = validate(manifest)
    if isinstance(manifest, dict) and isinstance(manifest.get("id"), str):
        if path.parent.name != short_id(manifest["id"]):
            errors.append(f"directory must be named after the short id {short_id(manifest['id'])!r}")
    if not errors and path.read_text(encoding="utf-8") != canonical(manifest):
        errors.append("not canonical JSON (json.dumps(indent=2) plus a newline)")
    return errors


def truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def mcp_entries(manifest: dict) -> list[dict]:
    """The manifest's mcp entries: `[mcp]` for an object, the list as is."""
    mcp = manifest.get("mcp")
    if isinstance(mcp, list):
        return mcp
    return [mcp] if mcp else []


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
                template = _raw_instance_template(entry)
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
                    stored = _instance_with_defaults(store, s, manifest["instances"]["settings"])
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
                            values = _instance_with_defaults(store, s, schema) or {}
                            urls.extend(_instance_url(inst["url"], values, schema, level, s)
                                        for level in ("ro", "rw"))
                elif "{access}" in inst["url"]:
                    schema = manifest["instances"]["settings"]
                    for s in store_slugs(store)[0]:
                        values = _instance_with_defaults(store, s, schema) or {}
                        urls.append(_instance_url(inst["url"], values, schema, "rw", s))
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


# The instance store's slug rule. addon_store re-exports it as addon_store.SLUG_RE.
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}\Z")
# A key that reaches a profile's .env must be one line of printable text.
KEY_TEXT_RE = re.compile(r"^[^\x00-\x1f\x7f]+\Z")


def _raw_instance_template(entry) -> str | None:
    """mcp.instances.name of an entry in a manifest that may be invalid, when it
    has the {slug}-after-a-prefix shape."""
    inst = entry.get("instances") if isinstance(entry, dict) else None
    name = inst.get("name") if isinstance(inst, dict) else None
    if not (isinstance(name, str) and name.count("{slug}") == 1 and not name.startswith("{slug}")
            and NAME_RE.match(name.replace("{slug}", "x"))):
        return None
    return name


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


def _header_secret(inst: dict) -> str | None:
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


def _instance_with_defaults(store: Path, slug: str, schema: dict) -> dict | None:
    """read_instance() over the schema's defaults, or None as read_instance gives it."""
    stored = read_instance(store, slug)
    if stored is None:
        return None
    values = {k: s["default"] for k, s in schema.items() if isinstance(s, dict) and "default" in s}
    values.update(stored)
    return values


def _fill_url(template: str, values: dict, schema: dict) -> str:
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


def _instance_url(template: str, values: dict, schema: dict, level: str, slug: str) -> str:
    """_fill_url, then {access} as LEVEL (ro or rw) and {slug}."""
    return _fill_url(template, values, schema).replace("{access}", level).replace("{slug}", slug)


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
            for entry in _raw_mcp_list(manifest):
                template = _raw_instance_template(entry)
                if template:
                    pins = entry.get("pin") if isinstance(entry, dict) else None
                    pins = [p for p in pins if TOOL_RE.match(p)] if _is_str_list(pins) else []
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
            header_secret = _header_secret(inst)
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

                values = _instance_with_defaults(store, slug, schema)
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
                    url = _instance_url(inst["url"], values, schema, use, slug)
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
        values = _instance_with_defaults(store, slug, schema) or {}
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
    gate = _service_gate(manifest["services"][key])
    return not gate or truthy(environ.get(gate))


def _level_url(template, values, schema, level, slug, published, manifest, listen) -> str | None:
    """One level's host-reachable URL of an instance whose url has {access}."""
    url = _instance_url(template, values, schema, level, slug)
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
