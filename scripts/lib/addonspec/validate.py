"""Validation of built-in add-on manifests and loading of the addons/ directory.

validate() checks one manifest, load_dir() parses a directory, dir_conflicts()
finds clashes between manifests, and checked_dir() combines them: every plan
builder reads manifests through it. The share block's accessors (share_block,
listen_setting, endpoint_auth) live here because they validate the block
before reading it. Imports rules and model, and compose_text only on the host
once the repo root is found.

A built-in manifest may list `gates`, each {flag, profile, seed}: one more
sync-profiles.sh row, so a second flag can switch on part of an add-on. An
`mcp` entry or a `services` entry names one with "when": {"gate": FLAG}.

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
{setting:<url, string or choice setting>} and at most one {secret:<secret
setting>} across all headers; a header that is exactly {setting:<optional
setting>} is left out when that setting is empty}, in place of auth, gate?: {setting: a bool instance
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
scripts/test-addon-manifests.py checks they exist in the compose files.
`data.schemas` lists the shared-Postgres schemas it drops, with their
svc_<schema> roles (needs uses postgres; no two add-ons may share one).
`web` ({service, path}) is the page a person opens: addon.sh list resolves
it to a URL on the port compose publishes for that service's `port`.
`gateway` ({platform, sync}) marks a Hermes chat platform; addon.sh runs
its sync script when the flags change (_validate_gateway())."""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path

from .rules import (
    ACCESS, ANY_TOOL, CHECK_SCRIPT, COMPOSE_NAME_RE, CORE_MCP_NAMES, CORE_VAULT_NAMES,
    CRON_CLIENT_REFUSED_READS,
    DATA_PATH_RE, ENDPOINT_SECRETS, ENV_RE, ERROR_NAME_RE, GENERATE_ENCODINGS, HEADER_RE,
    HOOK_NAMES, HOOK_SCRIPT_RE, HOST_FIELDS, ID_RE, INSTANCE_ACCESS_LEVELS, INSTANCE_HOOKS,
    KEYWORD_GLOB_RE, KEYWORD_RE, KEY_TEXT_RE, MANIFEST_VERSION, MCP_FIELDS, MOUNT_MODES,
    MOUNT_PATHS, NAME_RE, QUERY_NAME_RE, READ_CLASSES, REMOVED_FIELDS, REMOVED_SERVICE_FIELDS,
    REQUIRED, RESERVED_SCHEMAS, RESERVED_SETTINGS, SCHEMA_RE, SECRET_REF_RE, SEMVER_RE,
    SERVICE_FIELDS, SETTING_FIELDS, SETTING_NAME_RE, SETTING_REF_RE, SETTING_TYPES, SHARED_ERRORS,
    SHARE_KEY_COMMANDS, SHARE_LEVELS, SHARE_METHODS, SHARE_TOKEN_PATH_RE, STACK_SERVICES,
    STORE_FIELDS, TOOL_RE, TOP_LEVEL_FIELDS, TRANSPORTS, UNATTENDED_PROFILE, URL_PATH_RE,
    VAULT_NAME_RE,
)
from .model import (
    canonical, data_schemas, is_str_list, mcp_entries, raw_instance_template, raw_mcp_list,
    service_gate, setting_for_flag, share_auth_secrets, short_id, value_fits_type,
)


def _unknown(obj: dict, allowed, where: str) -> list[str]:
    """The error for keys of OBJ outside ALLOWED, or none."""
    extra = set(obj) - set(allowed)
    return [f"{where} has unknown fields: {', '.join(sorted(extra))}"] if extra else []


_AUTO = object()


def _find_repo() -> Path | None:
    """The repo root this file sits in (scripts/lib/addonspec/..), or None
    where it doesn't, such as the bootstrap containers, where it is
    /bootstrap/addonspec/validate.py."""
    parents = Path(__file__).resolve().parents
    root = parents[3] if len(parents) > 3 else None
    return root if root is not None and (root / "docker-compose.yml").is_file() else None


def validate(manifest, repo=_AUTO) -> list[str]:
    """Return every problem with built-in add-on `manifest`.

    `repo` is the repo root, for the checks that read it: a hook script must
    exist, and a data path must be a bind-mount source in the compose files
    (compose_text.compose_files), or the parent of one on whole path segments (`./data/twenty` for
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
        # A gateway add-on (a Hermes chat platform) may run no container of its own,
        # nor may one whose MCP servers are all somewhere a setting names.
        if key not in manifest and not (
                key == "services" and ("gateway" in manifest or _all_remote(manifest))):
            err(f"missing required field {key!r}")
    if manifest.get("manifestVersion", MANIFEST_VERSION) != MANIFEST_VERSION:
        err(f"manifestVersion must be {MANIFEST_VERSION}")
    mid = manifest.get("id", "")
    if "id" in manifest and not (isinstance(mid, str) and ID_RE.match(mid)):
        err("id must be reverse-domain, e.g. io.example.gptr")
    if "version" in manifest and not (isinstance(manifest["version"], str)
                                      and SEMVER_RE.match(manifest["version"])):
        err("version must be semver")
    for key in ("title", "tagline", "description"):
        if key in manifest and not (isinstance(manifest[key], str) and manifest[key].strip()):
            err(f"{key} must be a non-empty string")
    if "postInstallMessage" in manifest and not (isinstance(manifest["postInstallMessage"], str)
                                                 and manifest["postInstallMessage"].strip()):
        err("postInstallMessage must be a non-empty string")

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
                err(f"services.{name}: a built-in add-on keeps its image in its compose file, not the manifest")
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
    if not is_str_list(uses):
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
    if not is_str_list(reads):
        err("permissions.reads must be a list")
        reads = []
    for r in reads:
        if r not in READ_CLASSES:
            err(f"permissions.reads: unknown class {r!r}")
    if not is_str_list(perms.get("writes", [])):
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
    if not is_str_list(egress):
        err("permissions.egress must be a list")
    sends = perms.get("sends", False) is True
    cron = perms.get("cron", False) in (True, "ro")
    errors.extend(_validate_store(manifest.get("store"),
                                  internet=is_str_list(egress) and "internet" in egress))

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
            errors.extend(_unknown(instances, {"name", "settings", *INSTANCE_HOOKS, "errors", "optional",
                                               "check"}, "instances"))
            if "check" in instances:
                errors.extend(_validate_check(manifest, repo))
            if "optional" in instances and not isinstance(instances["optional"], bool):
                err("instances.optional must be true or false")
            if ("connect" in instances) != ("disconnect" in instances):
                err("instances.connect and instances.disconnect come as a pair")
            if "errors" in instances:
                names = instances["errors"]
                if not (is_str_list(names) and all(ERROR_NAME_RE.match(n) for n in names)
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
            if not (is_str_list(argv) and argv):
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


def _all_remote(manifest: dict) -> bool:
    """Whether every mcp entry has instances with a url that starts with a
    setting, so no entry points at a compose service."""
    if not manifest.get("mcp"):
        return False
    for entry in raw_mcp_list(manifest):
        inst = entry.get("instances") if isinstance(entry, dict) else None
        url = inst.get("url") if isinstance(inst, dict) else None
        if not (isinstance(url, str) and url.startswith("{setting:")):
            return False
    return True


def _validate_check(manifest: dict, repo) -> list[str]:
    """instances.check, what `connect` and `check` try after listing the tools:
    {tool, arguments?}, a read tool to call, or {script: "check.py"}."""
    instances = manifest["instances"]
    spec = instances["check"]
    entries = [e for e in raw_mcp_list(manifest) if isinstance(e, dict) and "instances" in e]
    errors: list[str] = []
    err = errors.append
    if not entries:
        err("instances.check needs an mcp entry with instances")
    if "connect" in instances:
        err("instances.check is refused beside instances.connect: the hook replaces the check")
    keys = set(spec) if isinstance(spec, dict) else set()
    if keys == {"script"}:
        mid = manifest.get("id")
        if spec["script"] != CHECK_SCRIPT:
            err(f"instances.check.script must be {CHECK_SCRIPT}")
        elif repo is not None and isinstance(mid, str) and ID_RE.match(mid):
            path = f"addons/{short_id(mid)}/{CHECK_SCRIPT}"
            if not (Path(repo) / path).is_file():
                err(f"instances.check.script: {path} does not exist in the repo")
    elif "tool" in keys and keys <= {"tool", "arguments"}:
        tool = spec["tool"]
        for entry in entries:
            tools, writes = entry.get("tools"), entry.get("writeTools", [])
            if not (isinstance(tool, str) and is_str_list(tools) and tool in tools
                    and is_str_list(writes) and tool not in writes):
                err("instances.check.tool must be a name in mcp.tools that is not in mcp.writeTools")
                break
        if not isinstance(spec.get("arguments", {}), dict):
            err("instances.check.arguments must be an object")
    else:
        err('instances.check must be {"tool": NAME, "arguments": {...}} or {"script": "check.py"}')
    return errors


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
    gates = {service_gate(services[key]) for key in listen.values()}
    if None in gates or len(gates) != 1:
        return ["share.listen services must all be gated on one flag (when.gate), "
                "so one setting turns the listeners on"]
    if setting_for_flag(settings, gates.pop()) is None:
        errors.append("share.listen services' gate flag must be the flag of a bool setting, "
                      "the setting that turns the listeners on")
    return errors


def listen_setting(manifest: dict) -> str | None:
    """The add-on setting that turns its share listeners on (CR 0053): the
    bool setting owning the flag every share.listen service is gated on.
    None when the share block is invalid or has no listen."""
    share = share_block(manifest)
    listen = share.get("listen") if share else None
    if not listen:
        return None
    return setting_for_flag(manifest.get("settings"), service_gate(manifest["services"][next(iter(listen.values()))]))


def _validate_share_forward(forward) -> list[str]:
    if not isinstance(forward, dict):
        return ["share.forward must be an object {methods, path, query, headers}"]
    errors: list[str] = []
    err = errors.append
    errors.extend(_unknown(forward, {"methods", "path", "query", "headers"}, "share.forward"))
    methods = forward.get("methods")
    if not (is_str_list(methods) and methods):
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
    if not (is_str_list(query) and all(QUERY_NAME_RE.match(q) for q in query)):
        err("share.forward.query must be a list of query parameter names")
    headers = forward.get("headers")
    if not (isinstance(headers, dict) and set(headers) == {"request", "response"}):
        err("share.forward.headers must be {request, response}, each a list of header names")
    else:
        for side in ("request", "response"):
            names = headers[side]
            if not (is_str_list(names) and all(HEADER_RE.match(h) for h in names)):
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
    if "grants" in host and not (is_str_list(grants) and all(g.strip() for g in grants)):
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
    if not (is_str_list(argv) and argv):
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


def _validate_data(data, repo) -> list[str]:
    if not isinstance(data, dict):
        return ["data must be an object {paths, volumes, schemas}"]
    errors: list[str] = []
    err = errors.append
    errors.extend(_unknown(data, {"paths", "volumes", "schemas"}, "data"))
    if "volumes" in data:
        vols = data["volumes"]
        if not (is_str_list(vols) and vols and all(COMPOSE_NAME_RE.match(v) for v in vols)
                and len(set(vols)) == len(vols)):
            err("data.volumes must be a non-empty list of distinct compose volume names")
    if "schemas" in data:
        schemas = data["schemas"]
        if not (is_str_list(schemas) and schemas and len(set(schemas)) == len(schemas)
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
            import compose_text  # host only: never in the bootstraps
            if (Path(repo) / "docker-compose.yml").is_file():
                bound = compose_text.bind_sources(compose_text.read_all(repo))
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
                        "in the compose files")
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


def _validate_backup(backup) -> list[str]:
    if not isinstance(backup, dict):
        return ["backup must be an object {secrets, recommended}"]
    errors: list[str] = []
    for key in ("secrets", "recommended"):
        if key in backup and not (is_str_list(backup[key])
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
        if not SETTING_NAME_RE.match(name):
            err(f"{at}: name must start with a letter and hold only letters, digits, - and _")
            continue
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
            if not (is_str_list(opts) and opts):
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
        if "connectWrites" in s:
            if not isinstance(s["connectWrites"], bool):
                err(f"{at}.connectWrites must be true or false")
            elif s["connectWrites"]:
                if not in_instance or t != "secret":
                    err(f"{at}.connectWrites is for secret settings inside instances.settings only")
                elif not has_connect:
                    err(f"{at}.connectWrites needs instances.connect, which writes the value")
                elif s.get("transient") is True:
                    err(f"{at}.connectWrites is refused on a transient setting, which is never stored")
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
        if not (is_str_list(words) and words and all(KEYWORD_RE.match(w) for w in words)):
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
        if key == "connectTimeout" and key not in mcp:
            continue
        if not (isinstance(mcp.get(key), int) and mcp[key] > 0):
            err(f"mcp.{key} must be a positive number of seconds")
    tools = mcp.get("tools")
    if not (is_str_list(tools) and tools
            and all(TOOL_RE.match(t) or (per_instance and t == ANY_TOOL) for t in tools)):
        err("mcp.tools must list the tools Hermes may use")
        tools = []
    for key in ("pin", "writeTools"):
        value = mcp.get(key, [])
        if not is_str_list(value):
            err(f"mcp.{key} must be a list")
            continue
        stray = [t for t in value if t not in tools]
        if stray:
            err(f"mcp.{key} names tools not in mcp.tools: {', '.join(stray)}")
    writes, pinned = mcp.get("writeTools", []), mcp.get("pin", [])
    # A read level drops writeTools, so this is what keeps * from it.
    if ANY_TOOL in tools and not (is_str_list(writes) and ANY_TOOL in writes):
        err("mcp.tools holds *, so it needs * in writeTools too")
    # With every name in writeTools, a read level's list is empty. The bootstrap
    # then writes no tools.include and Hermes gets every tool. An instance can be
    # bound ro whatever the profiles say.
    bound = mcp.get("profiles")
    has_ro = per_instance or (isinstance(bound, dict) and "ro" in bound.values())
    if has_ro and tools and is_str_list(writes) and not set(tools) - set(writes):
        err("mcp.tools needs at least one tool that is not in writeTools, for the read level")
    if is_str_list(pinned) and ANY_TOOL in pinned:
        err("mcp.pin may not hold *")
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
                if setting_type(ref) not in ("url", "string", "choice"):
                    err(f"mcp.instances.headers.{hname}: {ref!r} is not a url, string or choice "
                        "instance setting")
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
    if not (is_str_list(tools) and tools and all(TOOL_RE.match(t) for t in tools)):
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
        for entry in raw_mcp_list(manifest):
            name = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(name, str) and name:
                names.append((path, name))
            template = raw_instance_template(entry)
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
