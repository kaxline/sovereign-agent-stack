"""Save a login into a Bitwarden account in the running broker, over its Unix socket.

``python3 -m broker.save_login <slug> [--replace]`` reads one JSON object from
stdin, ``{"origin", "identifier", "label", "password"}`` as
compose/hermes/vault_export_login.py prints it, and sends it in a
``POST /save-login`` body. scripts/vault.sh save-login pipes the export into
this module, so the password goes from hermes to the broker without the host
script holding it. The socket is ``BITWARDEN_SYNC_SOCKET``; the TCP API has no
such call.

stdout is one JSON line with no value in it: the route's answer,
``{"handle", "created"}``, or ``{"error": code}`` (with ``handle`` for
``already_saved``). Exit codes: 0 saved, 1 the broker is unreachable or
answered ``unavailable``, 2 ``account_locked``, 3 ``unknown_account``,
4 ``already_saved``, 5 nothing usable on stdin (nothing is sent),
6 ``login_changed`` (nothing is sent).

``--expect-origin`` and ``--expect-identifier`` are what the user's card showed.
The local vault can be rewritten by agent code between the card and the save, so
a login whose origin or identifier differs is refused with ``login_changed``.
"""

from __future__ import annotations

import http.client
import json
import os
import sys

from .unlock import DEFAULT_SOCKET, UnixHTTPConnection

TIMEOUT_SECONDS = 120  # a folder create, the item create and the listing after it
FIELDS = ("origin", "identifier", "label", "password")
EXIT_BY_ERROR = {"account_locked": 2, "unknown_account": 3, "already_saved": 4, "bad_request": 5}


def _read_login() -> dict | None:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else None
    except ValueError:
        data = None
    raw = None
    if not isinstance(data, dict) or set(data) != set(FIELDS) or not all(isinstance(data[k], str) for k in FIELDS):
        return None
    return data


def _post(body: dict) -> tuple[int, dict] | None:
    data = json.dumps(body).encode("utf-8")
    body.clear()
    conn = UnixHTTPConnection(os.environ.get("BITWARDEN_SYNC_SOCKET") or DEFAULT_SOCKET, timeout=TIMEOUT_SECONDS)
    try:
        conn.request("POST", "/save-login", body=data, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        text = resp.read().decode("utf-8")
        answer = json.loads(text) if text else {}
        return resp.status, answer if isinstance(answer, dict) else {}
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        data = None
        conn.close()


def _parse(argv: list[str]) -> tuple[str, dict, bool] | None:
    args, expect, replace = [], {}, False
    it = iter(argv)
    for arg in it:
        if arg == "--replace":
            replace = True
        elif arg in ("--expect-origin", "--expect-identifier"):
            value = next(it, None)
            if value is None:
                return None
            expect[arg[len("--expect-"):]] = value
        elif arg.startswith("-"):
            return None
        else:
            args.append(arg)
    return (args[0], expect, replace) if len(args) == 1 else None


def main(argv: list[str]) -> int:
    parsed = _parse(argv)
    if parsed is None:
        print("usage: python3 -m broker.save_login <slug> [--expect-origin O] [--expect-identifier I] [--replace]"
              " < login.json", file=sys.stderr)
        return 5
    slug, expect, replace = parsed
    login = _read_login()
    if login is None:
        print("No login on stdin.", file=sys.stderr)
        return 5
    if any(login[key] != value for key, value in expect.items()):
        login = None
        print(json.dumps({"error": "login_changed"}))
        return 6
    got = _post({"slug": slug, **login, **({"replace": True} if replace else {})})
    login = None
    if got is None:
        print("The Bitwarden broker is not reachable.", file=sys.stderr)
        return 1
    status, answer = got
    if status == 200 and isinstance(answer.get("handle"), str):
        print(json.dumps({"handle": answer["handle"], "created": bool(answer.get("created"))}))
        return 0
    code = answer.get("error") if isinstance(answer.get("error"), str) else "unavailable"
    out = {"error": code}
    if code == "already_saved" and isinstance(answer.get("handle"), str):
        out["handle"] = answer["handle"]
    print(json.dumps(out))
    return EXIT_BY_ERROR.get(code, 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
