"""A throwaway GreenMail IMAP server with synthetic mail, for the email tests.

scripts/test-mail-imap.py and scripts/test-email-e2e.py import this module.
``greenmail(certs)`` runs GreenMail in Docker with the two synthetic users in
``USERS`` (password ``PASSWORD``); ``seed`` loads scripts/lib/synthetic_mail.py's
specs into it; ``server_state`` reads back every message's flags; ``write_config``
writes an indexer config for it; ``rows`` reads an index. No real account is used.
"""

from __future__ import annotations

import imaplib
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parent
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))
MAIL_LIB = LIB.parents[1] / "compose" / "email-imap" / "lib"  # the mail library, shared with the email-imap image
if str(MAIL_LIB) not in sys.path:
    sys.path.insert(0, str(MAIL_LIB))

import mail_imap  # noqa: E402
import mail_imap_conn  # noqa: E402
import synthetic_mail as sm  # noqa: E402

from testkit import expect, fail  # noqa: E402

IMAGE = "greenmail/standalone:2.1.3"
PASSWORD = "synthetic-pw"  # a throwaway user on a throwaway server
USERS = {"personal": sm.ME[1], "work": sm.WORK_ME[1]}
PASSWORD_ENV = "SYNTHETIC_IMAP_PASSWORD"
KEYSTORE_PASSWORD = "synthetic-keystore"


def docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def greenmail_opts() -> str:
    """GREENMAIL_OPTS for plain IMAP on 3143 with the two synthetic users, who
    log in with their address and PASSWORD."""
    users = ",".join(f"{addr.split('@')[0]}:{PASSWORD}@{addr.split('@')[1]}" for addr in USERS.values())
    return (f"-Dgreenmail.setup.test.imap -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.users={users}"
            " -Dgreenmail.users.login=email")


@contextmanager
def greenmail(certs: Path | None):
    """GreenMail with IMAP on 3143 and, given certs, IMAPS on 3993 with that
    certificate. Yields (imap port, imaps port or None)."""
    name = f"synthetic-mail-imap-{os.getpid()}"
    opts = greenmail_opts()
    args = ["-p", "127.0.0.1::3143"]
    if certs:
        opts += (" -Dgreenmail.setup.test.imaps -Dgreenmail.tls.keystore.file=/certs/server.p12"
                 f" -Dgreenmail.tls.keystore.password={KEYSTORE_PASSWORD}")
        args += ["-p", "127.0.0.1::3993", "-v", f"{certs}:/certs:ro"]
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, *args,
                    "-e", f"GREENMAIL_OPTS={opts}", IMAGE], check=True, capture_output=True)

    def host_port(inner: int) -> int:
        return int(subprocess.run(["docker", "port", name, str(inner)], check=True, capture_output=True,
                                  text=True).stdout.strip().splitlines()[0].rsplit(":", 1)[1])

    try:
        port = host_port(3143)
        tls_port = host_port(3993) if certs else None
        deadline = time.time() + 60
        while not greenmail_ready(port):
            if time.time() > deadline:
                fail("GreenMail didn't start")
            time.sleep(0.5)
        yield port, tls_port
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


def greenmail_ready(port: int) -> bool:
    """Every test user can log in. GreenMail answers on IMAP before it has
    created the users in GREENMAIL_OPTS, so a greeting alone is not enough."""
    for account in USERS:
        try:
            admin(port, account).logout()
        except (OSError, imaplib.IMAP4.error):
            return False
    return True


def admin(port: int, account: str) -> imaplib.IMAP4:
    """A full-access test connection, for seeding and checking the server."""
    conn = imaplib.IMAP4("127.0.0.1", port, timeout=10)
    conn.login(USERS[account], PASSWORD)
    return conn


def server_name(path: str) -> str:
    return mail_imap_conn.encode_mutf7(path.replace("/", "."))  # GreenMail separates levels with "."


def appended_at(epoch: int) -> str:
    """APPEND's date. GreenMail 2.1 reads a 12:xx hour as 00:xx, so write the
    same instant in a zone where the hour isn't 12."""
    for hours in (0, 1):
        when = datetime.fromtimestamp(epoch, timezone(timedelta(hours=hours)))
        if when.hour != 12:
            return imaplib.Time2Internaldate(when)
    raise AssertionError("unreachable")


def seed(port: int) -> None:
    for account in USERS:
        conn = admin(port, account)
        for spec in sm.SPECS:
            if spec.account != account:
                continue
            box = server_name(spec.mailbox)
            if box != "INBOX":
                conn.create(mail_imap.quote(box))
            flags = [f for bit, f in ((sm.FLAG_READ, "\\Seen"), (sm.FLAG_FLAGGED, "\\Flagged"),
                                      (sm.FLAG_ANSWERED, "\\Answered"), (sm.FLAG_DELETED, "\\Deleted"))
                     if spec.flags & bit]
            raw = sm.build_message(spec).as_bytes(policy=sm.POLICY.clone(linesep="\r\n"))
            typ, _ = conn.append(mail_imap.quote(box), f"({' '.join(flags)})",
                                 appended_at(spec.epoch), raw)
            expect(typ == "OK", f"seeding {spec.rowid}")
        conn.logout()


def server_state(port: int) -> dict:
    """Every message's flags in every mailbox (without \\Recent, which is per session)."""
    state = {}
    for account in USERS:
        conn = admin(port, account)
        for box in mail_imap_conn.parse_list(conn.list()[1]):
            typ, _ = conn.select(mail_imap.quote(box.raw), readonly=True)
            if typ != "OK":
                expect(not box.selectable, f"test connection can't open {box.path}")
                continue
            typ, data = conn.uid("FETCH", "1:*", "(UID FLAGS)")
            for meta, _ in mail_imap.fetch_items(data or []):
                if meta and b"UID" in meta:
                    flags = mail_imap.flags_of(meta) - {"\\recent"}
                    state[(account, box.path, mail_imap.uid_of(meta))] = sorted(flags)
        conn.logout()
    return state


def write_config(tmp: Path, port: int, accounts: dict[str, list[str]], *, index: Path, name: str,
                 bodies=True, attachments=True, store: Path | None = None, security: str = "plain",
                 tls_ca: Path | None = None, password_env: bool = True) -> Path:
    lines = [f'index = "{index}"', "since = 2026-01-01", f"bodies = {str(bodies).lower()}",
             f"attachments = {str(attachments).lower()}"]
    if store:
        lines.append(f'store = "{store}"')
    for key, boxes in accounts.items():
        if key.startswith("store:"):
            lines += ["", "[[accounts]]", f'id = "{key[6:]}"', 'source = "store"', f"mailboxes = {json.dumps(boxes)}"]
            continue
        lines += ["", "[[accounts]]", f'id = "{key}"', 'source = "imap"', 'host = "127.0.0.1"', f"port = {port}",
                  f'security = "{security}"', f'user = "{USERS[key]}"', f'address = "{USERS[key]}"',
                  f"mailboxes = {json.dumps(boxes)}"]
        if password_env:
            lines.append(f'password_env = "{PASSWORD_ENV}"')
        if tls_ca:
            lines.append(f'tls_ca = "{tls_ca}"')
    path = tmp / f"{name}.toml"
    path.write_text("\n".join(lines) + "\n")
    return path


def rows(index: Path) -> dict[str, sqlite3.Row]:
    db = sqlite3.connect(index)
    db.row_factory = sqlite3.Row
    out = {r["message_id"]: r for r in db.execute("SELECT * FROM messages")}
    db.close()
    return out
