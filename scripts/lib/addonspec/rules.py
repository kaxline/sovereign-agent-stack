"""Constants of the add-on manifest format: field sets, name rules and the
values the stack fills in itself. Every other addonspec module, addon_cli and
addon_store read them through here or through addon_manifest.

Standard library only, like the rest of addonspec: the Hermes bootstraps
import it at /bootstrap/addonspec."""

import re

MANIFEST_VERSION = 1

# Names core still registers itself. An add-on may not take one, and no
# per-instance prefix may cover one.
CORE_MCP_NAMES = {"searxng"}
# Names of the login backends core ships; an add-on's vaultBackend may not take one.
CORE_VAULT_NAMES = {"vault", "op", "bw"}

READ_CLASSES = {"mail", "messages", "contacts", "calendar", "projects", "memory", "sessions",
                "credentials", "home"}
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
            "services", "permissions")
# Every top-level key validate() knows. REMOVED_FIELDS keys get their own error.
TOP_LEVEL_FIELDS = set(REQUIRED) | {
    "postInstallMessage", "builtin", "gates", "uses", "mcp", "vaultBackend",
    "settings", "instances", "commands", "hooks", "data", "web", "backup", "generate", "share",
    "store", "gateway", "host"}
SERVICE_FIELDS = {"compose", "image", "when", "port", "mounts"}
MCP_FIELDS = {"title", "when", "service", "path", "name", "instances", "transport", "timeout",
              "connectTimeout", "tools", "pin", "writeTools", "keywords", "profiles", "env",
              # removed; _validate_mcp names the replacement
              "auth", "unmanaged"}
SETTING_FIELDS = {"type", "label", "optional", "options", "default", "transient", "connectWrites", "flag", "min"}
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
# In tools and writeTools of an mcp.instances entry only, and as the whole string:
# every tool the entry doesn't name, held back from a read level.
ANY_TOOL = "*"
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
                 "timeout", "server_unreachable", "certificate_untrusted", "no_mcp", "check_failed"}
# prepare runs on the host on every enable, before any service starts (an
# add-on's schema in the shared Postgres, a bind-mount directory); init runs
# once, after the services start.
HOOK_NAMES = ("prepare", "init")
INSTANCE_HOOKS = ("connect", "disconnect")
# instances.check.script: the one file name, in the add-on's own directory.
CHECK_SCRIPT = "check.py"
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


SHARE_TOKEN_PATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\Z")


# Secret names of an endpoint instance's credentials when the add-on's own
# instances keep theirs elsewhere (share.auth: Actual's tokens are the
# provider's, under share/). Stack-chosen; no add-on setting has these names.
ENDPOINT_SECRETS = {"ro": "endpoint_ro", "rw": "endpoint_rw"}


SETTING_REF_RE = re.compile(r"\{setting:([^{}:]+)\}")
SECRET_REF_RE = re.compile(r"\{secret:([^{}:]+)\}")
HEADER_RE = re.compile(r"^[A-Za-z0-9-]+\Z")
# The options an instance's access setting may offer, and the level each maps to.
INSTANCE_ACCESS_LEVELS = {"read": "ro", "write": "rw"}


# The instance store's slug rule, read by addonspec.instances. addon_store re-exports it
# as addon_store.SLUG_RE.
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}\Z")
# A settings key, top-level or in instances.settings. addon_store configures only names
# that match, and builds ADDON_<SHORT>_<NAME> env keys and secrets/<slug>.<name> files from them.
SETTING_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*\Z")
# A key that reaches a profile's .env must be one line of printable text.
KEY_TEXT_RE = re.compile(r"^[^\x00-\x1f\x7f]+\Z")
