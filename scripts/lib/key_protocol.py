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

import ssl
import urllib.error


class KeyFailure(Exception):
    """A key command's failure: a code for Boundary and a message. No secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def untrusted_certificate(service: str, url: str, exc: BaseException | None) -> KeyFailure | None:
    """certificate_untrusted when EXC is a server certificate that didn't verify,
    naming SERVICE's URL and OpenSSL's reason; else None. urlopen raises it as a
    URLError whose reason is the ssl.SSLCertVerificationError, so EXC may be
    either. Kept apart from server_unreachable because the server is answering:
    the fix is the CA bundle on this computer or the server's certificate."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if not isinstance(reason, ssl.SSLCertVerificationError):
        return None
    why = reason.verify_message or str(reason)
    return KeyFailure("certificate_untrusted", f"can't verify the certificate of {service} at {url}: {why}")


def plain(text: str) -> str:
    """TEXT on one line with no tab: control characters become spaces."""
    return "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in text)


def emit(*fields: str) -> None:
    print("\t".join(plain(f) for f in fields), flush=True)


def fail(code: str, message: str) -> int:
    """Prints the failure line and returns the exit status for it."""
    emit(code, message)
    return 4
