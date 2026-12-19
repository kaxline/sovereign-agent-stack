"""Vikunja API helpers for the todo add-on, and the minting of Hermes' two MCP
tokens. scripts/todo.sh init runs main() through stack_python.

Importable: login(), permission_maps(), create_token(), mint_token() and delete_tokens() take a
base URL and a JWT and know nothing of the environment, so scripts/lib/vikunja_keys.py
(member keys) can reuse them. Failures raise VikunjaError.

main() reads VK_BASE, VK_USER, VK_PASS, VK_TITLE_RW, VK_TITLE_RO and VK_OUT from
the environment, so the password stays off argv. It writes the tokens to
VK_OUT/token_rw and VK_OUT/token_ro (a directory the caller made, files 0600)
and prints only LOG lines for todo.sh to show; no token reaches stdout.
Tested by scripts/test-vikunja-tokens.py.
"""

import json
import os
import sys
import urllib.error
import urllib.request

# Vikunja requires an expiry. Far enough out that nothing silently breaks;
# rotate by re-running make todo-init.
EXPIRES = "2099-12-31T00:00:00Z"


class VikunjaError(Exception):
    """A failed call. status is the HTTP status when the server answered;
    unreachable is True when it didn't, and reason is urlopen's reason then
    (an ssl.SSLCertVerificationError for a certificate that didn't verify)."""

    def __init__(self, message, status=None, unreachable=False, reason=None):
        super().__init__(message)
        self.status = status
        self.unreachable = unreachable
        self.reason = reason


def call(base, method, path, body=None, token=None):
    req = urllib.request.Request(base + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=30) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise VikunjaError(f"{method} {path} failed: HTTP {exc.code} {detail}", status=exc.code) from None
    except urllib.error.URLError as exc:
        raise VikunjaError(f"cannot reach Vikunja at {base}: {exc.reason}", unreachable=True,
                           reason=exc.reason) from None
    return json.loads(raw) if raw else None


def login(base, username, password):
    """A short-lived JWT for the account."""
    return call(base, "POST", "/api/v1/login", {
        "username": username,
        "password": password,
        "long_token": False,
    })["token"]


def permission_maps(base, jwt):
    """(rw, ro): the permission maps of Hermes' read/write and read-only tokens,
    for this server's version."""
    # Presets from the server: "typed" is what the Settings -> MCP page offers as
    # the everyday read/write set (tasks, projects, labels, comments, assignees).
    typed = (call(base, "GET", "/api/v2/mcp/info", token=jwt).get("presets") or {}).get("typed") or {}
    if not typed.get("tasks"):
        raise VikunjaError("this Vikunja has no MCP presets; it needs 2.7.0 or later")
    rw = {group: list(actions) for group, actions in typed.items()}
    ro = {}
    for group, actions in typed.items():
        reads = [a for a in actions if a in ("read_all", "read_one")]
        if reads:
            ro[group] = reads
    # The preset leaves out kanban: project views and their buckets. Both tokens
    # read them; the read/write one also creates, renames and deletes buckets and
    # moves tasks between them. Views themselves stay read-only on both.
    # Bucket permission keys are looked up by route: Vikunja 2.7.1 renamed them,
    # and "views_buckets_tasks" went from the POST that moves a task (2.7.0) to
    # the GET that lists bucket tasks (2.8.0).
    project_routes = (call(base, "GET", "/api/v1/routes", token=jwt) or {}).get("projects") or {}

    def bucket_key(method, suffix):
        for key, route in project_routes.items():
            if route.get("method") == method and route.get("path", "").endswith(suffix):
                return key
        raise VikunjaError(f"this Vikunja has no {method} route ending in {suffix}")

    bucket_reads = [
        bucket_key("GET", "/views/:view/buckets"),
        bucket_key("GET", "/views/:view/buckets/tasks"),
    ]
    bucket_writes = [
        bucket_key("PUT", "/views/:view/buckets"),
        bucket_key("POST", "/buckets/:bucket"),
        bucket_key("DELETE", "/buckets/:bucket"),
        bucket_key("POST", "/buckets/:bucket/tasks"),
    ]
    for perms, extra in ((rw, bucket_reads + bucket_writes), (ro, bucket_reads)):
        projects = perms.setdefault("projects", [])
        projects.extend(a for a in extra if a not in projects)
        perms["projects_views"] = ["read_all", "read_one"]
        perms["projects_views_tasks"] = ["read_all"]
    rw["mcp"] = ["access"]
    ro["mcp"] = ["access"]
    return rw, ro


def create_token(base, jwt, title, perms):
    """Create an API token; returns Vikunja's answer (id, title, token)."""
    return call(base, "PUT", "/api/v1/tokens",
                {"title": title, "expires_at": EXPIRES, "permissions": perms}, token=jwt)


def mint_token(base, jwt, title, perms):
    """Create an API token; returns its value."""
    return create_token(base, jwt, title, perms)["token"]


def delete_tokens(base, jwt, titles):
    """Delete every token whose title is in TITLES; returns the titles deleted."""
    gone = []
    for tok in call(base, "GET", "/api/v1/tokens", token=jwt) or []:
        if tok.get("title") in titles:
            call(base, "DELETE", f"/api/v1/tokens/{tok['id']}", token=jwt)
            gone.append(tok["title"])
    return gone


def _write_secret(directory, name, value):
    fd = os.open(os.path.join(directory, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(value)


def main():
    base = os.environ["VK_BASE"]
    out = os.environ["VK_OUT"]
    title_rw, title_ro = os.environ["VK_TITLE_RW"], os.environ["VK_TITLE_RO"]
    try:
        jwt = login(base, os.environ["VK_USER"], os.environ["VK_PASS"])
        rw, ro = permission_maps(base, jwt)
        for title in delete_tokens(base, jwt, {title_rw, title_ro}):
            print(f"LOG Replaced token {title}")
        for name, title, perms in (("token_rw", title_rw, rw), ("token_ro", title_ro, ro)):
            _write_secret(out, name, mint_token(base, jwt, title, perms))
            print(f"LOG Created token {title} ({', '.join(sorted(perms))})")
    except VikunjaError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
