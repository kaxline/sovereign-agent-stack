#!/usr/bin/env python3
"""Read and check add-on manifests (addons/<short-id>/addon.json).

Standard library only: the Hermes bootstrap containers run this with the
image's python3, mounted at /bootstrap/addon_manifest.py with the addonspec
package beside it at /bootstrap/addonspec. This file is the command line and
the import surface; the code is in addonspec/ (its __init__.py says which
module does what). Other modules import the names in __all__ from here.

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

The manifest format is documented in addons/README.md and
docs/contracts/tools.md, and the plan lines the bootstraps read in tools.md and
docs/contracts/agent.md. Only built-in add-ons (manifests in addons/) are
accepted; packaged add-ons and feeds are design only. addonspec/validate.py
describes the rules validate() adds to them, addonspec/plans.py the cron
fence. A service is a one-shot when another compose service depends on it
with condition service_completed_successfully (compose_text.compose_oneshots()).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# The bootstraps load this file from /bootstrap, beside addonspec/. With -I
# (crm.sh) the script's directory is not on sys.path, so put it there.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from addonspec.rules import (  # noqa: E402
    COMPOSE_NAME_RE, CORE_MCP_NAMES, DATE_RE, ENDPOINT_SECRETS, ENV_RE, ERROR_NAME_RE,
    HEADER_RE, HOOK_NAMES, ID_RE, INSTANCE_ACCESS_LEVELS, INSTANCE_HOOKS, KEYWORD_GLOB_RE, KEYWORD_RE, KEY_TEXT_RE,
    MOUNT_PATHS, NAME_RE, SEMVER_RE, SETTING_NAME_RE, SETTING_REF_RE, SHARED_ERRORS, SHORT_ID_RE, SLUG_RE,
    STACK_INSTANCE_FIELDS, TOOL_RE, UNATTENDED_PROFILE, URL_PATH_RE, VAULT_NAME_RE,
)
from addonspec.model import (  # noqa: E402
    canonical, data_schemas, data_volumes, generated_env, hook, mcp_entries, permissions, pins,
    service_gate, share_auth_secrets, short_id, truthy, value_fits_type, without_write_tools,
)
from addonspec.validate import (  # noqa: E402
    check_builtin_file, checked_dir, dir_conflicts, endpoint_auth, listen_setting, load_dir,
    share_block, validate,
)
from addonspec.instances import (  # noqa: E402
    bind_problem, endpoint_url, fill_headers, fill_url, instance_header_secret, instance_key_env,
    instance_key_suffix, instance_url, is_endpoint, key_problem, read_instance, store_slugs, url_problem,
)
from addonspec.plans import (  # noqa: E402
    cron_client_allow, cron_fence, cron_fence_toolsets, instances_plan, mcp_keywords, mcp_plan,
    mcp_urls, service_names, vault_plan,
)

# What the bootstrap, addon_cli, addon_store, twenty_admin and the tests read
# from here. The host-only modules (compose_text, addon_view) are never
# re-exported: the bootstraps don't mount them. ENDPOINT_SECRETS stays named in
# this file: Boundary detects `connect --endpoint` support by finding it here.
__all__ = [
    # addonspec.rules
    "COMPOSE_NAME_RE", "CORE_MCP_NAMES", "DATE_RE", "ENDPOINT_SECRETS", "ENV_RE",
    "ERROR_NAME_RE", "HEADER_RE", "HOOK_NAMES", "ID_RE", "INSTANCE_ACCESS_LEVELS", "INSTANCE_HOOKS",
    "KEYWORD_GLOB_RE",
    "KEYWORD_RE", "KEY_TEXT_RE", "MOUNT_PATHS", "NAME_RE", "SEMVER_RE", "SETTING_NAME_RE",
    "SETTING_REF_RE", "SHARED_ERRORS",
    "SHORT_ID_RE", "SLUG_RE", "STACK_INSTANCE_FIELDS", "TOOL_RE", "UNATTENDED_PROFILE", "URL_PATH_RE",
    "VAULT_NAME_RE",
    # addonspec.model
    "canonical", "data_schemas", "data_volumes", "generated_env", "hook", "mcp_entries", "permissions",
    "pins", "service_gate", "share_auth_secrets", "short_id", "truthy", "value_fits_type", "without_write_tools",
    # addonspec.validate
    "check_builtin_file", "checked_dir", "dir_conflicts", "endpoint_auth", "listen_setting",
    "load_dir", "share_block", "validate",
    # addonspec.instances
    "bind_problem", "endpoint_url", "fill_headers", "fill_url", "instance_header_secret", "instance_key_env",
    "instance_key_suffix", "instance_url", "is_endpoint", "key_problem", "read_instance", "store_slugs", "url_problem",
    # addonspec.plans
    "cron_client_allow", "cron_fence", "cron_fence_toolsets", "instances_plan", "mcp_keywords",
    "mcp_plan", "mcp_urls", "service_names", "vault_plan",
]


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
