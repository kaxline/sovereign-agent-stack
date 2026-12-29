#!/usr/bin/env python3
"""Assert compose gives each service only its own secret names.

Runs `docker compose config` with every profile compose defines and compares
environment key names. It does not print secret values.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import compose_config  # noqa: E402
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# Every profile compose defines, so a service in a new profile is checked
# without editing this file.
PROFILES = compose_config.all_profiles()

# Secret-bearing environment keys, and the services allowed to carry them.
# An empty set means the key must not appear on any service.
SECRET_KEYS = {
    "POSTGRES_PASSWORD": {"postgres-db", "twenty-db"},
    "DB_ADMIN_PASSWORD": set(),
    "PGPASSWORD": {"db-provision"},
    "DB_AGENT_RO_PASSWORD": {"db-provision"},
    "DB_AGENT_RW_PASSWORD": {"db-provision"},
    "DATABASE_URI": {"sql-mcp-ro", "sql-mcp-rw"},
    # From compose/postgres/services/vikunja.env (env_file) when it exists.
    "DB_SERVICE_PASSWORD": {"vikunja"},
    "DATABASE_URL": {"vikunja"},
    "VIKUNJA_DATABASE_PASSWORD": {"vikunja"},
    "VIKUNJA_SECRET": set(),
    "VIKUNJA_SERVICE_SECRET": {"vikunja"},
    # Twenty (crm profile). The stack-level names never reach a container;
    # Twenty's own names carry them to the server and worker only.
    "TWENTY_ENCRYPTION_KEY": set(),
    "TWENTY_DB_PASSWORD": set(),
    "TWENTY_PASSWORD": set(),
    "ENCRYPTION_KEY": {"twenty-server", "twenty-worker"},
    "PG_DATABASE_URL": {"twenty-server", "twenty-worker"},
    # Actual Budget credentials: each budget's session token is a file under
    # <data root>/addons/actual/secrets, so no service carries these.
    "ACTUAL_PASSWORD": set(),
    "ACTUAL_SESSION_TOKEN": set(),
    "ACTUAL_BUDGET_ENCRYPTION_PASSWORD": set(),
    "BEARER_TOKEN": set(),
    "MESSAGES_WEBHOOK_SECRET": {"messages-mcp", "hermes-api-bootstrap", "hermes-browser-bootstrap"},
    # n8n stores its data in SQLite; no service gets n8n Postgres settings.
    "DB_POSTGRESDB_PASSWORD": set(),
    "N8N_ENCRYPTION_KEY": {"n8n", "n8n-import"},
    "N8N_USER_MANAGEMENT_JWT_SECRET": {"n8n", "n8n-import"},
    "NEO4J_PASSWORD": {"lightrag", "n8n-import"},
    "LIGHTRAG_API_KEY": {"lightrag", "n8n-import"},
    # LightRAG WebUI sign-in: compose passes them as AUTH_ACCOUNTS and
    # TOKEN_SECRET.
    "LIGHTRAG_WEBUI_PASSWORD": set(),
    "LIGHTRAG_TOKEN_SECRET": set(),
    "AUTH_ACCOUNTS": {"lightrag"},
    "TOKEN_SECRET": {"lightrag"},
    "OPENCODE_SERVER_PASSWORD": {"opencode", "opencode-mcp"},
    # client-gateway signs in to the dashboard as the user, with the same
    # password hermes takes through the BASIC_AUTH name.
    "HERMES_DASHBOARD_PASSWORD": {"client-gateway"},
    "CLIENT_API_TOKEN": {"client-gateway"},
    "HERMES_DASHBOARD_AUTH_SECRET": set(),
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD": {"hermes"},
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET": {"hermes"},
    "HERMES_DASHBOARD_HANDOFF_SECRET": {"hermes"},
    "SEARXNG_SECRET": set(),
    "SEARCH_GATE_FALLBACK_AUTH": {"search-gate"},
    "BUZZ_OPERATOR_PRIVATE_KEY": set(),
    "API_SERVER_KEY": {"hermes-webui"},
    "LLM_BINDING_API_KEY": {"llm-proxy", "lightrag"},
    "LIGHTRAG_LLM_BINDING_API_KEY": {"llm-proxy"},
    "EMBEDDING_BINDING_API_KEY": {"llm-proxy", "lightrag"},
    "OPENAI_API_KEY": {"gpt-researcher", "gptr-mcp"},
    "LLM_PROXY_ADMIN_TOKEN": {"llm-proxy"},
    # signal-cli's own account number, which its daemon command also names.
    "SIGNAL_ACCOUNT": {"signal-cli"},
    "SIGNAL_ALLOWED_USERS": set(),
    "SIGNAL_HOME_CHANNEL": set(),
    "SIGNAL_HTTP_URL": set(),
    # bw reads these from its environment; the broker hands them to bw only
    # in the child process it starts, so no container carries them.
    "BW_CLIENTID": set(),
    "BW_CLIENTSECRET": set(),
    "BW_PASSWORD": set(),
    "BW_SESSION": set(),
}

# hermes-worker may carry only these. Any other key, including a secret, fails.
WORKER_ENV = {"HERMES_UID", "HERMES_GID", "TZ"}

# bitwarden-broker runs on the internal credentials and browser networks and
# may carry only these.
BROKER_ENV = {
    "BITWARDEN_INSTANCES_DIR",
    "BITWARDEN_DATA_DIR",
    "BITWARDEN_SECRETS_DIR",
    "BITWARDEN_SYNC_MINUTES",
    "BITWARDEN_ITEMS_SYNC_SECONDS",
    "BITWARDEN_IDLE_LOCK_MINUTES",
    "BITWARDEN_LISTEN",
    "BITWARDEN_API_TOKEN_FILE",
    "BROWSER_PROVIDERS",
    "BITWARDEN_SYNC_SOCKET",
    "BITWARDEN_SIGNIN_SOCKET",
    "NODE_EXTRA_CA_CERTS",
}
# bitwarden-signin (the sign-in Chromium) may carry only these, all of them.
SIGNIN_ENV = {
    "BITWARDEN_SIGNIN_SOCKET",
    "BITWARDEN_SIGNIN_IDLE_MINUTES",
    "BITWARDEN_SIGNIN_ACTION_SECONDS",
}
# Actual Budget services may carry only these keys. The MCP containers get
# their credentials from the /app/.env file, never from the environment.
ACTUAL_ENV = {
    "actual-server": set(),
    "actual-mcp-rw": {"ACTUAL_SYNC_TTL_MS", "ACTUAL_DATA_DIR"},
    "actual-mcp-ro": {"ACTUAL_SYNC_TTL_MS", "ACTUAL_DATA_DIR"},
}
# The only ACTUAL_* key any other service may carry: the add-on's flag.
ACTUAL_BOOTSTRAP_KEYS = {"ACTUAL_MCP_ENABLED"}
ACTUAL_BOOTSTRAPS = {"hermes-api-bootstrap", "hermes-browser-bootstrap"}

# Keys that must still be present after the allowlist, so a drop is caught.
REQUIRED = {
    "lightrag": {"NEO4J_PASSWORD", "LIGHTRAG_API_KEY", "AUTH_ACCOUNTS", "TOKEN_SECRET"},
    "n8n": {"N8N_ENCRYPTION_KEY", "N8N_USER_MANAGEMENT_JWT_SECRET"},
    "n8n-import": {
        "N8N_ENCRYPTION_KEY",
        "N8N_USER_MANAGEMENT_JWT_SECRET",
        "LIGHTRAG_API_KEY",
        "NEO4J_PASSWORD",
    },
    "hermes": {
        "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
        "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
        "HERMES_BUZZ_ENABLED",
        "SEARXNG_URL",
    },
    "opencode": {"OPENCODE_SERVER_PASSWORD"},
    "client-gateway": {"CLIENT_API_TOKEN", "HERMES_DASHBOARD_PASSWORD"},
    "signal-cli": {"SIGNAL_ACCOUNT"},
    "opencode-mcp": {"OPENCODE_SERVER_PASSWORD"},
    "gpt-researcher": {"OPENAI_API_KEY"},
    "gptr-mcp": {"OPENAI_API_KEY"},
    "llm-proxy": {
        "LLM_BINDING_API_KEY",
        "LIGHTRAG_LLM_BINDING_API_KEY",
        "EMBEDDING_BINDING_API_KEY",
        "LLM_PROXY_ADMIN_TOKEN",
    },
    "postgres-db": {"POSTGRES_PASSWORD"},
    "db-provision": {"PGPASSWORD", "DB_AGENT_RO_PASSWORD", "DB_AGENT_RW_PASSWORD"},
    "sql-mcp-ro": {"DATABASE_URI"},
    "sql-mcp-rw": {"DATABASE_URI"},
    "hermes-webui": {"API_SERVER_KEY"},
    "vikunja": {"VIKUNJA_SERVICE_SECRET"},
    "twenty-server": {"ENCRYPTION_KEY", "PG_DATABASE_URL"},
    "twenty-worker": {"ENCRYPTION_KEY", "PG_DATABASE_URL"},
    "twenty-db": {"POSTGRES_PASSWORD"},
    "actual-mcp-rw": {"ACTUAL_SYNC_TTL_MS", "ACTUAL_DATA_DIR"},
    "actual-mcp-ro": {"ACTUAL_SYNC_TTL_MS", "ACTUAL_DATA_DIR"},
    "hermes-api-bootstrap": {"ACTUAL_MCP_ENABLED"},
    "hermes-browser-bootstrap": {"ACTUAL_MCP_ENABLED"},
}

# Clients may carry these names only when the value is the placeholder.
# The real keys are interpolated on llm-proxy.
PLACEHOLDER = "local-llm"
PLACEHOLDER_ON = {
    "lightrag": {"LLM_BINDING_API_KEY", "EMBEDDING_BINDING_API_KEY"},
    "gpt-researcher": {"OPENAI_API_KEY"},
    "gptr-mcp": {"OPENAI_API_KEY"},
}


def env_map(service: dict) -> dict:
    raw = service.get("environment") or {}
    if isinstance(raw, dict):
        return {str(key): value for key, value in raw.items()}
    mapped = {}
    for item in raw:
        if not isinstance(item, str):
            continue
        if "=" in item:
            key, value = item.split("=", 1)
            mapped[key] = value
        else:
            mapped[item] = None
    return mapped


def load_config() -> dict:
    # A local .env must not hide the worker allowlist. ssh is the default layout.
    return compose_config.render(PROFILES, {"HERMES_TERMINAL_BACKEND": "ssh"})


def check_secrets(services: dict) -> list[str]:
    errors = []
    for name, service in services.items():
        keys = set(env_map(service))
        for key in sorted(keys & SECRET_KEYS.keys()):
            allowed = SECRET_KEYS[key]
            if name not in allowed:
                errors.append(f"{name} environment includes {key}")
        missing = REQUIRED.get(name, set()) - keys
        for key in sorted(missing):
            errors.append(f"{name} environment is missing {key}")
    for name in REQUIRED:
        if name not in services:
            errors.append(f"service {name} missing from compose config")
    hermes_env = env_map(services.get("hermes") or {})
    if "SEARXNG_URL" in hermes_env and hermes_env["SEARXNG_URL"] not in ("", None):
        errors.append("hermes SEARXNG_URL must be empty")
    return errors


def check_actual(services: dict) -> list[str]:
    errors = []
    for name, allowed in ACTUAL_ENV.items():
        service = services.get(name)
        if not service:
            errors.append(f"service {name} missing from compose config")
            continue
        for key in sorted(set(env_map(service)) - allowed):
            errors.append(f"{name} environment includes {key}")
        if service.get("env_file"):
            errors.append(f"{name} has an env_file; credentials go through /app/.env")
    for name, service in services.items():
        if name in ACTUAL_ENV:
            continue
        actual_keys = {k for k in env_map(service) if k.startswith("ACTUAL_")}
        allowed = ACTUAL_BOOTSTRAP_KEYS if name in ACTUAL_BOOTSTRAPS else set()
        for key in sorted(actual_keys - allowed):
            errors.append(f"{name} environment includes {key}")
    return errors


# The email add-on. The two MCP servers hold no password and sit on the
# internal email network with hermes; the indexer and outbox hold the
# passwords (as files under /run/addon/secrets, never in the environment) and
# sit alone on email-egress.
EMAIL_ENV = {
    "email-indexer": set(),
    "email-outbox": set(),
    "email-mcp": {"MAIL_INDEX_PATH", "MCP_HOST", "MCP_PORT"},
    "email-drafts-mcp": {"MAIL_DRAFTS_PATH", "MCP_HOST", "MCP_PORT"},
}
EMAIL_NETS = {
    "email-indexer": {"email-egress"},
    "email-outbox": {"email-egress"},
    "email-mcp": {"email"},
    "email-drafts-mcp": {"email"},
}
EMAIL_BOOTSTRAP_KEYS = {"EMAIL_ENABLED", "EMAIL_DRAFTS_ENABLED"}
# The email-alias add-on's flag (addons/email-alias) shares the EMAIL_ prefix.
EMAIL_ALIAS_KEYS = {"EMAIL_ALIAS_ENABLED"}
EMAIL_BOOTSTRAPS = {"hermes-api-bootstrap", "hermes-browser-bootstrap"}
# The only services that may mount data/addons/email/secrets.
EMAIL_SECRET_MOUNTERS = {"email-indexer", "email-outbox"}


def check_email(services: dict, networks: dict) -> list[str]:
    errors = []
    email_net = networks.get("email")
    if not email_net:
        errors.append("network email missing from compose config")
    elif not email_net.get("internal"):
        errors.append("network email must be internal")
    if "email-egress" not in networks:
        errors.append("network email-egress missing from compose config")
    for name, allowed in EMAIL_ENV.items():
        service = services.get(name)
        if not service:
            errors.append(f"service {name} missing from compose config")
            continue
        for key in sorted(set(env_map(service)) - allowed):
            errors.append(f"{name} environment includes {key}")
        for key in sorted(allowed - set(env_map(service))):
            errors.append(f"{name} environment is missing {key}")
        if service.get("env_file"):
            errors.append(f"{name} has an env_file")
        if service.get("ports"):
            errors.append(f"{name} publishes a host port")
        nets = set(service.get("networks") or {})
        if nets != EMAIL_NETS[name]:
            errors.append(f"{name} networks are {sorted(nets)}, want {sorted(EMAIL_NETS[name])}")
    for name, service in services.items():
        nets = set(service.get("networks") or {})
        if name not in EMAIL_ENV and "email-egress" in nets:
            errors.append(f"{name} joins email-egress, which only the email indexer and outbox may")
        if name not in EMAIL_ENV and name != "hermes" and "email" in nets:
            errors.append(f"{name} joins the email network")
        if name not in EMAIL_SECRET_MOUNTERS:
            for vol in service.get("volumes") or []:
                source = vol.get("source", "") if isinstance(vol, dict) else str(vol).split(":", 1)[0]
                if "addons/email/secrets" in source:
                    errors.append(f"{name} mounts {source}; only email-indexer and email-outbox may")
        if name in EMAIL_ENV:
            continue
        keys = {k for k in env_map(service) if k.startswith("EMAIL_")}
        allowed = EMAIL_BOOTSTRAP_KEYS | EMAIL_ALIAS_KEYS if name in EMAIL_BOOTSTRAPS else set()
        for key in sorted(keys - allowed):
            errors.append(f"{name} environment includes {key}")
        if name in EMAIL_BOOTSTRAPS:
            for key in sorted(EMAIL_BOOTSTRAP_KEYS - keys):
                errors.append(f"{name} environment is missing {key}")
    return errors


# The detector add-on. detector holds the provider keys (files under
# /run/addon/secrets) and the bearer token; :8000 takes requests without a
# token, so only detector-mcp shares its network. hermes reaches detector-mcp
# on detector-agent and never joins detector. The host port is 127.0.0.1 only.
DETECTOR_ENV = {
    "detector": set(),
    "detector-mcp": {"DETECTOR_BACKEND_URL", "MCP_HOST", "MCP_PORT"},
}
DETECTOR_NETS = {
    "detector": {"detector", "detector-egress"},
    "detector-mcp": {"detector", "detector-agent"},
}
DETECTOR_BOOTSTRAP_KEYS = {"DETECTOR_ENABLED", "DETECTOR_AGENT_ENABLED"}


def check_detector(services: dict, networks: dict) -> list[str]:
    errors = []
    for net in ("detector", "detector-agent"):
        if not networks.get(net):
            errors.append(f"network {net} missing from compose config")
        elif not networks[net].get("internal"):
            errors.append(f"network {net} must be internal")
    if "detector-egress" not in networks:
        errors.append("network detector-egress missing from compose config")
    for name, allowed in DETECTOR_ENV.items():
        service = services.get(name)
        if not service:
            errors.append(f"service {name} missing from compose config")
            continue
        env = set(env_map(service))
        for key in sorted(env - allowed):
            errors.append(f"{name} environment includes {key}")
        for key in sorted(allowed - env):
            errors.append(f"{name} environment is missing {key}")
        if service.get("env_file"):
            errors.append(f"{name} has an env_file")
        nets = set(service.get("networks") or {})
        if nets != DETECTOR_NETS[name]:
            errors.append(f"{name} networks are {sorted(nets)}, want {sorted(DETECTOR_NETS[name])}")
    if services.get("detector-mcp", {}).get("ports"):
        errors.append("detector-mcp publishes a host port")
    ports = services.get("detector", {}).get("ports") or []
    if len(ports) != 1:
        errors.append(f"detector publishes {len(ports)} ports, want 1")
    for port in ports:
        if not isinstance(port, dict) or port.get("host_ip") != "127.0.0.1" or str(port.get("target")) != "8001":
            errors.append(f"detector must publish only 127.0.0.1:<port>:8001, got {port}")
    for name, service in services.items():
        nets = set(service.get("networks") or {})
        if name not in DETECTOR_ENV and nets & {"detector", "detector-egress"}:
            errors.append(f"{name} joins {sorted(nets & {'detector', 'detector-egress'})}")
        if name not in DETECTOR_ENV and name != "hermes" and "detector-agent" in nets:
            errors.append(f"{name} joins the detector-agent network")
        if name != "detector":
            for vol in service.get("volumes") or []:
                source = vol.get("source", "") if isinstance(vol, dict) else str(vol).split(":", 1)[0]
                if "addons/detector/secrets" in source:
                    errors.append(f"{name} mounts {source}; only detector may")
        if name in DETECTOR_ENV:
            continue
        keys = {k for k in env_map(service) if k.startswith("DETECTOR_")}
        allowed = DETECTOR_BOOTSTRAP_KEYS if name in EMAIL_BOOTSTRAPS else set()
        for key in sorted(keys - allowed):
            errors.append(f"{name} environment includes {key}")
        if name in EMAIL_BOOTSTRAPS:
            for key in sorted(DETECTOR_BOOTSTRAP_KEYS - keys):
                errors.append(f"{name} environment is missing {key}")
    if "detector-agent" not in set(services.get("hermes", {}).get("networks") or {}):
        errors.append("hermes is not on detector-agent")
    return errors


def check_proxy(services: dict) -> list[str]:
    errors = []
    service = services.get("llm-proxy")
    if not service:
        return ["service llm-proxy missing from compose config"]
    env = env_map(service)
    for name, keys in PLACEHOLDER_ON.items():
        client = env_map(services.get(name) or {})
        for key in sorted(keys):
            if key in client and client[key] != PLACEHOLDER:
                errors.append(f"{name} {key} must be the placeholder {PLACEHOLDER}")
    published = []
    for port in service.get("ports") or []:
        if not isinstance(port, dict):
            errors.append("llm-proxy has an unparsed published port")
            continue
        try:
            target = int(port.get("target"))
        except (TypeError, ValueError):
            errors.append("llm-proxy has an unparsed published port")
            continue
        published.append(target)
        if target == 4000:
            errors.append("llm-proxy publishes the inference port")
    if 4001 not in published:
        errors.append("llm-proxy admin port is not published")
    if "LLM_PROXY_ADMIN_TOKEN" in env and not env["LLM_PROXY_ADMIN_TOKEN"]:
        errors.append("llm-proxy admin token is empty")
    return errors


def check_worker(services: dict) -> list[str]:
    errors = []
    service = services.get("hermes-worker")
    if not service:
        return ["service hermes-worker missing from compose config"]
    keys = set(env_map(service))
    for key in sorted(keys - WORKER_ENV):
        errors.append(f"hermes-worker environment includes {key}")
    for key in sorted(SECRET_KEYS):
        if key in keys:
            errors.append(f"hermes-worker environment includes secret {key}")
    if service.get("ports"):
        errors.append("hermes-worker publishes a host port")
    return errors


def check_broker(services: dict) -> list[str]:
    service = services.get("bitwarden-broker")
    if not service:
        return ["service bitwarden-broker missing from compose config"]
    keys = set(env_map(service))
    errors = [f"bitwarden-broker environment includes {key}" for key in sorted(keys - BROKER_ENV)]
    errors += [f"bitwarden-broker environment is missing {key}" for key in sorted(BROKER_ENV - keys)]
    if service.get("env_file"):
        errors.append("bitwarden-broker reads an env_file")
    return errors


def check_signin(services: dict) -> list[str]:
    service = services.get("bitwarden-signin")
    if not service:
        return ["service bitwarden-signin missing from compose config"]
    keys = set(env_map(service))
    errors = [f"bitwarden-signin environment includes {key}" for key in sorted(keys - SIGNIN_ENV)]
    errors += [f"bitwarden-signin environment is missing {key}" for key in sorted(SIGNIN_ENV - keys)]
    if service.get("env_file"):
        errors.append("bitwarden-signin reads an env_file")
    return errors


def check_loopback(services: dict) -> list[str]:
    errors = []
    for name, service in services.items():
        for port in service.get("ports") or []:
            if not isinstance(port, dict):
                errors.append(f"{name} has an unparsed published port")
                continue
            host_ip = port.get("host_ip")
            target = port.get("target")
            if host_ip != "127.0.0.1":
                errors.append(
                    f"{name} publishes {target} without a 127.0.0.1 bind"
                )
    return errors


# The shared Postgres and its SQL MCP sidecars live on the internal db network
# only, publish nothing, and hermes is the sole bridge from the default network.
DB_ONLY = {"postgres-db", "db-provision", "sql-mcp-ro", "sql-mcp-rw"}
# Services on both default and db. An integration that stores data and needs
# the internet goes here; one that needs neither goes in DB_ONLY.
DB_BRIDGES = {"hermes", "vikunja"}
# Networks a DB_BRIDGES service joins besides default and db. hermes is on
# vault, the internal network the Bitwarden broker reaches the local Vaultwarden
# through, on budget for the Actual Budget MCPs, and on email for email-mcp and
# email-drafts-mcp.
BRIDGE_EXTRA_NETS = {"hermes": {"budget", "email", "vault", "detector-agent", "browser",
                                "credentials"}}


def check_db_network(services: dict, networks: dict) -> list[str]:
    errors = []
    db_net = next((net for key, net in networks.items() if key == "db"), None)
    if not db_net:
        return ["network db missing from compose config"]
    if not db_net.get("internal"):
        errors.append("network db must be internal")
    for name in sorted(DB_ONLY):
        service = services.get(name)
        if not service:
            errors.append(f"service {name} missing from compose config")
            continue
        if service.get("ports"):
            errors.append(f"{name} publishes a host port")
        nets = set(service.get("networks") or {})
        if nets != {"db"}:
            errors.append(f"{name} networks are {sorted(nets)}, want ['db']")
    for name in sorted(DB_BRIDGES):
        nets = set((services.get(name) or {}).get("networks") or {})
        want = {"default", "db"} | BRIDGE_EXTRA_NETS.get(name, set())
        if nets != want:
            errors.append(f"{name} networks are {sorted(nets)}, want {sorted(want)}")
    for name, service in services.items():
        if name in DB_ONLY or name in DB_BRIDGES:
            continue
        if "db" in set(service.get("networks") or {}):
            errors.append(f"{name} joins the db network; add it to DB_ONLY or DB_BRIDGES on purpose")
    return errors


# n8n and n8n-import must read one SQLite store, or the import's "database
# exists" check looks somewhere n8n never reads.
N8N_HOME = "/home/node/.n8n"

# Keys from the x-n8n anchor that both services must keep. A service-level
# environment list replaces the anchor's, which once sent n8n's diagnostics
# to n8n and dropped the workflow URLs.
N8N_SHARED_ENV = {
    "N8N_DIAGNOSTICS_ENABLED": "false",
    "N8N_PERSONALIZATION_ENABLED": "false",
    "LIGHTRAG_URL": "http://lightrag:9621",
    "NEO4J_HTTP_URL": "http://neo4j:7474",
    "SEARXNG_URL": "http://searxng:8080",
}


def n8n_home_source(service: dict) -> str | None:
    for vol in service.get("volumes") or []:
        if isinstance(vol, dict) and vol.get("target") == N8N_HOME:
            return vol.get("source")
    return None


def check_n8n_store(services: dict) -> list[str]:
    errors = []
    sources = {}
    for name in ("n8n", "n8n-import"):
        service = services.get(name)
        if not service:
            errors.append(f"service {name} missing from compose config")
            continue
        env = env_map(service)
        if env.get("DB_TYPE") != "sqlite":
            errors.append(f"{name} DB_TYPE is {env.get('DB_TYPE')!r}, want 'sqlite'")
        for key in sorted(k for k in env if k.startswith("DB_POSTGRESDB_")):
            errors.append(f"{name} environment includes {key}")
        for key, want in sorted(N8N_SHARED_ENV.items()):
            if env.get(key) != want:
                errors.append(f"{name} {key} is {env.get(key)!r}, want {want!r}")
        sources[name] = n8n_home_source(service)
        if not sources[name]:
            errors.append(f"{name} does not mount {N8N_HOME}")
    if len(set(sources.values())) > 1:
        errors.append(f"n8n and n8n-import mount different {N8N_HOME}: {sources}")
    return errors


# The Home Assistant add-on runs no service. Its store holds the tokens, which
# only the bootstraps read.
HOME_ASSISTANT_MOUNTERS = {"hermes-api-bootstrap", "hermes-browser-bootstrap"}


def check_home_assistant(services: dict) -> list[str]:
    errors = []
    mounted = {}
    flagged = set()
    for name, service in services.items():
        for volume in service.get("volumes") or []:
            if "addons/home-assistant" in str(volume.get("source", "")):
                mounted[name] = volume.get("read_only", False)
        if "HOME_ASSISTANT_ENABLED" in env_map(service):
            flagged.add(name)
    # Without the flag a bootstrap registers no home and says nothing.
    if flagged != HOME_ASSISTANT_MOUNTERS:
        errors.append(f"HOME_ASSISTANT_ENABLED is passed to {sorted(flagged)}, want {sorted(HOME_ASSISTANT_MOUNTERS)}")
    if set(mounted) != HOME_ASSISTANT_MOUNTERS:
        errors.append(f"data/addons/home-assistant is mounted by {sorted(mounted)}, "
                      f"want {sorted(HOME_ASSISTANT_MOUNTERS)}")
    errors += [f"{name} mounts data/addons/home-assistant read-write" for name, ro in mounted.items() if not ro]
    return errors


def main() -> None:
    config = load_config()
    services = config.get("services") or {}
    errors = check_secrets(services) + check_worker(services) + check_proxy(services) + check_loopback(services)
    errors += check_broker(services)
    errors += check_signin(services)
    errors += check_db_network(services, config.get("networks") or {})
    errors += check_n8n_store(services)
    errors += check_actual(services)
    errors += check_email(services, config.get("networks") or {})
    errors += check_detector(services, config.get("networks") or {})
    errors += check_home_assistant(services)
    checks = Checks()
    for err in errors:
        checks.fail(err)
    checks.finish(
        f"OK compose env allowlists ({len(services)} services, profiles={PROFILES})"
    )


if __name__ == "__main__":
    main()
