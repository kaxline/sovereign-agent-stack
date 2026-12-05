"""The Vikunja add-on's instance store, for scripts/todo.sh. todo.sh runs it
through stack_python, so the host needs no python3.

    vikunja_store.py show-main DIR      account of instance main, if it exists
    vikunja_store.py write-main DIR     write instance main and the proxy login map
    vikunja_store.py write-map          rewrite the login map from instance main
    vikunja_store.py main-complete      exit 0 when main is the bundled server with
                                        both tokens and the account password stored
    vikunja_store.py connect-values DIR read connect's values on stdin
    vikunja_store.py instance-info SLUG print "none", or local (1/0) and url

Values never travel on argv. DIR is a 0600 temp directory the caller made:
show-main puts the stored account password there as account_password;
write-main reads token_rw, token_ro and account_password from it and the
account name from VK_ACCOUNT; connect-values writes token_ro and token_rw
there. Output is tab-separated lines for todo.sh to read, never a secret.

Reads ASSISTANT_DATA_ROOT, and ADDONS_DIR when the add-ons are not in this
checkout. The store is <data root>/addons/vikunja (scripts/lib/addon_store.py).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import addon_store  # noqa: E402

LOCAL_URL = "http://vikunja:3456"
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
HEX_RE = re.compile(r"^[0-9a-f]+$")
URL_SAFE_RE = re.compile(r"^https?://[^\s\"\\`$']+$")
MAP_NAME = "login-map.conf"


class StoreError(Exception):
    pass


def _manifest() -> dict:
    addons = Path(os.environ.get("ADDONS_DIR") or Path(__file__).resolve().parents[2] / "addons")
    try:
        return json.loads((addons / "vikunja" / "addon.json").read_text())
    except (OSError, ValueError):
        raise StoreError(f"can't read {addons / 'vikunja' / 'addon.json'}") from None


def _data_root() -> Path:
    root = os.environ.get("ASSISTANT_DATA_ROOT", "")
    if not root:
        raise StoreError("ASSISTANT_DATA_ROOT is not set")
    return Path(root)


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


def login_map_text(account: str, password: str) -> str:
    """The nginx map lines vikunja-proxy's /login-local/session reads: the
    default (no ?instance=) and main, both signing in as ACCOUNT. Values are
    refused rather than escaped: the account must be [A-Za-z0-9._-]+ and the
    password lowercase hex, which is what init generates."""
    if not ACCOUNT_RE.fullmatch(account or ""):
        raise StoreError("the account name must use only letters, digits, '.', '_' and '-'")
    if not HEX_RE.fullmatch(password or ""):
        raise StoreError("the account password is not generated hex; run todo.sh init to give it one")
    body = json.dumps({"username": account, "password": password, "long_token": True},
                      separators=(",", ":"))
    return f"\"\" '{body}';\nmain '{body}';\n"


def write_login_map(data_root: Path, manifest: dict, account: str, password: str) -> None:
    text = login_map_text(account, password)
    d = addon_store.addon_dir(data_root, manifest)
    (d / "proxy").mkdir(parents=True, exist_ok=True)
    _write_private(d / "proxy" / MAP_NAME, text)


def _main_values(data_root: Path, manifest: dict) -> dict | None:
    d = addon_store.addon_dir(data_root, manifest)
    if "main" not in addon_store.slugs(d):
        return None
    values = addon_store.instance_values(d, "main")
    values["account_password"] = _read(d / "secrets" / "main.account_password").strip()
    return values


def cmd_show_main(directory: str) -> int:
    manifest, root = _manifest(), _data_root()
    values = _main_values(root, manifest)
    if values is None:
        print("none")
        return 0
    password = values.get("account_password", "")
    if password:
        _write_private(Path(directory) / "account_password", password)
    print("account\t" + (values.get("account") or "-"))
    print("has_password\t" + ("1" if password else "0"))
    return 0


def cmd_write_main(directory: str) -> int:
    manifest, root = _manifest(), _data_root()
    d = Path(directory)
    account = os.environ.get("VK_ACCOUNT", "")
    values: dict = {"url": LOCAL_URL, "local": True, "access": "write"}
    if account:
        values["account"] = account
    for name in ("token_rw", "token_ro", "account_password"):
        text = _read(d / name).strip()
        if text:
            values[name] = text
    try:
        addon_store.apply_instance(manifest, root, "main", values)
    except addon_store.InputError as exc:
        raise StoreError(f"instance main: {exc}") from None
    print("stored\tmain")
    stored = _main_values(root, manifest) or {}
    try:
        write_login_map(root, manifest, stored.get("account", ""), stored.get("account_password", ""))
        print("map\twritten")
    except StoreError as exc:
        print(f"warn\tlogin map not written: {exc}")
    return 0


def cmd_main_complete() -> int:
    """0 only when instance main is local and holds token_rw, token_ro and
    account_password, so it is safe to drop the legacy .env copies."""
    values = _main_values(_data_root(), _manifest())
    if values is None or values.get("local") is not True or not values.get("account_password"):
        return 1
    d = addon_store.addon_dir(_data_root(), _manifest())
    for name in ("token_rw", "token_ro"):
        if not _read(d / "secrets" / f"main.{name}").strip():
            return 1
    return 0


def cmd_write_map() -> int:
    manifest, root = _manifest(), _data_root()
    stored = _main_values(root, manifest)
    if stored is None:
        print("none")
        return 0
    try:
        write_login_map(root, manifest, stored.get("account", ""), stored.get("account_password", ""))
        print("map\twritten")
    except StoreError as exc:
        print(f"warn\tlogin map not written: {exc}")
    return 0


def _clean_secret(value) -> bool:
    return isinstance(value, str) and value != "" \
        and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)


def cmd_connect_values(directory: str) -> int:
    """Check connect's stdin and print what todo.sh needs. Token files are
    written; no token is printed."""
    try:
        v = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        v = None
    if not isinstance(v, dict):
        print("error\tstdin is not a JSON object")
        return 0
    for name in ("account", "account_password"):
        if name in v and v[name] not in (None, ""):
            print(f"error\t{name} is set by todo.sh init and cannot be sent to connect")
            return 0
    url = v.get("url")
    if isinstance(url, str) and re.match(r"^[A-Za-z]+://[^/?#]*@", url):
        print("error\turl holds a user name or password before the host")
        return 0
    for name in ("token_ro", "token_rw"):
        tok = v.get(name)
        if tok is not None and tok != "" and not _clean_secret(tok):
            print(f"error\t{name} must be text without whitespace or control characters")
            return 0
    print("url\t" + (url if isinstance(url, str) and URL_SAFE_RE.match(url) else "-"))
    access = v.get("access", "write")
    print("access\t" + (access if access in ("read", "write") else "-"))
    local = v.get("local")
    print("local\t" + ("-" if local is None else "1" if local is True else "0" if local is False else "bad"))
    for name in ("token_ro", "token_rw"):
        tok = v.get(name)
        ok = _clean_secret(tok)
        if ok:
            fd = os.open(os.path.join(directory, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(tok)
        print("has_" + name[6:] + "\t" + ("1" if ok else "0"))
    write_tools = (_manifest().get("mcp") or {}).get("writeTools") or []
    print("write_tools\t" + " ".join(write_tools))
    return 0


def cmd_instance_info(slug: str) -> int:
    d = addon_store.addon_dir(_data_root(), _manifest())
    if slug not in addon_store.slugs(d):
        print("none")
        return 0
    values = addon_store.instance_values(d, slug)
    print("local\t" + ("1" if values.get("local") is True else "0"))
    url = values.get("url")
    safe = (isinstance(url, str) and URL_SAFE_RE.fullmatch(url)
            and not re.match(r"^[A-Za-z]+://[^/?#]*@", url))
    print("url\t" + (url if safe else "-"))
    return 0


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 3 and argv[1] == "show-main":
            return cmd_show_main(argv[2])
        if len(argv) == 3 and argv[1] == "write-main":
            return cmd_write_main(argv[2])
        if len(argv) == 2 and argv[1] == "main-complete":
            return cmd_main_complete()
        if len(argv) == 2 and argv[1] == "write-map":
            return cmd_write_map()
        if len(argv) == 3 and argv[1] == "instance-info":
            return cmd_instance_info(argv[2])
        if len(argv) == 3 and argv[1] == "connect-values":
            return cmd_connect_values(argv[2])
    except StoreError as exc:
        print(f"vikunja_store: {exc}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
