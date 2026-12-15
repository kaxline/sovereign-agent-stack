"""The helper side of the member-key commands, crm.sh key and todo.sh key
(Boundary's per-person keys). twenty_admin.py and vikunja_keys.py print
their result with emit(); scripts/lib/member-key.sh's key_finish turns it
into protocol lines.

A result is tab-separated fields, one record per line: "id<TAB>token" for
create, nothing for revoke, "id<TAB>name[<TAB>...]" per key for list. A
failure is one "code<TAB>message" line and exit status 4 (fail()). No field
holds a tab or line break: emit() turns control characters into spaces.
"""

from __future__ import annotations


class KeyFailure(Exception):
    """A key command's failure: a code for Boundary and a message. No secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def plain(text: str) -> str:
    """TEXT on one line with no tab: control characters become spaces."""
    return "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in text)


def emit(*fields: str) -> None:
    print("\t".join(plain(f) for f in fields), flush=True)


def fail(code: str, message: str) -> int:
    """Prints the failure line and returns the exit status for it."""
    emit(code, message)
    return 4
