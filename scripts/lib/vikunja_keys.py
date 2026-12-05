"""Member API keys on a Vikunja, for scripts/todo.sh key (Boundary's per-person
keys). todo.sh runs it through stack_python.

    vikunja_keys.py create --slug S --name NAME --access read|write [--owner-stdin]
    vikunja_keys.py revoke --slug S --id ID [--owner-stdin]
    vikunja_keys.py list   --slug S --name NAME [--owner-stdin]

VK_BASE is the Vikunja's base URL. A local instance signs in with the account
and password stored in the add-on's instance S; --owner-stdin reads
{"username", "password"} from stdin instead, so a password never reaches argv
or the environment. The keys are Vikunja API tokens titled member:NAME:ro or
member:NAME:rw, with the permission maps and expiry Hermes' own tokens use.

todo.sh wraps the result in protocol lines. create prints "id<TAB>token";
revoke prints nothing; list prints "id<TAB>name" per key. A failure is one
"code<TAB>message" line and exit 4: login_refused, server_unreachable,
not_found, bad_input or command_failed. The token is in create's line and
nowhere else. Tested by scripts/test-todo-keys.sh.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import addon_store  # noqa: E402
import vikunja_tokens as vt  # noqa: E402

NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
ID_RE = re.compile(r"[0-9]{1,18}")
LEVELS = {"read": "ro", "write": "rw"}
PREFIX = "member:"
PAGE = 50  # Vikunja caps a page at its max items per page, 50 by default


class KeyError_(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def plain(text: str) -> str:
    """TEXT on one line with no tab: control characters become spaces."""
    return "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in text)


def emit(*fields: str) -> None:
    print("\t".join(plain(f) for f in fields), flush=True)


def _read_secret(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def stored_login(slug: str) -> tuple[str, str]:
    root = os.environ.get("ASSISTANT_DATA_ROOT", "")
    addons = Path(os.environ.get("ADDONS_DIR") or Path(__file__).resolve().parents[2] / "addons")
    try:
        manifest = json.loads((addons / "vikunja" / "addon.json").read_text())
        d = addon_store.addon_dir(Path(root), manifest)
    except (OSError, ValueError, addon_store.InputError):
        raise KeyError_("command_failed", "can't read the Vikunja add-on's store") from None
    account = (addon_store.instance_values(d, slug).get("account") or "").strip()
    password = _read_secret(d / "secrets" / f"{slug}.account_password")
    if not account or not password:
        raise KeyError_("bad_input", f"instance '{slug}' has no stored account; run ./scripts/todo.sh init")
    return account, password


def owner_login() -> tuple[str, str]:
    try:
        v = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        v = None
    user = v.get("username") if isinstance(v, dict) else None
    password = v.get("password") if isinstance(v, dict) else None
    if not (isinstance(user, str) and user and isinstance(password, str) and password):
        raise KeyError_("bad_input", 'stdin must be one JSON object {"username", "password"}')
    return user, password


def sign_in(base: str, args: dict) -> str:
    user, password = owner_login() if args["owner_stdin"] else stored_login(args["slug"])
    try:
        return vt.login(base, user, password)
    except vt.VikunjaError as exc:
        if exc.unreachable:
            raise KeyError_("server_unreachable", str(exc)) from None
        if exc.status in (400, 401, 403, 412):
            raise KeyError_("login_refused", f"Vikunja refused the sign-in (HTTP {exc.status})") from None
        raise


def all_tokens(base: str, jwt: str) -> list[dict]:
    """Every API token of the account. Pages until one adds nothing new."""
    seen: dict = {}
    page = 1
    while page < 1000:
        rows = vt.call(base, "GET", f"/api/v1/tokens?page={page}&per_page={PAGE}", token=jwt) or []
        fresh = [r for r in rows if isinstance(r, dict) and r.get("id") not in seen]
        for r in fresh:
            seen[r["id"]] = r
        # The server may cap a page below PAGE, so only an empty page ends it.
        if not fresh:
            break
        page += 1
    return list(seen.values())


def do_create(base: str, jwt: str, args: dict) -> None:
    name, access = args["name"], args["access"]
    if not NAME_RE.fullmatch(name or ""):
        raise KeyError_("bad_input", "--name must be 1 to 64 letters, digits, '.', '_' or '-'")
    if access not in LEVELS:
        raise KeyError_("bad_input", "--access must be read or write")
    rw, ro = vt.permission_maps(base, jwt)
    level = LEVELS[access]
    tok = vt.create_token(base, jwt, f"{PREFIX}{name}:{level}", rw if level == "rw" else ro)
    if not tok.get("token"):
        # Don't leave a key nobody holds.
        if ID_RE.fullmatch(str(tok.get("id", ""))):
            vt.call(base, "DELETE", f"/api/v1/tokens/{tok['id']}", token=jwt)
        raise KeyError_("command_failed", "Vikunja created the key without returning it")
    emit(str(tok["id"]), tok["token"])


def do_revoke(base: str, jwt: str, args: dict) -> None:
    key_id = args["id"] or ""
    if not ID_RE.fullmatch(key_id):
        raise KeyError_("not_found", "no such key")
    for tok in all_tokens(base, jwt):
        if str(tok.get("id")) == key_id and str(tok.get("title", "")).startswith(PREFIX):
            vt.call(base, "DELETE", f"/api/v1/tokens/{key_id}", token=jwt)
            return
    raise KeyError_("not_found", "no such key")


def do_list(base: str, jwt: str, args: dict) -> None:
    name = args["name"]
    if not NAME_RE.fullmatch(name or ""):
        raise KeyError_("bad_input", "--name must be 1 to 64 letters, digits, '.', '_' or '-'")
    wanted = {f"{PREFIX}{name}:ro", f"{PREFIX}{name}:rw"}
    for tok in all_tokens(base, jwt):
        if tok.get("title") in wanted:
            emit(str(tok["id"]), name)


def parse(argv: list[str]) -> dict:
    if not argv or argv[0] not in ("create", "revoke", "list"):
        raise KeyError_("bad_input", "usage: vikunja_keys.py create|revoke|list")
    args = {"action": argv[0], "slug": "main", "name": None, "access": None, "id": None,
            "owner_stdin": False}
    rest = argv[1:]
    while rest:
        flag = rest.pop(0)
        if flag == "--owner-stdin":
            args["owner_stdin"] = True
        elif flag in ("--slug", "--name", "--access", "--id") and rest:
            args[flag[2:]] = rest.pop(0)
        else:
            raise KeyError_("bad_input", f"unknown option {flag}")
    return args


def main(argv: list[str]) -> int:
    try:
        args = parse(argv)
        base = os.environ.get("VK_BASE", "")
        if not base:
            raise KeyError_("command_failed", "VK_BASE is not set")
        jwt = sign_in(base, args)
        {"create": do_create, "revoke": do_revoke, "list": do_list}[args["action"]](base, jwt, args)
        return 0
    except KeyError_ as exc:
        emit(exc.code, str(exc))
    except vt.VikunjaError as exc:
        emit("server_unreachable" if exc.unreachable else "command_failed", str(exc))
    except Exception as exc:  # noqa: BLE001  one error line, never a traceback with values
        emit("command_failed", f"{type(exc).__name__}: {exc}")
    return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
