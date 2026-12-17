"""Print one local login from this profile's vault, for scripts/vault.sh save-login.

Run in the hermes container as ``python - <handle>`` with this file on stdin and HERMES_HOME set to
the profile's home. vault.sh pipes stdout straight into ``python3 -m broker.save_login`` in the
broker, so the password goes from this process to the broker and is never held by the host script.

On success stdout is one line, ``{"origin", "identifier", "label", "password"}``, and the exit code
is 0. Exit 3: no item with that handle, or the item is not a login. Exit 1: anything else (no
handle, the vault key is missing, the vault does not decrypt). On a failure stdout is empty and
stderr is a fixed message that holds no value. Handles are ``vault_`` plus 12 hex characters
(agent/vault_store.py add_item).
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str]) -> int:
    handle = argv[1] if len(argv) > 1 else ""
    if not handle:
        print("vault_export_login: no handle given", file=sys.stderr)
        return 1
    try:
        from agent.vault_store import VaultStore
        items = VaultStore().snapshot()
    except Exception:  # health: allow BLE001 -- a store error's text may hold vault content
        print("vault_export_login: the vault could not be read", file=sys.stderr)
        return 1
    found = items.get(handle)
    items = None
    if found is None or found[0].kind != "login":
        print("vault_export_login: no local login with that handle", file=sys.stderr)
        return 3
    meta, secret = found
    found = None
    password = secret.get("password")
    if not isinstance(password, str) or not password:
        print("vault_export_login: the login has no password", file=sys.stderr)
        return 3
    line = json.dumps({"origin": meta.origin or "", "identifier": str(secret.get("identifier") or meta.identifier or ""),
                       "label": meta.label or "", "password": password}, ensure_ascii=False)
    secret = password = None
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
