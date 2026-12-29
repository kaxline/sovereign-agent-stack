"""A stub SimpleLogin or addy.io API for the email-alias tests.

It follows the request and response shapes in the services' public API docs
(and, for addy.io, the open-source app at https://github.com/anonaddy/anonaddy),
for the calls compose/alias-mcp/alias_api.py makes. A request without the
right key gets 401.

Tests seed and inspect state in one neutral shape for both services:

    aliases:   {"id": str, "email", "note", "enabled", "mailbox_ids": [str],
                "created": int (seconds), "deleted": bool}
    mailboxes: {"id": str, "email", "verified", "default"}

and `requests` records (method, path with query, headers, body) for each call.
`fail_next(status)` answers the next request with that status;
`delay_next(seconds)` sleeps before answering it.

Run as a script (`python3 fake_alias_service.py SERVICE KEY [HOST [PORT]]`) it
serves until stopped and prints its URL.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SL_PAGE = 20
SL_DOMAINS = ["sl.example.net", "d.example.com"]
ADDY_DOMAINS = ["anonaddy.me", "d.example.com"]


class FakeService:
    def __init__(self, service: str, key: str, host: str = "127.0.0.1", port: int = 0) -> None:
        if service not in ("simplelogin", "addy"):
            raise ValueError(service)
        self.service = service
        self.key = key
        self.aliases: list[dict] = []
        self.mailboxes: list[dict] = [
            {"id": "1", "email": "person@example.org", "verified": True, "default": True},
            {"id": "2", "email": "second@example.org", "verified": True, "default": False},
            {"id": "3", "email": "pending@example.org", "verified": False, "default": False},
        ]
        if service == "addy":
            for m, uid in zip(self.mailboxes, ("a1", "a2", "a3")):
                m["id"] = f"{uid}000000-0000-4000-8000-000000000000"
        self.default_domain: str | None = "anonaddy.me"
        # SimpleLogin ids that belong to another account (answered with 403).
        self.foreign_ids: set[str] = set()
        self.requests: list[tuple[str, str, dict, object]] = []
        self._fail: list[int] = []
        self._fail_method: dict[str, int] = {}
        self._delay: list[float] = []
        self._next_id = 100
        self._lock = threading.Lock()
        self.server = ThreadingHTTPServer((host, port), self._handler())
        self.server.daemon_threads = True
        self.server.block_on_close = False
        h, p = self.server.server_address[:2]
        self.url = f"http://{h}:{p}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    # --- test controls -----------------------------------------------------
    def fail_next(self, status: int) -> None:
        self._fail.append(status)

    def fail_method(self, method: str, status: int) -> None:
        """The next METHOD request gets STATUS."""
        self._fail_method[method] = status

    def delay_next(self, seconds: float) -> None:
        self._delay.append(seconds)

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def add_alias(self, note: str = "", enabled: bool = True, email: str | None = None) -> dict:
        with self._lock:
            a = self._new_alias(email or f"seed{self._next_id}@sl.example.net", note, enabled,
                                [self.default_mailbox()["id"]])
        return a

    def alias(self, alias_id: str) -> dict | None:
        return next((a for a in self.aliases if a["id"] == str(alias_id)), None)

    def default_mailbox(self) -> dict:
        return next(m for m in self.mailboxes if m["default"])

    def writes(self) -> list[tuple[str, str]]:
        # SimpleLogin's list is a POST (it carries the search), but reads.
        return [(m, p) for m, p, _h, _b in self.requests
                if m != "GET" and not p.startswith("/api/v2/aliases")]

    # --- internals ---------------------------------------------------------
    def _new_alias(self, email: str, note: str, enabled: bool, mailbox_ids: list[str]) -> dict:
        self._next_id += 1
        aid = str(self._next_id) if self.service == "simplelogin" else \
            f"{self._next_id:08d}-0000-4000-8000-000000000000"
        a = {"id": aid, "email": email, "note": note, "enabled": enabled,
             "mailbox_ids": list(mailbox_ids), "created": 1_700_000_000 + self._next_id,
             "deleted": False}
        self.aliases.insert(0, a)  # newest first, as both services list them
        return a

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # quiet
                pass

            def _send(self, status: int, body: object = None) -> None:
                data = b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw.decode(errors="replace")
                fake.requests.append((method, self.path, dict(self.headers.items()), body))
                if fake._delay:
                    time.sleep(fake._delay.pop(0))
                if method in fake._fail_method:
                    return self._send(fake._fail_method.pop(method), {"error": "induced failure"})
                if fake._fail:
                    return self._send(fake._fail.pop(0), {"error": "induced failure"})
                if fake.service == "simplelogin":
                    if self.headers.get("Authentication") != fake.key:
                        return self._send(401, {"error": "Wrong api key"})
                elif self.headers.get("Authorization") != f"Bearer {fake.key}":
                    return self._send(401, {"message": "Unauthenticated."})
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                with fake._lock:
                    route = fake._sl if fake.service == "simplelogin" else fake._addy
                    status, out = route(method, parts.path, query, body if isinstance(body, dict) else {})
                self._send(status, out)

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_PATCH(self) -> None:
                self._handle("PATCH")

            def do_DELETE(self) -> None:
                self._handle("DELETE")

        return Handler

    # --- SimpleLogin -------------------------------------------------------
    def _sl_alias(self, a: dict) -> dict:
        boxes = [m for m in self.mailboxes if m["id"] in a["mailbox_ids"]]
        return {"id": int(a["id"]), "email": a["email"], "name": None, "enabled": a["enabled"],
                "creation_timestamp": a["created"], "note": a["note"] or None,
                "mailbox": {"id": int(boxes[0]["id"]), "email": boxes[0]["email"]} if boxes else None,
                "mailboxes": [{"id": int(m["id"]), "email": m["email"]} for m in boxes]}

    def _sl(self, method: str, path: str, q: dict, body: dict):
        live = [a for a in self.aliases if not a["deleted"]]
        if method == "GET" and path == "/api/user_info":
            return 200, {"name": "Person", "email": "person@example.org", "is_premium": True}
        if method == "GET" and path == "/api/v2/mailboxes":
            return 200, {"mailboxes": [{"id": int(m["id"]), "email": m["email"], "default": m["default"],
                                        "verified": m["verified"]} for m in self.mailboxes]}
        if method == "POST" and path == "/api/alias/random/new":
            a = self._new_alias(f"rand{self._next_id + 1}@{SL_DOMAINS[0]}", body.get("note") or "",
                                True, [self.default_mailbox()["id"]])
            return 201, self._sl_alias(a)
        if method == "GET" and path == "/api/v5/alias/options":
            return 200, {"can_create": True, "prefix_suggestion": q.get("hostname", ""),
                         "suffixes": [{"suffix": f".x7@{d}", "signed_suffix": f".x7@{d}.signed",
                                       "is_custom": False, "is_premium": False} for d in SL_DOMAINS]}
        if method == "POST" and path == "/api/v3/alias/custom/new":
            signed = body.get("signed_suffix", "")
            prefix = body.get("alias_prefix", "")
            ids = [str(i) for i in body.get("mailbox_ids") or []]
            if not signed.endswith(".signed") or not re.fullmatch(r"[a-z0-9._-]+", prefix) or not ids \
                    or any(i not in {m["id"] for m in self.mailboxes} for i in ids):
                return 400, {"error": "bad custom alias request"}
            a = self._new_alias(prefix + signed[: -len(".signed")], body.get("note") or "", True, ids)
            return 201, self._sl_alias(a)
        if method in ("GET", "POST") and path == "/api/v2/aliases":
            # POST carries {"query"}, matched against email, note and name.
            if "page_id" not in q:
                return 400, {"error": "page_id must be provided in request query"}
            page = int(q["page_id"])
            rows = live
            query = (body.get("query") or "").lower() if method == "POST" else ""
            if query:
                rows = [a for a in rows if query in a["email"].lower() or query in (a["note"] or "").lower()]
            return 200, {"aliases": [self._sl_alias(a) for a in rows[page * SL_PAGE:(page + 1) * SL_PAGE]]}
        m = re.fullmatch(r"/api/aliases/(\d+)(/toggle)?", path)
        if m:
            if m.group(1) in self.foreign_ids:
                return 403, {"error": "Forbidden"}
            a = next((x for x in live if x["id"] == m.group(1)), None)
            if a is None:
                # SimpleLogin answers an unknown (or deleted) id with 400.
                return 400, {"error": "Unknown error"}
            if m.group(2) and method == "POST":
                a["enabled"] = not a["enabled"]
                return 200, {"enabled": a["enabled"]}
            if method == "GET":
                return 200, self._sl_alias(a)
            if method == "PATCH":
                if "mailbox_ids" in body:
                    a["mailbox_ids"] = [str(i) for i in body["mailbox_ids"]]
                return 200, {"ok": True}
            if method == "DELETE":
                self.aliases.remove(a)
                return 200, {"deleted": True}
        return 404, {"error": f"no route {method} {path}"}

    # --- addy.io -----------------------------------------------------------
    def _addy_alias(self, a: dict) -> dict:
        local, _, domain = a["email"].partition("@")
        created = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(a["created"]))
        return {"id": a["id"], "local_part": local, "domain": domain, "email": a["email"],
                "active": a["enabled"], "description": a["note"] or None,
                "recipients": [{"id": i} for i in a["mailbox_ids"]],
                "created_at": created, "updated_at": created,
                "deleted_at": created if a["deleted"] else None}

    def _addy(self, method: str, path: str, q: dict, body: dict):
        if method == "GET" and path == "/api/v1/account-details":
            return 200, {"data": {"id": "u1", "username": "person",
                                  "default_recipient_id": self.default_mailbox()["id"],
                                  "default_alias_domain": self.default_domain,
                                  "default_alias_format": "random_characters"}}
        if method == "GET" and path == "/api/v1/domain-options":
            return 200, {"data": ADDY_DOMAINS, "sharedDomains": ADDY_DOMAINS[:1],
                         "defaultAliasDomain": self.default_domain,
                         "defaultAliasFormat": "random_characters"}
        if method == "GET" and path == "/api/v1/recipients":
            return 200, {"data": [{"id": m["id"], "email": m["email"],
                                   "email_verified_at": "2026-01-01 00:00:00" if m["verified"] else None}
                                  for m in self.mailboxes]}
        if path == "/api/v1/aliases" and method == "GET":
            size = int(q.get("page[size]", 100))
            if not 1 <= size <= 100:
                return 422, {"message": "The page.size field must not be greater than 100."}
            number = int(q.get("page[number]", 1))
            search = q.get("filter[search]")
            if search is not None and not 3 <= len(search) <= 50:
                return 422, {"message": "The filter.search field must be between 3 and 50 characters."}
            rows = [a for a in self.aliases if not a["deleted"]]
            if search:
                s = search.lower()
                rows = [a for a in rows if s in a["email"].lower() or s in (a["note"] or "").lower()]
            last = max(1, -(-len(rows) // size))
            chunk = rows[(number - 1) * size:number * size]
            return 200, {"data": [self._addy_alias(a) for a in chunk],
                         "meta": {"current_page": number, "last_page": last, "per_page": size,
                                  "total": len(rows)}}
        if path == "/api/v1/aliases" and method == "POST":
            domain = body.get("domain")
            if domain not in ADDY_DOMAINS:
                return 422, {"message": "The selected domain is invalid."}
            ids = body.get("recipient_ids") or [self.default_mailbox()["id"]]
            if any(i not in {m["id"] for m in self.mailboxes} for i in ids):
                return 422, {"message": "The selected recipient ids is invalid."}
            a = self._new_alias(f"r{self._next_id + 1}@{domain}", body.get("description") or "", True, ids)
            return 201, {"data": self._addy_alias(a)}
        if path == "/api/v1/active-aliases" and method == "POST":
            a = self.alias(body.get("id", ""))
            if a is None or a["deleted"]:
                return 404, {"message": "Not found."}
            a["enabled"] = True
            return 200, {"data": self._addy_alias(a)}
        m = re.fullmatch(r"/api/v1/(aliases|active-aliases)/([0-9a-f-]+)", path)
        if m:
            a = self.alias(m.group(2))
            if a is None or a["deleted"]:
                return 404, {"message": "Not found."}
            if m.group(1) == "active-aliases" and method == "DELETE":
                a["enabled"] = False
                return 204, None
            if m.group(1) == "aliases" and method == "GET":
                return 200, {"data": self._addy_alias(a)}
            if m.group(1) == "aliases" and method == "DELETE":
                a["deleted"] = True
                a["enabled"] = False
                return 204, None
        return 404, {"message": f"no route {method} {path}"}


def start(service: str, key: str, host: str = "127.0.0.1", port: int = 0) -> FakeService:
    return FakeService(service, key, host, port)


if __name__ == "__main__":
    args = sys.argv[1:]
    fake = start(args[0], args[1], args[2] if len(args) > 2 else "127.0.0.1",
                 int(args[3]) if len(args) > 3 else 0)
    print(fake.url, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        fake.stop()
