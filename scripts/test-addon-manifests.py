#!/usr/bin/env python3
"""Add-on manifests: the validator's policy, and every built-in manifest
against docker-compose.yml and sync-profiles.sh.

    python3 scripts/test-addon-manifests.py
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import addon_manifest as am  # noqa: E402
import addon_view  # noqa: E402
import compose_text  # noqa: E402
import addon_store  # noqa: E402
from testkit import fn_source  # noqa: E402

failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global failures
    if ok:
        print(f"ok: {label}")
    else:
        failures += 1
        print(f"FAIL: {label}{': ' + detail if detail else ''}")


def refused(label: str, manifest, needle: str) -> None:
    errors = am.validate(manifest)
    check(label, any(needle in e for e in errors), f"errors were {errors}")


BASE = json.loads((ROOT / "addons" / "gptr" / "addon.json").read_text())


def variant(**changes):
    m = copy.deepcopy(BASE)
    for dotted, value in changes.items():
        node = m
        keys = dotted.split("__")
        for k in keys[:-1]:
            node = node[k]
        if value is None:
            node.pop(keys[-1], None)
        else:
            node[keys[-1]] = value
    return m


# --- Policy ---------------------------------------------------------------
check("gptr manifest is valid as built-in", am.validate(BASE) == [],
      str(am.validate(BASE)))

refused("missing permissions", variant(permissions=None), "'permissions'")

# publisher, minStackVersion and maxStackVersion are gone; mcp.connectTimeout is optional.
check("a manifest without publisher, minStackVersion or connectTimeout is valid",
      not any(k in BASE for k in ("publisher", "minStackVersion", "maxStackVersion"))
      and "connectTimeout" not in BASE["mcp"] and am.validate(BASE) == [])
for key, value in (("publisher", {"name": "x", "url": "https://example.com"}),
                   ("minStackVersion", "0.3.12"), ("maxStackVersion", "1.0.0")):
    refused(f"{key} is an unknown field", variant(**{key: value}), "unknown fields")
refused("connectTimeout, when set, is a positive number", variant(mcp__connectTimeout=0),
        "mcp.connectTimeout must be a positive number")
check("an mcp entry may still set connectTimeout", am.validate(variant(mcp__connectTimeout=30)) == [])
refused("bad id", variant(id="gptr"), "reverse-domain")
refused("built-in without builtin block", variant(builtin=None), "builtin block")
refused("an image in a built-in manifest", variant(services__server__image="x@sha256:" + "a" * 64),
        "keeps its image in its compose file")
refused("pin outside tools", variant(mcp__pin=["nope"]), "mcp.pin")
refused("writeTools outside tools", variant(mcp__writeTools=["nope"]), "mcp.writeTools")
refused("core name collision", variant(mcp__name="searxng"), "collides")
check("mail and drafts are add-on names now (email-local), not core ones",
      not {"mail", "drafts"} & am.CORE_MCP_NAMES, str(am.CORE_MCP_NAMES))
check("messages is an add-on name now (addons/messages), not a core one",
      "messages" not in am.CORE_MCP_NAMES, str(am.CORE_MCP_NAMES))
refused("mcp.unmanaged is refused", variant(mcp__unmanaged=["default"]), "mcp.unmanaged was removed")
refused("onToggle is refused", variant(onToggle={"recreate": ["hermes"]}), "onToggle was removed")
refused("services.<k>.oneshot is refused", variant(services__server__oneshot=True), "oneshot was removed")
refused("services.<k>.volumes is refused", variant(services__server__volumes=["a"]),
        "services.<name>.volumes was removed")
refused("hooks.upgrade is refused", variant(hooks={"upgrade": {"script": ["scripts/crm.sh"]}}),
        "hooks has unknown fields: upgrade")
refused("internet egress needs store.dataLeaves", variant(store=None), "store.dataLeaves")
refused("internet egress needs dataLeaves inside store", variant(store={}), "store.dataLeaves")
refused("store.dataLeaves may not be blank", variant(store={"dataLeaves": " "}), "store.dataLeaves")
refused("store must be an object", variant(store="x"), "store must be an object")
refused("store refuses unknown fields", variant(store={"dataLeaves": "x", "colour": "red"}), "unknown fields")
refused("a misspelt top-level key is refused", variant(hook={}), "manifest has unknown fields: hook")
refused("services.<name> refuses unknown fields", variant(services__server__ports=[1]),
        "services.server has unknown fields: ports")
refused("an mcp entry refuses unknown fields", variant(mcp__tool=["x"]), "mcp has unknown fields: tool")
refused("a setting refuses unknown fields",
        variant(settings={"depth": {"type": "int", "default": 1, "maximum": 3}}),
        "settings.depth has unknown fields: maximum")
check("a setting's min on an int is valid",
      am.validate(variant(settings={"depth": {"type": "int", "default": 2, "min": 1}})) == [])
refused("min is for int settings only", variant(settings={"n": {"type": "string", "min": 1}}),
        "settings.n.min is an integer, for int settings only")
refused("a default below min is refused", variant(settings={"n": {"type": "int", "default": 0, "min": 1}}),
        "settings.n.default is below its min")
HOST = {"platform": "macos", "install": "x/install.sh", "uninstall": "x/install.sh uninstall",
        "grants": ["full-disk-access"], "grantTarget": "~/Applications/X.app", "check": "make x-doctor"}
check("a host block is valid", am.validate(variant(host=HOST)) == [], str(am.validate(variant(host=HOST))))
refused("host must be an object", variant(host="macos"), "host must be an object")
refused("host refuses unknown fields", variant(host={**HOST, "arch": "arm64"}), "host has unknown fields: arch")
refused("host.platform is a lowercase name", variant(host={**HOST, "platform": "macOS"}), "host.platform")
refused("host.install is a non-empty string", variant(host={**HOST, "install": ""}), "host.install")
refused("host.grants is a list of strings", variant(host={**HOST, "grants": "fda"}), "host.grants")
for label, regex, good in [("ID_RE", am.ID_RE, "io.example.x"), ("SEMVER_RE", am.SEMVER_RE, "1.2.3"),
                           ("NAME_RE", am.NAME_RE, "abc"), ("VAULT_NAME_RE", am.VAULT_NAME_RE, "a_b"),
                           ("TOOL_RE", am.TOOL_RE, "t.x"), ("KEYWORD_GLOB_RE", am.KEYWORD_GLOB_RE, "t*"),
                           ("KEYWORD_RE", am.KEYWORD_RE, "word"), ("ENV_RE", am.ENV_RE, "FOO"),
                           ("DATE_RE", am.DATE_RE, "2026-01-02"), ("URL_PATH_RE", am.URL_PATH_RE, "/mcp"),
                           ("HEADER_RE", am.HEADER_RE, "X-Key")]:
    check(f"{label} refuses a trailing newline", bool(regex.match(good)) and not regex.match(good + "\n"))
refused("an mcp.name ending in a newline is refused", variant(mcp__name="gptr\n"), "mcp.name")
check("is_endpoint: a string endpoint", am.is_endpoint({"endpoint": "https://x.example/mcp"}))
check("is_endpoint: an ill-typed endpoint is a normal instance", not am.is_endpoint({"endpoint": 5}))
check("is_endpoint: no endpoint, or no values", not am.is_endpoint({"url": "x"}) and not am.is_endpoint(None))
check("no internet egress needs no store",
      am.validate(variant(store=None, permissions__egress=["llm-proxy"])) == [])
check("postInstallMessage as a string is valid", am.validate(variant(postInstallMessage="Open it.")) == [])
refused("postInstallMessage must be a string", variant(postInstallMessage=5), "postInstallMessage")
refused("postInstallMessage may not be blank", variant(postInstallMessage=" "), "postInstallMessage")
refused("bad access level", variant(mcp__profiles={"default": "admin"}), "ro or rw")
refused("unknown stack service", variant(uses=["kafka"]), "kafka")
refused("postgres without exposesToAgent", variant(uses=["postgres"]), "exposesToAgent")
refused("neo4j without exposesToAgent", variant(uses=["neo4j"]), "exposesToAgent")
refused("choice default not in options",
        variant(settings={"access": {"type": "choice", "options": ["read", "write"], "default": "ask"}}),
        "not one of its options")

# The personal-data checks from the spec's "What changes".
reader = variant(permissions__reads=["messages"], permissions__cron=False,
                 mcp__profiles={"default": "ro", "browser": "ro"})
check("messages reader is valid as built-in", am.validate(reader) == [],
      str(am.validate(reader)))
refused("reader that sends", variant(permissions__reads=["messages"], permissions__cron=False,
                                     permissions__sends=True, mcp__profiles={"default": "ro"}),
        "may not send")
refused("reader on api-server", variant(permissions__reads=["messages"], permissions__cron=False,
                                        mcp__profiles={"default": "ro", "api-server": "ro"}),
        "api-server")
refused("reader with a default path",
        variant(permissions__reads=["messages"], permissions__cron=False,
                mcp__profiles={"default": "ro"},
                settings={"db": {"type": "path", "default": "~/Library/Messages/chat.db"}}),
        "may not have a default")
refused("reader in cron", variant(permissions__reads=["mail"], permissions__cron=True,
                                  mcp__profiles={"default": "ro"}), "cron false")

# The same three checks against the shipped Messages manifest.
MESSAGES = json.loads((ROOT / "addons" / "messages" / "addon.json").read_text())
check("addons/messages is valid as built-in", am.validate(MESSAGES) == [], str(am.validate(MESSAGES)))
msg_sends = copy.deepcopy(MESSAGES)
msg_sends["permissions"]["sends"] = True
refused("messages with sends: true", msg_sends, "may not send")
msg_api = copy.deepcopy(MESSAGES)
msg_api["mcp"]["profiles"]["api-server"] = "ro"
refused("messages with api-server in mcp.profiles", msg_api,
        "an add-on that reads personal data may not be on api-server")
msg_path = copy.deepcopy(MESSAGES)
msg_path["settings"] = {"store": {"type": "path", "default": "./data/messages/store"}}
refused("messages with a default store path", msg_path, "may not have a default")

# --- gateway: Hermes chat platforms (Signal, Buzz) ---------------------------
SIGNAL = json.loads((ROOT / "addons" / "signal" / "addon.json").read_text())
BUZZ = json.loads((ROOT / "addons" / "buzz" / "addon.json").read_text())
check("addons/signal is valid as built-in", am.validate(SIGNAL) == [], str(am.validate(SIGNAL)))
check("addons/buzz is valid as built-in", am.validate(BUZZ) == [], str(am.validate(BUZZ)))
check("mcp is optional: neither gateway add-on has one", "mcp" not in SIGNAL and "mcp" not in BUZZ)
check("signal declares that it reads and sends messages",
      "messages" in SIGNAL["permissions"]["reads"] and SIGNAL["permissions"]["sends"] is True
      and am.permissions(SIGNAL)["cron"] is False)
check("signal declares no data paths: remove --delete-data never touches the signal-cli store",
      "data" not in SIGNAL)
check("signal and buzz keep their flags", (SIGNAL["builtin"]["flag"], BUZZ["builtin"]["flag"])
      == ("HERMES_SIGNAL_ENABLED", "HERMES_BUZZ_ENABLED"))
check("a gateway add-on may leave out services", "services" not in BUZZ and am.validate(BUZZ) == [])
no_svc = copy.deepcopy(BASE)
no_svc.pop("services")
no_svc.pop("mcp")
refused("an add-on without gateway still needs services", no_svc, "missing required field 'services'")
sig_mcp = copy.deepcopy(SIGNAL)
sig_mcp["mcp"] = copy.deepcopy(MESSAGES["mcp"])
sig_mcp["services"]["reader"] = {"compose": "messages-mcp", "port": 8000}
refused("a gateway add-on with an mcp entry may not read and send", sig_mcp, "may not send")
sig_nogw = copy.deepcopy(SIGNAL)
sig_nogw.pop("gateway")
refused("reads and sends without a gateway is refused", sig_nogw, "may not send")
sig_cron = copy.deepcopy(SIGNAL)
sig_cron["permissions"]["cron"] = True
refused("a gateway add-on that reads still needs cron false", sig_cron, "cron false")
for label, gw, needle in (
        ("gateway is a string", "signal", "gateway must be an object"),
        ("gateway has an unknown field", {**SIGNAL["gateway"], "restart": "hermes"}, "gateway has unknown fields"),
        ("gateway.platform is not a name", {**SIGNAL["gateway"], "platform": "Signal"}, "gateway.platform"),
        ("gateway.sync is missing", {"platform": "signal"}, "gateway.sync must be"),
        ("gateway.sync is an argv list", {**SIGNAL["gateway"], "sync": ["scripts/sync-signal-profile.sh"]},
         "gateway.sync must be"),
        ("gateway.sync is outside scripts/", {**SIGNAL["gateway"], "sync": "bin/sync.sh"}, "gateway.sync must be"),
        ("gateway.sync does not exist", {**SIGNAL["gateway"], "sync": "scripts/no-such-sync.sh"},
         "does not exist in the repo")):
    m = copy.deepcopy(SIGNAL)
    m["gateway"] = gw
    refused(label, m, needle)
# --- credentials and vaultBackend ---------------------------------------------
VAULT = {"name": "bwbroker", "plugin": "compose/hermes/plugins/bwbroker", "toolset": "bitwarden",
         "tools": ["bitwarden_request_access", "bitwarden_release_access"],
         "profiles": {"default": "rw", "browser": "rw"}}


def vault_manifest(**changes):
    m = variant(id="io.github.kaxline.stack.bitwarden", title="Bitwarden",
                builtin__flag="BITWARDEN_ENABLED", builtin__profile="bitwarden",
                permissions__reads=["credentials"], permissions__cron=False, mcp=None,
                vaultBackend=copy.deepcopy(VAULT))
    m["services"] = {"broker": {"compose": "bwbroker", "port": 8099}}
    for dotted, value in changes.items():
        node = m
        keys = dotted.split("__")
        for k in keys[:-1]:
            node = node[k]
        if value is None:
            node.pop(keys[-1], None)
        else:
            node[keys[-1]] = value
    return m


check("vault manifest is valid as built-in", am.validate(vault_manifest()) == [],
      str(am.validate(vault_manifest())))
refused("credentials_cron_refused", vault_manifest(permissions__cron=True), 
        "needs permissions.cron false")
refused("credentials_api_server_refused",
        vault_manifest(vaultBackend__profiles={"default": "rw", "api-server": "rw"}), 
        "api-server")
for reserved in ("vault", "op", "bw"):
    refused(f"vault_backend_reserved_name {reserved}", vault_manifest(vaultBackend__name=reserved),
            "vaultBackend.name is reserved")
refused("vault_backend_bad_name", vault_manifest(vaultBackend__name="Bad-Name"), 
        "vaultBackend.name must")
refused("vault_backend_shape: missing plugin", vault_manifest(vaultBackend__plugin=None), 
        "vaultBackend.plugin")
refused("vault_backend_shape: plugin escapes", vault_manifest(vaultBackend__plugin="a/../x"),
        "vaultBackend.plugin")
refused("vault_backend_shape: absolute plugin", vault_manifest(vaultBackend__plugin="/x/y"),
        "vaultBackend.plugin")
refused("vault_backend_shape: missing toolset", vault_manifest(vaultBackend__toolset=None), 
        "vaultBackend.toolset")
refused("vault_backend_shape: bad toolset", vault_manifest(vaultBackend__toolset="Bit warden"), 
        "vaultBackend.toolset")
refused("vault_backend_shape: tools not a list", vault_manifest(vaultBackend__tools="a b"),
        "vaultBackend.tools")
refused("vault_backend_shape: bad profile value",
        vault_manifest(vaultBackend__profiles={"default": "admin"}), "ro or rw")
refused("vaultBackend is not an object", vault_manifest(vaultBackend="x"), 
        "vaultBackend must be an object")
refused("vaultBackend without profiles", vault_manifest(vaultBackend__profiles={}), 
        "vaultBackend.profiles")

# --- vault-plan ---------------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp) / "bitwarden"
    d.mkdir()
    (d / "addon.json").write_text(am.canonical(vault_manifest()))
    tail = "compose/hermes/plugins/bwbroker|bitwarden_request_access bitwarden_release_access"
    plan = am.vault_plan(Path(tmp), "default", {"BITWARDEN_ENABLED": "1"})
    check("vault_plan_lines", plan == [f"bwbroker|1|rw|{tail}"], str(plan))
    plan = am.vault_plan(Path(tmp), "api-server", {"BITWARDEN_ENABLED": "1"})
    check("vault plan leaves api-server without access", plan == [f"bwbroker|1||{tail}"], str(plan))
    plan = am.vault_plan(Path(tmp), "default", {})
    check("vault plan flag off", plan == [f"bwbroker|0|rw|{tail}"], str(plan))
    check("mcp-plan ignores a vault-only add-on", am.mcp_plan(Path(tmp), "default", {}) == [])
    (d / "addon.json").write_text(am.canonical(vault_manifest(vaultBackend__plugin="x|y")))
    check("vault plan skips a value with a pipe", am.vault_plan(Path(tmp), "default", {}) == [])
    (d / "addon.json").write_text("{broken")
    check("vault plan skips invalid manifests", am.vault_plan(Path(tmp), "default", {}) == [])
repo_plan = am.vault_plan(ROOT / "addons", "default", {"BITWARDEN_ENABLED": "1"})
check("vault plan for the repo's add-ons is the Bitwarden broker on default",
      repo_plan == [f"bwbroker|1|rw|{tail}"], str(repo_plan))
repo_plan = am.vault_plan(ROOT / "addons", "api-server", {})
check("the repo's Bitwarden add-on has no api-server access and is off without its flag",
      repo_plan == [f"bwbroker|0||{tail}"], str(repo_plan))

refused("a {ro, rw} service map is refused", variant(mcp__service={"rw": "server"}),
        "map was removed in 0.3.15")
refused("mcp.env.access is refused", variant(mcp__env={"access": "GPTR_ACCESS"}),
        "mcp.env.access was removed")
refused("an unknown env key", variant(mcp__env={"acess": "GPTR_ACCESS"}), "mcp.env")

# --- mcp-urls: every URL, whatever profiles say --------------------------------
urls = am.mcp_urls(ROOT / "addons", {})
check("mcp-urls lists LightRAG", "http://lightrag-mcp:8000/mcp" in urls, str(urls))
urls = am.mcp_urls(ROOT / "addons", {"LIGHTRAG_MCP_URL": "http://x:1/mcp"})
check("mcp-urls honours the env URL override",
      "http://x:1/mcp" in urls and "http://lightrag-mcp:8000/mcp" not in urls, str(urls))

# permissions.cron: true, false or "ro".
refused("cron ro on an add-on that reads", variant(permissions__cron="ro", permissions__reads=["mail"]),
        "permissions.cron false")
refused("cron ro with a string service", variant(permissions__cron="ro"), "cron ro needs an ro service")
refused("cron yes", variant(permissions__cron="yes"), "permissions.cron")

# --- mcp-plan ---------------------------------------------------------------
env = {"GPTR_MCP_ENABLED": "1"}
plan = am.mcp_plan(ROOT / "addons", "browser", env)
want = ("gptr|GPT Researcher|1|rw|http://gptr-mcp:8000/sse|900||sse|"
        "deep_research quick_search write_report get_research_sources get_research_context|"
        "deep_research quick_search write_report|http://gptr-mcp:8000/sse")
check("plan for browser with the flag on", want in plan, str(plan))
plan = am.mcp_plan(ROOT / "addons", "api-server", env)
check("plan leaves api-server without access", any(line.startswith("gptr|GPT Researcher|1||") for line in plan),
      str(plan))
plan = am.mcp_plan(ROOT / "addons", "default",
                   {"GPTR_MCP_ENABLED": "0", "GPTR_MCP_URL": "http://elsewhere:9/sse", "GPTR_MCP_TIMEOUT": "60"})
check("plan honours the env overrides and the flag off",
      any(line.startswith("gptr|GPT Researcher|0|rw|http://elsewhere:9/sse|60||") for line in plan), str(plan))

with tempfile.TemporaryDirectory() as tmp:
    bad = Path(tmp) / "broken"
    bad.mkdir()
    (bad / "addon.json").write_text("{not json")
    wrong_dir = Path(tmp) / "wrong"
    wrong_dir.mkdir()
    (wrong_dir / "addon.json").write_text(am.canonical(BASE))
    loose = Path(tmp) / "gptr"
    loose.mkdir()
    (loose / "addon.json").write_text(json.dumps(BASE))
    results = {p.parent.name: am.check_builtin_file(p, m, e) for p, m, e in am.load_dir(Path(tmp))}
    check("unparsable manifest is reported", any("cannot parse" in e for e in results["broken"]))
    check("directory must match the short id", any("short id" in e for e in results["wrong"]))
    check("non-canonical layout is refused", any("canonical" in e for e in results["gptr"]))
    rows = [l.split("|") for l in am.mcp_plan(Path(tmp), "default", env)]
    check("plan only drops for invalid manifests", len(rows) == 2 and all(r[2] == "0" and r[3] == "" for r in rows),
          str(rows))

# --- invalid manifests fail closed ----------------------------------------------
LR = json.loads((ROOT / "addons" / "lightrag" / "addon.json").read_text())
LR_URL = "http://lightrag-mcp:8000/mcp"
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "lightrag").mkdir()
    # Valid but not canonical: the whole manifest is refused.
    (Path(tmp) / "lightrag" / "addon.json").write_text(json.dumps(LR))
    for env, url in (({}, LR_URL), ({"LIGHTRAG_MCP_URL": "http://x:1/mcp"}, "http://x:1/mcp")):
        for flag in ("0", "1"):
            e = {**env, "LIGHTRAG_MCP_ENABLED": flag}
            plan = am.mcp_plan(Path(tmp), "api-server", e)
            row = plan[0].split("|") if len(plan) == 1 else []
            check(f"invalid manifest drops {url} on api-server (flag {flag})",
                  len(row) == 11 and row[2] == "0" and row[3] == "" and row[4] == url
                  and row[10] == url, str(plan))
    _plan = am.mcp_plan(Path(tmp), "default", {})
    check("invalid manifest drops LightRAG on default too",
          len(_plan) == 1 and _plan[0].split("|")[2:5] == ["0", "", LR_URL], str(_plan))
    check("mcp_urls lists an invalid manifest's URL", am.mcp_urls(Path(tmp), {}) == [LR_URL],
          str(am.mcp_urls(Path(tmp), {})))
    check("mcp_urls honours the override for an invalid manifest",
          am.mcp_urls(Path(tmp), {"LIGHTRAG_MCP_URL": "http://x:1/mcp"}) == ["http://x:1/mcp"])
    # Invalid for another reason (a stray field).
    (Path(tmp) / "lightrag" / "addon.json").write_text(am.canonical({**LR, "bogus": 1}))
    plan = am.mcp_plan(Path(tmp), "browser", {})
    check("a manifest with an unknown field drops the URL", len(plan) == 1 and plan[0].split("|")[4] == LR_URL,
          str(plan))
    # Nothing derivable: no line, no exception.
    for label, broken in (("no services", {"mcp": LR["mcp"]}),
                          ("mcp is a string", {"mcp": "x", "services": LR["services"]}),
                          ("service names nothing", {"mcp": {**LR["mcp"], "service": "nope"},
                                                     "services": LR["services"]}),
                          ("services is a list", {"mcp": LR["mcp"], "services": []}),
                          ("port is an object", {"mcp": LR["mcp"],
                                                 "services": {"mcp": {"compose": "a", "port": {}}}}),
                          ("mcp entries are junk", {"mcp": [1, None, "x"], "services": LR["services"]})):
        (Path(tmp) / "lightrag" / "addon.json").write_text(json.dumps(broken))
        try:
            got_plan = am.mcp_plan(Path(tmp), "api-server", {})
            got_urls = am.mcp_urls(Path(tmp), {})
        except Exception as exc:  # noqa: BLE001
            check(f"broken manifest ({label}) does not raise", False, repr(exc))
            continue
        check(f"broken manifest ({label}) yields no line", got_plan == [] and got_urls == [],
              f"{got_plan} {got_urls}")

# An invalid manifest's drop-only line must not undo a valid add-on's entry at
# the same URL, whichever directory sorts first.
for first, second in (("abad", "lightrag"), ("lightrag", "zbad")):
    with tempfile.TemporaryDirectory() as tmp:
        good = "lightrag"
        bad = first if first.endswith("bad") else second
        (Path(tmp) / good).mkdir()
        (Path(tmp) / good / "addon.json").write_text(am.canonical(LR))
        (Path(tmp) / bad).mkdir()
        (Path(tmp) / bad / "addon.json").write_text(json.dumps({**LR, "id": f"io.example.{bad}",
                                                              "mcp": {**LR["mcp"], "name": "bad-mcp"}}))  # not canonical
        plan = [l.split("|") for l in am.mcp_plan(Path(tmp), "api-server", {"LIGHTRAG_MCP_ENABLED": "1"})]
        errs = {p.parent.name: e for p, _m, e in am.checked_dir(Path(tmp))}
        check(f"shared URL, {first} before {second}: only the bad one is invalid",
              errs[good] == [] and errs[bad] != [], str(errs))
        check(f"shared URL, {first} before {second}: the valid line is kept",
              any(r[0] == LR["mcp"]["name"] and r[2] == "1" and r[4] == LR_URL for r in plan), str(plan))
        check(f"shared URL, {first} before {second}: no drop-only line for the shared URL",
              not any(r[0] == "bad-mcp" for r in plan), str(plan))
        check(f"shared URL, {first} before {second}: mcp_urls still lists it once",
              am.mcp_urls(Path(tmp), {}) == [LR_URL], str(am.mcp_urls(Path(tmp), {})))

# A valid line skipped for a | in a value registers nothing, so it does not
# protect the URL; a trailing slash does not hide a shared URL.
def shared_dir(tmp, good_mcp, bad_mcp):
    (Path(tmp) / "lightrag").mkdir()
    (Path(tmp) / "lightrag" / "addon.json").write_text(am.canonical({**LR, "mcp": {**LR["mcp"], **good_mcp}}))
    (Path(tmp) / "zbad").mkdir()  # not canonical, so invalid
    (Path(tmp) / "zbad" / "addon.json").write_text(json.dumps({**LR, "id": "io.example.zbad",
                                                              "mcp": {**LR["mcp"], "name": "bad-mcp", **bad_mcp}}))


on = {"LIGHTRAG_MCP_ENABLED": "1"}
with tempfile.TemporaryDirectory() as tmp:
    shared_dir(tmp, {"title": "A|B"}, {})
    errs = {p.parent.name: e for p, _m, e in am.checked_dir(Path(tmp))}
    plan = [l.split("|") for l in am.mcp_plan(Path(tmp), "api-server", on)]
    check("a valid line skipped for a pipe does not protect its URL",
          errs["lightrag"] == [] and [r[0] for r in plan] == ["bad-mcp"], f"{errs} {plan}")
with tempfile.TemporaryDirectory() as tmp:
    shared_dir(tmp, {}, {"path": "/mcp/"})
    plan = [l.split("|") for l in am.mcp_plan(Path(tmp), "api-server", on)]
    check("a trailing slash on the invalid add-on's URL does not hide the shared URL",
          [r[0] for r in plan] == ["lightrag"], str(plan))

# --- one MCP name per add-on -------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    for d in ("lightrag", "gptr"):
        (Path(tmp) / d).mkdir()
    (Path(tmp) / "lightrag" / "addon.json").write_text(am.canonical(LR))
    other = copy.deepcopy(BASE)
    (Path(tmp) / "gptr" / "addon.json").write_text(am.canonical(other))
    def dir_errs(d):
        return {p.parent.name: e for p, _m, e in am.checked_dir(d)}

    check("distinct mcp names pass the directory check", dir_errs(Path(tmp)) == {"lightrag": [], "gptr": []},
      str(dir_errs(Path(tmp))))
    other["mcp"]["name"] = "lightrag"
    (Path(tmp) / "gptr" / "addon.json").write_text(am.canonical(other))
    errs = dir_errs(Path(tmp))
    check("two add-ons with one mcp name are both refused",
          all(len(errs[k]) == 1 and "'lightrag'" in errs[k][0] and "gptr" in errs[k][0] for k in errs)
          and set(errs) == {"lightrag", "gptr"}, str(errs))
    check("mcp-plan treats a name clash like any directory conflict: off lines only",
          all(l.split("|")[2:4] == ["0", ""] for l in am.mcp_plan(Path(tmp), "api-server", {"LIGHTRAG_MCP_ENABLED": "1"})),
          str(am.mcp_plan(Path(tmp), "api-server", {"LIGHTRAG_MCP_ENABLED": "1"})))
    rc = subprocess.run([sys.executable, str(ROOT / "scripts" / "lib" / "addon_manifest.py"), "validate", tmp],
                        capture_output=True, text=True)
    check("validate CLI reports the duplicate", rc.returncode == 1 and "more than one add-on" in rc.stdout, rc.stdout)
check("the built-in add-ons have distinct mcp names",
      all(not any("more than one add-on" in e for e in errs) for _p, _m, errs in am.checked_dir(ROOT / "addons")))

# --- cron fence ---------------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "gptr").mkdir()
    shutil.copy(ROOT / "addons" / "gptr" / "addon.json", Path(tmp) / "gptr" / "addon.json")
    check("an add-on with cron true is not fenced", am.cron_fence(Path(tmp), env) == ([], []),
          str(am.cron_fence(Path(tmp), env)))


def fence_of(manifests: dict[str, str], environ) -> tuple[list[str], list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in manifests.items():
            (Path(tmp) / name).mkdir()
            (Path(tmp) / name / "addon.json").write_text(text)
        return am.cron_fence(Path(tmp), environ)


got = fence_of({"gptr": am.canonical(variant(permissions__cron=False))}, env)
check("cron false fences the server by name and URL", got == (["gptr"], ["http://gptr-mcp:8000/sse"]), str(got))
got = fence_of({"gptr": am.canonical(variant(permissions__cron=None))},
               {**env, "GPTR_MCP_URL": "http://elsewhere:9/sse"})
check("a missing cron field fences, at the overridden URL", got == (["gptr"], ["http://elsewhere:9/sse"]),
      str(got))
broken = variant(permissions__cron=True, permissions__reads=["mail"])
got = fence_of({"gptr": am.canonical(broken)}, env)
check("an invalid manifest is fenced by its MCP name", got[0] == ["gptr"], str(got))
got = fence_of({"gptr": json.dumps({"mcp": "nonsense"})}, env)
check("a manifest with no readable MCP name fences nothing", got == ([], []), str(got))

check("the repo's Bitwarden toolset is fenced from cron",
      am.cron_fence_toolsets(ROOT / "addons") == [("bwbroker", "bitwarden")],
      str(am.cron_fence_toolsets(ROOT / "addons")))


def toolsets_of(manifests: dict[str, str]) -> list[tuple[str, str]]:
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in manifests.items():
            (Path(tmp) / name).mkdir()
            (Path(tmp) / name / "addon.json").write_text(text)
        return am.cron_fence_toolsets(Path(tmp))


got = toolsets_of({"bitwarden": am.canonical(vault_manifest())})
check("a vaultBackend with cron false fences its toolset", got == [("bwbroker", "bitwarden")], str(got))
got = toolsets_of({"bitwarden": am.canonical(vault_manifest(permissions__reads=[], permissions__cron=True))})
check("a vaultBackend with cron true is not fenced", got == [], str(got))
got = toolsets_of({"bitwarden": am.canonical(vault_manifest(permissions__cron=True))})
check("an invalid vault manifest is fenced by its toolset", got == [("bwbroker", "bitwarden")], str(got))
got = toolsets_of({"gptr": am.canonical(variant(permissions__cron=False))})
check("an MCP-only add-on has no plugin toolset to fence", got == [], str(got))

# permissions.cronClientAllow: a client may mark an entry at the add-on's
# address cron_fence: allowed.
ALLOW = {"permissions__cron": False, "permissions__cronClientAllow": True}
check("cronClientAllow with cron false is accepted",
      am.validate(variant(**ALLOW)) == [], str(am.validate(variant(**ALLOW))))
refused("cronClientAllow not a bool",
        variant(**{**ALLOW, "permissions__cronClientAllow": "yes"}), "cronClientAllow")
refused("cronClientAllow with cron true", variant(**{**ALLOW, "permissions__cron": True}),
        "cronClientAllow")
refused("cronClientAllow with cron ro", variant(**{**ALLOW, "permissions__cron": "ro"}),
        "cronClientAllow")
refused("cronClientAllow on an add-on that sends", variant(**ALLOW, permissions__sends=True),
        "cronClientAllow")
for cls in ("mail", "messages", "credentials"):
    refused(f"cronClientAllow on an add-on that reads {cls}",
            variant(**ALLOW, permissions__reads=[cls]), "cronClientAllow")
check("cronClientAllow on an add-on that reads calendar is accepted",
      am.validate(variant(**ALLOW, permissions__reads=["calendar"])) == [],
      str(am.validate(variant(**ALLOW, permissions__reads=["calendar"]))))


def allow_of(manifests: dict[str, str], environ) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in manifests.items():
            (Path(tmp) / name).mkdir()
            (Path(tmp) / name / "addon.json").write_text(text)
        return am.cron_client_allow(Path(tmp), environ)


got = allow_of({"gptr": am.canonical(variant(**ALLOW))}, env)
check("cronClientAllow lists the add-on's URL", got == ["http://gptr-mcp:8000/sse"], str(got))
got = allow_of({"gptr": am.canonical(variant(permissions__cron=False))}, env)
check("without cronClientAllow no URL is listed", got == [], str(got))
got = allow_of({"gptr": am.canonical(variant(**ALLOW, permissions__sends=True))}, env)
check("an invalid manifest with cronClientAllow lists nothing", got == [], str(got))
got = am.cron_client_allow(ROOT / "addons", env)
check("only CalDAV lets clients allow entries in cron", got == ["http://caldav-mcp:8080/mcp"], str(got))

# --- gates and several MCP entries ---------------------------------------------
def two_entry(**changes):
    m = variant(**changes)
    m["gates"] = [{"flag": "GPTR_EXTRA_ENABLED", "profile": "research-extra", "seed": False}]
    first = copy.deepcopy(m["mcp"])
    second = {**copy.deepcopy(m["mcp"]), "name": "gptr-extra", "title": "Extra",
              "when": {"gate": "GPTR_EXTRA_ENABLED"}}
    second.pop("env", None)
    second["service"] = "extra"
    m["services"]["extra"] = {"compose": "gptr-extra", "port": 8001}
    m["mcp"] = [first, second]
    return m


check("a two-entry manifest is valid", am.validate(two_entry()) == [],
      str(am.validate(two_entry())))
two_bad_gate = two_entry()
two_bad_gate["mcp"][1]["when"] = {"gate": "NOPE_ENABLED"}
refused("when names an unknown gate", two_bad_gate, "when.gate")
two_dup = two_entry()
two_dup["mcp"][1]["name"] = "gptr"
refused("two entries share a name and a profile", two_dup, "mcp entries named 'gptr' share a profile")
two_split = two_entry()
two_split["mcp"][1]["name"] = "gptr"
two_split["mcp"][0]["profiles"] = {"default": "rw", "browser": "rw"}
two_split["mcp"][1]["profiles"] = {"api-server": "ro"}
check("two entries may share a name on disjoint profiles", am.validate(two_split) == [],
      str(am.validate(two_split)))
two_shared = two_entry()
two_shared["mcp"][1]["service"] = "server"
refused("two entries share a service", two_shared, "mcp entries 0 and 1 share service 'server'")
two_shared["mcp"][1]["service"] = {"ro": "extra", "rw": "server"}
refused("a service map overlapping another entry's service", two_shared, 
        "mcp entries 0 and 1 share service 'server'")
two_api = two_entry(permissions__reads=["messages"], permissions__cron=False)
for entry in two_api["mcp"]:
    entry["profiles"] = {"default": "ro"}
two_api["mcp"][1]["profiles"] = {"default": "ro", "api-server": "ro"}
refused("api-server on any entry of a reads add-on", two_api, "api-server")
two_gate_shape = two_entry()
two_gate_shape["gates"] = [{"flag": "lower", "profile": "x", "seed": "no"}]
refused("a gate needs an env var name", two_gate_shape, "gates[0].flag")
refused("a gate needs a boolean seed", two_gate_shape, "gates[0].seed")
# sync-profiles.sh reads gates line by line with awk, so key order is part of the format.
two_order = two_entry()
two_order["gates"] = [{"seed": False, "flag": "GPTR_EXTRA_ENABLED", "profile": "research-extra"}]
refused("gate keys must be flag, profile, seed in that order", two_order, "gates keys")
two_empty = two_entry()
two_empty["mcp"] = []
refused("an empty mcp list", two_empty, "mcp")
two_svc = two_entry()
two_svc["services"]["server"]["when"] = {"gate": "NOPE_ENABLED"}
refused("a service when names an unknown gate", two_svc, "services.server.when.gate")
two_svc["services"]["server"]["when"] = {"gate": "GPTR_EXTRA_ENABLED"}
check("a service may carry a known when", am.validate(two_svc) == [],
      str(am.validate(two_svc)))
two_ro = two_entry(permissions__cron="ro")
refused("cron ro is checked on every entry", two_ro, "cron ro needs an ro service")

with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "gptr").mkdir()
    (Path(tmp) / "gptr" / "addon.json").write_text(am.canonical(two_entry()))
    plan = am.mcp_plan(Path(tmp), "default", {"GPTR_MCP_ENABLED": "0", "GPTR_EXTRA_ENABLED": "1"})
    first, second = (p.split("|") for p in plan) if len(plan) == 2 else ([], [])
    check("mcp-plan prints one line per entry", len(plan) == 2, str(plan))
    check("the first entry follows builtin.flag", first[:3] == ["gptr", "GPT Researcher", "0"], str(plan))
    check("the second entry follows its gate and title", second[:3] == ["gptr-extra", "Extra", "1"], str(plan))
    check("each line keeps the 11 fields", len(first) == 11 and len(second) == 11, str(plan))
    plan = am.mcp_plan(Path(tmp), "default", {"GPTR_MCP_ENABLED": "1"})
    check("a gate that is unset is off", [p.split("|")[2] for p in plan] == ["1", "0"], str(plan))

for prof in ("default", "api-server", "browser"):
    fixture = (ROOT / "scripts" / "fixtures" / f"addon-mcp-plan-{prof}.txt").read_text().splitlines()
    check(f"mcp-plan over addons/ for {prof} matches the fixture",
          am.mcp_plan(ROOT / "addons", prof, {}) == fixture, str(am.mcp_plan(ROOT / "addons", prof, {})))

# --- mcp.auth was removed ------------------------------------------------------
VK = json.loads((ROOT / "addons" / "vikunja" / "addon.json").read_text())

check("vikunja manifest is valid", am.validate(VK) == [], str(am.validate(VK)))
refused("mcp.auth is refused", {**copy.deepcopy(VK), "mcp": {**VK["mcp"], "auth": {
    "header": "Authorization", "scheme": "Bearer", "env": {"ro": "A_RO", "rw": "A_RW"}}}},
        "mcp.auth was removed in 0.3.21; use mcp.instances.auth")
check("mcp-plan lists no todos line: Vikunja is instance-only",
      not any(p.startswith("todos") for p in am.mcp_plan(ROOT / "addons", "default", {})))

# projects_create is pinned on the read-write levels. The read-only token
# doesn't list it, so api-server's pins stay as they were.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "addons" / "vikunja").mkdir(parents=True)
    (root / "addons" / "vikunja" / "addon.json").write_text(am.canonical(VK))
    store = root / "data" / "vikunja"
    (store / "instances").mkdir(parents=True)
    (store / "secrets").mkdir()
    (store / "instances" / "main.json").write_text(
        '{"url": "http://vikunja:3456", "access": "write", "local": true}\n')
    (store / "secrets" / "main.token_ro").write_text("secret-ro")
    (store / "secrets" / "main.token_rw").write_text("secret-rw")
    on = {"VIKUNJA_MCP_ENABLED": "1", "VIKUNJA_LOCAL_ENABLED": "1"}
    for prof, want in (("default", True), ("browser", True), ("api-server", False)):
        lines = am.instances_plan(root / "addons", root / "data", prof, on)
        row = next(l for l in lines if l.startswith("todos-main|")).split("|")
        check(f"vikunja pins projects_create on {prof}: {want}",
              ("projects_create" in row[8].split()) == want, str(row))
        check(f"vikunja todos-main on {prof} reads its token from the store",
              row[3] == "http://vikunja:3456/api/v2/mcp" and row[4] == "TODOS_MAIN_KEY"
              and row[5].endswith(f"main.token_{'ro' if prof == 'api-server' else 'rw'}"), str(row))
        check(f"vikunja plan on {prof} never prints a token", not any("secret-" in l for l in lines), str(lines))
    gate_off = am.instances_plan(root / "addons", root / "data", "default",
                                 {"VIKUNJA_MCP_ENABLED": "1", "VIKUNJA_LOCAL_ENABLED": "0"})
    row = next(l for l in gate_off if l.startswith("todos-main|")).split("|")
    check("vikunja main is off while VIKUNJA_LOCAL_ENABLED is off", row[2] == "0", str(row))


# --- mcp.keywords ---------------------------------------------------------------
def vk_keywords(value):
    m = copy.deepcopy(VK)
    m["mcp"]["keywords"] = value
    return m


check("keywords on an instance entry are accepted",
      am.validate(vk_keywords({"*": ["vikunja"]})) == [], str(am.validate(vk_keywords({"*": ["vikunja"]}))))


refused("keywords must be an object", vk_keywords(["vikunja"]), "mcp.keywords must map")
refused("keywords may not be empty", vk_keywords({}), "mcp.keywords must map")
refused("a keywords glob must match a tool", vk_keywords({"boards_*": ["list"]}), "matches none of mcp.tools")
refused("a keywords glob holds tool-name characters", vk_keywords({"projects create": ["x"]}), "tool-name characters")
refused("keywords are lowercase words", vk_keywords({"*": ["Vikunja"]}), "lowercase words")
refused("keywords list at least one word", vk_keywords({"*": []}), "lowercase words")
check("mcp-keywords prints Vikunja's keywords for an instance's server name",
      am.mcp_keywords(ROOT / "addons", "todos-main") == VK["mcp"]["keywords"],
      str(am.mcp_keywords(ROOT / "addons", "todos-main")))
check("mcp-keywords gives None for the bare prefix, a bad slug and another prefix",
      all(am.mcp_keywords(ROOT / "addons", n) is None for n in ("todos", "todos-", "todos-Bad_Slug", "todo-main")))
check("mcp-keywords gives None for a server without keywords", am.mcp_keywords(ROOT / "addons", "sql") is None)

# web: the page a person opens (Boundary CR 0032 R3).
check("web naming a service with a port is accepted",
      am.validate(variant(web={"service": "server", "path": "/login-local"})) == [],
      str(am.validate(variant(web={"service": "server", "path": "/login-local"}))))
refused("web.service must be one of services", variant(web={"service": "nope", "path": "/"}), "web.service")
refused("web.service needs a port",
        variant(services={"server": {"compose": "gptr-mcp"}}, web={"service": "server", "path": "/"}),
        "web.service")
for bad in ("login", "/a?b=1", "/a b", "", 5):
    refused(f"web.path {bad!r} is refused", variant(web={"service": "server", "path": bad}), "web.path")
refused("web takes no unknown fields", variant(web={"service": "server", "path": "/", "port": 1}),
        "web has unknown fields")
refused("web must be an object", variant(web="/"), "web must be")

# data.schemas: shared-Postgres schemas remove --delete-data drops (CR 0032 R4).
PG = dict(uses=["postgres"], permissions__exposesToAgent=True)
check("data.schemas with uses postgres is accepted",
      am.validate(variant(data={"schemas": ["todo_x"]}, **PG), repo=None) == [],
      str(am.validate(variant(data={"schemas": ["todo_x"]}, **PG), repo=None)))
refused("data.schemas needs uses postgres", variant(data={"schemas": ["todo_x"]}), "uses must include postgres")
for bad in (["agent"], ["public"], ["information_schema"], ["pg_x"], ["Bad"], ["a-b"], ["x" * 59], [], ["a", "a"], "a"):
    refused(f"data.schemas {bad!r} is refused", variant(data={"schemas": bad}, **PG), "data.schemas")
check("data_schemas reads data.schemas",
      am.data_schemas(variant(data={"schemas": ["todo_x"]})) == ["todo_x"] and am.data_schemas(BASE) == [])
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    for sid in ("one", "two"):
        m = variant(id=f"io.example.{sid}", data={"schemas": ["shared_x"]}, **PG)
        (d / sid).mkdir()
        (d / sid / "addon.json").write_text(am.canonical(m))
    conflicts = am.dir_conflicts(am.load_dir(d))
    check("two add-ons may not declare the same schema",
          all(any("data.schemas 'shared_x'" in e for e in conflicts.get(d / sid / "addon.json", []))
              for sid in ("one", "two")), str(conflicts))

# --- hooks.prepare ------------------------------------------------------------
check("prepare is a hook name", "prepare" in am.HOOK_NAMES)
refused("prepare must be a script",
        {**copy.deepcopy(VK), "commands": {"x": {"service": "proxy", "instance": False, "argv": ["true"]}},
         "hooks": {"prepare": {"command": "x"}}}, "hooks.prepare must be a script")
check("vikunja's prepare hook is todo.sh prepare", am.hook(VK, "prepare") == {"script": ["scripts/todo.sh", "prepare"]})

got = fence_of({"gptr": am.canonical(two_entry(permissions__cron=False))}, env)
check("cron false fences every entry", got[0] == ["gptr", "gptr-extra"], str(got))

# --- mcp.instances ------------------------------------------------------------
INST_MCP = {
    "instances": {
        "name": "crm-{slug}",
        "url": "{setting:url}/mcp",
        "access": "{setting:access}",
        "auth": {"header": "Authorization", "scheme": "Bearer",
                 "secret": {"ro": "key_ro", "rw": "key_rw"}},
        "gate": {"setting": "local", "flag": "TWENTY_LOCAL_ENABLED"},
    },
    "transport": "http", "timeout": 120,
    "tools": ["search_things", "create_thing"], "pin": ["search_things"],
    "writeTools": ["create_thing"],
    "profiles": {"default": "rw", "browser": "ro"},
}
INST_SETTINGS = {
    "url": {"type": "url"},
    "access": {"type": "choice", "options": ["read", "write"], "default": "read"},
    "key_ro": {"type": "secret", "optional": True},
    "key_rw": {"type": "secret", "optional": True},
    "local": {"type": "bool", "default": False},
}


def inst_manifest(mcp_changes=None, instances_settings=None, **top):
    m = variant()
    m["gates"] = [{"flag": "TWENTY_LOCAL_ENABLED", "profile": "crm", "seed": False}]
    m["instances"] = {"name": "workspace", "settings": copy.deepcopy(instances_settings or INST_SETTINGS)}
    mcp = copy.deepcopy(INST_MCP)
    for dotted, value in (mcp_changes or {}).items():
        node = mcp
        keys = dotted.split("__")
        for k in keys[:-1]:
            node = node[k]
        if value is None:
            node.pop(keys[-1], None)
        else:
            node[keys[-1]] = value
    m["mcp"] = mcp
    for k, v in top.items():
        if v is None:
            m.pop(k, None)
        else:
            m[k] = v
    return m


check("mcp.instances manifest is valid as built-in", am.validate(inst_manifest()) == [],
      str(am.validate(inst_manifest())))
check("mcp.instances takes env and no service, path or name",
      am.validate(inst_manifest({"env": {"timeout": "TWENTY_MCP_TIMEOUT"}})) == [],
      str(am.validate(inst_manifest({"env": {"timeout": "TWENTY_MCP_TIMEOUT"}}))))
check("mcp.instances may gate on builtin.flag",
      am.validate(inst_manifest({"instances__gate__flag": "GPTR_MCP_ENABLED"})) == [])
check("mcp.instances gate is optional",
      am.validate(inst_manifest({"instances__gate": None})) == [])
refused("mcp.instances name without {slug}", inst_manifest({"instances__name": "crm"}),
        "mcp.instances.name")
refused("mcp.instances name needs a lowercase prefix", inst_manifest({"instances__name": "{slug}"}),
        "mcp.instances.name")
refused("mcp.instances name with a bad character", inst_manifest({"instances__name": "CRM-{slug}"}),
        "mcp.instances.name")
refused("mcp.instances name with {slug} twice", inst_manifest({"instances__name": "a-{slug}-{slug}"}),
        "mcp.instances.name")
refused("mcp.instances prefix collides with a core name", inst_manifest({"instances__name": "searxng-{slug}"}),
        "collides")
# The bootstrap drops every entry under an instance prefix that has no
# instance, so a prefix that overlaps a core name in either direction would
# drop core entries (searxng).
for bad_name in ("s{slug}", "searx{slug}"):
    refused(f"mcp.instances prefix overlapping a core name or prefix ({bad_name})",
            inst_manifest({"instances__name": bad_name}), "collides with a server core registers")
check("mcp.instances prefix crm- is accepted", am.validate(inst_manifest()) == [])
check("mcp.instances prefix searx- is accepted (no core name starts with it)",
      am.validate(inst_manifest({"instances__name": "searx-{slug}"})) == [])
refused("mcp.instances url naming an unknown setting",
        inst_manifest({"instances__url": "{setting:host}/mcp"}), "mcp.instances.url")
refused("mcp.instances url without a setting",
        inst_manifest({"instances__url": "http://example.com/mcp"}), "mcp.instances.url")
refused("mcp.instances url naming a bool setting",
        inst_manifest({"instances__url": "{setting:local}/mcp"}), "mcp.instances.url")
refused("mcp.instances access that is not a setting reference",
        inst_manifest({"instances__access": "read"}), "mcp.instances.access")
refused("mcp.instances access naming an unknown setting",
        inst_manifest({"instances__access": "{setting:level}"}), "mcp.instances.access")
refused("mcp.instances access naming a non-choice setting",
        inst_manifest({"instances__access": "{setting:url}"}), "mcp.instances.access")
refused("mcp.instances access with an option outside read and write",
        inst_manifest(instances_settings={**INST_SETTINGS, "access": {
            "type": "choice", "options": ["read", "write", "ask"], "default": "read"}}),
        "mcp.instances.access")
check("mcp.instances access may offer read only",
      am.validate(inst_manifest(instances_settings={**INST_SETTINGS, "access": {
          "type": "choice", "options": ["read"], "default": "read"}})) == [])
for bad_opts in ([["x"]], [{}], "read", None):
    refused(f"mcp.instances access with options {bad_opts!r} is an error, not a crash",
            inst_manifest(instances_settings={**INST_SETTINGS, "access": {
                "type": "choice", "options": bad_opts, "default": "read"}}),
            "mcp.instances.access")
cron_ro = inst_manifest(permissions={**BASE["permissions"], "cron": "ro"})
check("cron ro is accepted with mcp.instances whose auth.secret has ro",
      am.validate(cron_ro) == [], str(am.validate(cron_ro)))
cron_ro_no_key = inst_manifest({"instances__auth__secret": {"rw": "key_rw"}},
                               permissions={**BASE["permissions"], "cron": "ro"})
refused("cron ro is refused when mcp.instances auth.secret has no ro", cron_ro_no_key, 
        'permissions.cron "ro"')
refused("mcp.instances auth.secret.ro naming an unknown setting",
        inst_manifest({"instances__auth__secret__ro": "nope"}), "mcp.instances.auth.secret.ro")
refused("mcp.instances auth.secret.rw naming a non-secret setting",
        inst_manifest({"instances__auth__secret__rw": "url"}), "mcp.instances.auth.secret.rw")
refused("mcp.instances auth.secret needs both levels",
        inst_manifest({"instances__auth__secret": {"ro": "key_ro"}}), "mcp.instances.auth.secret")
refused("mcp.instances auth.secret with an extra level",
        inst_manifest({"instances__auth__secret__admin": "key_rw"}), "mcp.instances.auth.secret")
refused("mcp.instances auth.header must be a header name",
        inst_manifest({"instances__auth__header": "Bad Header"}), "mcp.instances.auth.header")
refused("mcp.instances auth unknown key",
        inst_manifest({"instances__auth__extra": "x"}), "mcp.instances.auth")
check("mcp.instances auth is optional", am.validate(inst_manifest({"instances__auth": None})) == [],
      str(am.validate(inst_manifest({"instances__auth": None}))))
check("mcp.instances access is optional", am.validate(inst_manifest({"instances__access": None})) == [],
      str(am.validate(inst_manifest({"instances__access": None}))))
check("mcp.instances url may use {access} and {slug}",
      am.validate(inst_manifest({"instances__url": "http://x-{access}:1/{slug}/mcp"})) == [],
      str(am.validate(inst_manifest({"instances__url": "http://x-{access}:1/{slug}/mcp"}))))
refused("mcp.instances url with an unknown placeholder",
        inst_manifest({"instances__url": "http://x-{level}:1/{slug}/mcp"}), "mcp.instances.url")
refused("mcp.instances url with only {access} gives every instance one URL",
        inst_manifest({"instances__url": "http://x-{access}:1/mcp"}), "mcp.instances.url")
refused("an instance schema may not declare bind",
        inst_manifest(instances_settings={**INST_SETTINGS, "bind": {"type": "string"}}), "reserved")
refused("mcp.instances gate.setting naming a non-bool setting",
        inst_manifest({"instances__gate__setting": "url"}), "mcp.instances.gate.setting")
refused("mcp.instances gate.setting naming an unknown setting",
        inst_manifest({"instances__gate__setting": "nope"}), "mcp.instances.gate.setting")
refused("mcp.instances gate.flag that is neither builtin.flag nor a gate",
        inst_manifest({"instances__gate__flag": "OTHER_ENABLED"}), "mcp.instances.gate.flag")
refused("mcp.instances gate unknown key",
        inst_manifest({"instances__gate__extra": 1}), "mcp.instances.gate")
refused("mcp.instances unknown key", inst_manifest({"instances__colour": "red"}),
        "mcp.instances has unknown fields")
refused("mcp.instances without a top-level instances block", inst_manifest(instances=None),
        "needs a top-level instances block")
refused("mcp.instances alongside mcp.service",
        inst_manifest({"service": "server"}), "mcp.instances")
refused("mcp.instances alongside mcp.path", inst_manifest({"path": "/mcp"}), "mcp.instances")
refused("mcp.instances alongside mcp.name", inst_manifest({"name": "twenty"}), "mcp.instances")
refused("mcp.instances needs transport", inst_manifest({"transport": None}), "mcp.transport")
refused("mcp.instances needs tools", inst_manifest({"tools": None}), "mcp.tools")
refused("mcp.instances needs profiles", inst_manifest({"profiles": None}), "mcp.profiles")
refused("mcp.instances pin outside tools", inst_manifest({"pin": ["nope"]}), "mcp.pin")
refused("mcp.instances not an object", inst_manifest({"instances": "crm-{slug}"}),
        "mcp.instances must be an object")

# --- *, services, pin default and instances.check (add-on framework) ----------
STAR = {"tools": ["search_things", "*"], "writeTools": ["*"], "pin": ["search_things"]}


def star(**changes):
    return inst_manifest({**STAR, **changes})


check("* in tools and writeTools of an instances entry is valid",
      am.validate(star()) == [], str(am.validate(star())))
refused("* in tools only", star(writeTools=["create_thing"], tools=["search_things", "create_thing", "*"]),
        "needs * in writeTools too")
refused("* on an entry without instances",
        variant(mcp__tools=BASE["mcp"]["tools"] + ["*"], mcp__writeTools=["*"]), "mcp.tools")
refused("a partial glob such as script__* in tools",
        star(tools=["search_things", "script__*"], writeTools=["script__*"]), "mcp.tools")
refused("* alone", star(tools=["*"], pin=[]), "at least one tool that is not in writeTools")
refused("* with only write tools", star(tools=["create_thing", "*"], writeTools=["create_thing", "*"], pin=[]),
        "at least one tool that is not in writeTools")
refused("an instance with only write tools", star(tools=["create_thing"], writeTools=["create_thing"], pin=[]),
        "at least one tool that is not in writeTools")
refused("only write tools with an ro profile",
        variant(mcp__writeTools=BASE["mcp"]["tools"], mcp__profiles={"default": "rw", "api-server": "ro"}),
        "at least one tool that is not in writeTools")
check("only write tools are fine when every profile is rw",
      am.validate(variant(mcp__writeTools=BASE["mcp"]["tools"], mcp__profiles={"default": "rw"})) == [])
refused("* in pin", star(pin=["*"]), "mcp.pin may not hold *")
check("pins: * is left out of the default", am.pins({"tools": ["a", "*"]}) == ["a"])
check("pins: an explicit pin wins", am.pins({"tools": ["a", "b"], "pin": ["b"]}) == ["b"])
check("pins: an empty pin pins nothing", am.pins({"tools": ["a"], "pin": []}) == [])
read_level = am.without_write_tools(STAR, STAR["tools"])
check("a read level never gets *", read_level == ["search_things"], str(read_level))


def no_services(**kwargs):
    m = inst_manifest(**kwargs)
    m.pop("services")
    return m


check("no services: every mcp entry has instances whose url starts with a setting",
      am.validate(no_services()) == [], str(am.validate(no_services())))
cd_no_svc = json.loads((ROOT / "addons" / "caldav" / "addon.json").read_text())
cd_no_svc.pop("services")
refused("no services with a url on a compose service", cd_no_svc, "missing required field 'services'")
refused("no services and no mcp", {k: v for k, v in BASE.items() if k not in ("services", "mcp")},
        "missing required field 'services'")
two = no_services()
two["mcp"] = [two["mcp"], copy.deepcopy(BASE["mcp"])]
refused("no services with a second entry that needs one", two, "missing required field 'services'")

filled = am.permissions({"permissions": {"reads": []}})
check("permissions: cron and sends left out are False",
      filled == {"reads": [], "cron": False, "sends": False}, str(filled))
given = am.permissions({"permissions": {"cron": "ro", "sends": True}})
check("permissions: given values are kept", given == {"cron": "ro", "sends": True}, str(given))


def checked(value, **changes):
    m = inst_manifest(**changes)
    m["instances"]["check"] = value
    return m


for label, value in (("tool", {"tool": "search_things"}),
                     ("tool with arguments", {"tool": "search_things", "arguments": {"limit": 1}})):
    check(f"instances.check {label} is valid", am.validate(checked(value)) == [],
          str(am.validate(checked(value))))
refused("check.tool not in tools", checked({"tool": "nope"}), "instances.check.tool")
refused("check.tool in writeTools", checked({"tool": "create_thing"}), "instances.check.tool")
refused("check.arguments not an object", checked({"tool": "search_things", "arguments": []}),
        "instances.check.arguments")
for label, value in (("empty", {}), ("a string", "search_things"),
                     ("tool and script", {"tool": "search_things", "script": "check.py"}),
                     ("an unknown key", {"tool": "search_things", "extra": 1})):
    refused(f"instances.check {label}", checked(value), "instances.check must be")
refused("check.script other than check.py", checked({"script": "other.py"}), "instances.check.script")
refused("check.script whose file is missing", checked({"script": "check.py"}), "does not exist")
scripted = checked({"script": "check.py"})
scripted.pop("data", None)
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "addons" / "gptr").mkdir(parents=True)
    (Path(tmp) / "addons" / "gptr" / "check.py").write_text("")
    errs = am.validate(scripted, repo=Path(tmp))
    check("check.script with addons/<id>/check.py is valid", errs == [], str(errs))
hooked = checked({"tool": "search_things"})
hooked["instances"]["connect"] = {"script": ["scripts/crm.sh", "connect"]}
hooked["instances"]["disconnect"] = {"script": ["scripts/crm.sh", "disconnect"]}
refused("check beside connect", hooked, "the hook replaces the check")
no_entry = variant(instances={"name": "workspace", "settings": {"url": {"type": "url"}},
                              "check": {"tool": "search_things"}})
refused("check with no mcp.instances entry", no_entry, "needs an mcp entry with instances")
for name in ("no_mcp", "check_failed"):
    check(f"{name} is a shared error name", name in am.SHARED_ERRORS)

# Add-ons with mcp.instances have no name or URL of their own yet, so the
# plan and the cron fence skip them without failing.
with tempfile.TemporaryDirectory() as tmp:
    for sid, manifest in (("gptr", BASE), ("twentyish", None)):
        (Path(tmp) / sid).mkdir()
    (Path(tmp) / "gptr" / "addon.json").write_text(am.canonical(BASE))
    im = inst_manifest()
    im["id"] = "io.example.twentyish"
    im["permissions"]["cron"] = False
    (Path(tmp) / "twentyish" / "addon.json").write_text(am.canonical(im))
    check("the instances manifest passes check_builtin_file",
          am.check_builtin_file(Path(tmp) / "twentyish" / "addon.json", im, None) == [],
          str(am.check_builtin_file(Path(tmp) / "twentyish" / "addon.json", im, None)))
    plan = am.mcp_plan(Path(tmp), "default", {"GPTR_MCP_ENABLED": "1", "GPTR_EXTRA_ENABLED": "1"})
    check("mcp-plan emits a line for gptr only", len(plan) == 1 and plan[0].startswith("gptr|"), str(plan))
    got = am.cron_fence(Path(tmp), {})
    check("cron fence tolerates an instances manifest with cron false", got == ([], []), str(got))

# --- instances-plan (Twenty's real manifest, a synthetic store) ---------------
# Fields: name|title|on|url|keyenv|keyfile|timeout|connect|pins|reason|header|scheme|tools.
# A line whose name ends in * describes the add-on: on is its flag, pins the bare
# pin names, reason the flag's name.
TW = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
TW_PINS = ("get_tool_catalog learn_tools execute_tool get_workspace_schema list_object_metadata_names "
           "list_skills load_skills search_help_center")
FAKE_KEYS = {"main.key_ro": "ro-fake-main", "main.key_rw": "rw-fake-main",
             "remote.key_rw": "rw-fake-remote", "lookup.key_ro": "ro-fake-lookup",
             "lookup.key_rw": "rw-fake-lookup", "rdonly.key_rw": "rw-fake-rdonly",
             "odd.key_ro": "ro-fake-odd", "odd.key_rw": "rw-fake-odd",
             "badkey.key_rw": "rw-fake\nline", "withmcp.key_rw": "rw-fake-withmcp",
             "creds.key_rw": "rw-fake-creds"}


def tw_store(tmp: Path, instances: dict) -> Path:
    """data dir with addons-data/twenty/{instances,secrets}; returns the data dir."""
    data = tmp / "addon-data"
    (data / "twenty" / "instances").mkdir(parents=True)
    (data / "twenty" / "secrets").mkdir()
    for slug, values in instances.items():
        (data / "twenty" / "instances" / f"{slug}.json").write_text(json.dumps(values))
    for name, value in FAKE_KEYS.items():
        if name.split(".")[0] in instances:
            (data / "twenty" / "secrets" / name).write_text(value)
    return data


def plan_rows(data: Path, profile: str, environ: dict) -> dict[str, list[str]]:
    lines = am.instances_plan(ROOT / "addons", data, profile, environ)
    rows = {}
    for line in lines:
        fields = line.split("|")
        check(f"instances-plan line has 15 fields ({fields[0]})", len(fields) == 15, line)
        if fields[0].startswith("crm-"):
            rows[fields[0]] = fields
    return rows


TW_ON = {"TWENTY_MCP_ENABLED": "1", "TWENTY_LOCAL_ENABLED": "1"}
CD_READ = ["caldav_list_calendars", "caldav_get_events", "caldav_get_today_events",
           "caldav_get_week_events", "caldav_get_event_by_uid", "caldav_search_events",
           "caldav_get_freebusy", "caldav_list_attendees"]
CD_WRITE = ["caldav_create_event", "caldav_update_event", "caldav_delete_event",
            "caldav_move_event", "caldav_add_attendee", "caldav_remove_attendee"]
CD_TOOLS = CD_READ + CD_WRITE
with tempfile.TemporaryDirectory() as tmp:
    data = tw_store(Path(tmp), {
        "main": {"url": "http://twenty-server:3000", "access": "write", "local": True},
        "remote": {"url": "https://crm.example.com/", "access": "write", "local": False},
        "lookup": {"url": "https://lookup.example.com", "access": "read"},
        "rdonly": {"url": "https://rdonly.example.com", "access": "read"},
        "odd": {"url": "https://odd.example.com", "access": "admin"},
        "ftp": {"url": "ftp://crm.example.com", "access": "write"},
        "badkey": {"url": "https://badkey.example.com", "access": "write"},
        "Bad_Slug": {"url": "https://bad.example.com", "access": "write"},
        "withmcp": {"url": "https://crm.example.com/mcp/", "access": "write"},
        "creds": {"url": "https://user:pw@crm.example.com", "access": "write"},
    })
    (data / "twenty" / "instances" / ".hidden.json").write_text("{}")
    (data / "twenty" / "instances" / "sample.json.example").write_text("{}")
    out = "\n".join(am.instances_plan(ROOT / "addons", data, "default", TW_ON))
    check("instances-plan never prints a key value", "fake" not in out, out)

    rows = plan_rows(data, "default", TW_ON)
    check("the add-on line names the prefix, flag and bare pins",
          rows.get("crm-*", [])[:3] == ["crm-*", "Twenty CRM", "1"]
          and rows["crm-*"][8] == TW_PINS and rows["crm-*"][9] == "TWENTY_MCP_ENABLED", str(rows.get("crm-*")))
    m = rows.get("crm-main", [])
    check("default: crm-main is on at twenty-server/mcp with CRM_MAIN_KEY and key_rw",
          m[2:6] == ["1", "http://twenty-server:3000/mcp?mode=meta", "CRM_MAIN_KEY",
                     str(data / "twenty" / "secrets" / "main.key_rw")], str(m))
    check("crm-main carries timeouts, the seven pins and the Bearer header",
          m[6:8] == ["60", ""] and m[8] == TW_PINS and m[9] == "" and m[10:12] == ["Authorization", "Bearer"]
          and m[12] == " ".join(TW["mcp"]["tools"]), str(m))
    check("a trailing slash on the url is dropped",
          rows.get("crm-remote", [""] * 4)[3] == "https://crm.example.com/mcp?mode=meta", str(rows.get("crm-remote")))
    check("access read gives default the ro key",
          rows.get("crm-lookup", [""] * 6)[5].endswith("lookup.key_ro"), str(rows.get("crm-lookup")))
    r = rows.get("crm-rdonly", [])
    check("access read with no key_ro: off, reason names key_ro",
          r[2:3] == ["0"] and r[5] == "" and r[9].startswith("key ") and "key_ro" in r[9], str(r))
    o = rows.get("crm-odd", [])
    check("unknown access: off with an access reason that holds no value",
          o[2:3] == ["0"] and o[9].startswith("access ") and "admin" not in o[9], str(o))
    f = rows.get("crm-ftp", [])
    check("a non-http url is off", f[2:3] == ["0"] and f[9].startswith("url "), str(f))
    w = rows.get("crm-withmcp", [])
    check("a stored url already ending in /mcp is not doubled",
          w[2:4] == ["1", "https://crm.example.com/mcp?mode=meta"], str(w))
    url_schema = {"url": {"type": "url"}}
    for stored, want in (("https://x.example.com", "https://x.example.com/mcp?mode=meta"),
                         ("https://x.example.com/mcp/", "https://x.example.com/mcp?mode=meta"),
                         ("https://x.example.com/mcp?mode=meta", "https://x.example.com/mcp?mode=meta"),
                         ("https://x.example.com/base/mcp", "https://x.example.com/base/mcp?mode=meta")):
        got = am.fill_url("{setting:url}/mcp?mode=meta", {"url": stored}, url_schema)
        check(f"fill_url keeps one /mcp and the query for {stored}", got == want, got)
    c = rows.get("crm-creds", [])
    check("a url with a user name or password is off, and the reason holds no URL",
          c[2:4] == ["0", ""] and c[9].startswith("url ") and "example" not in c[9] and "pw" not in c[9], str(c))
    check("instances-plan never prints a url's password", "pw@" not in out, out)
    b = rows.get("crm-badkey", [])
    check("a key holding a line break is off", b[2:3] == ["0"] and b[9].startswith("key "), str(b))
    check("bad slugs and hidden files get no line",
          not any(k in rows for k in ("crm-Bad_Slug", "crm-.hidden", "crm-sample")), str(sorted(rows)))

    rows = plan_rows(data, "api-server", TW_ON)
    check("api-server: crm-main uses key_ro",
          rows.get("crm-main", [""] * 6)[2] == "1" and rows["crm-main"][5].endswith("main.key_ro"),
          str(rows.get("crm-main")))
    r = rows.get("crm-remote", [])
    check("api-server: remote without key_ro is off, reason key", r[2:3] == ["0"] and r[9].startswith("key "), str(r))
    check("api-server: access read keeps key_ro",
          rows.get("crm-lookup", [""] * 6)[5].endswith("lookup.key_ro"), str(rows.get("crm-lookup")))
    check("api-server: no line hands out a key_rw",
          not any(r[5].endswith(".key_rw") for r in rows.values()), str(rows))
    check("api-server: unknown access is off too", rows.get("crm-odd", ["", "", "1"])[2] == "0")

    rows = plan_rows(data, "browser", TW_ON)
    check("browser follows access", rows.get("crm-main", [""] * 6)[5].endswith("main.key_rw")
          and rows.get("crm-lookup", [""] * 6)[5].endswith("lookup.key_ro"), str(rows))

    rows = plan_rows(data, "worker", TW_ON)
    check("a profile outside mcp.profiles gets no entry, reason profile",
          rows.get("crm-main", [""] * 10)[2] == "0" and rows["crm-main"][9].startswith("profile "),
          str(rows.get("crm-main")))

    local_off = {"TWENTY_MCP_ENABLED": "1", "TWENTY_LOCAL_ENABLED": "0"}
    rows = plan_rows(data, "default", local_off)
    check("local instance skipped while TWENTY_LOCAL_ENABLED=0, reason gate",
          rows.get("crm-main", [""] * 10)[2] == "0" and rows["crm-main"][9].startswith("gate "),
          str(rows.get("crm-main")))
    check("remote instance kept while the local one is off", rows.get("crm-remote", ["", "", "0"])[2] == "1")
    rows = plan_rows(data, "default", {"TWENTY_MCP_ENABLED": "1"})
    check("an unset gate flag is off", rows.get("crm-main", ["", "", "1"])[2] == "0")

    rows = plan_rows(data, "default", {"TWENTY_MCP_ENABLED": "0", "TWENTY_LOCAL_ENABLED": "1"})
    check("TWENTY_MCP_ENABLED=0: the add-on line is off and every instance is off with reason flag",
          rows.get("crm-*", ["", "", "1"])[2] == "0"
          and all(r[2] == "0" and r[9].startswith("flag ") for k, r in rows.items() if k != "crm-*"),
          str(rows))
    rows = plan_rows(data, "default", {**TW_ON, "TWENTY_MCP_TIMEOUT": "90"})
    check("TWENTY_MCP_TIMEOUT overrides the timeout", rows.get("crm-main", [""] * 7)[6] == "90")

# Values of the wrong JSON type in an instance file: that instance is off with
# a reason, the others still register, and nothing raises.
with tempfile.TemporaryDirectory() as tmp:
    FAKE_KEYS.update({"listacc.key_rw": "rw-fake-l", "dictacc.key_rw": "rw-fake-d",
                      "strlocal.key_rw": "rw-fake-s", "listlocal.key_rw": "rw-fake-ll",
                      "listurl.key_rw": "rw-fake-lu"})
    data = tw_store(Path(tmp), {
        "remote": {"url": "https://crm.example.com", "access": "write", "local": False},
        "listacc": {"url": "https://crm.example.com", "access": ["write"]},
        "dictacc": {"url": "https://crm.example.com", "access": {"write": 1}},
        "strlocal": {"url": "http://twenty-server:3000", "access": "write", "local": "true"},
        "listlocal": {"url": "http://twenty-server:3000", "access": "write", "local": [1]},
        "listurl": {"url": ["https://crm.example.com"], "access": "write"},
    })
    try:
        rows = plan_rows(data, "default", {"TWENTY_MCP_ENABLED": "1", "TWENTY_LOCAL_ENABLED": "0"})
    except Exception as e:  # noqa: BLE001
        rows = {}
        check("instances-plan survives ill-typed instance values", False, f"{type(e).__name__}: {e}")
    check("a good instance still registers beside ill-typed ones",
          rows.get("crm-remote", ["", "", "0"])[2] == "1", str(rows.get("crm-remote")))
    for slug in ("listacc", "dictacc"):
        r = rows.get(f"crm-{slug}", [""] * 10)
        check(f"access that isn't a string is off, reason access ({slug})",
              r[2] == "0" and r[9].startswith("access "), str(r))
    for slug in ("strlocal", "listlocal"):
        r = rows.get(f"crm-{slug}", [""] * 10)
        check(f"a gate setting that isn't a bool is off, reason gate ({slug})",
              r[2] == "0" and r[9].startswith("gate "), str(r))
    r = rows.get("crm-listurl", [""] * 10)
    check("a url that isn't a string is off, reason url", r[2] == "0" and r[9].startswith("url "), str(r))
    rows = plan_rows(data, "default", TW_ON)
    for slug in ("strlocal", "listlocal"):
        r = rows.get(f"crm-{slug}", [""] * 10)
        check(f"a non-bool gate setting stays off with the gate flag on ({slug})",
              r[2] == "0" and r[9].startswith("gate "), str(r))

with tempfile.TemporaryDirectory() as tmp:
    rows = plan_rows(Path(tmp) / "missing", "default", TW_ON)
    check("no store: only the add-on line", sorted(rows) == ["crm-*"], str(sorted(rows)))
    check("main() prints instances-plan",
          subprocess.run([sys.executable, str(ROOT / "scripts/lib/addon_manifest.py"), "instances-plan",
                          str(ROOT / "addons"), str(Path(tmp) / "missing"), "default"],
                         capture_output=True, text=True, env={"TWENTY_MCP_ENABLED": "1"}).stdout.splitlines()
          == ["budget-*|Actual Budget|0||||120||get-accounts get-grouped-categories get-transactions "
              "monthly-summary get-budget-month get-payees|ACTUAL_MCP_ENABLED|||||",
              "caldav-*|CalDAV calendars|0||PASSWORD||60||" + " ".join(CD_TOOLS)
              + "|CALDAV_MCP_ENABLED|||||",
              "alias-*|Email aliases|0||API_KEY||60||alias_create alias_list alias_disable"
              "|EMAIL_ALIAS_ENABLED|||||",
              "house-*|Home Assistant|0||TOKEN||60||homeassistant__GetLiveContext intent__HassTurnOn "
              "intent__HassTurnOff|HOME_ASSISTANT_ENABLED|||||",
              "crm-*|Twenty CRM|1||||60||" + TW_PINS + "|TWENTY_MCP_ENABLED|||||",
              "todos-*|Todo lists|0||||60||tasks_list tasks_read tasks_create tasks_update "
              "projects_list projects_create|VIKUNJA_MCP_ENABLED|||||"])

# A broken manifest with mcp.instances still names its prefix, off, so the
# bootstrap drops its entries.
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "twenty").mkdir()
    broken = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
    broken["permissions"]["sends"] = "maybe"
    (Path(tmp) / "twenty" / "addon.json").write_text(am.canonical(broken))
    lines = am.instances_plan(Path(tmp), Path(tmp) / "data", "default", TW_ON)
    check("an invalid instances manifest gives an off add-on line",
          [l.split("|")[:3] for l in lines] == [["crm-*", "twenty", "0"]], str(lines))

with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "twenty").mkdir()
    tw = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
    (Path(tmp) / "twenty" / "addon.json").write_text(am.canonical(tw))
    check("mcp-urls leaves out instance entries", am.mcp_urls(Path(tmp), {}) == [], str(am.mcp_urls(Path(tmp), {})))

# --- cross-manifest conflicts -------------------------------------------------
check("real addons/ has no cross-manifest conflict", am.dir_conflicts(am.load_dir(ROOT / "addons")) == {},
      str(am.dir_conflicts(am.load_dir(ROOT / "addons"))))


def conflict_dir(tmp: Path, extra: dict) -> Path:
    """Real addons/ plus extra {sid: manifest} in a scratch addons dir."""
    d = tmp / "addons"
    shutil.copytree(ROOT / "addons", d)
    for sid, m in extra.items():
        (d / sid).mkdir()
        (d / sid / "addon.json").write_text(am.canonical(m))
    return d


crmx = copy.deepcopy(BASE)
crmx["id"] = "io.example.crmx"
crmx["mcp"]["name"] = "crm-x"
check("crm-x alone is a valid manifest (crm- is not a core prefix)", am.validate(crmx) == [],
      str(am.validate(crmx)))
with tempfile.TemporaryDirectory() as tmp:
    d = conflict_dir(Path(tmp), {"crmx": crmx})
    errs = {p.parent.name: e for p, _m, e in am.checked_dir(d)}
    check("an mcp.name under Twenty's instance prefix is refused",
          any("crm-x" in e and "twenty" in e for e in errs["crmx"]), str(errs["crmx"]))
    check("Twenty itself stays valid next to it", errs["twenty"] == [], str(errs["twenty"]))
    plan = am.mcp_plan(d, "default", {"GPTR_MCP_ENABLED": "1"})
    # Fail closed: the invalid add-on gives only an off line with no access,
    # which drops its URL and registers nothing.
    check("mcp-plan registers nothing for the conflicting add-on",
          all(l.split("|")[2:4] == ["0", ""] for l in plan if l.startswith("crm-x|")), str(plan))
    validate = subprocess.run([sys.executable, str(ROOT / "scripts/lib/addon_manifest.py"), "validate", str(d)],
                              capture_output=True, text=True)
    check("validate reports the conflict", validate.returncode == 1 and "crm-x" in validate.stdout,
          validate.stdout)

# mail and drafts left CORE_MCP_NAMES for email-local, so the cross-add-on
# check is what keeps another add-on's instance prefix off them.
mai = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
mai["id"] = "io.example.mai"
mai["mcp"]["instances"]["name"] = "mai{slug}"
check("instance prefix mai passes validate alone", am.validate(mai) == [],
      str(am.validate(mai)))
with tempfile.TemporaryDirectory() as tmp:
    d = conflict_dir(Path(tmp), {"mai": mai})
    errs = {p.parent.name: e for p, _m, e in am.checked_dir(d)}
    check("email-local's mail under another add-on's instance prefix is refused",
          any("'mail'" in e and "mai's instance prefix" in e for e in errs["email-local"]), str(errs))

# opencode left CORE_MCP_NAMES for addons/opencode the same way.
op = copy.deepcopy(mai)
op["id"] = "io.example.op"
op["mcp"]["instances"]["name"] = "op{slug}"
with tempfile.TemporaryDirectory() as tmp:
    d = conflict_dir(Path(tmp), {"op": op})
    errs = {p.parent.name: e for p, _m, e in am.checked_dir(d)}
    check("opencode under another add-on's instance prefix is refused",
          any("'opencode'" in e and "op's instance prefix" in e for e in errs["opencode"]), str(errs))

# A second add-on that takes email-local's fixed name "mail" refuses both.
dup = copy.deepcopy(BASE)
dup["id"] = "io.example.dupmail"
dup["mcp"]["name"] = "mail"
check("mcp.name mail alone is a valid manifest", am.validate(dup) == [],
      str(am.validate(dup)))
with tempfile.TemporaryDirectory() as tmp:
    d = conflict_dir(Path(tmp), {"dupmail": dup})
    errs = {p.parent.name: e for p, _m, e in am.checked_dir(d)}
    check("the same mcp.name in two add-ons refuses both",
          any("used by more than one add-on" in e for e in errs["dupmail"])
          and any("used by more than one add-on" in e for e in errs["email-local"]), str(errs))
    plan = am.mcp_plan(d, "default", {"MAIL_MCP_ENABLED": "1"})
    # Gated-off entries stay in the plan with no access and zero timeouts, so
    # neither profile can register them.
    check("mcp-plan registers neither",
          not any(l.split("|")[0] == "mail" and l.split("|")[3] for l in plan), str(plan))

overlap = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
overlap["id"] = "io.example.twentyish"
overlap["mcp"]["instances"]["name"] = "crm-eu-{slug}"
with tempfile.TemporaryDirectory() as tmp:
    d = conflict_dir(Path(tmp), {"twentyish": overlap})
    errs = {p.parent.name: e for p, _m, e in am.checked_dir(d)}
    check("overlapping instance prefixes refuse both add-ons",
          any("overlap" in e for e in errs["twentyish"]) and any("overlap" in e for e in errs["twenty"]),
          str(errs))
    lines = am.instances_plan(d, Path(tmp) / "data", "default", TW_ON)
    check("instances-plan turns both off, so their entries are dropped",
          sorted(l.split("|")[0] + ":" + l.split("|")[2] for l in lines if l.startswith("crm"))
          == ["crm-*:0", "crm-eu-*:0"], str(lines))

with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    for sid, m in (("crmx", crmx), ("twenty", json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text()))):
        (d / sid).mkdir()
        (d / sid / "addon.json").write_text(am.canonical(m))
    conflicts = am.dir_conflicts(am.load_dir(d))
    check("synthetic dir: only the add-on with the name is refused",
          sorted(p.parent.name for p in conflicts) == ["crmx"], str(conflicts))
    same = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
    same["id"] = "io.example.twentyish"
    (d / "twentyish").mkdir()
    (d / "twentyish" / "addon.json").write_text(am.canonical(same))
    conflicts = am.dir_conflicts(am.load_dir(d))
    check("synthetic dir: the same prefix twice is an overlap",
          any("overlap" in e for e in conflicts.get(d / "twentyish" / "addon.json", [])), str(conflicts))

# Cron: Twenty declares cron true, which is what it does: crm-* entries stay
# in cron as before 0.3.13, and a job on default uses that profile's key (rw
# for a write workspace). With cron false every instance's entry is fenced.
TW_MANIFEST = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
check("twenty declares permissions.cron true", TW_MANIFEST["permissions"]["cron"] is True,
      repr(TW_MANIFEST["permissions"]["cron"]))
with tempfile.TemporaryDirectory() as tmp:
    data = tw_store(Path(tmp), {"main": {"url": "http://twenty-server:3000", "access": "write"},
                                "remote": {"url": "https://crm.example.com", "access": "read"}})
    got = am.cron_fence(ROOT / "addons", TW_ON, data)
    check("twenty (cron true): no crm-* name or instance URL is fenced",
          not any(n.startswith("crm-") for n in got[0])
          and not any("twenty" in u or "example.com" in u for u in got[1]), str(got))
    addons = Path(tmp) / "addons"
    (addons / "twenty").mkdir(parents=True)
    fenced = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
    fenced["permissions"]["cron"] = False
    (addons / "twenty" / "addon.json").write_text(am.canonical(fenced))
    got = am.cron_fence(addons, TW_ON, data)
    check("an instances add-on with cron false fences each instance's name",
          got[0] == ["crm-main", "crm-remote"], str(got))
    check("an instances add-on with cron false fences each instance's URL",
          {"http://twenty-server:3000/mcp?mode=meta",
           "https://crm.example.com/mcp?mode=meta"} <= set(got[1]), str(got))
    fenced["permissions"]["sends"] = "maybe"
    (addons / "twenty" / "addon.json").write_text(am.canonical(fenced))
    got = am.cron_fence(addons, TW_ON, data)
    check("an invalid instances manifest fences each instance's name",
          got[0] == ["crm-main", "crm-remote"], str(got))

# --- settings, instances, commands and mounts -------------------------------
def with_settings(settings, **changes):
    return variant(settings=settings, **changes)


rich = variant(
    builtin__flag="GPTR_MCP_ENABLED",
    gates=[{"flag": "GPTR_EXTRA_ENABLED", "profile": "research-extra", "seed": False}],
    settings={
        "count": {"type": "int", "default": 3, "label": "How many"},
        "tags": {"type": "list", "default": ["a", "b"]},
        "since": {"type": "date", "optional": True},
        "extra": {"type": "bool", "default": False, "flag": "GPTR_EXTRA_ENABLED"},
        "token": {"type": "secret"},
    },
    instances={"name": "account", "settings": {
        "host": {"type": "string"},
        "port": {"type": "port", "default": 993},
        "password": {"type": "secret"},
    }},
    commands={"sync": {"service": "server", "instance": True, "argv": ["sync", "--all"]}},
)
rich["services"]["worker"] = {"compose": "gptr-worker", "mounts": {"secrets": "ro", "config": "ro",
                                                                    "instances": "rw"}}
check("a manifest using every new field is valid", am.validate(rich) == [],
      str(am.validate(rich)))

refused("list default must be strings", with_settings({"t": {"type": "list", "default": [1]}}),
        "settings.t.default")
refused("date default must be YYYY-MM-DD", with_settings({"d": {"type": "date", "default": "2026-13-40"}}),
        "settings.d.default")
refused("int default must be an int", with_settings({"n": {"type": "int", "default": "3"}}),
        "settings.n.default")
refused("optional must be a bool", with_settings({"n": {"type": "int", "optional": "yes"}}),
        "settings.n.optional")
refused("flag only on bool", with_settings({"n": {"type": "int", "default": 1, "flag": "GPTR_MCP_ENABLED"}}),
        "settings.n.flag")
refused("flag must be a known flag",
        with_settings({"b": {"type": "bool", "default": True, "flag": "NOPE_ENABLED"}}),
        "settings.b.flag")
refused("a setting flag may not be builtin.flag",
        with_settings({"b": {"type": "bool", "default": True, "flag": "GPTR_MCP_ENABLED"}}),
        "settings.b.flag must name a flag listed in gates")
refused("a secret setting may not have a default", with_settings({"t": {"type": "secret", "default": "x"}}),
        "settings.t: a secret setting may not have a default")
refused("an instance secret may not have a default",
        variant(instances={"name": "acct", "settings": {"p": {"type": "secret", "default": ""}}}),
        "instances.settings.p: a secret setting may not have a default")
refused("setting names that differ only by case collide",
        with_settings({"api": {"type": "string"}, "API": {"type": "string"}}),
        "settings.API: same settings.env key as 'api'")
refused("setting names that differ only by - and _ collide",
        with_settings({"api-key": {"type": "string"}, "api_key": {"type": "string"}}),
        "settings.api_key: same settings.env key as 'api-key'")
refused("instance setting names that collide",
        variant(instances={"name": "acct", "settings": {"Host": {"type": "string"},
                                                        "host": {"type": "string"}}}),
        "instances.settings.host: same settings.env key as 'Host'")
for bad_name in ("a.b", "1st", "-x", "has space", "x\n"):
    refused(f"a setting name the store never configures ({bad_name!r})",
            with_settings({bad_name: {"type": "string"}}),
            f"settings.{bad_name}: name must start with a letter and hold only letters, digits, - and _")
refused("an instance setting name the store never configures",
        variant(instances={"name": "acct", "settings": {"a.b": {"type": "string"}}}),
        "instances.settings.a.b: name must start with a letter and hold only letters, digits, - and _")
check("addon_store takes SETTING_NAME_RE from addon_manifest",
      addon_store.SETTING_NAME_RE is getattr(am, "SETTING_NAME_RE", None))
refused("a setting may not be called slug", with_settings({"slug": {"type": "string"}}),
        "reserved")
refused("flag inside an instance",
        variant(instances={"name": "acct", "settings": {
            "b": {"type": "bool", "default": True, "flag": "GPTR_MCP_ENABLED"}}}),
        "refused inside an instance")
refused("instance schema may not declare slug",
        variant(instances={"name": "acct", "settings": {"slug": {"type": "string"}}}),
        "reserved")
refused("instances need a name", variant(instances={"settings": {"a": {"type": "string"}}}),
        "instances.name")

refused("unknown mount key", variant(services__server__mounts={"logs": "ro"}), "mounts")
refused("mount mode as a list", variant(services__server__mounts={"config": ["ro"]}), "mounts")
refused("mount mode as a dict", variant(services__server__mounts={"config": {}}), "mounts")
refused("command service as a list",
        variant(commands={"x": {"service": ["server"], "instance": False, "argv": ["a"]}}),
        "commands.x.service")
refused("command service as a dict",
        variant(commands={"x": {"service": {}, "instance": False, "argv": ["a"]}}),
        "commands.x.service")
refused("setting type as a list", with_settings({"t": {"type": ["int"]}}), "settings.t.type")
refused("setting type as a dict", with_settings({"t": {"type": {}}}), "settings.t.type")
refused("bad mount mode", variant(services__server__mounts={"secrets": "wo"}), "mounts")
refused("an mcp service may not mount secrets", variant(services__server__mounts={"secrets": "ro"}),
        "holds secrets")
refused("a command needs a known service",
        variant(commands={"x": {"service": "nope", "instance": False, "argv": ["a"]}}),
        "commands.x.service")
refused("a command needs argv",
        variant(commands={"x": {"service": "server", "instance": False, "argv": []}}),
        "commands.x.argv")
refused("a command needs instance as a bool",
        variant(commands={"x": {"service": "server", "instance": "yes", "argv": ["a"]}}),
        "commands.x.instance")
refused("a reader's command may not run in an MCP service",
        variant(permissions__reads=["messages"], permissions__cron=False,
                mcp__profiles={"default": "ro"},
                commands={"x": {"service": "server", "instance": False, "argv": ["a"]}}),
        "command runs in an MCP service")
reader_cmd = copy.deepcopy(rich)
reader_cmd.update(permissions={**reader_cmd["permissions"], "reads": ["messages"], "cron": False})
reader_cmd["mcp"]["profiles"] = {"default": "ro"}
reader_cmd["settings"].pop("token")
reader_cmd["commands"]["sync"]["service"] = "worker"
check("a reader's command may run in a non-MCP service", am.validate(reader_cmd) == [],
      str(am.validate(reader_cmd)))

# --- Built-in manifests against the repo ------------------------------------
compose = compose_text.read_all(ROOT)
# compose_files globs addons/*/compose.yml; docker-compose.yml must include
# exactly those, so a file the glob finds is one Compose loads.
included = re.findall(r"^  - path: \./(addons/[^/\s]+/compose\.yml)$",
                      (ROOT / "docker-compose.yml").read_text(), re.M)
globbed = [str(f.relative_to(ROOT)) for f in compose_text.compose_files(ROOT)[1:]]
check("docker-compose.yml includes every addons/<id>/compose.yml, in id order", included == globbed,
      f"include: {included}, files: {globbed}")
sync = ROOT / "scripts" / "sync-profiles.sh"
table = subprocess.run(["bash", str(sync), "--table"], capture_output=True, text=True, cwd=ROOT)
check("sync-profiles.sh --table runs", table.returncode == 0, table.stderr.strip())
rows = [line.split() for line in table.stdout.splitlines() if line.strip()]
flags = [r[0] for r in rows]
check("sync-profiles table has no duplicate flags", len(flags) == len(set(flags)),
      ", ".join(f for f in flags if flags.count(f) > 1))


# --- Lifecycle fields: hooks, instance hooks, data, backup ----------------------
LIFE_REPO = Path(tempfile.mkdtemp(prefix="addon-life-"))
(LIFE_REPO / "scripts").mkdir()
(LIFE_REPO / "scripts" / "crm.sh").write_text("#!/bin/sh\n")
(LIFE_REPO / "docker-compose.yml").write_text(
    "services:\n  gptr-mcp:\n    volumes:\n"
    "      - ${FIXTURE_DATA_DIR:-./data/fixture}:/data\n"
    "      - ./data/plain:/plain:ro\n"
    "      - ./data/other:/other\n"
    "      - ./data/par/child:/par\n"
    "      - ${TW_DIR:-./data/tw}/storage:/tw\n"
    "      - ./data/twenty/storage:/twl\n"
    "      - ${TW2_DIR:-./data/twenty}/storage:/twe\n"
    "volumes:\n  cache_a:\n")


def life(**changes):
    m = variant(**changes)
    m.setdefault("commands", {})
    m["commands"].setdefault("seed-init", {"service": "server", "instance": False, "argv": ["init"]})
    m["commands"].setdefault("sync", {"service": "server", "instance": True, "argv": ["sync"]})
    return m


def life_errors(manifest):
    return am.validate(manifest, repo=LIFE_REPO)


def life_refused(label, manifest, needle):
    errors = life_errors(manifest)
    check(label, any(needle in e for e in errors), f"errors were {errors}")


EVERYTHING = life(
    services__job={"compose": "gptr-job"},
    hooks={"init": {"command": "seed-init"}},
    instances={"name": "workspace", "settings": {"url": {"type": "url"}},
               "connect": {"script": ["scripts/crm.sh", "connect"]},
               "disconnect": {"script": ["scripts/crm.sh", "disconnect"]},
               "errors": ["bad_access", "file-access-not-allowed"]},
    data={"paths": [{"env": "FIXTURE_DATA_DIR", "default": "./data/fixture"},
                    {"default": "./data/plain"}],
          "volumes": ["cache_a"]},
    backup={"secrets": ["CRM_TOKEN"], "recommended": ["CRM_URL"]})
check("a manifest with every lifecycle field is valid", life_errors(EVERYTHING) == [],
      str(life_errors(EVERYTHING)))
check("data_volumes reads data.volumes", am.data_volumes(EVERYTHING) == ["cache_a"],
      str(am.data_volumes(EVERYTHING)))
check("backup and restore hooks are refused as unknown",
      any("hooks has unknown fields: backup, restore" in e
          for e in life_errors(life(hooks={"backup": {"script": ["scripts/crm.sh"]},
                                           "restore": {"script": ["scripts/crm.sh"]}}))))
check("hook() finds no retired hook", am.hook(life(hooks={"backup": {"script": ["scripts/crm.sh"]}}), "backup") is None)
check("hook() finds init, connect and a missing one",
      am.hook(EVERYTHING, "init") == {"command": "seed-init"}
      and am.hook(EVERYTHING, "connect") == {"script": ["scripts/crm.sh", "connect"]}
      and am.hook(variant(), "init") is None and am.hook(EVERYTHING, "nope") is None)

life_refused("a hook with both command and script fails",
             life(hooks={"init": {"command": "seed-init", "script": ["scripts/crm.sh"]}}), "hooks.init")
life_refused("a hook with neither key fails", life(hooks={"init": {}}), "hooks.init")
life_refused("a script outside scripts/ fails",
             life(hooks={"init": {"script": ["bin/crm.sh"]}}), "hooks.init")
life_refused("a script with a path component fails",
             life(hooks={"init": {"script": ["scripts/../crm.sh"]}}), "hooks.init")
life_refused("a script that does not exist fails",
             life(hooks={"init": {"script": ["scripts/missing.sh"]}}), "hooks.init")
life_refused("an argv item with a line break fails",
             life(hooks={"init": {"script": ["scripts/crm.sh", "a\nb"]}}), "hooks.init")
life_refused("an empty argv item fails",
             life(hooks={"init": {"script": ["scripts/crm.sh", ""]}}), "hooks.init")
life_refused("a hook as a bare string fails",
             life(hooks={"init": "scripts/crm.sh init"}), "hooks.init")
life_refused("a command hook naming an instance command fails",
             life(hooks={"init": {"command": "sync"}}), "hooks.init")
life_refused("a command hook naming no command fails",
             life(hooks={"init": {"command": "nope"}}), "hooks.init")
life_refused("an unknown hook name fails", life(hooks={"explode": {"command": "seed-init"}}), "hooks")

CONNECT = {"script": ["scripts/crm.sh", "connect"]}
life_refused("connect without disconnect fails",
             life(instances={"name": "w", "settings": {"url": {"type": "url"}}, "connect": CONNECT}),
             "connect and instances.disconnect")
life_refused("disconnect without connect fails",
             life(instances={"name": "w", "settings": {"url": {"type": "url"}}, "disconnect": CONNECT}),
             "connect and instances.disconnect")
for bad in ("timeout", "not_found", "Upper", "1x", ""):
    life_refused(f"instances.errors entry {bad!r} fails",
                 life(instances={"name": "w", "settings": {"url": {"type": "url"}}, "errors": [bad]}),
                 "instances.errors")
life_refused("instances.errors entries must be distinct",
             life(instances={"name": "w", "settings": {"url": {"type": "url"}}, "errors": ["a", "a"]}),
             "instances.errors")
life_refused("instances.errors must be a list",
             life(instances={"name": "w", "settings": {"url": {"type": "url"}}, "errors": "a"}),
             "instances.errors")

# transient instance secrets and optional instances
TRANSIENT_INST = {"name": "w", "settings": {"url": {"type": "url"},
                  "password": {"type": "secret", "transient": True}},
                  "connect": CONNECT, "disconnect": CONNECT}
check("a transient instance secret with a connect hook is valid",
      life_errors(life(instances=TRANSIENT_INST)) == [], str(life_errors(life(instances=TRANSIENT_INST))))
no_hooks = copy.deepcopy(TRANSIENT_INST)
del no_hooks["connect"], no_hooks["disconnect"]
life_refused("transient without instances.connect fails", life(instances=no_hooks), "instances.settings.password.transient")
str_inst = copy.deepcopy(TRANSIENT_INST)
str_inst["settings"]["url"]["transient"] = True
life_refused("transient on a string setting fails", life(instances=str_inst), "instances.settings.url.transient")
life_refused("transient on a top-level setting fails",
             life(settings={"tok": {"type": "secret", "transient": True}}, instances=TRANSIENT_INST),
             "settings.tok.transient")
nb_inst = copy.deepcopy(TRANSIENT_INST)
nb_inst["settings"]["password"]["transient"] = "yes"
life_refused("transient must be a bool", life(instances=nb_inst), "instances.settings.password.transient")
# connectWrites: a stored instance secret the connect hook writes itself
cw_inst = copy.deepcopy(TRANSIENT_INST)
cw_inst["settings"]["tok"] = {"type": "secret", "connectWrites": True}
check("a connectWrites instance secret with a connect hook is valid",
      life_errors(life(instances=cw_inst)) == [], str(life_errors(life(instances=cw_inst))))
for label, change in (("on a string setting", {"type": "url", "connectWrites": True}),
                      ("on a transient secret", {"type": "secret", "transient": True, "connectWrites": True}),
                      ("that is not a bool", {"type": "secret", "connectWrites": "yes"})):
    bad_inst = copy.deepcopy(cw_inst)
    bad_inst["settings"]["tok"] = change
    life_refused(f"connectWrites {label} fails", life(instances=bad_inst), "instances.settings.tok.connectWrites")
cw_no_hook = copy.deepcopy(cw_inst)
del cw_no_hook["connect"], cw_no_hook["disconnect"], cw_no_hook["settings"]["password"]
life_refused("connectWrites without instances.connect fails", life(instances=cw_no_hook),
             "instances.settings.tok.connectWrites")
life_refused("connectWrites on a top-level setting fails",
             life(settings={"tok": {"type": "secret", "connectWrites": True}}, instances=TRANSIENT_INST),
             "settings.tok.connectWrites")
opt = {"name": "w", "settings": {"url": {"type": "url"}}, "optional": True}
check("instances.optional true is valid", life_errors(life(instances=opt)) == [], str(life_errors(life(instances=opt))))
life_refused("instances.optional must be a bool",
             life(instances={**opt, "optional": "yes"}), "instances.optional")

for bad in ("../x", "/etc", "./data/../x", "./data", "./data/", "./data/unused",
            "./data/.", "./data//x", "./data/./", "./data/x/", "./data/./x", "./data/x/.."):
    life_refused(f"data.paths default {bad!r} fails", life(data={"paths": [{"default": bad}]}),
                 "data.paths")
check("a data.paths default that is the parent of a bind source passes",
      life_errors(life(data={"paths": [{"default": "./data/plain"}, {"default": "./data/par"},
                                       {"env": "TW_DIR", "default": "./data/tw"}]})) == [],
      str(life_errors(life(data={"paths": [{"default": "./data/par"}]}))))
life_refused("a parent match is on whole path segments",
             life(data={"paths": [{"default": "./data/pare"}]}), "data.paths")
life_refused("./data/twen is not a parent of the literal source ./data/twenty/storage",
             life(data={"paths": [{"default": "./data/twen"}]}), "data.paths")
life_refused("./data/twen is not a parent of ${TW2_DIR:-./data/twenty}/storage",
             life(data={"paths": [{"env": "TW2_DIR", "default": "./data/twen"}]}), "data.paths")
check("./data/twenty is a parent of both twenty/storage sources",
      life_errors(life(data={"paths": [{"default": "./data/twenty"},
                                       {"env": "TW2_DIR", "default": "./data/twenty"}]})) == [],
      str(life_errors(life(data={"paths": [{"default": "./data/twenty"}]}))))
life_refused("a parent match through the env form needs the same env",
             life(data={"paths": [{"env": "OTHER_DIR", "default": "./data/tw"}]}), "data.paths")
life_refused("data.paths env must be an env name",
             life(data={"paths": [{"env": "lower", "default": "./data/fixture"}]}), "data.paths")
life_refused("data.paths env must match the compose file's variable",
             life(data={"paths": [{"env": "OTHER_DIR", "default": "./data/fixture"}]}), "data.paths")
life_refused("data.paths entry needs a default", life(data={"paths": [{"env": "FIXTURE_DATA_DIR"}]}),
             "data.paths")
life_refused("data.paths entry with an unknown key fails",
             life(data={"paths": [{"default": "./data/plain", "mode": "rw"}]}), "data.paths")
life_refused("data.paths may not be empty", life(data={"paths": []}), "data.paths")
life_refused("data with an unknown key fails", life(data={"files": []}), "data has unknown")
life_refused("data.volumes must be distinct compose names",
             life(data={"volumes": ["a", "a"]}), "data.volumes")
check("data.paths is not checked against compose when there is no repo",
      am.validate(life(data={"paths": [{"default": "./data/unused"}]}), repo=None) == [],
      str(am.validate(life(data={"paths": [{"default": "./data/unused"}]}), repo=None)))

life_refused("backup.secrets entries are env names", life(backup={"secrets": ["lower"]}), "backup.secrets")
life_refused("backup.recommended entries are env names",
             life(backup={"recommended": ["lower"]}), "backup.recommended")
GEN = {"env": "FIXTURE_KEY", "encoding": "hex", "bytes": 32}
check("a generate entry {env, encoding, bytes} is accepted",
      not life_errors(life(generate=[GEN])), str(life_errors(life(generate=[GEN]))))
check("generated_env gives ENV:encoding:bytes",
      am.generated_env(life(generate=[GEN, {**GEN, "env": "B", "encoding": "base64"}]))
      == ["FIXTURE_KEY:hex:32", "B:base64:32"])
life_refused("generate must be a non-empty list", life(generate=[]), "generate must be")
life_refused("generate.env is an env name", life(generate=[{**GEN, "env": "lower"}]), "generate[0].env")
life_refused("generate lists an env once", life(generate=[GEN, GEN]), "listed twice")
life_refused("generate.encoding is hex or base64", life(generate=[{**GEN, "encoding": "raw"}]), "generate[0].encoding")
life_refused("generate.bytes is 16 to 64", life(generate=[{**GEN, "bytes": 8}]), "generate[0].bytes")
life_refused("generate.bytes is not a bool", life(generate=[{**GEN, "bytes": True}]), "generate[0].bytes")
life_refused("generate entries have no unknown fields", life(generate=[{**GEN, "x": 1}]), "unknown fields")
life_refused("backup with an unknown key fails", life(backup={"keys": []}), "backup has unknown")

FIXTURE_DIR = ROOT / "scripts" / "fixtures" / "addons-cli"
fixture_manifest = json.loads((FIXTURE_DIR / "fixture" / "addon.json").read_text())
fixture_errors = am.validate(fixture_manifest, repo=FIXTURE_DIR)
check("the addons-cli fixture is valid against its compose file", fixture_errors == [],
      str(fixture_errors))
check("the fixture's compose file makes fixture-seed a one-shot",
      "fixture-seed" in compose_text.compose_oneshots((FIXTURE_DIR / "docker-compose.yml").read_text()))
HERMES_USERS = compose_text.compose_hermes_user(compose)
check("compose_hermes_user finds the services that run as HERMES_UID",
      {"bitwarden-broker", "mail-mcp", "mail-drafts-mcp", "email-indexer"} <= HERMES_USERS
      and "signal-cli" not in HERMES_USERS and "hermes" not in HERMES_USERS, str(sorted(HERMES_USERS)))
check("compose_hermes_user reads only services' own user lines",
      compose_text.compose_hermes_user("services:\n  a:\n    user: \"${HERMES_UID:-1000}:1\"\n  b:\n    user: \"1000\"\n"
                             "  c:\n    environment:\n      user: HERMES_UID\nx-other:\n  d:\n"
                             "    user: \"${HERMES_UID}\"\n") == {"a"})
check("compose_oneshots finds n8n-import in the compose files",
      "n8n-import" in compose_text.compose_oneshots(compose))
check("compose_oneshots reads only completed-successfully conditions",
      compose_text.compose_oneshots("services:\n  a:\n    depends_on:\n      b:\n        condition: service_healthy\n"
                          "      c:\n        condition: service_completed_successfully\n"
                          "    image: x\n  d:\n    depends_on: [e]\n") == {"c"})
shutil.rmtree(LIFE_REPO)


def service_block(name: str) -> str:
    m = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", compose, re.M | re.S)
    return m.group(1) if m else ""


def service_profiles(block: str) -> list[str]:
    """A service's compose profiles, following a `<<: *anchor` merge into a
    top-level x- block and a `profiles: *alias` to an x- list (the SQL
    sidecars use both)."""
    m = re.search(r"^    profiles: (.*)$", block, re.M)
    if not m:
        merge = re.search(r"^    <<: \*([A-Za-z0-9_-]+)$", block, re.M)
        anchor = merge and re.search(rf"^x-[A-Za-z0-9_-]+: &{re.escape(merge.group(1))}\n(.*?)(?=^\S|\Z)",
                                     compose, re.M | re.S)
        m = anchor and re.search(r"^  profiles: (.*)$", anchor.group(1), re.M)
    if not m:
        return []
    value = m.group(1).strip()
    if value.startswith("*"):
        alias = re.search(rf"^x-[A-Za-z0-9_-]+: &{re.escape(value[1:])} (\[.*\])$", compose, re.M)
        value = alias.group(1) if alias else "[]"
    inner = re.fullmatch(r"\[(.*)\]", value)
    return [p.strip().strip('"') for p in inner.group(1).split(",")] if inner else []


def mount_problems(sid: str, manifest: dict, compose_text: str) -> list[str]:
    """Each service with `mounts` must mount exactly the fixed container paths
    from data/addons/<sid>/ with the declared mode."""
    problems = []
    for name, svc in manifest.get("services", {}).items():
        mounts = svc.get("mounts")
        if not mounts:
            continue
        m = re.search(rf"^  {re.escape(svc['compose'])}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)",
                      compose_text, re.M | re.S)
        block = m.group(1) if m else ""
        lines = re.findall(r"^      - (\S*/addons/\S+:/run/addon/\S+)$", block, re.M)
        want = [f"${{ASSISTANT_DATA_ROOT:-./data}}/addons/{sid}/{k}:{am.MOUNT_PATHS[k]}:{mode}"
                for k, mode in mounts.items()]
        if sorted(lines) != sorted(want):
            problems.append(f"{name}: compose mounts {sorted(lines)}, manifest wants {sorted(want)}")
    return problems


def compose_volumes(compose_text: str) -> set[str]:
    """Names under the top-level volumes: keys of compose files' joined text."""
    return {name for m in re.finditer(r"^volumes:\n(.*?)(?=^\S|\Z)", compose_text, re.M | re.S)
            for name in re.findall(r"^  ([A-Za-z0-9][A-Za-z0-9_.-]*):", m.group(1), re.M)}


def volume_problems(manifest: dict, compose_text: str) -> list[str]:
    declared = compose_volumes(compose_text)
    return [f"volume {v} is not in the compose files' volumes"
            for v in am.data_volumes(manifest) if v not in declared]


def volume_owner_problems(manifest: dict, compose_text: str) -> list[str]:
    """Compose services outside the add-on that mount one of its data volumes."""
    own = {svc["compose"] for svc in manifest.get("services", {}).values()}
    top = "".join(re.split(r"^volumes:\n.*?(?=^\S|\Z)", compose_text, flags=re.M | re.S))
    problems = []
    for m in re.finditer(r"^  ([A-Za-z0-9_-]+):\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", top, re.M | re.S):
        if m.group(1) in own:
            continue
        for v in am.data_volumes(manifest):
            if re.search(rf"^      - [\"']?{re.escape(v)}:", m.group(2), re.M):
                problems.append(f"{m.group(1)} mounts {v}, which belongs to the add-on")
    return problems


volumed = variant(data={"volumes": ["gptr_outputs"]})
own_svc = next(iter(volumed["services"].values()))["compose"]
FIX_OWNED = (f"services:\n  {own_svc}:\n    volumes:\n      - gptr_outputs:/o\n  core:\n    image: x\n"
             "volumes:\n  gptr_outputs:\n")
check("volume ownership accepts the add-on's own service", volume_owner_problems(volumed, FIX_OWNED) == [],
      str(volume_owner_problems(volumed, FIX_OWNED)))
shared = FIX_OWNED.replace("image: x", "volumes:\n      - gptr_outputs:/o")
check("volume ownership flags a core service that mounts the add-on's volume",
      len(volume_owner_problems(volumed, shared)) == 1, str(volume_owner_problems(volumed, shared)))

FIX_VOLUMES = "services:\n  x:\n    image: x\nvolumes:\n  gptr_outputs:\n  other:\n"
check("volumes cross-check accepts a declared volume", volume_problems(volumed, FIX_VOLUMES) == [],
      str(volume_problems(volumed, FIX_VOLUMES)))
check("volumes cross-check flags an undeclared volume",
      len(volume_problems(volumed, FIX_VOLUMES.replace("gptr_outputs", "renamed"))) == 1)
check("volumes cross-check reads only the top-level volumes key",
      len(volume_problems(volumed, "services:\n  x:\n    volumes:\n      - gptr_outputs:/x\n")) == 1)


FIX_COMPOSE = """services:
  gptr-worker:
    profiles: ["gptr"]
    volumes:
      - ${ASSISTANT_DATA_ROOT:-./data}/addons/gptr/secrets:/run/addon/secrets:ro
      - ${ASSISTANT_DATA_ROOT:-./data}/addons/gptr/config:/run/addon/config:ro
      - ${ASSISTANT_DATA_ROOT:-./data}/addons/gptr/instances:/run/addon/instances:rw
      - ./other:/other
  next:
    image: x
"""
check("the config mount is the config directory", am.MOUNT_PATHS["config"] == "/run/addon/config",
      str(am.MOUNT_PATHS))
check("mounts cross-check accepts a matching compose service", mount_problems("gptr", rich, FIX_COMPOSE) == [],
      str(mount_problems("gptr", rich, FIX_COMPOSE)))
check("mounts cross-check flags the bare ./data form",
      len(mount_problems("gptr", rich, FIX_COMPOSE.replace("${ASSISTANT_DATA_ROOT:-./data}", "./data"))) == 1)
check("mounts cross-check flags a wrong mode",
      len(mount_problems("gptr", rich, FIX_COMPOSE.replace("instances:rw", "instances:ro"))) == 1)
check("mounts cross-check flags a missing mount",
      len(mount_problems("gptr", rich, FIX_COMPOSE.replace(
          "      - ${ASSISTANT_DATA_ROOT:-./data}/addons/gptr/secrets:/run/addon/secrets:ro\n", ""))) == 1)
check("mounts cross-check flags a wrong source directory",
      len(mount_problems("gptr", rich, FIX_COMPOSE.replace("addons/gptr/secrets", "addons/other/secrets"))) == 1)

for path, manifest, parse_error in am.load_dir(ROOT / "addons"):
    sid = path.parent.name
    errors = am.check_builtin_file(path, manifest, parse_error)
    check(f"{sid}: manifest is valid, canonical and in the right directory", not errors, "; ".join(errors))
    if errors:
        continue
    b = manifest["builtin"]
    seed = "1" if b["seed"] else "0"
    check(f"{sid}: sync-profiles maps {b['flag']} to {b['profile']}", [b["flag"], b["profile"], seed] in rows,
          table.stdout)
    for name, svc in manifest.get("services", {}).items():
        block = service_block(svc["compose"])
        check(f"{sid}: compose service {svc['compose']} exists", bool(block))
        listed = service_profiles(block)
        # A service behind a gate runs under the gate's profile; builtin.profile
        # may then be a name no service uses (Twenty: crm-mcp).
        want_profile = b["profile"]
        if "when" in svc:
            want_profile = next(g["profile"] for g in manifest["gates"] if g["flag"] == svc["when"]["gate"])
        check(f"{sid}: {svc['compose']} is in the {want_profile} profile", want_profile in listed, str(listed))
    check(f"{sid}: compose mounts match services.*.mounts", not mount_problems(sid, manifest, compose),
          "; ".join(mount_problems(sid, manifest, compose)))
    check(f"{sid}: services.*.volumes are declared in the compose files",
          not volume_problems(manifest, compose), "; ".join(volume_problems(manifest, compose)))
    check(f"{sid}: data volumes are mounted only by its own compose services",
          not volume_owner_problems(manifest, compose), "; ".join(volume_owner_problems(manifest, compose)))
    for g in manifest.get("gates", []):
        check(f"{sid}: sync-profiles maps gate {g['flag']} to {g['profile']}",
              [g["flag"], g["profile"], "1" if g["seed"] else "0"] in rows, table.stdout)
        check(f"{sid}: gate profile {g['profile']} exists in the compose files",
              bool(re.search(rf'^    profiles: \[(?:.*[ ,"])?"?{re.escape(g["profile"])}"?[,\]]', compose, re.M)))
    # hermes-browser-bootstrap extends hermes-api-bootstrap (checked below), so
    # one line in the api service reaches both bootstraps.
    def flag_lines(var: str) -> int:
        """Compose lines passing VAR off by default: `- VAR=${VAR:-0}`."""
        return len(re.findall(rf"^      - {var}=\$\{{{var}:-0\}}$", compose, re.M))

    if manifest.get("mcp"):
        entries = am.mcp_entries(manifest)
        flags = [b["flag"], *(x["when"]["gate"] for x in entries if "when" in x)]
        flags += [x["instances"]["gate"]["flag"] for x in entries if "gate" in x.get("instances", {})]
        for var in dict.fromkeys(flags):
            n = flag_lines(var)
            check(f"{sid}: hermes-api-bootstrap, and so both bootstraps, receives {var}=${{{var}:-0}}",
                  n == 1, f"found {n}")
        for var in dict.fromkeys(v for x in entries for v in x.get("env", {}).values()):
            n = len(re.findall(rf"^      - {var}=", compose, re.M))
            check(f"{sid}: hermes-api-bootstrap, and so both bootstraps, receives {var}", n == 1, f"found {n}")
    if manifest.get("vaultBackend"):
        # Both bootstraps read the flag for vault-plan. hermes installs the plugin
        # whatever the flag says, so flipping it does not recreate hermes.
        n = flag_lines(b["flag"])
        check(f"{sid}: hermes-api-bootstrap, and so both bootstraps, but not hermes, receives "
              f"{b['flag']}=${{{b['flag']}:-0}}", n == 1, f"found {n}")

# --- Twenty ------------------------------------------------------------------
tw_path = ROOT / "addons" / "twenty" / "addon.json"
check("addons/twenty/addon.json exists", tw_path.is_file())
if tw_path.is_file():
    tw = json.loads(tw_path.read_text())
    check("twenty manifest is canonical JSON", tw_path.read_text() == am.canonical(tw))
    tw_default = tw["data"]["paths"][0]["default"]
    for svc_name in ("twenty-db", "twenty-server"):
        block = service_block(svc_name)
        want = "${TWENTY_DATA_DIR:-" + tw_default + "}/"
        check(f"data.paths[0].default matches the {svc_name} bind mount", want in block, want)
    check("twenty: builtin.profile is a name no compose service uses",
          not re.search(rf'^    profiles: \[(?:.*[ ,"])?"?{re.escape(tw["builtin"]["profile"])}"?[,\]]',
                        compose, re.M))
    check("twenty: TWENTY_LOCAL_ENABLED is a gate on the crm profile",
          {"flag": "TWENTY_LOCAL_ENABLED", "profile": "crm", "seed": False} in tw["gates"])
    check("twenty: every service is gated on TWENTY_LOCAL_ENABLED",
          all(s.get("when") == {"gate": "TWENTY_LOCAL_ENABLED"} for s in tw["services"].values()))
    check("twenty: the four compose services are listed",
          sorted(s["compose"] for s in tw["services"].values())
          == ["twenty-db", "twenty-redis", "twenty-server", "twenty-worker"])
    check("twenty: mcp.pin is the seven tools Twenty's MCP lists for every workspace",
          am.pins(tw["mcp"]) == TW_PINS.split(), str(am.pins(tw["mcp"])))
    bootstrap = (ROOT / "compose/hermes/bootstrap-api-profile.sh").read_text()
    check("the bootstrap has no Twenty-specific registration left",
          not re.search(r"register_twenty|reconcile_twenty|twenty_[a-z_]+\(\)|TWENTY_WORKSPACES_DIR|TWENTY_LOCAL_MCP_URL"
                        r"|TWENTY_MCP_PINS", bootstrap))

check("hermes-browser-bootstrap extends hermes-api-bootstrap",
      re.search(r"^    extends:\n      service: hermes-api-bootstrap$", service_block("hermes-browser-bootstrap"), re.M))
# The browser bootstrap gets these mounts and environment through extends.
block = service_block("hermes-api-bootstrap")
check("the bootstraps mount addons/", "- ./addons:/bootstrap/addons:ro" in block)
check("the bootstraps mount addon_manifest.py",
      "- ./scripts/lib/addon_manifest.py:/bootstrap/addon_manifest.py:ro" in block)
check("the bootstraps mount the addonspec package beside it",
      "- ./scripts/lib/addonspec:/bootstrap/addonspec:ro" in block)
check("the bootstrap's input hash covers the addonspec package",
      'cat "$(dirname "$ADDON_MANIFEST_PY")"/addonspec/*.py 2>/dev/null || true'
      in (ROOT / "compose/hermes/bootstrap-api-profile.sh").read_text())
# addon_manifest.py is the import surface the bootstrap, addon_cli, addon_store
# and Boundary read; the host-only modules stay out of it.
FACADE = (ROOT / "scripts/lib/addon_manifest.py").read_text()
check("addon_manifest.py names ENDPOINT_SECRETS (Boundary's addonShare.ts looks for it)",
      "ENDPOINT_SECRETS" in FACADE and "ENDPOINT_SECRETS" in am.__all__)
check("every name in addon_manifest.__all__ is defined",
      all(hasattr(am, n) for n in am.__all__), str([n for n in am.__all__ if not hasattr(am, n)]))
HOST_ONLY = {n for mod in (compose_text, addon_view) for n, v in vars(mod).items()
             if getattr(v, "__module__", None) == mod.__name__}
check("addon_manifest re-exports nothing compose_text or addon_view defines",
      HOST_ONLY and not HOST_ONLY & set(vars(am)), str(sorted(HOST_ONLY & set(vars(am)))))
check("addonspec imports compose_text and addon_view only inside functions",
      not any(re.search(r"^(?:import|from) (?:compose_text|addon_view)\b", f.read_text(), re.M)
              for f in (ROOT / "scripts/lib/addonspec").glob("*.py")))
check("the bootstraps mount the Twenty instance store read-only",
      "- ${ASSISTANT_DATA_ROOT:-./data}/addons/twenty:/bootstrap/addon-data/twenty:ro" in block)
check("the bootstraps set ADDON_DATA_DIR", "- ADDON_DATA_DIR=/bootstrap/addon-data" in block)
check("the bootstraps no longer mount the workspace files", "twenty-workspaces" not in block)

# --- share (CR 0044 R1) ---------------------------------------------------------
TW_SHARE = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
ACTUAL_M = json.loads((ROOT / "addons" / "actual" / "addon.json").read_text())


def tw_share(**changes):
    """Twenty's manifest with share's fields changed (None drops one; a__b reaches into a)."""
    m = copy.deepcopy(TW_SHARE)
    node = m.setdefault("share", {})
    for dotted, value in changes.items():
        n = node
        keys = dotted.split("__")
        for k in keys[:-1]:
            n = n[k]
        if value is None:
            n.pop(keys[-1], None)
        else:
            n[keys[-1]] = value
    return m


check("twenty: share block is valid", am.validate(TW_SHARE) == [], str(am.validate(TW_SHARE)))
check("twenty: share offers read on key_ro and write on key_rw",
      TW_SHARE.get("share", {}).get("levels") == {"read": "ro", "write": "rw"},
      str(TW_SHARE.get("share")))
check("twenty: share forwards POST and keeps mode",
      TW_SHARE.get("share", {}).get("forward") == {
          "methods": ["POST"], "path": "", "query": ["mode"],
          "headers": {"request": [], "response": []}}, str(TW_SHARE.get("share")))
check("twenty: share names the crm.sh key commands, each with --json",
      TW_SHARE.get("share", {}).get("memberKeys") == {
          "create": ["scripts/crm.sh", "key", "create", "--json"],
          "revoke": ["scripts/crm.sh", "key", "revoke", "--json"],
          "list": ["scripts/crm.sh", "key", "list", "--json"]}, str(TW_SHARE.get("share")))
check("twenty: share hands out per-person keys", TW_SHARE.get("share", {}).get("handout") is True)
check("twenty: share keeps its key order",
      list(TW_SHARE.get("share", {})) == ["levels", "forward", "memberKeys", "handout"])
check("vikunja: share block is valid", am.validate(VK) == [], str(am.validate(VK)))
check("vikunja: share names the todo.sh key commands, each with --json",
      VK.get("share", {}).get("memberKeys") == {
          "create": ["scripts/todo.sh", "key", "create", "--json"],
          "revoke": ["scripts/todo.sh", "key", "revoke", "--json"],
          "list": ["scripts/todo.sh", "key", "list", "--json"]}, str(VK.get("share")))
check("vikunja: connect errors name bad_input, not bad_value",
      "bad_input" in VK["instances"]["errors"] and "bad_value" not in VK["instances"]["errors"],
      str(VK["instances"]["errors"]))
check("share_block gives Twenty's block", am.share_block(TW_SHARE) == TW_SHARE.get("share"))
check("share_block is None for an add-on without share", am.share_block(BASE) is None)
check("share_block is None for an invalid block",
      am.share_block(tw_share(levels={"write": "rw"})) is None)

refused("share not an object", tw_share() | {"share": "yes"}, "share must be an object")
refused("share with an unknown field", tw_share(extra=1), "share has unknown fields: extra")
refused("share.levels without read", tw_share(levels={"write": "rw"}), "share.levels must offer read")
refused("share.levels with an unknown level", tw_share(levels={"read": "ro", "admin": "rw"}),
        "share.levels may offer read and write only")
refused("share.levels names a secret auth lacks", tw_share(levels={"read": "xx"}),
        "share.levels.read must be ro or rw")
actual_share = copy.deepcopy(ACTUAL_M)
actual_share["share"] = copy.deepcopy(TW_SHARE.get("share", {}))
refused("share without mcp.instances.auth", actual_share,
        "share needs an mcp entry with instances.auth")
refused("share without forward", tw_share(forward=None), "share.forward must be an object")
refused("forward with an unknown field", tw_share(forward__x=1), "share.forward has unknown fields: x")
refused("forward without POST", tw_share(forward__methods=["GET"]),
        "share.forward.methods must include POST")
refused("forward method PUT", tw_share(forward__methods=["POST", "PUT"]),
        "share.forward.methods may be POST, GET and DELETE")
refused("forward method twice", tw_share(forward__methods=["POST", "POST"]),
        "share.forward.methods lists a method twice")
check("forward with GET and DELETE is valid",
      am.validate(tw_share(forward__methods=["POST", "GET", "DELETE"])) == [])
refused("forward path with ..", tw_share(forward__path="/../x"), "share.forward.path")
refused("forward path not starting with /", tw_share(forward__path="mcp"), "share.forward.path")
check("forward path /mcp is valid", am.validate(tw_share(forward__path="/mcp")) == [])
refused("forward query not a list of names", tw_share(forward__query=["a b"]), "share.forward.query")
refused("forward headers with an unknown side", tw_share(forward__headers={"request": [], "both": []}),
        "share.forward.headers")
refused("forward header that isn't a header name",
        tw_share(forward__headers={"request": ["X Y"], "response": []}), "share.forward.headers.request")
check("forward headers may name Mcp-Session-Id both ways",
      am.validate(tw_share(forward__headers={"request": ["Mcp-Session-Id"],
                                             "response": ["Mcp-Session-Id"]})) == [])
refused("memberKeys not an object", tw_share(memberKeys=["scripts/crm.sh"]),
        "share.memberKeys must be an object")
refused("memberKeys without revoke", tw_share(memberKeys={"create": ["scripts/crm.sh", "key", "create"]}),
        "share.memberKeys needs create and revoke")
refused("memberKeys with an unknown command",
        tw_share(memberKeys={"create": ["scripts/crm.sh"], "revoke": ["scripts/crm.sh"],
                             "rotate": ["scripts/crm.sh"]}),
        "share.memberKeys has unknown fields: rotate")
refused("memberKeys script outside repo",
        tw_share(memberKeys={"create": ["/bin/sh", "-c", "x"], "revoke": ["scripts/crm.sh", "key", "revoke"]}),
        "share.memberKeys.create")
check("memberKeys naming crm.sh is valid",
      am.validate(tw_share(memberKeys={"create": ["scripts/crm.sh", "key", "create"],
                                       "revoke": ["scripts/crm.sh", "key", "revoke"],
                                       "list": ["scripts/crm.sh", "key", "list"]})) == [])
refused("handout not bool", tw_share(handout="yes"), "share.handout must be true or false")
for reserved_name in ("bind", "trust", "endpoint", "share"):
    m = copy.deepcopy(TW_SHARE)
    m["instances"]["settings"][reserved_name] = {"type": "string", "optional": True}
    refused(f"instances setting named {reserved_name}", m,
            f"instances.settings.{reserved_name}: {reserved_name!r} is reserved")
check("the stack-owned instance fields are bind, trust, endpoint and share",
      am.STACK_INSTANCE_FIELDS == {"bind", "trust", "endpoint", "share"})

with tempfile.TemporaryDirectory() as tmp:
    tw_listing = addon_store.listing(TW_SHARE, Path(tmp), {})
    check("listing carries Twenty's share block", tw_listing.get("share") == TW_SHARE.get("share"),
          str(tw_listing.get("share")))
    check("listing has no share key for an add-on without one",
          "share" not in addon_store.listing(BASE, Path(tmp), {}))

# share.auth and share.listen (Actual's block): the manifest's own, then variants.
check("actual: share block is valid", am.validate(ACTUAL_M) == [], str(am.validate(ACTUAL_M)))
check("actual: share_block gives the block", am.share_block(ACTUAL_M) == ACTUAL_M["share"])


def ac_share(**changes):
    """Actual's manifest with share's fields changed (None drops one; a__b reaches into a)."""
    m = copy.deepcopy(ACTUAL_M)
    for dotted, value in changes.items():
        n = m["share"]
        keys = dotted.split("__")
        for k in keys[:-1]:
            n = n[k]
        if value is None:
            n.pop(keys[-1], None)
        else:
            n[keys[-1]] = value
    return m


refused("share without auth on an add-on with no instances.auth", ac_share(auth=None),
        "share needs an mcp entry with instances.auth or a share.auth")
refused("share.auth on an add-on whose instances have auth", tw_share(auth=ACTUAL_M["share"]["auth"]),
        "share.auth is refused when mcp.instances has auth")
refused("share.auth not an object", ac_share(auth="x"), "share.auth must be an object")
refused("share.auth with an unknown field", ac_share(auth__x=1), "share.auth has unknown fields: x")
refused("share.auth header not a header name", ac_share(auth__header="A B"), "share.auth.header")
refused("share.auth without a scheme", ac_share(auth__scheme=""), "share.auth.scheme")
refused("share.auth tokens missing a level", ac_share(auth__tokens={"ro": "share/ro.token"}),
        "share.auth.tokens must have exactly the share.levels values")
refused("share.auth tokens with a key that is not a level",
        ac_share(auth__tokens={"ro": "a", "rw": "b", "x": "c"}),
        "share.auth.tokens must have exactly the share.levels values")
refused("share.auth token path with ..", ac_share(auth__tokens={"ro": "../ro.token", "rw": "share/rw.token"}),
        "share.auth.tokens.ro")
refused("share.auth token path from /", ac_share(auth__tokens={"ro": "share/ro.token", "rw": "/etc/x"}),
        "share.auth.tokens.rw")
check("share.auth with a read-only share is valid",
      am.validate(ac_share(levels={"read": "ro"}, auth__tokens={"ro": "share/ro.token"})) == [])
refused("share.listen not an object", ac_share(listen=["ro-share"]), "share.listen must map")
refused("share.listen with an unknown level", ac_share(listen={"ro": "ro-share", "x": "rw-share"}),
        "share.listen may name ro and rw only")
refused("share.listen naming a service that is not there", ac_share(listen={"ro": "ro-share", "rw": "nope"}),
        "share.listen.rw must be a key of services")
check("share.listen is optional", am.validate(ac_share(listen=None)) == [])
check("actual: listen_setting is host_ports", am.listen_setting(ACTUAL_M) == "host_ports",
      str(am.listen_setting(ACTUAL_M)))
check("listen_setting is None without share.listen", am.listen_setting(ac_share(listen=None)) is None)
ungated = copy.deepcopy(ACTUAL_M)
ungated["services"]["rw-share"].pop("when")
refused("share.listen with an ungated service", ungated, "share.listen services must all be gated on one flag")
split = copy.deepcopy(ACTUAL_M)
split["services"]["rw-share"]["when"] = {"gate": "ACTUAL_OTHER_ENABLED"}
refused("share.listen services on two gate flags", split, "share.listen services must all be gated on one flag")
nosetting = copy.deepcopy(ACTUAL_M)
nosetting["settings"].pop("host_ports")
refused("share.listen gate flag no setting owns", nosetting,
        "share.listen services' gate flag must be the flag of a bool setting")
notbool = copy.deepcopy(ACTUAL_M)
notbool["settings"]["host_ports"]["type"] = "string"
notbool["settings"]["host_ports"].pop("default", None)
refused("share.listen gate flag owned by a setting that isn't bool", notbool,
        "share.listen services' gate flag must be the flag of a bool setting")

# --- mcp.instances.headers ------------------------------------------------------
HDR_SETTINGS ={"url": {"type": "url"}, "username": {"type": "string"},
                "password": {"type": "secret"}, "local": {"type": "bool", "default": False}}
HDR = {"X-Dav-Url": "{setting:url}", "X-Dav-User": "{setting:username}",
       "X-Dav-Password": "{secret:password}"}


def hdr_manifest(headers=HDR, settings=HDR_SETTINGS, **changes):
    c = {"instances__headers": headers, "instances__url": "http://example.com/mcp",
         "instances__auth": None, "instances__access": None, "instances__gate": None}
    c.update(changes)
    return inst_manifest(c, instances_settings=settings)


check("mcp.instances.headers with a fixed url is valid", am.validate(hdr_manifest()) == [],
      str(am.validate(hdr_manifest())))
refused("mcp.instances.headers with no setting still needs a per-instance url",
        hdr_manifest({"X-Static": "yes"}), "mcp.instances.url")
refused("mcp.instances.headers and auth together",
        hdr_manifest(instances__auth={"header": "Authorization", "scheme": "Bearer",
                                      "secret": {"ro": "password", "rw": "password"}}),
        "auth or headers")
refused("mcp.instances.headers must not be empty", hdr_manifest({}), "mcp.instances.headers")
refused("mcp.instances.headers with a bad header name", hdr_manifest({"X Dav": "{setting:url}"}),
        "HTTP header name")
refused("mcp.instances.headers naming a header twice",
        hdr_manifest({"X-Dav": "{setting:url}", "x-dav": "{setting:username}"}), "HTTP header name")
refused("mcp.instances.headers naming a bool setting", hdr_manifest({"X-Dav": "{setting:local}"}),
        "not a url, string or choice")
refused("mcp.instances.headers {secret:} naming a string", hdr_manifest({"X-Dav": "{secret:username}"}),
        "stored secret")
refused("mcp.instances.headers {secret:} naming a transient secret",
        hdr_manifest({"X-Dav": "{setting:url}", "X-Tok": "{secret:token}"},
                     settings={**HDR_SETTINGS, "token": {"type": "secret", "transient": True,
                                                         "optional": True}}), "stored secret")
refused("mcp.instances.headers with two secrets",
        hdr_manifest({"X-Dav": "{setting:url}", "X-A": "{secret:password}", "X-B": "{secret:password}"}),
        "one {secret:<name>}")
refused("mcp.instances.headers with an unknown placeholder", hdr_manifest({"X-Dav": "{slug}"}),
        "the only placeholders")
# Header templates may name choice settings, and a bare {setting:<name>} for an
# optional setting that has no value leaves its header out instead of turning
# the instance off.
CH_SETTINGS = {"service": {"type": "choice", "options": ["simplelogin", "addy"]},
               "domain": {"type": "string", "optional": True},
               "token": {"type": "secret"}}
CH_HDR = {"X-Svc": "{setting:service}", "X-Domain": "{setting:domain}", "X-Key": "{secret:token}"}
check("mcp.instances.headers may name a choice setting",
      not any("X-Svc" in e for e in am.validate(hdr_manifest(CH_HDR, CH_SETTINGS))),
      str(am.validate(hdr_manifest(CH_HDR, CH_SETTINGS))))


def ch_row(headers, values):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "addons" / "gptr").mkdir(parents=True)
        (root / "addons" / "gptr" / "addon.json").write_text(am.canonical(hdr_manifest(headers, CH_SETTINGS)))
        store = root / "data" / "gptr"
        (store / "instances").mkdir(parents=True)
        (store / "secrets").mkdir()
        (store / "instances" / "home.json").write_text(json.dumps(values))
        (store / "secrets" / "home.token").write_text("fake-token")
        lines = am.instances_plan(root / "addons", root / "data", "default", {"GPTR_MCP_ENABLED": "1"})
        return next((l.split("|") for l in lines if l.split("|")[0] == "crm-home"), None)


r = ch_row(CH_HDR, {"service": "simplelogin"})
check("an empty optional bare header is left out and the instance stays on",
      r is not None and r[2] == "1"
      and json.loads(r[13]) == {"X-Svc": "simplelogin", "X-Key": "${CRM_HOME_TOKEN}"}, str(r))
r = ch_row(CH_HDR, {"service": "simplelogin", "domain": "d.example.com"})
check("a set optional header is filled",
      r is not None and r[2] == "1" and json.loads(r[13]).get("X-Domain") == "d.example.com", str(r))
r = ch_row({**CH_HDR, "X-Domain": "prefix-{setting:domain}"}, {"service": "simplelogin"})
check("only a bare optional ref is left out; one inside other text fills empty",
      r is not None and r[2] == "1" and json.loads(r[13]).get("X-Domain") == "prefix-", str(r))
check("instance_key_env takes a suffix",
      am.instance_key_env("caldav-work-cal", "password") == "CALDAV_WORK_CAL_PASSWORD"
      and am.instance_key_env("crm-sales-eu") == "CRM_SALES_EU_KEY")

# The bootstrap derives the same key names in shell (addon_instance_key_env).
_fn = fn_source(ROOT / "compose" / "hermes" / "bootstrap-api-profile.sh", "addon_instance_key_env")
for _name, _suffix in (("crm-main", "KEY"), ("crm-sales-eu", "KEY"), ("caldav-work-cal", "PASSWORD"),
                       ("budget-2", "TOKEN"), ("a", "KEY")):
    _want = am.instance_key_env(_name, _suffix)
    _args = [_name] if _suffix == "KEY" else [_name, _suffix]
    _sh = subprocess.run(["sh", "-c", _fn + 'addon_instance_key_env "$@"', "sh", *_args],
                         capture_output=True, text=True)
    check(f"shell and Python agree on the key for {_name} {_suffix}",
          _sh.stdout == _want, f"{_want!r} vs {_sh.stdout!r}")
check("instance_key_suffix: KEY with auth, the secret's name, or none",
      am.instance_key_suffix({"header": "X"}, "password") == "KEY"
      and am.instance_key_suffix(None, "password") == "PASSWORD"
      and am.instance_key_suffix(None, None) == "")

# --- CalDAV ------------------------------------------------------------------
cd_path = ROOT / "addons" / "caldav" / "addon.json"
cd = json.loads(cd_path.read_text())
check("caldav manifest is canonical JSON", cd_path.read_text() == am.canonical(cd))
check("caldav manifest is valid as built-in", am.validate(cd) == [], str(am.validate(cd)))
check("caldav: flag CALDAV_MCP_ENABLED on profile calendar, not seeded",
      cd["builtin"] == {"flag": "CALDAV_MCP_ENABLED", "profile": "calendar", "seed": False})
check("caldav: reads calendar, no cron, no api-server",
      cd["permissions"]["reads"] == ["calendar"] and am.permissions(cd)["cron"] is False
      and cd["mcp"]["profiles"] == {"default": "rw", "browser": "rw"})
check("caldav: 14 tools, all pinned, 6 of them writes",
      cd["mcp"]["tools"] == CD_TOOLS and am.pins(cd["mcp"]) == CD_TOOLS
      and cd["mcp"]["writeTools"] == CD_WRITE)
check("caldav: mcp-urls lists the shared caldav-mcp URL",
      "http://caldav-mcp:8080/mcp" in am.mcp_urls(ROOT / "addons", {}))

with tempfile.TemporaryDirectory() as tmp:
    data = Path(tmp) / "addon-data"
    (data / "caldav" / "instances").mkdir(parents=True)
    (data / "caldav" / "secrets").mkdir()
    for slug, url in (("personal", "https://caldav.example.com/"), ("work-cal", "https://dav.example.com/w")):
        (data / "caldav" / "instances" / f"{slug}.json").write_text(
            json.dumps({"url": url, "username": f"{slug}@example.com"}))
        (data / "caldav" / "secrets" / f"{slug}.password").write_text(f"fake-{slug}")
    (data / "caldav" / "instances" / "nokey.json").write_text(
        json.dumps({"url": "https://caldav.example.com/", "username": "n@example.com"}))
    (data / "caldav" / "instances" / "ctrl.json").write_text(
        json.dumps({"url": "https://caldav.example.com/", "username": "a\tb"}))
    (data / "caldav" / "secrets" / "ctrl.password").write_text("fake-ctrl")
    on = {"CALDAV_MCP_ENABLED": "1"}

    def cd_rows(profile, environ):
        out = {}
        for line in am.instances_plan(ROOT / "addons", data, profile, environ):
            f = line.split("|")
            check(f"caldav plan line has 15 fields ({f[0]})", len(f) == 15, line)
            if f[0].startswith("caldav-"):
                out[f[0]] = f
        return out

    text = "\n".join(am.instances_plan(ROOT / "addons", data, "default", on))
    check("caldav plan never prints a password", "fake-" not in text, text)
    rows = cd_rows("default", on)
    check("caldav add-on line carries the PASSWORD key suffix",
          rows["caldav-*"][2] == "1" and rows["caldav-*"][4] == "PASSWORD", str(rows["caldav-*"]))
    p = rows["caldav-personal"]
    check("caldav-personal: on, shared URL, key CALDAV_PERSONAL_PASSWORD from secrets/personal.password",
          p[2:6] == ["1", "http://caldav-mcp:8080/mcp", "CALDAV_PERSONAL_PASSWORD",
                     str(data / "caldav" / "secrets" / "personal.password")], str(p))
    check("caldav-personal: all 14 tools and pins, no auth header",
          p[12] == " ".join(CD_TOOLS) and p[8] == " ".join(CD_TOOLS) and p[10:12] == ["", ""], str(p))
    check("caldav-personal: headers carry the URL verbatim, the username and a password reference",
          json.loads(p[13]) == {"X-Caldav-Url": "https://caldav.example.com/",
                                "X-Caldav-Username": "personal@example.com",
                                "X-Caldav-Password": "${CALDAV_PERSONAL_PASSWORD}"}, p[13])
    w = rows["caldav-work-cal"]
    check("caldav-work-cal: key CALDAV_WORK_CAL_PASSWORD",
          w[2] == "1" and w[4] == "CALDAV_WORK_CAL_PASSWORD"
          and json.loads(w[13])["X-Caldav-Password"] == "${CALDAV_WORK_CAL_PASSWORD}", str(w))
    n = rows["caldav-nokey"]
    check("caldav: an account without a password file is off",
          n[2] == "0" and n[9] == "key password is missing" and n[13] == "", str(n))
    c = rows["caldav-ctrl"]
    check("caldav: a header with a control character is off",
          c[2] == "0" and c[9].startswith("header X-Caldav-Username"), str(c))
    rows = cd_rows("api-server", on)
    check("caldav: api-server gets no account",
          all(r[2] == "0" and r[9] == "profile not in the manifest's mcp.profiles"
              for k, r in rows.items() if k != "caldav-*"), str(rows))
    rows = cd_rows("default", {"CALDAV_MCP_ENABLED": "0"})
    check("caldav: flag off turns every account off",
          rows["caldav-*"][2] == "0" and all(r[2] == "0" for r in rows.values()), str(rows))
    names, _urls = am.cron_fence(ROOT / "addons", {}, data_dir=data)
    # By URL too, so a client's own entry at caldav-mcp (Boundary's
    # calendar-<slug>) is fenced like the stack's caldav-<slug>.
    check("caldav: every account is fenced from cron by name and by URL",
          {"caldav-personal", "caldav-work-cal"} <= set(names)
          and "http://caldav-mcp:8080/mcp" in _urls, f"{names} {_urls}")
    _names, _urls = am.cron_fence(ROOT / "addons", {})
    check("caldav: caldav-mcp is fenced with no store and no accounts",
          "http://caldav-mcp:8080/mcp" in _urls, str(_urls))

# --- Email aliases -------------------------------------------------------------
ea_path = ROOT / "addons" / "email-alias" / "addon.json"
ea = json.loads(ea_path.read_text())
check("email-alias manifest is canonical JSON", ea_path.read_text() == am.canonical(ea))
check("email-alias manifest is valid as built-in", am.validate(ea) == [], str(am.validate(ea)))
check("email-alias: flag EMAIL_ALIAS_ENABLED on profile email-alias, not seeded",
      ea["builtin"] == {"flag": "EMAIL_ALIAS_ENABLED", "profile": "email-alias", "seed": False}, str(ea["builtin"]))
check("email-alias: three tools, no delete, two of them writes, default and browser only",
      ea["mcp"]["tools"] == ["alias_create", "alias_list", "alias_disable"]
      and ea["mcp"]["writeTools"] == ["alias_create", "alias_disable"]
      and ea["mcp"]["profiles"] == {"default": "rw", "browser": "rw"}, str(ea["mcp"]))
check("email-alias: reads nothing, writes the alias service, no cron",
      ea["permissions"]["reads"] == [] and ea["permissions"]["writes"] == ["external:email-alias"]
      and am.permissions(ea)["cron"] is False and ea["permissions"]["egress"] == ["internet"],
      str(ea["permissions"]))
check("email-alias: instances.errors names the hook's own errors",
      ea["instances"]["errors"] == ["bad_input", "no_mailbox", "service_error"], str(ea["instances"]))
check("email-alias: connect and disconnect run scripts/alias.sh",
      am.hook(ea, "connect") == {"script": ["scripts/alias.sh", "connect"]}
      and am.hook(ea, "disconnect") == {"script": ["scripts/alias.sh", "disconnect"]})
check("email-alias: optional settings are url, domain and extra_mailbox; the key is a stored secret",
      sorted(k for k, v in ea["instances"]["settings"].items() if v.get("optional"))
      == ["domain", "extra_mailbox", "url"]
      and ea["instances"]["settings"]["api_key"] == {"type": "secret", "label": "API key"},
      str(ea["instances"]["settings"]))

# --- Home Assistant ----------------------------------------------------------
ha_path = ROOT / "addons" / "home-assistant" / "addon.json"
check("addons/home-assistant/addon.json exists", ha_path.is_file())
if ha_path.is_file():
    ha = json.loads(ha_path.read_text())
    ha_mcp = ha["mcp"]
    check("home-assistant manifest is canonical JSON", ha_path.read_text() == am.canonical(ha))
    check("home-assistant manifest is valid as built-in", am.validate(ha) == [], str(am.validate(ha)))
    check("home-assistant: flag HOME_ASSISTANT_ENABLED, not seeded, no service",
          ha["builtin"] == {"flag": "HOME_ASSISTANT_ENABLED", "profile": "home-assistant", "seed": False}
          and "services" not in ha, str(ha["builtin"]))
    # Without bad_input, check.py's refusal of a URL with a path comes out as check_failed.
    check("home-assistant: instances.errors names check.py's own errors",
          ha["instances"]["errors"] == ["admin_token", "old_version", "bad_input"], str(ha["instances"]["errors"]))
    check("home-assistant: read-only unless chosen, default and browser only",
          ha["instances"]["settings"]["access"]["default"] == "read"
          and ha_mcp["profiles"] == {"default": "rw", "browser": "rw"}, str(ha_mcp["profiles"]))
    check("home-assistant: the two intents and every unnamed tool are writes",
          ha_mcp["writeTools"] == ["intent__HassTurnOn", "intent__HassTurnOff", "*"]
          and ha_mcp["tools"][-3:] == ha_mcp["writeTools"] and len(ha_mcp["tools"]) == 8, str(ha_mcp["tools"]))
    check("home-assistant: reads and writes the home, no cron, no client may allow it",
          ha["permissions"] == {"reads": ["home"], "writes": ["external:home"], "egress": ["internet"],
                                "exposesToAgent": False}, str(ha["permissions"]))

# --- Actual Budget -----------------------------------------------------------
ac_path = ROOT / "addons" / "actual" / "addon.json"
ac = json.loads(ac_path.read_text())
check("actual manifest is canonical JSON", ac_path.read_text() == am.canonical(ac))
check("actual manifest is valid as built-in", am.validate(ac) == [], str(am.validate(ac)))
check("actual: gates ACTUAL_LOCAL_ENABLED on budget-local and ACTUAL_HOST_PORTS_ENABLED on budget-share, not seeded",
      ac.get("gates") == [{"flag": "ACTUAL_LOCAL_ENABLED", "profile": "budget-local", "seed": False},
                          {"flag": "ACTUAL_HOST_PORTS_ENABLED", "profile": "budget-share", "seed": False}],
      str(ac.get("gates")))
check("actual: services.server is actual-server on 5006, gated",
      ac["services"].get("server") == {"compose": "actual-server", "port": 5006,
                                       "when": {"gate": "ACTUAL_LOCAL_ENABLED"}},
      str(ac["services"].get("server")))
check("actual: rw and ro services are unchanged",
      ac["services"]["rw"] == {"compose": "actual-mcp-rw", "port": 3000}
      and ac["services"]["ro"] == {"compose": "actual-mcp-ro", "port": 3000})
check("actual: settings.local is a bool on ACTUAL_LOCAL_ENABLED, default false",
      ac.get("settings", {}).get("local", {}).get("type") == "bool"
      and ac["settings"]["local"].get("flag") == "ACTUAL_LOCAL_ENABLED"
      and ac["settings"]["local"].get("default") is False, str(ac.get("settings")))
check("actual: init hook", am.hook(ac, "init") == {"script": ["scripts/budget.sh", "init", "--server-only"]},
      str(am.hook(ac, "init")))
check("actual: connect hook", am.hook(ac, "connect") == {"script": ["scripts/budget.sh", "connect"]})
check("actual: disconnect hook", am.hook(ac, "disconnect") == {"script": ["scripts/budget.sh", "disconnect"]})
check("actual: instances.errors", ac["instances"].get("errors") == ["bad_input", "encryption_password"],
      str(ac["instances"].get("errors")))
check("actual: instances name is budget", ac["instances"].get("name") == "budget")
ai = ac["instances"]["settings"]
check("actual: password is a transient optional secret",
      ai.get("password", {}).get("type") == "secret" and ai["password"].get("transient") is True
      and ai["password"].get("optional") is True, str(ai.get("password")))
check("actual: session_token and encryption_password are optional secrets",
      all(ai.get(k, {}).get("type") == "secret" and ai[k].get("optional") is True
          for k in ("session_token", "encryption_password")))
check("actual: no profile or access setting; bind replaces them", "profile" not in ai and "access" not in ai,
      str(sorted(ai)))
check("actual: one mcp.instances entry, budget-{slug} on actual-mcp-{access}, no key",
      ac["mcp"].get("instances") == {"name": "budget-{slug}", "url": "http://actual-mcp-{access}:3000/{slug}/mcp"},
      str(ac["mcp"].get("instances")))
check("actual: read-only on every profile until bind raises one",
      ac["mcp"].get("profiles") == {"default": "ro", "browser": "ro", "api-server": "ro"}, str(ac["mcp"].get("profiles")))
check("actual: server and sync_id are strings", all(ai.get(k, {}).get("type") == "string" for k in ("server", "sync_id")))
check("actual: data.paths matches the actual-server bind mount",
      ac.get("data", {}).get("paths") == [{"env": "ACTUAL_DATA_DIR", "default": "./data/actual/server"}]
      and "${ACTUAL_DATA_DIR:-./data/actual/server}:/data" in compose, str(ac.get("data")))
check("actual: data.volumes are the two MCP caches",
      ac.get("data", {}).get("volumes") == ["actual_mcp_rw_cache", "actual_mcp_ro_cache"]
      and all(re.search(rf"^  {v}:", compose, re.M) for v in ("actual_mcp_rw_cache", "actual_mcp_ro_cache")))
check("actual: no services.<k>.volumes left", not any("volumes" in v for v in ac["services"].values()))
ac_listing = addon_store.listing(ac, Path("/nonexistent"), {})
check("actual: listing shows hooks and errors",
      ac_listing["hooks"] == ["connect", "disconnect", "init", "prepare"]
      and ac_listing["errors"] == ["bad_input", "encryption_password"],
      f"{ac_listing['hooks']} {ac_listing['errors']}")

# configure --instance with only bind keeps server and sync_id (budget.sh access).
WRITE_BIND = {"default": "rw", "browser": "rw", "api-server": "ro"}
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    addon_store.apply_instance(ac, root, "main", {"server": "https://actual.example.com", "sync_id": "abc-123"})
    addon_store.apply_instance(ac, root, "main", {"bind": WRITE_BIND})
    inst_file = root / "addons" / "actual" / "instances" / "main.json"
    stored_inst = json.loads(inst_file.read_text()) if inst_file.exists() else {}
    check("actual: configuring only bind keeps server and sync_id",
          stored_inst.get("bind") == WRITE_BIND and stored_inst.get("server") == "https://actual.example.com"
          and stored_inst.get("sync_id") == "abc-123", str(stored_inst))
    check("actual: list shows the bind", addon_store.listing(ac, root, {})["instances"]["main"].get("bind")
          == WRITE_BIND)
    for bad, needle in (({"api-server": "rw"}, "may only be ro"), ({"ops": "ro"}, "not in the manifest"),
                        ({"default": "admin"}, "must be ro or rw"), ("rw", "must map")):
        try:
            addon_store.apply_instance(ac, root, "main", {"bind": bad})
            check(f"actual: bind {bad!r} is refused", False)
        except addon_store.InputError as exc:
            check(f"actual: bind {bad!r} is refused", needle in str(exc), str(exc))
    check("actual: a refused bind leaves the stored one", json.loads(inst_file.read_text()).get("bind") == WRITE_BIND)
    try:
        addon_store.check_instance(ac, {"server": "local", "sync_id": "s", "access": "write"})
        check("actual: the removed access setting is refused", False)
    except addon_store.InputError as exc:
        check("actual: the removed access setting is refused", "unknown setting" in str(exc), str(exc))
    addon_store.check_instance(ac, {"server": "local", "sync_id": "s", "bind": {"default": "rw"}})
    check("actual: check_instance accepts bind", True)
tw_manifest = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
check("bind_problem refuses api-server for an add-on that reads personal data",
      "reads personal data" in (am.bind_problem({"api-server": "ro"}, {"api-server": "ro"}, True) or ""))
bw = json.loads((ROOT / "addons" / "bitwarden" / "addon.json").read_text())
if isinstance(bw.get("instances"), dict) and not any("instances" in e for e in am.mcp_entries(bw)):
    try:
        addon_store.check_instance(bw, {"bind": {"default": "ro"}})
        check("bind is refused on an add-on with no mcp.instances entry", False)
    except addon_store.InputError as exc:
        check("bind is refused on an add-on with no mcp.instances entry", "no MCP server per instance" in str(exc),
              str(exc))

# addon.sh enable actual works before any budget is connected (Boundary's local
# flow, and v0.3.12 installs): no row is required.
check("actual: instances block is optional", ac["instances"].get("optional") is True)
with tempfile.TemporaryDirectory() as tmp:
    ac_missing = addon_store.missing(ac, Path(tmp))
    check("actual: missing() is empty with no rows", ac_missing == [], str(ac_missing))

# --- Bitwarden accounts as instances ------------------------------------------
# addon.sh connect bitwarden runs vault.sh add --json with the values on stdin;
# the store keeps only the non-secret ones (CR 0028).
bw = json.loads((ROOT / "addons" / "bitwarden" / "addon.json").read_text())
bwi = bw.get("instances") or {}
bws = bwi.get("settings") or {}
check("bitwarden: instances block is named account and optional",
      bwi.get("name") == "account" and bwi.get("optional") is True, str(bwi.get("name")))
check("bitwarden: instance settings are the ones vault.sh add --json reads",
      sorted(bws) == sorted(["mode", "region", "url", "scope", "unlock", "client_id", "client_secret",
                             "master_password"]), str(sorted(bws)))
check("bitwarden: mode is a cloud/selfhosted choice and required",
      bws.get("mode", {}).get("type") == "choice" and bws["mode"].get("options") == ["cloud", "selfhosted"]
      and addon_store._required(bws["mode"]))
check("bitwarden: region is an optional us/eu choice",
      bws.get("region", {}).get("options") == ["us", "eu"] and bws["region"].get("optional") is True)
check("bitwarden: url is an optional url",
      bws.get("url", {}).get("type") == "url" and bws["url"].get("optional") is True)
check("bitwarden: scope defaults to folder:Agent",
      bws.get("scope", {}).get("type") == "string" and bws["scope"].get("default") == "folder:Agent")
check("bitwarden: unlock is stored or manual, default manual",
      bws.get("unlock", {}).get("options") == ["stored", "manual"] and bws["unlock"].get("default") == "manual")
check("bitwarden: client_id, client_secret and master_password are transient secrets",
      all(bws.get(k, {}).get("type") == "secret" and bws[k].get("transient") is True
          for k in ("client_id", "client_secret", "master_password")))
check("bitwarden: client_id and client_secret are required, master_password optional",
      addon_store._required(bws.get("client_id", {})) and addon_store._required(bws.get("client_secret", {}))
      and bws.get("master_password", {}).get("optional") is True)
check("bitwarden: every instance setting has a label", all(isinstance(s.get("label"), str) for s in bws.values()))
check("bitwarden: connect and disconnect are vault.sh add and remove",
      bwi.get("connect") == {"script": ["scripts/vault.sh", "add"]}
      and bwi.get("disconnect") == {"script": ["scripts/vault.sh", "remove"]}, str(bwi.get("connect")))
check("bitwarden: instances.errors are bad_input, rate_limited and broker_down",
      bwi.get("errors") == ["bad_input", "rate_limited", "broker_down"], str(bwi.get("errors")))
bw_values = {"mode": "cloud", "region": "eu", "unlock": "stored", "client_id": "user.syn",
             "client_secret": "syn-secret", "master_password": "syn-master"}
try:
    addon_store.check_instance(bw, bw_values)
    bw_checked = True
except addon_store.InputError as exc:
    bw_checked = str(exc)
check("bitwarden: a complete account passes check_instance", bw_checked is True, str(bw_checked))
for key in ("mode", "client_id", "client_secret"):
    try:
        addon_store.check_instance(bw, {k: v for k, v in bw_values.items() if k != key})
        got = "accepted"
    except addon_store.InputError as exc:
        got = exc.setting
    check(f"bitwarden: an account without {key} is refused", got == key, got)
with tempfile.TemporaryDirectory() as tmp:
    addon_store.apply_instance(bw, Path(tmp), "home", bw_values)
    d = Path(tmp) / "addons" / "bitwarden"
    kept = json.loads((d / "instances" / "home.json").read_text())
    check("bitwarden: the store keeps no secret of an account",
          kept == {"mode": "cloud", "region": "eu", "unlock": "stored"}, str(kept))
    left = sorted(p.name for p in (d / "secrets").iterdir()) if (d / "secrets").is_dir() else []
    check("bitwarden: the store writes no secret file for an account", left == [], str(left))
    check("bitwarden: an account row needs no stored secret", addon_store.missing(bw, Path(tmp)) == [],
          str(addon_store.missing(bw, Path(tmp))))
    check("bitwarden: missing() is empty with no accounts",
          addon_store.missing(bw, Path(tmp) / "none") == [])

# Endpoint instances (CR 0044 R3): the endpoint plus the template's query.
check("endpoint_url keeps the template's query",
      am.endpoint_url("http://h:1", "{setting:url}/mcp?mode=meta") == "http://h:1?mode=meta")
check("endpoint_url drops a trailing slash and appends no path",
      am.endpoint_url("http://h:1/", "http://actual-mcp-{access}:3000/{slug}/mcp") == "http://h:1")
with tempfile.TemporaryDirectory() as tmp:
    data = tw_store(Path(tmp), {"main": {"url": "http://twenty-server:3000", "access": "write",
                                         "local": True}})
    # The store writes under <root>/addons/twenty; the plan reads <data>/twenty.
    addon_store.apply_endpoint_instance(TW, Path(tmp) / "root", "shared-a",
                                        "http://host.docker.internal:45123", "read", "untrusted",
                                        {"ro": "ro-fake-shared"}, False)
    shutil.copytree(Path(tmp) / "root" / "addons" / "twenty", data / "twenty", dirs_exist_ok=True)
    ep_url = "http://host.docker.internal:45123?mode=meta"
    for label, env in (("the add-on on, TWENTY_LOCAL_ENABLED unset", {"TWENTY_MCP_ENABLED": "1"}),
                       ("the add-on off", {})):
        rows = plan_rows(data, "default", env)
        e = rows.get("crm-shared-a", [])
        check(f"endpoint instance is on at its endpoint's URL with {label}",
              e[2:6] == ["1", ep_url, "CRM_SHARED_A_KEY", str(data / "twenty" / "secrets" / "shared-a.key_ro")],
              str(e))
    check("the endpoint instance's plan line has 15 fields and field 15 is untrusted",
          len(e) == 15 and e[14] == "untrusted", str(e))
    check("an instance without a stored trust has an empty field 15",
          len(rows["crm-main"]) == 15 and rows["crm-main"][14] == "", str(rows.get("crm-main")))
    check("the add-on's own line has 15 fields and an empty field 15",
          len(rows["crm-*"]) == 15 and rows["crm-*"][14] == "", str(rows.get("crm-*")))
    (data / "twenty" / "instances" / "shared-a.json").write_text(json.dumps(
        {"endpoint": "http://host.docker.internal:45123", "access": "read", "trust": "trusted"}))
    check("a stored trusted gives an empty field 15",
          plan_rows(data, "default", {})["crm-shared-a"][14] == "")
    (data / "twenty" / "instances" / "main.json").write_text(json.dumps(
        {"url": "http://twenty-server:3000", "access": "write", "local": True, "trust": "untrusted"}))
    check("a non-endpoint instance with trust untrusted has field 15 untrusted",
          plan_rows(data, "default", {"TWENTY_MCP_ENABLED": "1", "TWENTY_LOCAL_ENABLED": "1"})["crm-main"][14] == "untrusted")
    check("with the add-on off an ordinary instance is still off, reason flag",
          rows["crm-main"][2] == "0" and rows["crm-main"][9].startswith("flag "), str(rows.get("crm-main")))
    (data / "twenty" / "instances" / "shared-a.json").write_text(json.dumps(
        {"endpoint": "http://host.docker.internal:45123", "access": "read", "trust": "untrusted"}))
    rows = plan_rows(data, "api-server", {})
    e = rows.get("crm-shared-a", [""] * 10)
    check("an endpoint instance is off on api-server with a profile reason",
          e[2] == "0" and "profile" in e[9] and "api-server" in e[9], str(e))
    rows = plan_rows(data, "api-server", TW_ON)
    check("an ordinary instance is unchanged on api-server",
          rows.get("crm-main", [""] * 3)[2] == "1", str(rows.get("crm-main")))
    (data / "twenty" / "instances" / "shared-a.json").write_text(json.dumps(
        {"endpoint": "http://host.docker.internal:45123", "access": "read", "trust": "untrusted",
         "bind": {"api-server": "ro"}}))
    check("an endpoint instance whose bind names api-server is on there at ro",
          plan_rows(data, "api-server", {})["crm-shared-a"][2] == "1")
    (data / "twenty" / "instances" / "shared-a.json").write_text(json.dumps(
        {"endpoint": "http://host.docker.internal:45123", "access": "write", "trust": "untrusted",
         "bind": {"api-server": "rw"}}))
    e = plan_rows(data, "api-server", {})["crm-shared-a"]
    check("a bind of api-server at rw keeps the bind refusal", e[2] == "0" and "ro" in e[9], str(e))
    (data / "twenty" / "instances" / "shared-a.json").write_text(json.dumps(
        {"endpoint": "http://host.docker.internal:45123", "access": "read"}))
    for flag_env, label in ((TW_ON, "on"), ({}, "off")):
        got = am.cron_fence(ROOT / "addons", flag_env, data)
        check(f"cron_fence names the endpoint instance with the add-on flag {label}",
              "crm-shared-a" in got[0] and "crm-main" not in got[0], str(got))
        check(f"cron_fence lists the endpoint instance's URL with the add-on flag {label}",
              "http://host.docker.internal:45123?mode=meta" in got[1], str(got))

# client_url and instances_view (CR 0044 R2).
for label, url, published, want in (
        ("an external URL is unchanged", "https://crm.example.com/mcp?mode=meta", {},
         "https://crm.example.com/mcp?mode=meta"),
        ("a compose service becomes its published loopback port", "http://twenty-server:3000/mcp?mode=meta",
         {"twenty-server": {3000: 3000}}, "http://127.0.0.1:3000/mcp?mode=meta"),
        ("a compose service on another host port", "http://twenty-server:3000/mcp",
         {"twenty-server": {3000: 43000}}, "http://127.0.0.1:43000/mcp"),
        ("a known compose service with nothing published is None", "http://actual-mcp-ro:3000/a/mcp",
         {"actual-mcp-ro": {}}, None),
        ("a dotless host that is not a known service is unchanged", "http://nas:8080/mcp",
         {"twenty-server": {3000: 3000}}, "http://nas:8080/mcp"),
        ("a dotless host is None when the service names are unknown", "http://nas:8080/mcp", None, None),
        ("an external host is unchanged when the service names are unknown", "https://crm.example.com/mcp", None,
         "https://crm.example.com/mcp"),
        ("a compose service with another port published is None", "http://actual-mcp-ro:3000/a/mcp",
         {"actual-mcp-ro": {8080: 8080}}, None),
        ("host.docker.internal becomes loopback", "http://host.docker.internal:45123?mode=meta", {},
         "http://127.0.0.1:45123?mode=meta")):
    check(f"client_url: {label}", addon_view.client_url(url, published) == want, str(addon_view.client_url(url, published)))

with tempfile.TemporaryDirectory() as tmp:
    data = tw_store(Path(tmp), {
        "main": {"url": "http://twenty-server:3000", "access": "write", "local": True},
        "remote": {"url": "https://crm.example.com/", "access": "write", "local": False},
        "lookup": {"url": "https://lookup.example.com", "access": "read", "trust": "untrusted"},
    })
    (data / "twenty" / "instances" / "ep.json").write_text(json.dumps(
        {"endpoint": "http://host.docker.internal:45123", "access": "read", "trust": "untrusted"}))
    (data / "twenty" / "secrets" / "ep.key_ro").write_text("ro-fake-ep")
    env = {"TWENTY_MCP_ENABLED": "1", "TWENTY_LOCAL_ENABLED": "1"}
    view = {v["slug"]: v for v in addon_view.instances_view(
        ROOT / "addons", data, "twenty", {"twenty-server": {3000: 3000}}, env)}
    check("instances_view lists every instance", sorted(view) == ["ep", "lookup", "main", "remote"], str(sorted(view)))
    r = view.get("remote", {})
    check("a hosted instance has its /mcp URL, header, scheme and levels",
          r.get("url") == "https://crm.example.com/mcp?mode=meta" and r.get("header") == "Authorization"
          and r.get("scheme") == "Bearer" and r.get("levels") == {"ro": False, "rw": True}
          and r.get("on") is True and r.get("access") == "write" and r.get("trust") == "trusted"
          and r.get("endpoint") is False, str(r))
    check("a local instance's URL is its published loopback port",
          view.get("main", {}).get("url") == "http://127.0.0.1:3000/mcp?mode=meta", str(view.get("main")))
    e = view.get("ep", {})
    check("an endpoint instance is on, untrusted, at loopback and flagged endpoint",
          e.get("url") == "http://127.0.0.1:45123?mode=meta" and e.get("trust") == "untrusted"
          and e.get("endpoint") is True and e.get("on") is True and e.get("levels") == {"ro": True, "rw": False}, str(e))
    check("a read instance uses its stored trust", view.get("lookup", {}).get("trust") == "untrusted")
    check("instances_view never holds a key value", "fake" not in json.dumps(view))
    off = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "twenty", {"twenty-server": {}}, {})}
    check("with the add-on off a hosted instance is off but keeps its URL, an endpoint instance stays on",
          off["remote"]["on"] is False and off["remote"]["url"] == "https://crm.example.com/mcp?mode=meta"
          and off["ep"]["on"] is True, str(off))
    check("with the add-on off a gated-off local instance has no URL",
          off["main"]["on"] is False and off["main"]["url"] is None, str(off["main"]))
    check("an unpublished local service gives a null URL",
          {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "twenty", {"twenty-server": {}}, env)}["main"]["url"] is None)
    check("an add-on without instances has no instance view",
          addon_view.instances_view(ROOT / "addons", data, "gptr", {}, env) == [])

# instances_view with {access} and share.listen (Actual).
with tempfile.TemporaryDirectory() as tmp:
    data = Path(tmp) / "addons"
    st = data / "actual"
    (st / "instances").mkdir(parents=True)
    (st / "share").mkdir()

    def ac_inst(slug, **fields):
        (st / "instances" / f"{slug}.json").write_text(json.dumps(
            {"server": "https://actual.example.com", "sync_id": "sync-" + slug, **fields}))

    ac_inst("plain")
    ac_inst("shared", share="rw")
    ac_inst("bound", bind={"default": "rw", "browser": "rw"})
    ac_inst("bound-ro", bind={"default": "ro"})
    (st / "share" / "ro.token").write_text("fake-ro-token")
    env = {"ACTUAL_MCP_ENABLED": "1", "ACTUAL_HOST_PORTS_ENABLED": "1"}
    pub = {"actual-mcp-ro-share": {3000: 5007}, "actual-mcp-ro": {}, "actual-mcp-rw": {}}
    av = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", pub, env)}
    check("actual: every instance is listed", sorted(av) == ["bound", "bound-ro", "plain", "shared"], str(sorted(av)))
    check("actual: ro URL is the published ro listener with the instance path",
          av["plain"]["urls"]["ro"] == "http://127.0.0.1:5007/plain/mcp", str(av["plain"]))
    check("actual: rw URL is null when its listener publishes nothing",
          all(av[s]["urls"]["rw"] is None for s in av), str({s: av[s]["urls"] for s in av}))
    check("actual: url is the instance's own level URL",
          av["plain"]["url"] == av["plain"]["urls"]["ro"], str(av["plain"]))
    check("actual: an rw-bound instance's url is its null rw URL", av["bound"]["url"] is None, str(av["bound"]))
    check("actual: header and scheme come from share.auth",
          av["plain"]["header"] == "Authorization" and av["plain"]["scheme"] == "Bearer", str(av["plain"]))
    check("actual: levels follow the token files and rw service",
          av["plain"]["levels"] == {"ro": True, "rw": False}, str(av["plain"]["levels"]))
    pub["actual-mcp-rw-share"] = {3000: 5008}
    av = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", pub, env)}
    check("actual: rw URL is null for an instance not served on rw",
          av["plain"]["urls"]["rw"] is None and av["bound-ro"]["urls"]["rw"] is None, str(av))
    check("actual: share rw serves the rw listener without a bind",
          av["shared"]["urls"]["rw"] == "http://127.0.0.1:5008/shared/mcp", str(av["shared"]))
    check("actual: a bind giving a profile rw serves the rw listener",
          av["bound"]["urls"]["rw"] == "http://127.0.0.1:5008/bound/mcp"
          and av["bound"]["url"] == av["bound"]["urls"]["rw"], str(av["bound"]))
    check("actual: a share rw instance stays ro for its own url",
          av["shared"]["url"] == "http://127.0.0.1:5007/shared/mcp", str(av["shared"]))
    (st / "share" / "rw.token").write_text("fake-rw-token")
    av = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", pub, env)}
    check("actual: rw level is true only where the budget is served on rw",
          av["shared"]["levels"] == {"ro": True, "rw": True} and av["plain"]["levels"] == {"ro": True, "rw": False},
          str({s: av[s]["levels"] for s in av}))
    check("actual: instances_view never holds a token value", "fake-" not in json.dumps(av))
    # `docker compose --profile '*' config` publishes the fronts whatever the
    # gate says, so the gate flag decides whether a level is reachable.
    off_env = {"ACTUAL_MCP_ENABLED": "1", "ACTUAL_HOST_PORTS_ENABLED": "0"}
    av = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", pub, off_env)}
    check("actual: gate 0 nulls both URLs although the fronts are published",
          all(v["urls"] == {"ro": None, "rw": None} and v["url"] is None for v in av.values()),
          str({s: av[s]["urls"] for s in av}))
    check("actual: gate 0 turns every level off although token files exist",
          all(v["levels"] == {"ro": False, "rw": False} for v in av.values()),
          str({s: av[s]["levels"] for s in av}))
    av = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", pub, {"ACTUAL_MCP_ENABLED": "1"})}
    check("actual: an unset gate counts as off", av["plain"]["urls"]["ro"] is None, str(av["plain"]))
    av = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", pub, env)}
    check("actual: gate 1 gives the URLs and levels back",
          av["shared"]["urls"]["rw"] == "http://127.0.0.1:5008/shared/mcp" and av["shared"]["levels"]["rw"] is True,
          str(av["shared"]))
    nolisten = copy.deepcopy(ACTUAL_M)
    nolisten["share"].pop("listen")
    addons2 = Path(tmp) / "addons-src"
    (addons2 / "actual").mkdir(parents=True)
    (addons2 / "actual" / "addon.json").write_text(am.canonical(nolisten))
    nl = {v["slug"]: v for v in addon_view.instances_view(addons2, data, "actual",
                                                 {"actual-mcp-ro": {3000: 6000}, "actual-mcp-rw": {}}, env)}
    check("actual: without share.listen the URL goes through client_url",
          nl["plain"]["urls"]["ro"] == "http://127.0.0.1:6000/plain/mcp" and nl["plain"]["urls"]["rw"] is None,
          str(nl["plain"]))
    # Twenty: both levels equal url.
    tdata = tw_store(Path(tmp), {"remote": {"url": "https://crm.example.com/", "access": "write", "local": False}})
    tv = addon_view.instances_view(ROOT / "addons", tdata, "twenty", {"twenty-server": {}}, {"TWENTY_MCP_ENABLED": "1"})
    check("twenty: urls are url at both levels",
          len(tv) == 1 and tv[0]["urls"] == {"ro": tv[0]["url"], "rw": tv[0]["url"]}
          and tv[0]["url"] == "https://crm.example.com/mcp?mode=meta", str(tv))

# Endpoint instances of an add-on with share.auth (Actual, CR 0052 R1): the
# credentials are stored as endpoint_ro and endpoint_rw, the entry sends
# share.auth's header, the stored access caps the level and bind picks it.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / "root"
    data = root / "addons"
    ac_ep = "http://host.docker.internal:45123"
    check("endpoint_auth of Actual is share.auth's header with the stack's secret names",
          am.endpoint_auth(ACTUAL_M, ACTUAL_M["mcp"]["instances"])
          == {"header": "Authorization", "scheme": "Bearer",
              "secret": {"ro": "endpoint_ro", "rw": "endpoint_rw"}})
    check("endpoint_auth of Twenty is its own mcp.instances.auth",
          am.endpoint_auth(TW, TW["mcp"]["instances"]) == TW["mcp"]["instances"]["auth"])
    addon_store.apply_endpoint_instance(ACTUAL_M, root, "shared-a", ac_ep, "read", "untrusted",
                                        {"ro": "ro-fake-ac"}, False)
    st = data / "actual"
    check("an Actual endpoint instance stores endpoint, access and trust",
          json.loads((st / "instances" / "shared-a.json").read_text())
          == {"endpoint": ac_ep, "access": "read", "trust": "untrusted"})
    check("an Actual endpoint instance stores its ro credential as endpoint_ro",
          (st / "secrets" / "shared-a.endpoint_ro").read_text() == "ro-fake-ac")

    def ac_rows(profile, environ):
        return {ln.split("|")[0]: ln.split("|") for ln in am.instances_plan(ROOT / "addons", data, profile, environ)
                if ln.startswith("budget-")}

    for label, env in (("the add-on off", {}), ("the add-on on", {"ACTUAL_MCP_ENABLED": "1"})):
        e = ac_rows("default", env).get("budget-shared-a", [])
        check(f"an Actual endpoint instance is on at the endpoint with its ro key and Bearer header, {label}",
              len(e) == 15 and e[2:6] == ["1", ac_ep, "BUDGET_SHARED_A_KEY", str(st / "secrets" / "shared-a.endpoint_ro")]
              and e[10:12] == ["Authorization", "Bearer"] and e[14] == "untrusted", str(e))
    try:
        addon_store.apply_endpoint_instance(ACTUAL_M, root, "shared-b", ac_ep, "write", "trusted",
                                            {"ro": "ro-fake-b"}, False)
        check("an Actual write endpoint without rw is refused", False)
    except addon_store.InputError as exc:
        check("an Actual write endpoint without rw is refused", "rw" in str(exc), str(exc))
    check("a refused Actual endpoint writes nothing", not (st / "instances" / "shared-b.json").exists())
    addon_store.apply_endpoint_instance(ACTUAL_M, root, "shared-b", ac_ep, "write", "trusted",
                                        {"ro": "ro-fake-b", "rw": "rw-fake-b"}, False)
    e = ac_rows("default", {})["budget-shared-b"]
    check("an Actual write endpoint without a bind sends ro (profiles stay read-only)",
          e[2] == "1" and e[5].endswith("shared-b.endpoint_ro"), str(e))
    addon_store.apply_endpoint_instance(ACTUAL_M, root, "shared-b", ac_ep, "write", "trusted",
                                        {"ro": "ro-fake-b", "rw": "rw-fake-b"}, True,
                                        {"default": "rw", "browser": "rw"})
    check("connect --endpoint stores the bind",
          json.loads((st / "instances" / "shared-b.json").read_text())["bind"] == {"default": "rw", "browser": "rw"})
    rows = ac_rows("default", {})
    check("an Actual write endpoint bound rw sends rw on that profile",
          rows["budget-shared-b"][5].endswith("shared-b.endpoint_rw"), str(rows["budget-shared-b"]))
    check("its rw profile gets the write tools",
          "create-transaction" in rows["budget-shared-b"][12].split(), rows["budget-shared-b"][12])
    e = ac_rows("api-server", {}).get("budget-shared-b", [""] * 10)
    check("an Actual endpoint is off on api-server without a bind naming it", e[2] == "0", str(e))
    addon_store.apply_endpoint_instance(ACTUAL_M, root, "shared-c", ac_ep, "read", "trusted",
                                        {"ro": "ro-fake-c"}, False, {"default": "rw"})
    e = ac_rows("default", {})["budget-shared-c"]
    check("a read endpoint bound rw is capped at ro",
          e[5].endswith("shared-c.endpoint_ro") and "create-transaction" not in e[12].split(), str(e))
    try:
        addon_store.apply_endpoint_instance(ACTUAL_M, root, "shared-d", ac_ep, "read", "trusted",
                                            {"ro": "x"}, False, {"nobody": "rw"})
        check("connect --endpoint refuses a bind naming an unknown profile", False)
    except addon_store.InputError as exc:
        check("connect --endpoint refuses a bind naming an unknown profile", "bind" in str(exc), str(exc))
    (st / "secrets" / "shared-c.endpoint_ro").unlink()
    e = ac_rows("default", {})["budget-shared-c"]
    check("an Actual endpoint with no stored key is off with a key reason",
          e[2] == "0" and e[9].startswith("key endpoint_ro is missing"), str(e))
    check("no plan line holds a credential", not any("fake" in ln for ln in am.instances_plan(ROOT / "addons", data, "default", {})))
    view = {v["slug"]: v for v in addon_view.instances_view(ROOT / "addons", data, "actual", {}, {})}
    a = view.get("shared-a", {})
    check("instances_view: an Actual endpoint has endpoint true, its access and both urls equal to url",
          a.get("endpoint") is True and a.get("access") == "read" and a.get("on") is True
          and a.get("url") == "http://127.0.0.1:45123" and a.get("urls") == {"ro": a.get("url"), "rw": a.get("url")}, str(a))
    check("instances_view: an Actual endpoint's header and levels are the member's own",
          a.get("header") == "Authorization" and a.get("scheme") == "Bearer"
          and a.get("levels") == {"ro": True, "rw": False}
          and view["shared-b"]["levels"] == {"ro": True, "rw": True} and view["shared-b"]["access"] == "write",
          str({s: (v["levels"], v["access"]) for s, v in view.items()}))
    check("instances_view holds no credential", "fake" not in json.dumps(view))
    got = am.cron_fence(ROOT / "addons", {}, data)
    check("cron_fence names the Actual endpoint and its URL",
          "budget-shared-a" in got[0] and ac_ep in got[1], str(got))
    addon_store.remove_instance(ACTUAL_M, root, "shared-b")
    check("removing an Actual endpoint deletes its file and credentials",
          not (st / "instances" / "shared-b.json").exists() and not list((st / "secrets").glob("shared-b.*")))

# sync-profiles.sh --addon-table (read by setup.sh and doctor.sh) lists the same
# flag rows the manifests declare: builtin first, then its gates.
def manifest_flag_rows() -> list[str]:
    rows = []
    # The shell glob sorts whole path strings, Path sorts by component.
    for path in sorted((ROOT / "addons").glob("*/addon.json"), key=str):
        m = json.loads(path.read_text())
        for b in [m["builtin"], *m.get("gates", [])]:
            rows.append(f"{b['flag']} {b['profile']} {1 if b['seed'] else 0}")
    return rows


def test_addon_table_matches_manifests() -> None:
    r = subprocess.run(["bash", str(ROOT / "scripts" / "sync-profiles.sh"), "--addon-table"],
                       capture_output=True, text=True, cwd=ROOT)
    check("sync-profiles.sh --addon-table lists the manifests' flag rows",
          r.returncode == 0 and r.stdout.splitlines() == manifest_flag_rows(),
          f"exit {r.returncode}: {r.stderr.strip()[:200]}")


def test_env_example_lists_addon_flags() -> None:
    text = (ROOT / ".env.example").read_text()
    missing = [row.split()[0] for row in manifest_flag_rows()
               if not re.search(rf"^#? ?{re.escape(row.split()[0])}=", text, re.M)]
    check(".env.example has a line for every add-on flag", not missing, ", ".join(missing))


def test_services_subcommand() -> None:
    def run(short: str):
        return subprocess.run([sys.executable, str(ROOT / "scripts/lib/addon_manifest.py"), "services",
                               str(ROOT / "addons"), short], capture_output=True, text=True)
    r = run("caldav")
    check("services prints the compose names of an add-on", r.returncode == 0 and r.stdout == "caldav-mcp\n",
          f"exit {r.returncode}: {r.stdout!r} {r.stderr.strip()[:200]}")
    r = run("sql")
    check("services keeps manifest order", r.stdout.splitlines() == ["sql-mcp-ro", "sql-mcp-rw"], repr(r.stdout))
    r = run("nope")
    check("services exits 1 for a missing manifest", r.returncode == 1 and r.stdout == "" and "nope" in r.stderr,
          f"exit {r.returncode}: {r.stderr.strip()[:200]}")


test_addon_table_matches_manifests()
test_services_subcommand()
test_env_example_lists_addon_flags()

if failures:
    print(f"{failures} failed")
    sys.exit(1)
print("all add-on manifest checks passed")
