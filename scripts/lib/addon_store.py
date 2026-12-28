#!/usr/bin/env python3
"""The add-on data directory: <data_root>/addons/<short-id>/.

    config/settings.env   ADDON_<SHORT>_<NAME>=value, one per line (shlex-quoted;
                          lists as JSON; bools as 1/0), secrets excluded
    instances/<slug>.json non-secret instance values
    secrets/<name>        a top-level secret setting
    secrets/<slug>.<name> an instance's secret setting
    state.json            what the lifecycle recorded, e.g. {"init": {"version", "at"}}

Standard library only. Directories are 0700 and secret files 0600, set with
explicit chmods. config/ is created with the add-on directory, so a service
that mounts it finds a directory before the first configure. Every file is written to a temp name in its own directory and
renamed. No exception message, and nothing listing() returns, holds a secret
value; messages name the setting only.

Programs that run on their own open an add-on with open_store() and read an
instance's secret with read_secret(). Other modules call instance_schema()
(the manifest's instance settings), instance_values() (one instance's
non-secret values as stored, {} when its file is missing or unreadable),
slugs() and SLUG_RE. The slug rule, the slug lister
and the file reader live in addonspec (rules and instances), which the
bootstrap runs without this module; the functions here wrap them through
addon_manifest.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

import addon_manifest as am
from atomic_write import write_atomic

SLUG_RE = am.SLUG_RE
SETTING_NAME_RE = am.SETTING_NAME_RE


class InputError(ValueError):
    """A value, name or slug that can't be used. `.setting` is a name only."""

    def __init__(self, message: str, setting: str = ""):
        super().__init__(message)
        self.setting = setting


# --- paths -------------------------------------------------------------------

def addon_dir(data_root: Path, manifest: dict) -> Path:
    try:
        sid = am.short_id(manifest["id"])
    except Exception:  # noqa: BLE001
        raise InputError("the manifest id has no usable short id", "id") from None
    if not (isinstance(sid, str) and am.SHORT_ID_RE.match(sid)):
        raise InputError("the manifest id has no usable short id", "id")
    base = (Path(data_root) / "addons").resolve()
    target = (base / sid).resolve()
    if target == base or base not in target.parents:
        raise InputError("the add-on directory is outside data/addons", "id")
    return target


def load_manifest(short_id: str, environ) -> dict:
    """addons/SHORT_ID/addon.json under ENVIRON's ADDONS_DIR, else this
    checkout's addons/. Raises InputError naming the file it can't read."""
    addons = Path(environ.get("ADDONS_DIR") or Path(__file__).resolve().parents[2] / "addons")
    path = addons / short_id / "addon.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        raise InputError(f"can't read {path}") from None


def open_store(short_id: str, environ) -> tuple[dict, Path, Path]:
    """(manifest, data root, add-on directory) of add-on SHORT_ID, for a
    program that ENVIRON points at the store with ASSISTANT_DATA_ROOT and,
    when the add-ons are not in this checkout, ADDONS_DIR. Raises InputError
    when ASSISTANT_DATA_ROOT is unset or the manifest can't be read."""
    root = environ.get("ASSISTANT_DATA_ROOT", "")
    if not root:
        raise InputError("ASSISTANT_DATA_ROOT is not set")
    manifest = load_manifest(short_id, environ)
    return manifest, Path(root), addon_dir(Path(root), manifest)


def read_secret(d: Path, slug: str, name: str) -> str:
    """Instance SLUG's secret NAME as stored, or "" when it is missing or
    unreadable."""
    try:
        return (d / "secrets" / f"{slug}.{name}").read_text()
    except OSError:
        return ""


def _slug(slug) -> str:
    if not (isinstance(slug, str) and SLUG_RE.match(slug)):
        raise InputError("slug must be lowercase letters, digits and -", "slug")
    return slug


# The public name; apply_instance and remove_instance take a `slug` argument
# that shadows it, so they call _slug.
slug = _slug


def _mkdir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except PermissionError as exc:
        # Docker on Linux creates a missing bind-mount source owned by root.
        raise PermissionError(
            exc.errno, f"can't set {path} to 0700: another user (often root) owns it; "
            f"run sudo chown -R \"$(id -u):$(id -g)\" '{path}'") from None


def _mkdir_addon(d: Path) -> None:
    _mkdir(d)
    _mkdir(d / "config")


def prepare(manifest: dict, data_root: Path) -> None:
    """Create config/, instances/ and secrets/ under the add-on's data
    directory (mode 0700) so compose bind mounts find real directories owned
    by the caller. Existing files are left alone."""
    d = addon_dir(data_root, manifest)
    _mkdir_addon(d)
    for name in ("instances", "secrets"):
        _mkdir(d / name)


def _settings_env(d: Path) -> Path:
    return d / "config" / "settings.env"


def _write(path: Path, data: str, mode: int) -> None:
    _mkdir(path.parent)
    write_atomic(path, data, mode)


# --- state -------------------------------------------------------------------

class StateError(RuntimeError):
    """state.json exists but isn't a JSON object. Not repaired, so a write
    can't drop the keys it holds."""


def state(manifest: dict, data_root: Path) -> dict:
    """data/addons/<id>/state.json as a dict; {} when the file is missing.
    Raises StateError when it can't be read or isn't a JSON object."""
    path = addon_dir(data_root, manifest) / "state.json"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError):
        raise StateError("state.json can't be read") from None
    try:
        v = json.loads(text)
    except ValueError:
        v = None
    if not isinstance(v, dict):
        raise StateError("state.json is not a JSON object; fix or remove it")
    return v


def set_state(manifest: dict, data_root: Path, key: str, value) -> None:
    """Set one top-level key of state.json (mode 0600, written through a temp
    file and os.replace)."""
    d = addon_dir(data_root, manifest)
    current = state(manifest, data_root)
    current[key] = value
    _mkdir_addon(d)
    _write(d / "state.json", json.dumps(current, indent=2) + "\n", 0o600)


# --- schema ------------------------------------------------------------------

def _schema(manifest: dict) -> dict:
    s = manifest.get("settings")
    return s if isinstance(s, dict) else {}


def instance_schema(manifest: dict) -> dict:
    """The manifest's instances.settings, or {}."""
    i = manifest.get("instances")
    s = i.get("settings") if isinstance(i, dict) else None
    return s if isinstance(s, dict) else {}


def _has_connect(manifest: dict) -> bool:
    i = manifest.get("instances")
    return isinstance(i, dict) and bool(i.get("connect"))


def _required(spec: dict) -> bool:
    return "default" not in spec and spec.get("optional") is not True


def _check_value(name: str, spec: dict, value):
    """Return `value` if it fits the setting's type, else raise InputError
    naming the setting (never the value)."""
    t = spec.get("type")
    if t == "choice":
        ok = isinstance(value, str) and value in (spec.get("options") or [])
    elif t in ("int", "port", "bool", "list", "date"):
        ok = am.value_fits_type(t, value)
    else:
        ok = isinstance(value, str)
    if not ok:
        raise InputError(f"{name}: the value does not fit type {t}", name)
    if t == "int" and "min" in spec and value < spec["min"]:
        raise InputError(f"{name}: the value is below the minimum, {spec['min']}", name)
    strings = [value] if isinstance(value, str) else (value if isinstance(value, list) else [])
    for item in strings:
        try:
            item.encode("utf-8")
        except UnicodeEncodeError:
            raise InputError(f"{name}: the value is not valid UTF-8 text", name) from None
    return value


def _has_line_break(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text)


def _validated(schema: dict, values) -> dict:
    if not isinstance(values, dict):
        raise InputError("values must be an object", "")
    out = {}
    for name, value in values.items():
        if not (isinstance(name, str) and SETTING_NAME_RE.match(name)) or name not in schema:
            raise InputError("unknown setting", name if isinstance(name, str) and
                             SETTING_NAME_RE.match(name) else "")
        out[name] = _check_value(name, schema[name], value)
    return out


# --- settings.env ------------------------------------------------------------

def _env_key(manifest: dict, name: str) -> str:
    return f"ADDON_{am.short_id(manifest['id'])}_{name}".upper().replace("-", "_")


def _env_text(spec: dict, value) -> str:
    t = spec["type"]
    if t == "bool":
        return "1" if value else "0"
    if t == "list":
        return json.dumps(value)
    if t in ("int", "port"):
        return str(value)
    return value


def _env_value(spec: dict, text: str):
    t = spec["type"]
    try:
        if t == "bool":
            return am.truthy(text)
        if t == "list":
            v = json.loads(text)
            return v if am.value_fits_type("list", v) else None
        if t in ("int", "port"):
            return int(text)
    except ValueError:
        return None
    return text


def _read_env(path: Path) -> dict[str, str]:
    """settings.env as {KEY: value}. A missing file is empty; any other read
    error raises, so apply_settings never rewrites a file it couldn't read.
    The detector and email-imap images keep copies of this reader;
    scripts/test-settings-env-readers.py checks they agree."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except FileNotFoundError:
        return out
    for line in lines:
        try:
            parts = shlex.split(line)
        except ValueError:
            continue
        if len(parts) == 1 and "=" in parts[0]:
            key, _, val = parts[0].partition("=")
            out[key] = val
    return out


def _write_env(path: Path, env: dict[str, str]) -> None:
    _write(path, "".join(f"{k}={shlex.quote(v)}\n" for k, v in env.items()), 0o644)


def stored(manifest: dict, d: Path) -> dict:
    """Non-secret top-level values in settings.env, typed."""
    env = _read_env(_settings_env(d))
    out = {}
    for name, spec in _schema(manifest).items():
        if spec.get("type") == "secret" or not isinstance(spec, dict):
            continue
        key = _env_key(manifest, name)
        if key in env:
            v = _env_value(spec, env[key])
            if v is not None:
                out[name] = v
    return out


def instance_values(d: Path, slug: str) -> dict:
    """instances/<slug>.json as stored, without schema defaults; {} when it is
    missing, unreadable or not an object (am.read_instance gives None)."""
    return am.read_instance(d, slug) or {}


def _secret_set(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


def slugs(d: Path) -> list[str]:
    """The instance slugs under d, sorted; files whose names fail SLUG_RE are skipped."""
    return am.store_slugs(d)[0]


# --- writes ------------------------------------------------------------------

def apply_settings(manifest: dict, data_root: Path, values: dict) -> dict[str, str]:
    """Validate and store top-level values. Returns {ENV: "1"|"0"} for bool
    settings with a `flag` that were given; the caller writes them to .env."""
    schema = _schema(manifest)
    clean = _validated(schema, values)
    for name, value in clean.items():
        if schema[name]["type"] != "secret" and isinstance(value, str) and _has_line_break(value):
            raise InputError(f"{name}: control characters and line breaks are not allowed", name)
    d = addon_dir(data_root, manifest)
    env = _read_env(_settings_env(d))
    flags: dict[str, str] = {}
    secrets: dict[str, str] = {}
    for name, value in clean.items():
        spec = schema[name]
        if spec["type"] == "secret":
            secrets[name] = value
            continue
        env[_env_key(manifest, name)] = _env_text(spec, value)
        if spec["type"] == "bool" and spec.get("flag"):
            flags[spec["flag"]] = "1" if value else "0"
    _mkdir_addon(d)
    if env:
        _write_env(_settings_env(d), env)
    for name, value in secrets.items():
        _write(d / "secrets" / name, value, 0o600)
    return flags


def _validated_instance(schema: dict, values, connect: bool = True) -> dict:
    """_validated, plus, for an add-on with a connect hook: a secret value may
    not hold CR or LF. The hook's output is redacted line by line, which can't
    match a value split across lines."""
    clean = _validated(schema, values)
    for name, value in clean.items():
        if connect and schema[name]["type"] == "secret" and isinstance(value, str) and ("\n" in value or "\r" in value):
            raise InputError(f"{name}: a secret may not contain a line break", name)
    return clean


TRUST_VALUES = ("trusted", "untrusted")


def _split_stack_fields(manifest: dict, values):
    """(VALUES less the stack-owned fields, {field: checked value} for those
    given). `bind` is the per-instance binding, a map from profile to ro or rw
    that replaces mcp.profiles for the instance (addon_manifest.bind_problem
    has the rules). `trust` is trusted or untrusted. `endpoint` is refused
    here: only apply_endpoint_instance stores it."""
    if not isinstance(values, dict) or not (am.STACK_INSTANCE_FIELDS & values.keys()):
        return values, {}
    rest = {k: v for k, v in values.items() if k not in am.STACK_INSTANCE_FIELDS}
    fields: dict = {}
    if "endpoint" in values:
        raise InputError("endpoint: only connect --endpoint sets it", "endpoint")
    if "bind" in values:
        entries = [e for e in am.mcp_entries(manifest) if "instances" in e]
        if not entries:
            raise InputError("bind: this add-on registers no MCP server per instance", "bind")
        profiles: dict = {}
        for e in entries:
            profiles.update(e.get("profiles", {}))
        reads = bool(manifest.get("permissions", {}).get("reads"))
        problem = am.bind_problem(values["bind"], profiles, reads)
        if problem:
            raise InputError(f"bind: {problem}", "bind")
        fields["bind"] = dict(values["bind"])
    if "trust" in values:
        fields["trust"] = _checked_trust(values["trust"])
    if "share" in values:
        fields["share"] = _checked_share(manifest, values["share"])
    return rest, fields


def _checked_share(manifest: dict, share):
    """`share`: "rw" serves the instance on the read-write server for sharing
    without binding any profile rw, None removes the field. Only an add-on
    whose instance URL has {access} and whose share block offers write has it."""
    entries = [e for e in am.mcp_entries(manifest) if "instances" in e]
    block = am.share_block(manifest) or {}
    if not (entries and "{access}" in entries[0]["instances"]["url"] and "write" in block.get("levels", {})):
        raise InputError("share: this add-on cannot serve an instance read-write for sharing", "share")
    if share is not None and share != "rw":
        raise InputError('share must be "rw" or null', "share")
    return share


def _checked_trust(trust) -> str:
    if trust not in TRUST_VALUES:
        raise InputError("trust must be trusted or untrusted", "trust")
    return trust


def check_instance(manifest: dict, values: dict) -> None:
    """Raise InputError unless `values` is a complete new instance: every
    setting known and well-typed, and every required one given. Writes
    nothing; `connect` calls it before the hook sees the values."""
    schema = instance_schema(manifest)
    values, _fields = _split_stack_fields(manifest, values)
    clean = _validated_instance(schema, values, _has_connect(manifest))
    for name, spec in schema.items():
        if _required(spec) and name not in clean:
            raise InputError(f"{name}: required for a new instance", name)


def apply_instance(manifest: dict, data_root: Path, slug: str, values: dict,
                   replace: bool = False) -> None:
    """Write VALUES into instance SLUG, merged over what it holds. With
    REPLACE (connect --force) the instance is VALUES alone: settings left out
    fall back to their defaults and this slug's stored secrets left out are
    deleted, apart from a `connectWrites` one: the connect hook has written it
    by then. An endpoint instance's credentials are deleted too. VALUES may
    carry `bind`, `trust` and `share` (_split_stack_fields), stored beside the
    settings."""
    slug = _slug(slug)
    schema = instance_schema(manifest)
    d = addon_dir(data_root, manifest)
    was_endpoint = am.is_endpoint(instance_values(d, slug))
    if not replace and isinstance(values, dict) and was_endpoint \
            and not set(values) <= {"trust", "bind", "share"}:
        raise InputError("an endpoint instance takes only trust and bind; "
                         "change the rest with connect --endpoint --force", "slug")
    values, fields = _split_stack_fields(manifest, values)
    clean = _validated_instance(schema, values, _has_connect(manifest))
    # A transient secret was checked above and goes to the connect hook only.
    plain = {k: v for k, v in clean.items() if schema[k]["type"] != "secret"}
    _mkdir_addon(d)
    merged = {} if replace else instance_values(d, slug)
    merged.update(plain)
    merged.update(fields)
    for name in [k for k, v in merged.items() if k == "share" and v is None]:
        del merged[name]
    _write(d / "instances" / f"{slug}.json", json.dumps(merged, indent=2) + "\n", 0o644)
    for name, value in clean.items():
        if schema[name]["type"] == "secret" and not schema[name].get("transient"):
            _write(d / "secrets" / f"{slug}.{name}", value, 0o600)
    if replace:
        left_out = {name for name, spec in schema.items()
                    if spec["type"] == "secret" and not spec.get("connectWrites")}
        if was_endpoint:
            left_out |= set(_endpoint_secret_names(manifest).values())
        for name in left_out - set(clean):
            (d / "secrets" / f"{slug}.{name}").unlink(missing_ok=True)


def _endpoint_secret_names(manifest: dict) -> dict:
    """The secret name of each credential level (ro, rw) of an endpoint instance."""
    names = {}
    for e in am.mcp_entries(manifest):
        auth = am.endpoint_auth(manifest, e["instances"]) if "instances" in e else None
        if auth is not None:
            names.update(auth["secret"])
    return names


def _checked_endpoint(endpoint) -> str:
    bad = InputError("endpoint must be an http or https URL with a host and no credentials", "endpoint")
    if not isinstance(endpoint, str) or not endpoint or _has_line_break(endpoint) \
            or any(c.isspace() for c in endpoint):
        raise bad
    try:
        u = urlsplit(endpoint)
        host, _port = u.hostname, u.port
    except ValueError:
        raise bad from None
    if u.scheme not in ("http", "https") or not host or u.username is not None or u.password is not None:
        raise bad
    if u.query or u.fragment or "?" in endpoint or "#" in endpoint:
        raise InputError("endpoint may not carry a query or fragment", "endpoint")
    return endpoint


def apply_endpoint_instance(manifest: dict, data_root: Path, slug: str, endpoint: str, access: str,
                            trust: str, credentials: dict, replace: bool, bind=None) -> bool:
    """Store SLUG as an endpoint instance: a share some other stack serves at
    ENDPOINT. It skips the instance settings schema and holds `endpoint`,
    `access`, `trust`, `bind` when given (checked as configure checks it) and
    the credentials, each in secrets/<slug>.<name> where
    addon_manifest.endpoint_auth names it for the credential key (ro, rw).
    Without REPLACE an existing SLUG is refused ("exists"); with it, the old
    instance's file and secrets are removed first. Returns whether an instance
    was replaced."""
    slug = _slug(slug)
    share = am.share_block(manifest)
    if share is None:
        name = manifest.get("id", "this add-on")
        raise InputError(f"{am.short_id(name) if isinstance(name, str) else name} can't be shared", "slug")
    endpoint = _checked_endpoint(endpoint)
    trust = _checked_trust(trust)
    if access not in share["levels"]:
        raise InputError(f"access must be {' or '.join(sorted(share['levels']))}", "access")
    if not isinstance(credentials, dict):
        raise InputError("credentials must be an object", "credentials")
    secret_names = _endpoint_secret_names(manifest)
    fields = {}
    if bind is not None:
        _rest, fields = _split_stack_fields(manifest, {"bind": bind})
    needed = ["ro"] + (["rw"] if access == "write" else [])
    for key in needed:
        value = credentials.get(key)
        if not (isinstance(value, str) and value):
            raise InputError(f"an {key} credential is required" if key == "ro"
                             else "write access needs an rw credential", key)
        if _has_line_break(value):
            raise InputError(f"{key} credential may not contain a line break", key)
        if key not in secret_names:
            raise InputError(f"this add-on names no secret for the {key} credential", key)
    d = addon_dir(data_root, manifest)
    exists = slug in slugs(d)
    if exists and not replace:
        raise InputError("exists", "slug")
    _mkdir_addon(d)
    if exists:
        remove_instance(manifest, data_root, slug)
    _write(d / "instances" / f"{slug}.json",
           json.dumps({"endpoint": endpoint, "access": access, "trust": trust, **fields}, indent=2) + "\n",
           0o644)
    for key in needed:
        _write(d / "secrets" / f"{slug}.{secret_names[key]}", credentials[key], 0o600)
    return exists


def remove_instance(manifest: dict, data_root: Path, slug: str) -> None:
    slug = _slug(slug)
    d = addon_dir(data_root, manifest)
    try:
        (d / "instances" / f"{slug}.json").unlink()
    except FileNotFoundError:
        pass
    try:
        names = os.listdir(d / "secrets")
    except FileNotFoundError:
        return
    for n in names:
        if n.startswith(slug + "."):
            (d / "secrets" / n).unlink()


# --- access ------------------------------------------------------------------

def _instance_entry(manifest: dict) -> dict | None:
    return next((e for e in am.mcp_entries(manifest) if "instances" in e), None)


def access_setting(manifest: dict) -> str | None:
    """The instance setting mcp.instances.access names, or None."""
    entry = _instance_entry(manifest)
    ref = entry["instances"].get("access") if entry else None
    return am.SETTING_REF_RE.fullmatch(ref).group(1) if ref else None


def has_access_choice(manifest: dict) -> bool:
    """Whether an instance has an access level to choose: the mcp.instances
    entry names an access setting, has writeTools or has {access} in its URL."""
    entry = _instance_entry(manifest)
    return entry is not None and bool(access_setting(manifest) or entry.get("writeTools")
                                      or "{access}" in entry["instances"]["url"])


def access_change(manifest: dict, values: dict, level: str, have: set[str]) -> dict:
    """The values apply_instance takes to give an instance LEVEL (read or
    write): {<access setting>: level} when the entry names one, else
    {"bind": ...} with each profile of the stored bind, or of mcp.profiles when
    there is none, at rw or ro. api-server is always ro, and an endpoint
    instance gets it only when its bind already names it. With an access
    setting and a stored bind, write returns both: the setting only lowers what
    the bind gives. VALUES are the instance's non-secret values and HAVE the
    names of its secrets."""
    if not has_access_choice(manifest):
        raise InputError("this add-on has one access level")
    if level not in am.INSTANCE_ACCESS_LEVELS:
        raise InputError("access must be read or write", "access")
    entry = _instance_entry(manifest)
    endpoint = am.is_endpoint(values)
    if endpoint and level == "write" and values.get("access") != "write":
        raise InputError("access: this instance is shared with this stack read-only; "
                         "its owner has to share it with write access", "access")
    use = am.INSTANCE_ACCESS_LEVELS[level]
    auth = am.endpoint_auth(manifest, entry["instances"]) if endpoint else entry["instances"].get("auth")
    if auth and auth["secret"][use] not in have:
        name = auth["secret"][use]
        # An endpoint instance's secrets (endpoint_ro, endpoint_rw) are no setting.
        fallback = "read-only key" if use == "ro" else "read/write key"
        label = instance_schema(manifest).get(name, {}).get("label", fallback)
        raise InputError(f"{name}: {level} access needs the {label}", name)
    # An endpoint instance's own `access` is what its share allows, so the
    # level goes in its bind.
    stored = values.get("bind") if isinstance(values.get("bind"), dict) else None
    if level == "write" and stored is not None and all(p == am.UNATTENDED_PROFILE for p in stored):
        raise InputError(f"bind: it names no profile that can have write access ({am.UNATTENDED_PROFILE} "
                         "stays read-only); change it with configure --instance", "bind")
    name = access_setting(manifest)
    if name and not endpoint:
        if level != "write" or stored is None:
            return {name: level}
        return {name: level, "bind": {p: "ro" if p == am.UNATTENDED_PROFILE else "rw" for p in stored}}
    bind = {}
    for profile in stored if stored is not None else entry["profiles"]:
        if profile != am.UNATTENDED_PROFILE:
            bind[profile] = use
        elif not endpoint or profile in (stored or {}):
            bind[profile] = "ro"
    return {"bind": bind}


def access_values(manifest: dict, data_root: Path, slug: str, level: str) -> dict:
    """access_change for stored instance SLUG."""
    slug = _slug(slug)
    d = addon_dir(data_root, manifest)
    if slug not in slugs(d):
        raise InputError(f"no instance {slug}", "slug")
    names = {n for n, spec in instance_schema(manifest).items() if spec["type"] == "secret"}
    names |= set(_endpoint_secret_names(manifest).values())
    have = {n for n in names if _secret_set(d / "secrets" / f"{slug}.{n}")}
    return access_change(manifest, instance_values(d, slug), level, have)


# --- reads -------------------------------------------------------------------

def missing(manifest: dict, data_root: Path) -> list[str]:
    d = addon_dir(data_root, manifest)
    have = stored(manifest, d)
    out = []
    for name, spec in _schema(manifest).items():
        if not _required(spec):
            continue
        if spec["type"] == "secret":
            if not _secret_set(d / "secrets" / name):
                out.append(name)
        elif name not in have:
            out.append(name)
    if isinstance(manifest.get("instances"), dict):
        found = slugs(d)
        if not found and not manifest["instances"].get("optional"):
            # Prefixed so it can't be read as a top-level setting's name.
            out.append(f"instances:{manifest['instances'].get('name') or 'instance'}")
        for slug in found:
            vals = instance_values(d, slug)
            if am.is_endpoint(vals):
                continue  # an endpoint instance skips the settings schema
            for name, spec in instance_schema(manifest).items():
                if not _required(spec) or spec.get("transient"):
                    continue
                if spec["type"] == "secret":
                    if not _secret_set(d / "secrets" / f"{slug}.{name}"):
                        out.append(f"{slug}.{name}")
                elif name not in vals:
                    out.append(f"{slug}.{name}")
    return out


def _view(schema: dict, vals: dict, secret_path) -> dict:
    out = {}
    for name, spec in schema.items():
        if spec.get("transient"):
            continue
        if spec["type"] == "secret":
            out[name] = {"set": _secret_set(secret_path(name))}
        elif name in vals:
            out[name] = vals[name]
        elif "default" in spec:
            out[name] = spec["default"]
    return out


def _schema_view(schema: dict) -> dict:
    """A copy of a settings schema for listing(). A secret's default is
    dropped (validate() refuses one anyway), so no secret value can reach it."""
    out = {}
    for name, spec in schema.items():
        spec = json.loads(json.dumps(spec))
        if isinstance(spec, dict) and spec.get("type") == "secret":
            spec.pop("default", None)
        out[name] = spec
    return out


_MEM_UNITS = {"": 1, "b": 1, "k": 1024, "kb": 1024, "m": 1024**2, "mb": 1024**2, "g": 1024**3, "gb": 1024**3}
_MEM_RE = re.compile(r"^(\d+)([a-z]*)$")


def memory_bytes(value):
    """Bytes in a compose memory value: an integer, "1073741824" or a string
    with a b/k/m/g unit ("1g", "512m", "2GB"; binary multiples, as compose
    reads them). None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if not isinstance(value, str):
        return None
    m = _MEM_RE.match(value.strip().lower())
    if not m or m.group(2) not in _MEM_UNITS:
        return None
    return int(m.group(1)) * _MEM_UNITS[m.group(2)]


def service_figures(config: dict) -> dict:
    """{compose service: {"image", "reservation", "limit", "ports"}} from the
    JSON of `docker compose config`. Memory comes from deploy.resources, then
    mem_reservation and mem_limit; None where compose gives nothing. "ports"
    maps each published container port to (host_ip, host port)."""
    services = config.get("services") if isinstance(config, dict) else None
    out = {}
    for name, svc in (services.items() if isinstance(services, dict) else []):
        if not isinstance(svc, dict):
            continue
        res = ((svc.get("deploy") or {}).get("resources") or {}) if isinstance(svc.get("deploy"), dict) else {}
        res = res if isinstance(res, dict) else {}

        def pick(section, legacy):
            block = res.get(section)
            v = memory_bytes(block.get("memory")) if isinstance(block, dict) else None
            return v if v is not None else memory_bytes(svc.get(legacy))

        image = svc.get("image")
        out[name] = {"image": image if isinstance(image, str) else None,
                     "reservation": pick("reservations", "mem_reservation"),
                     "limit": pick("limits", "mem_limit"),
                     "ports": _published(svc.get("ports"))}
    return out


def _published(ports) -> dict:
    """{container port: (host_ip, host port)} from compose config's long-form
    ports, first binding per container port. Ranges and unpublished ports are
    left out."""
    out = {}
    for p in ports if isinstance(ports, list) else []:
        if not isinstance(p, dict):
            continue
        target, published = p.get("target"), str(p.get("published") or "")
        if isinstance(target, int) and published.isdigit() and target not in out:
            host_ip = p.get("host_ip")
            out[target] = (host_ip if isinstance(host_ip, str) else "", int(published))
    return out


def web_view(manifest: dict, environ, figures) -> dict | None:
    """listing's "web": {"service", "path", "url"}, or None without a `web`
    field. url is http://localhost:<port><path> on the host port compose
    publishes for the service's `port` (the host_ip when it binds one other
    than loopback or every address), and null when compose config gave no
    figures, the port isn't published, or the service's gate flag isn't 1."""
    web = manifest.get("web")
    if not isinstance(web, dict):
        return None
    key, path = web.get("service"), web.get("path")
    services = manifest.get("services") if isinstance(manifest.get("services"), dict) else {}
    spec = services.get(key) if isinstance(services.get(key), dict) else {}
    out = {"service": key, "path": path, "url": None}
    gate = (spec.get("when") or {}).get("gate") if isinstance(spec.get("when"), dict) else None
    if gate and not am.truthy(environ.get(gate)):
        return out
    figure = ((figures or {}).get("services") or {}).get(spec.get("compose")) or {}
    bound = (figure.get("ports") or {}).get(spec.get("port"))
    if bound:
        host_ip, port = bound
        if host_ip in ("", "127.0.0.1", "0.0.0.0", "::", "::1"):
            # localhost, not 127.0.0.1: the app's own public URL and cookies use it.
            host = "localhost"
        else:
            host = f"[{host_ip}]" if ":" in host_ip else host_ip
        out["url"] = f"http://{host}:{port}{path}"
    return out


def host_ports_view(manifest: dict, data_root: Path, environ, figures) -> dict | None:
    """listing's "hostPorts" for an add-on whose share block has `listen`:
    {level: {"port", "tokenFile"}} while every listening service's gate flag
    is on, else None. port is the host port compose publishes for the
    service's `port` (None when it isn't published or compose config gave no
    figures). tokenFile is the absolute path of share.auth.tokens[level] in
    the add-on's data folder, or None without one; the file is not read."""
    share = am.share_block(manifest)
    listen = share.get("listen") if isinstance(share, dict) else None
    if not isinstance(listen, dict) or not listen:
        return None
    services = manifest.get("services") if isinstance(manifest.get("services"), dict) else {}
    auth = share.get("auth") if isinstance(share.get("auth"), dict) else {}
    tokens = auth.get("tokens") if isinstance(auth.get("tokens"), dict) else {}
    d = addon_dir(data_root, manifest)
    out = {}
    for level, key in listen.items():
        spec = services.get(key) if isinstance(services.get(key), dict) else {}
        when = spec.get("when")
        gate = when.get("gate") if isinstance(when, dict) else None
        if gate and not am.truthy(environ.get(gate)):
            return None
        figure = ((figures or {}).get("services") or {}).get(spec.get("compose")) or {}
        bound = (figure.get("ports") or {}).get(spec.get("port"))
        token = tokens.get(level)
        out[level] = {"port": bound[1] if bound else None,
                      "tokenFile": str(d / token) if isinstance(token, str) else None}
    return out


def image_size(manifests, platform: str):
    """Sum of layer sizes in the `docker manifest inspect --verbose` entry for
    PLATFORM ("linux/arm64"), or None when no entry matches."""
    entries = [manifests] if isinstance(manifests, dict) else manifests
    for entry in (entries if isinstance(entries, list) else []):
        if not isinstance(entry, dict):
            continue
        plat = (entry.get("Descriptor") or {}).get("platform") or {}
        if f"{plat.get('os')}/{plat.get('architecture')}" != platform:
            continue
        body = entry.get("OCIManifest") or entry.get("SchemaV2Manifest") or {}
        layers = body.get("layers") if isinstance(body, dict) else None
        sizes = [l.get("size") for l in layers] if isinstance(layers, list) else []
        if sizes and all(isinstance(n, int) and not isinstance(n, bool) for n in sizes):
            return sum(sizes)
    return None


def _service_rows(manifest: dict, figures) -> list:
    figures = figures or {}
    by_compose = figures.get("services") or {}
    sizes = figures.get("sizes") or {}
    oneshots = figures.get("oneshots") or set()
    services = manifest.get("services")
    rows = []
    for key in sorted(services if isinstance(services, dict) else []):
        spec = services[key] if isinstance(services[key], dict) else {}
        f = by_compose.get(spec.get("compose")) or {}
        row = {"key": key, "compose": spec.get("compose"), "oneshot": spec.get("compose") in oneshots,
               "image": f.get("image"),
               "memory": {"reservation": f.get("reservation"), "limit": f.get("limit")}}
        if f.get("image") in sizes:
            row["downloadSize"] = sizes[f["image"]]
        rows.append(row)
    return rows


def listing(manifest: dict, data_root: Path, environ, figures=None) -> dict:
    d = addon_dir(data_root, manifest)
    builtin = manifest.get("builtin") if isinstance(manifest.get("builtin"), dict) else {}
    host = manifest.get("host") if isinstance(manifest.get("host"), dict) else {}
    instances = manifest.get("instances")
    out = {
        "id": manifest["id"],
        "shortId": am.short_id(manifest["id"]),
        "title": manifest.get("title"),
        "tagline": manifest.get("tagline"),
        "description": manifest.get("description"),
        "store": manifest.get("store") if isinstance(manifest.get("store"), dict) else {},
        "permissions": am.permissions(manifest),
        "platform": host.get("platform") or "any",
        "enabled": am.truthy(environ.get(builtin.get("flag"))) if builtin.get("flag") else False,
        "settings": _view(_schema(manifest), stored(manifest, d), lambda n: d / "secrets" / n),
        "instances": {},
        "services": _service_rows(manifest, figures),
        "missing": missing(manifest, data_root),
        "data": manifest.get("data") or {},
        "backup": manifest.get("backup") or {},
        "hooks": sorted([n for n in (*am.HOOK_NAMES, *am.INSTANCE_HOOKS) if am.hook(manifest, n)]),
        "web": web_view(manifest, environ, figures),
        "errors": list(instances.get("errors", [])) if isinstance(instances, dict) else [],
        "schema": {
            "settings": _schema_view(_schema(manifest)),
            "instances": {"name": manifest["instances"].get("name"),
                          **({"optional": True} if manifest["instances"].get("optional") is True else {}),
                          "settings": _schema_view(instance_schema(manifest))}
            if isinstance(manifest.get("instances"), dict) else None,
        },
    }
    message = manifest.get("postInstallMessage")
    if isinstance(message, str) and message.strip():
        out["postInstallMessage"] = message
    share = am.share_block(manifest)
    if share is not None:
        out["share"] = share
        if isinstance(share.get("listen"), dict):
            out["share"] = {**share, "listenSetting": am.listen_setting(manifest)}
            out["hostPorts"] = host_ports_view(manifest, data_root, environ, figures)
    for slug in slugs(d):
        vals = instance_values(d, slug)
        if am.is_endpoint(vals):
            view = {k: vals[k] for k in ("endpoint", "access", "trust") if k in vals}
        else:
            view = _view(instance_schema(manifest), vals, lambda n, s=slug: d / "secrets" / f"{s}.{n}")
            if vals.get("trust") in TRUST_VALUES:
                view["trust"] = vals["trust"]
        if isinstance(vals.get("bind"), dict):
            view["bind"] = vals["bind"]
        if vals.get("share") == "rw":
            view["share"] = "rw"
        out["instances"][slug] = view
    return out
