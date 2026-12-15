"""The host side of the email-alias add-on: scripts/alias.sh runs this through
fast_python. Usage:

    alias_cli.py connect --slug S                  values JSON on stdin
    alias_cli.py list --store DIR --slug S
    alias_cli.py disable|enable|delete --store DIR --slug S --id ID

It prints exactly one JSON-lines protocol line (docs/extending.md#json-lines):
a done line, or an error line with one of alias_api.ERROR_NAMES (or
bad_input). It exits 0 either way; alias.sh reads the line. The key comes from
stdin (connect) or the store's secrets/<slug>.api_key file, never argv.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import alias_api  # noqa: E402

ALLOW_LOOPBACK = os.environ.get("ALIAS_ALLOW_LOOPBACK") == "1"  # tests only
SETTINGS = ("service", "url", "domain", "extra_mailbox")


def _line(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def _done(**members) -> None:
    _line({"phase": "done", **members})


def _error(name: str, message: str) -> None:
    _line({"phase": "error", "error": name, "step": None, "message": message[:500], "logTail": []})


def _client(values: dict, key: str) -> alias_api.Client:
    def s(name: str) -> str:
        v = values.get(name)
        return v.strip() if isinstance(v, str) else ""
    return alias_api.client(s("service"), s("url"), key, domain=s("domain"),
                            extra_mailbox=s("extra_mailbox"), _allow_loopback_for_tests=ALLOW_LOOPBACK)


def _stored(store: Path, slug: str) -> alias_api.Client:
    inst = store / "instances" / f"{slug}.json"
    if not inst.is_file():
        raise alias_api.AliasError("not_found", f"no email-alias account '{slug}'")
    try:
        values = json.loads(inst.read_text())
    except (OSError, ValueError):
        raise alias_api.AliasError("bad_input", f"account '{slug}': instances/{slug}.json is not JSON") from None
    if not isinstance(values, dict):
        raise alias_api.AliasError("bad_input", f"account '{slug}': instances/{slug}.json is not an object")
    try:
        key = (store / "secrets" / f"{slug}.api_key").read_text().strip()
    except OSError:
        key = ""
    if not key:
        raise alias_api.AliasError("bad_input", f"account '{slug}' has no API key "
                                   f"(secrets/{slug}.api_key); connect it again with addon.sh connect --force")
    return _client(values, key)


def _arg(args: list[str], name: str) -> str:
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return ""


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else ""
    slug = _arg(argv, "--slug")
    if cmd == "connect":
        try:
            values = json.loads(sys.stdin.read())
        except ValueError:
            values = None
        if not isinstance(values, dict):
            raise alias_api.AliasError("bad_input", "stdin is not a JSON object")
        key = values.get("api_key")
        if not isinstance(key, str) or not key.strip():
            raise alias_api.AliasError("bad_input", "api_key is required")
        _client(values, key.strip()).check()
        _done(account=slug, mcp=[f"alias-{slug}"])
        return
    if cmd not in ("list", "disable", "enable", "delete"):
        raise alias_api.AliasError("bad_input", f"unknown command '{cmd}'")
    cl = _stored(Path(_arg(argv, "--store")), slug)
    if cmd == "list":
        _done(aliases=cl.list())
        return
    alias_id = _arg(argv, "--id")
    if not alias_id:
        raise alias_api.AliasError("bad_input", f"{cmd} needs --id")
    _done(**getattr(cl, cmd)(alias_id))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except alias_api.AliasError as e:
        _error(e.name, str(e))
    except Exception as e:  # noqa: BLE001  never a traceback on stdout
        _error("service_error", f"alias_cli failed: {type(e).__name__}")
