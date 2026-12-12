"""The failures the mail programs share, with their error names and exit codes.

mail-index.py, mail-drafts.py and the IMAP source map these the same way; each
adds its own other cases, default and message text. The names are the
`--json-errors` names mail-index.py documents in ERRORS. Exit 4 means a person
has to act (allow Automation, store or fix a password); 5 means the server or
Mail failed and a later run may succeed.
"""
from __future__ import annotations

import jxa
import mail_credentials
import mail_imap_conn

CODES = {
    "permission_denied": 4,
    "password_missing": 4,
    "login_refused": 4,
    "server_unreachable": 5,
    "server_error": 5,
}


def failure_kind(exc: BaseException) -> str | None:
    """The shared error name for exc, or None when it isn't one of them."""
    if isinstance(exc, jxa.AutomationDenied):
        return "permission_denied"
    if isinstance(exc, mail_credentials.MissingPassword):
        return "password_missing"
    if isinstance(exc, mail_imap_conn.AuthFailed):
        return "login_refused"
    if isinstance(exc, mail_imap_conn.Unreachable):
        return "server_unreachable"
    if isinstance(exc, (jxa.ScriptError, mail_imap_conn.ImapError)):
        return "server_error"
    return None


def failure_code(exc: BaseException, default: int | None = None) -> int | None:
    """The exit code for exc (4 or 5), or default when it isn't a shared failure."""
    kind = failure_kind(exc)
    return CODES[kind] if kind else default
