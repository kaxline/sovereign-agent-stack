#!/usr/bin/env python3
"""Checks for compose/alias-mcp/alias_api.py, the SimpleLogin and addy.io
client of the email-alias add-on, against the stub services in
scripts/lib/fake_alias_service.py. Nothing here talks to a real service."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE / "lib", HERE.parent / "compose" / "alias-mcp"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import alias_api  # noqa: E402
import fake_alias_service  # noqa: E402
from testkit import Checks  # noqa: E402

KEY = "TESTKEY-alias-5f3a"
TODAY = "2026-12-14"
c = Checks()
seen: list[str] = []  # every error message and returned dict, checked for the key at the end


def mk(fake, key=KEY, **kw):
    return alias_api.client(fake.service, fake.url, key, _allow_loopback_for_tests=True, **kw)


def err_of(fn, *a, **kw):
    try:
        out = fn(*a, **kw)
    except alias_api.AliasError as e:
        seen.append(str(e))
        return e
    seen.append(json.dumps(out))
    return None


def ok(fn, *a, **kw):
    try:
        out = fn(*a, **kw)
    except alias_api.AliasError as e:
        seen.append(str(e))
        c.fail(f"{fn.__name__}{a}: unexpected {e.name}: {e}")
        return None
    seen.append(json.dumps(out))
    return out


def note(host, day=TODAY):
    return f"Created by the assistant stack for {host} on {day}"


for service in ("simplelogin", "addy"):
    tag = service
    fake = fake_alias_service.start(service, KEY)
    try:
        cl = mk(fake)
        # check
        c.expect(err_of(cl.check) is None, f"{tag}: check with the right key passes")
        e = err_of(mk(fake, key="wrong").check)
        c.expect(e is not None and e.name == "login_refused", f"{tag}: wrong key gives login_refused: {e!r}")
        fake.delay_next(25)
        t0 = time.monotonic()
        e = err_of(mk(fake, timeout=1).check)
        c.expect(e is not None and e.name == "timeout" and time.monotonic() - t0 < 10,
                 f"{tag}: a slow service gives timeout: {e!r}")

        # create, reuse, new after disable
        before = len(fake.writes())
        a = ok(cl.create, "https://WWW.Example.com:8443/signup?x=1", today=TODAY)
        if a:
            c.expect(a["reused"] is False and "@" in a["address"], f"{tag}: create makes a new alias: {a}")
            stored = fake.alias(a["id"])
            c.expect(stored and stored["note"] == note("www.example.com"),
                     f"{tag}: note names the lowercased host and the date: {stored}")
            c.expect(a["origin"] == "www.example.com" and a["created"] == TODAY and a["enabled"] is True,
                     f"{tag}: create returns origin, created and enabled: {a}")
            writes = len(fake.writes())
            b = ok(cl.create, "https://www.example.com/", today=TODAY)
            c.expect(b and b["id"] == a["id"] and b["reused"] is True, f"{tag}: second create reuses: {b}")
            c.expect(len(fake.writes()) == writes, f"{tag}: reuse makes no write: {fake.writes()[writes:]}")
            d = ok(cl.disable, a["id"])
            c.expect(d and d["enabled"] is False and fake.alias(a["id"])["enabled"] is False,
                     f"{tag}: disable turns the alias off: {d}")
            n = ok(cl.create, "https://www.example.com/", today=TODAY)
            c.expect(n and n["reused"] is False and n["id"] != a["id"],
                     f"{tag}: a host whose alias is disabled gets a new one: {n}")
            en = ok(cl.enable, a["id"])
            c.expect(en and en["enabled"] is True and fake.alias(a["id"])["enabled"] is True,
                     f"{tag}: enable turns it back on: {en}")
            if service == "simplelogin":
                ok(cl.disable, a["id"])
                toggles = [p for m, p in fake.writes() if p.endswith("/toggle")]
                ok(cl.disable, a["id"])
                c.expect(len([p for m, p in fake.writes() if p.endswith("/toggle")]) == len(toggles),
                         f"{tag}: disable on a disabled alias sends no toggle")
            dl = ok(cl.delete, n["id"]) if n else None
            gone = fake.alias(n["id"]) if n else None
            c.expect(dl == {"id": n["id"], "deleted": True} and (gone is None or gone["deleted"]),
                     f"{tag}: delete removes the alias: {dl} {gone}")
        del before

        # aliases without the marker are refused
        own = fake.add_alias(note="my newsletter alias")
        for action in ("disable", "enable", "delete"):
            writes = len(fake.writes())
            e = err_of(getattr(cl, action), own["id"])
            c.expect(e is not None and e.name == "not_found", f"{tag}: {action} refuses a foreign alias: {e!r}")
            c.expect(len(fake.writes()) == writes, f"{tag}: {action} on a foreign alias sends no write")
        c.expect(fake.alias(own["id"]) and not fake.alias(own["id"])["deleted"], f"{tag}: foreign alias kept")
        e = err_of(cl.disable, "999999")
        c.expect(e is not None and e.name == "not_found", f"{tag}: an unknown id gives not_found: {e!r}")
        e = err_of(cl.disable, "../user_info")
        c.expect(e is not None and e.name == "bad_input", f"{tag}: a malformed id gives bad_input: {e!r}")

        # list keeps only marker aliases, every page
        listed = ok(cl.list) or []
        c.expect(all(x["origin"] and set(x) == {"id", "address", "origin", "created", "enabled"} for x in listed)
                 and own["id"] not in {x["id"] for x in listed}, f"{tag}: list keeps only marker aliases: {listed}")

        # domain
        dom = ok(mk(fake, domain="d.example.com").create, "https://shop.example.org", today=TODAY)
        c.expect(dom and dom["address"].endswith("@d.example.com"), f"{tag}: domain setting is used: {dom}")
        if service == "simplelogin":
            posts = [(p, b) for m, p, h, b in fake.requests if m == "POST" and p.startswith("/api/v3/alias/custom/new")]
            c.expect(posts and posts[-1][1].get("signed_suffix") == ".x7@d.example.com.signed",
                     f"{tag}: custom/new carries the domain's signed_suffix: {posts[-1:]}")
        else:
            posts = [b for m, p, h, b in fake.requests if m == "POST" and p == "/api/v1/aliases"]
            c.expect(posts[-1].get("domain") == "d.example.com" and posts[-1].get("format") == "random_characters",
                     f"{tag}: addy sends the domain setting: {posts[-1]}")
            ok(cl.create, "https://news.example.org", today=TODAY)
            posts = [b for m, p, h, b in fake.requests if m == "POST" and p == "/api/v1/aliases"]
            c.expect(posts[-1].get("domain") == "anonaddy.me", f"{tag}: addy uses the default domain: {posts[-1]}")
            fake.default_domain = None
            ok(cl.create, "https://blog.example.org", today=TODAY)
            posts = [b for m, p, h, b in fake.requests if m == "POST" and p == "/api/v1/aliases"]
            c.expect(posts[-1].get("domain") == "anonaddy.me",
                     f"{tag}: no default domain falls back to the first domain option: {posts[-1]}")
            fake.default_domain = "anonaddy.me"

        # extra mailbox
        default_id, second_id = fake.mailboxes[0]["id"], fake.mailboxes[1]["id"]
        for dom_kw in ({}, {"domain": "d.example.com"}):
            x = ok(mk(fake, extra_mailbox="Second@Example.org", **dom_kw).create,
                   f"https://extra{len(dom_kw)}.example.org", today=TODAY)
            c.expect(x and fake.alias(x["id"])["mailbox_ids"] == [default_id, second_id],
                     f"{tag}: extra_mailbox {dom_kw} adds the second mailbox: {x and fake.alias(x['id'])}")
        if service == "addy":
            posts = [b for m, p, h, b in fake.requests if m == "POST" and p == "/api/v1/aliases"]
            c.expect(posts[-1].get("recipient_ids") == [default_id, second_id],
                     f"{tag}: addy sends recipient_ids: {posts[-1]}")
        for bad in ("pending@example.org", "nobody@example.org"):
            count = len(fake.aliases)
            e = err_of(mk(fake, extra_mailbox=bad).create, "https://nomail.example.org", today=TODAY)
            c.expect(e is not None and e.name == "no_mailbox" and len(fake.aliases) == count,
                     f"{tag}: extra_mailbox {bad} gives no_mailbox and makes nothing: {e!r}")
            e = err_of(mk(fake, extra_mailbox=bad).check)
            c.expect(e is not None and e.name == "no_mailbox", f"{tag}: check resolves extra_mailbox {bad}: {e!r}")

        if service == "simplelogin":
            # The mailboxes go in a second request. When it fails, the new
            # alias is deleted, so the next create makes one with both.
            sl = mk(fake, extra_mailbox="second@example.org")
            count = len([a for a in fake.aliases if not a["deleted"]])
            fake.fail_method("PATCH", 500)
            e = err_of(sl.create, "https://patchfail.example.org", today=TODAY)
            c.expect(e is not None and e.name == "service_error" and "500" in str(e),
                     f"{tag}: a failed mailbox update is reported: {e!r}")
            c.expect(len([a for a in fake.aliases if not a["deleted"]]) == count,
                     f"{tag}: a failed mailbox update leaves no alias")
            x = ok(sl.create, "https://patchfail.example.org", today=TODAY)
            c.expect(x and x["reused"] is False and fake.alias(x["id"])["mailbox_ids"] == [default_id, second_id],
                     f"{tag}: the next create makes an alias with both mailboxes: {x}")
            fake.fail_method("PATCH", 500)
            fake.fail_method("DELETE", 503)
            e = err_of(sl.create, "https://cleanupfail.example.org", today=TODAY)
            c.expect(e is not None and "500" in str(e) and "503" not in str(e),
                     f"{tag}: a failed cleanup keeps the first error: {e!r}")

        # service errors
        for status in (500, 429):
            fake.fail_next(status)
            e = err_of(cl.create, f"https://err{status}.example.org", today=TODAY)
            c.expect(e is not None and e.name == "service_error" and str(status) in str(e),
                     f"{tag}: HTTP {status} gives service_error naming it: {e!r}")
        fake.fail_next(401)
        e = err_of(cl.check)
        c.expect(e is not None and e.name == "login_refused", f"{tag}: 401 gives login_refused: {e!r}")
        if service == "simplelogin":
            # SimpleLogin answers 403 for another account's alias and 400 for
            # an unknown id; neither means the key is bad.
            fake.foreign_ids.add("424242")
            e = err_of(cl.disable, "424242")
            c.expect(e is not None and e.name == "not_found", f"{tag}: another account's alias (403) gives not_found: {e!r}")
            fake.fail_next(403)
            e = err_of(cl.check)
            c.expect(e is not None and e.name == "service_error", f"{tag}: a 403 elsewhere is a service_error: {e!r}")
        else:
            fake.fail_next(403)
            e = err_of(cl.check)
            c.expect(e is not None and e.name == "login_refused", f"{tag}: 403 gives login_refused: {e!r}")

        e = err_of(cl.create, "ftp://example.com/")
        c.expect(e is not None and e.name == "bad_input", f"{tag}: a non-http origin gives bad_input: {e!r}")
    finally:
        fake.stop()
    e = err_of(cl.check)
    c.expect(e is not None and e.name == "server_unreachable", f"{tag}: a stopped service gives server_unreachable: {e!r}")

# SimpleLogin paging: 45 aliases, 30 of them the tool's.
fake = fake_alias_service.start("simplelogin", KEY)
try:
    for i in range(45):
        fake.add_alias(note=note(f"site{i}.example.com") if i % 3 else f"personal alias {i}")
    listed = ok(mk(fake).list) or []
    c.expect(len(listed) == 30, f"list reads every page: {len(listed)} aliases")
    lists = [(m, p, b) for m, p, h, b in fake.requests if p.startswith("/api/v2/aliases")]
    c.expect(lists and all(m == "POST" and isinstance(b, dict) and b.get("query") == "Created by the assistant stack for"
                           for m, p, b in lists),
             f"list asks SimpleLogin for the marker with query: {lists[:2]}")
    c.expect(len({p for m, p, b in lists}) == 2, f"list reads the 30 matches in pages 0 and 1: {[p for m, p, b in lists]}")
    first = next(a for a in reversed(fake.aliases) if a["note"].startswith("Created"))
    writes = len(fake.writes())
    host = first["note"].split(" for ")[1].split(" ")[0]
    r = ok(mk(fake).create, f"https://{host}/", today=TODAY)
    c.expect(r and r["reused"] and r["id"] == first["id"] and len(fake.writes()) == writes,
             f"reuse finds an alias on the last page: {r}")
    c.expect([x["created"] for x in listed] == sorted((x["created"] for x in listed), reverse=True),
             "list is newest first")
finally:
    fake.stop()

# Broken transports: a body cut short, a garbled status line, JSON that is
# not an object, and a service that trickles its answer past the timeout.
import socket  # noqa: E402
import threading  # noqa: E402


def raw_server(behaviour):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                conn.recv(65536)
                behaviour(conn)
            except OSError:
                pass
            finally:
                conn.close()
    threading.Thread(target=loop, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.getsockname()[1]}"


def cut(conn):
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{\"a\":")


def garbled(conn):
    conn.sendall(b"not http at all\r\n\r\n")


def array(conn):
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n[]")


def trickle(conn):
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 400\r\n\r\n")
    for _ in range(400):
        conn.sendall(b" ")
        time.sleep(0.25)


for name, fn, want in (("cut", cut, "server_unreachable"), ("garbled", garbled, "server_unreachable"),
                       ("array", array, "service_error"), ("trickle", trickle, "timeout")):
    srv, url = raw_server(fn)
    try:
        for service in ("simplelogin", "addy"):
            t0 = time.monotonic()
            e = err_of(alias_api.client(service, url, KEY, timeout=2, _allow_loopback_for_tests=True).list)
            took = time.monotonic() - t0
            c.expect(e is not None and e.name == want and took < 6,
                     f"{service}: a {name} answer gives {want} within the timeout: {e!r} after {took:.1f}s")
    finally:
        srv.close()

# URL checks
for bad in ("http://localhost:7777", "http://127.0.0.1", "http://10.0.0.5", "http://192.168.1.2",
            "http://169.254.1.1", "http://[::1]", "http://simplelogin", "ftp://example.com", "",
            "https://app.example.com/?q=1", "https://user@app.example.com"):
    e = err_of(alias_api.check_url, bad)
    c.expect(e is not None and e.name == "bad_input", f"check_url refuses {bad!r}: {e!r}")
c.expect(err_of(alias_api.check_url, "https://sl.example.com/") is None
         and alias_api.check_url("https://sl.example.com/") == "https://sl.example.com",
         "check_url accepts a public URL and drops the trailing /")
e = err_of(alias_api.client, "simplelogin", "http://10.0.0.5", KEY)
c.expect(e is not None and e.name == "bad_input", f"client() refuses a private url: {e!r}")
e = err_of(alias_api.client, "simplelogin", "http://10.0.0.5", KEY, _allow_loopback_for_tests=True)
c.expect(e is not None and e.name == "bad_input", f"the tests' flag lets only the stubs' hosts through: {e!r}")
e = err_of(alias_api.client, "simplelogin", "", KEY)
c.expect(e is not None and e.name == "bad_input", f"simplelogin needs a url: {e!r}")
c.expect(alias_api.client("addy", "", KEY).base == "https://app.addy.io", "addy defaults to https://app.addy.io")
e = err_of(alias_api.client, "mailgun", "https://x.example.com", KEY)
c.expect(e is not None and e.name == "bad_input", f"an unknown service gives bad_input: {e!r}")
c.expect(alias_api.host_of("https://WWW.Example.com:8443/signup?x=1") == "www.example.com", "host_of lowercases")
for bad in ("example.com", "mailto:a@example.com", "https://"):
    e = err_of(alias_api.host_of, bad)
    c.expect(e is not None and e.name == "bad_input", f"host_of refuses {bad!r}: {e!r}")

leaks = [s for s in seen if KEY in s]
c.expect(not leaks, f"the key appears in an error or a result: {leaks[:3]}")
c.expect(len(seen) > 50, f"enough results were checked for the key: {len(seen)}")
c.finish("ok: alias_api against stub SimpleLogin and addy.io")
