"""Client for SimpleLogin and addy.io, used by the alias-mcp server and by
scripts/alias.sh (through alias_cli.py). Standard library only.

Every alias it makes carries the note MARKER + "<host> on <YYYY-MM-DD>", and
list, disable, enable and delete act only on aliases with that note, so the
person's own aliases are never touched. Failures raise AliasError with a
shared error name; no message holds the API key or a request header.

Only alias services on the public internet are used: a URL whose host is a
dotless name, or that is or resolves to a loopback, private, link-local or
otherwise non-global address, is refused (bad_input), and redirects are not
followed.
"""

from __future__ import annotations

import datetime as _dt
import http.client
import ipaddress
import json
import re
import secrets
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

MARKER = "Created by the assistant stack for "
NOTE_RE = re.compile(r"^Created by the assistant stack for (\S+) on (\d{4}-\d{2}-\d{2})$")
ADDY_DEFAULT_URL = "https://app.addy.io"
SERVICES = ("simplelogin", "addy")
ERROR_NAMES = ("login_refused", "server_unreachable", "timeout", "not_found", "bad_input",
               "service_error", "no_mailbox")
_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_HOST_RE = re.compile(r"^[a-z0-9._:-]+$")
_MAX_PAGES = 200


class AliasError(Exception):
    def __init__(self, name: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.name = name
        self.status = status  # the HTTP status, for login_refused and service_error


def _bad(message: str) -> AliasError:
    return AliasError("bad_input", message)


def _global_ip(text: str) -> bool:
    try:
        return ipaddress.ip_address(text.split("%", 1)[0]).is_global
    except ValueError:
        return False


_TEST_HOSTS = ("127.0.0.1", "::1", "localhost", "host.docker.internal")


def _test_host(host: str, allow_loopback: bool) -> bool:
    return allow_loopback and host in _TEST_HOSTS


def check_url(url: str, _allow_loopback_for_tests: bool = False) -> str:
    """URL without a trailing /, or bad_input when it isn't an http(s) URL on
    an internet host. The tests' flag lets the stub services' hosts (loopback
    and host.docker.internal) through, and nothing else."""
    if not isinstance(url, str) or not url:
        raise _bad("the alias service URL is empty")
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        parts.port  # noqa: B018  (raises on a bad port)
    except ValueError:
        raise _bad("the alias service URL is not a valid URL") from None
    if parts.scheme not in ("http", "https") or not host:
        raise _bad("the alias service URL must be an http or https URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise _bad("the alias service URL may not hold a user, a query or a fragment")
    if _test_host(host, _allow_loopback_for_tests):
        return url.rstrip("/")
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        literal = True
    except ValueError:
        literal = False
    if literal:
        if not _global_ip(host):
            raise _bad(f"{host} is not an internet address; only alias services on the internet are supported")
    elif "." not in host.strip(".") or host.rstrip(".").endswith(".localhost") \
            or host.rstrip(".") == "localhost":
        raise _bad(f"{host} is not an internet host name; only alias services on the internet are supported")
    return url.rstrip("/")


def host_of(origin: str) -> str:
    """Lowercased host of an http or https URL, without port or path."""
    try:
        parts = urllib.parse.urlsplit(origin if isinstance(origin, str) else "")
        host = parts.hostname or ""
    except ValueError:
        host, parts = "", None
    if parts is None or parts.scheme not in ("http", "https") or not host:
        raise _bad("origin must be an http or https URL with a host, such as https://example.com")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise _bad("origin's host is not a valid host name") from None
    if not _HOST_RE.match(host):
        raise _bad("origin's host is not a valid host name")
    return host


def _today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).date().isoformat()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401
        return None


class Client:
    """One account. Subclasses implement the service calls."""

    # HTTP statuses that mean the key was refused, and those that mean an
    # alias lookup found no such alias (of this account).
    LOGIN_STATUSES: tuple[int, ...] = (401, 403)
    MISSING_STATUSES: tuple[int, ...] = (404,)

    def __init__(self, base: str, key: str, domain: str = "", extra_mailbox: str = "",
                 timeout: float = 20.0, allow_loopback: bool = False) -> None:
        self.base = base
        self._key = key
        self.domain = (domain or "").strip().lower()
        self.extra_mailbox = (extra_mailbox or "").strip().lower()
        self.timeout = timeout
        self._allow_loopback = allow_loopback
        self._opener = urllib.request.build_opener(_NoRedirect())

    # --- shared ------------------------------------------------------------
    def _headers(self) -> dict:
        raise NotImplementedError

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def _check_resolved(self) -> None:
        parts = urllib.parse.urlsplit(self.base)
        if _test_host(parts.hostname or "", self._allow_loopback):
            return
        try:
            infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                                       proto=socket.IPPROTO_TCP)
        except (socket.gaierror, UnicodeError, OSError):
            raise AliasError("server_unreachable", f"{parts.hostname} could not be resolved") from None
        if any(not _global_ip(info[4][0]) for info in infos):
            raise _bad(f"{parts.hostname} resolves to an address that is not on the internet; "
                       "only alias services on the internet are supported")

    def _request(self, method: str, path: str, query: dict | None = None, body: dict | None = None):
        self._check_resolved()
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=self._headers())
        # The socket timeout restarts on every read, so a service that
        # trickles its answer is held to one deadline for the whole request.
        deadline = time.monotonic() + self.timeout
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                chunks = []
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if time.monotonic() > deadline:
                        raise TimeoutError
                if resp.length:  # the body ended before its Content-Length
                    raise http.client.IncompleteRead(b"".join(chunks), resp.length)
                raw = b"".join(chunks)
        except urllib.error.HTTPError as e:
            status = e.code
            detail = ""
            try:
                payload = json.loads(e.read() or b"{}")
                if isinstance(payload, dict):
                    detail = str(payload.get("error") or payload.get("message") or "")[:200]
            except (ValueError, OSError):
                pass
            finally:
                e.close()
            if status in self.LOGIN_STATUSES:
                raise AliasError("login_refused", f"the alias service refused the API key (HTTP {status})",
                                 status) from None
            msg = f"the alias service answered HTTP {status}"
            if detail:
                msg += f": {self._scrub(detail)}"
            raise AliasError("service_error", msg, status) from None
        except (TimeoutError, socket.timeout):
            raise AliasError("timeout", f"the alias service did not answer within {self.timeout:g} seconds") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise AliasError("timeout",
                                 f"the alias service did not answer within {self.timeout:g} seconds") from None
            raise AliasError("server_unreachable", "the alias service could not be reached") from None
        except (ConnectionError, OSError, http.client.HTTPException):
            raise AliasError("server_unreachable", "the alias service could not be reached") from None
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except ValueError:
            raise AliasError("service_error", "the alias service sent an answer that is not JSON") from None
        if not isinstance(payload, dict):
            raise AliasError("service_error", "the alias service sent an answer that is not a JSON object")
        return payload

    @staticmethod
    def _shape(alias_id: str, address: str, note: str, enabled: bool) -> dict | None:
        m = NOTE_RE.match(note or "")
        if not m:
            return None
        return {"id": alias_id, "address": address, "origin": m.group(1), "created": m.group(2),
                "enabled": bool(enabled)}

    def _check_id(self, alias_id) -> str:
        alias_id = str(alias_id) if isinstance(alias_id, (str, int)) else ""
        if not _ID_RE.match(alias_id):
            raise _bad("id must be an alias id from alias_list")
        return alias_id

    def _marked(self, alias_id) -> dict:
        """The tool's alias with this id, or not_found."""
        alias_id = self._check_id(alias_id)
        try:
            a = self._get(alias_id)
        except AliasError as e:
            if e.status in self.MISSING_STATUSES:
                a = None
            else:
                raise
        if a is None:
            raise AliasError("not_found", f"no alias {alias_id} made by the assistant stack on this account")
        return a

    # --- interface ---------------------------------------------------------
    def check(self) -> None:
        """Checks the key, and that extra_mailbox (if set) is a verified mailbox."""
        self._check_key()
        if self.extra_mailbox:
            self._mailbox_ids()

    def list(self) -> list[dict]:
        out = [a for a in self._list_all() if a]
        out.sort(key=lambda a: a["created"], reverse=True)  # stable: keeps the service's order within a day
        return out

    def create(self, origin: str, today: str | None = None) -> dict:
        host = host_of(origin)
        for a in self.list():
            if a["origin"] == host and a["enabled"]:
                return {**a, "reused": True}
        note = f"{MARKER}{host} on {today or _today()}"
        a = self._create(host, note)
        if a is None:
            raise AliasError("service_error", "the alias service did not return the new alias")
        return {**a, "reused": False}

    def disable(self, alias_id) -> dict:
        a = self._marked(alias_id)
        return self._set_enabled(a, False) if a["enabled"] else a

    def enable(self, alias_id) -> dict:
        a = self._marked(alias_id)
        return a if a["enabled"] else self._set_enabled(a, True)

    def delete(self, alias_id) -> dict:
        a = self._marked(alias_id)
        self._delete(a["id"])
        return {"id": a["id"], "deleted": True}

    # --- per service -------------------------------------------------------
    def _check_key(self) -> None: ...
    def _mailbox_ids(self) -> list[str]: ...
    def _list_all(self) -> list[dict | None]: ...
    def _get(self, alias_id: str) -> dict | None: ...
    def _create(self, host: str, note: str) -> dict | None: ...
    def _set_enabled(self, a: dict, enabled: bool) -> dict: ...
    def _delete(self, alias_id: str) -> None: ...


class SimpleLogin(Client):
    PAGE = 20
    # SimpleLogin answers a bad key with 401, an unknown or deleted alias id
    # with 400, and another account's alias with 403.
    LOGIN_STATUSES = (401,)
    MISSING_STATUSES = (400, 403, 404)

    def _headers(self) -> dict:
        return {"Authentication": self._key, "Accept": "application/json",
                "Content-Type": "application/json"}

    def _alias(self, a) -> dict | None:
        if not isinstance(a, dict) or "id" not in a:
            return None
        return self._shape(str(a["id"]), str(a.get("email", "")), a.get("note") or "", a.get("enabled"))

    def _check_key(self) -> None:
        self._request("GET", "/api/user_info")

    def _mailbox_ids(self) -> list[str]:
        out = self._request("GET", "/api/v2/mailboxes") or {}
        boxes = out.get("mailboxes")
        boxes = [m for m in boxes if isinstance(m, dict)] if isinstance(boxes, list) else []
        default = next((m for m in boxes if m.get("default")), None)
        if default is None:
            raise AliasError("service_error", "the account has no default mailbox")
        ids = [str(default["id"])]
        if self.extra_mailbox:
            extra = next((m for m in boxes if str(m.get("email", "")).lower() == self.extra_mailbox
                          and m.get("verified")), None)
            if extra is None:
                raise AliasError("no_mailbox", f"{self.extra_mailbox} is not a verified mailbox on this account")
            if str(extra["id"]) not in ids:
                ids.append(str(extra["id"]))
        return ids

    def _list_all(self) -> list[dict | None]:
        out = []
        for page in range(_MAX_PAGES):
            # query matches email, note and name, so only the stack's aliases
            # (and the odd lookalike, which NOTE_RE drops) come back.
            batch = (self._request("POST", "/api/v2/aliases", {"page_id": page},
                                   {"query": MARKER.strip()}) or {}).get("aliases")
            batch = batch if isinstance(batch, list) else []
            out.extend(self._alias(a) for a in batch)
            if len(batch) < self.PAGE:
                break
        return out

    def _get(self, alias_id: str) -> dict | None:
        return self._alias(self._request("GET", f"/api/aliases/{alias_id}"))

    def _create(self, host: str, note: str) -> dict | None:
        if not self.domain:
            ids = self._mailbox_ids() if self.extra_mailbox else None
            a = self._alias(self._request("POST", "/api/alias/random/new", {"hostname": host}, {"note": note}))
            if a and ids:
                try:
                    self._request("PATCH", f"/api/aliases/{a['id']}", body={"mailbox_ids": [int(i) for i in ids]})
                except AliasError:
                    # Left in place, the next create would reuse it without the extra mailbox.
                    try:
                        self._delete(a["id"])
                    except AliasError:
                        pass
                    raise
            return a
        ids = self._mailbox_ids()
        options = self._request("GET", "/api/v5/alias/options", {"hostname": host}) or {}
        suffix = next((s for s in options.get("suffixes", []) if isinstance(s, dict)
                       and str(s.get("suffix", "")).rpartition("@")[2].lower() == self.domain), None)
        if suffix is None:
            raise _bad(f"the account offers no alias suffix on {self.domain}")
        prefix = "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(10))
        return self._alias(self._request("POST", "/api/v3/alias/custom/new", {"hostname": host},
                                         {"alias_prefix": prefix, "signed_suffix": suffix["signed_suffix"],
                                          "mailbox_ids": [int(i) for i in ids], "note": note}))

    def _set_enabled(self, a: dict, enabled: bool) -> dict:
        # toggle flips the state, so callers only call it when the state differs
        out = self._request("POST", f"/api/aliases/{a['id']}/toggle") or {}
        return {**a, "enabled": bool(out.get("enabled", enabled))}

    def _delete(self, alias_id: str) -> None:
        self._request("DELETE", f"/api/aliases/{alias_id}")


class Addy(Client):
    PAGE = 100

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}", "Accept": "application/json",
                "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest"}

    def _alias(self, a) -> dict | None:
        if not isinstance(a, dict) or "id" not in a or a.get("deleted_at"):
            return None
        return self._shape(str(a["id"]), str(a.get("email", "")), a.get("description") or "", a.get("active"))

    def _account(self) -> dict:
        out = self._request("GET", "/api/v1/account-details") or {}
        return out.get("data") if isinstance(out.get("data"), dict) else {}

    def _check_key(self) -> None:
        self._account()

    def _mailbox_ids(self) -> list[str]:
        default = self._account().get("default_recipient_id")
        if not default:
            raise AliasError("service_error", "the account has no default recipient")
        ids = [str(default)]
        if self.extra_mailbox:
            rows = (self._request("GET", "/api/v1/recipients") or {}).get("data")
            rows = rows if isinstance(rows, list) else []
            extra = next((r for r in rows if isinstance(r, dict)
                          and str(r.get("email", "")).lower() == self.extra_mailbox
                          and r.get("email_verified_at")), None)
            if extra is None:
                raise AliasError("no_mailbox", f"{self.extra_mailbox} is not a verified recipient on this account")
            if str(extra["id"]) not in ids:
                ids.append(str(extra["id"]))
        return ids

    def _list_all(self) -> list[dict | None]:
        out = []
        for page in range(1, _MAX_PAGES + 1):
            res = self._request("GET", "/api/v1/aliases", {"filter[search]": MARKER.strip().lower(),
                                                           "page[size]": self.PAGE, "page[number]": page}) or {}
            rows = res.get("data")
            out.extend(self._alias(a) for a in (rows if isinstance(rows, list) else []))
            meta = res.get("meta") if isinstance(res.get("meta"), dict) else {}
            if page >= int(meta.get("last_page") or 1):
                break
        return out

    def _get(self, alias_id: str) -> dict | None:
        return self._alias((self._request("GET", f"/api/v1/aliases/{alias_id}") or {}).get("data"))

    def _default_domain(self) -> str:
        # account-details carries default_alias_domain (UserResource in
        # https://github.com/anonaddy/anonaddy, app/Http/Resources/UserResource.php).
        # It may be null; then use the first of the account's domain options
        # (DomainOptionController, GET /api/v1/domain-options).
        domain = self._account().get("default_alias_domain")
        if domain:
            return str(domain)
        options = (self._request("GET", "/api/v1/domain-options") or {}).get("data") or []
        if not options:
            raise AliasError("service_error", "the account offers no alias domain")
        return str(options[0])

    def _create(self, host: str, note: str) -> dict | None:
        body = {"domain": self.domain or self._default_domain(), "format": "random_characters",
                "description": note}
        if self.extra_mailbox:
            body["recipient_ids"] = self._mailbox_ids()
        return self._alias((self._request("POST", "/api/v1/aliases", body=body) or {}).get("data"))

    def _set_enabled(self, a: dict, enabled: bool) -> dict:
        if enabled:
            self._request("POST", "/api/v1/active-aliases", body={"id": a["id"]})
        else:
            self._request("DELETE", f"/api/v1/active-aliases/{a['id']}")
        return {**a, "enabled": enabled}

    def _delete(self, alias_id: str) -> None:
        # a soft delete; /forget is never called
        self._request("DELETE", f"/api/v1/aliases/{alias_id}")


def client(service: str, url: str, key: str, domain: str = "", extra_mailbox: str = "",
           timeout: float = 20.0, _allow_loopback_for_tests: bool = False) -> Client:
    if service not in SERVICES:
        raise _bad("service must be simplelogin or addy")
    if not key:
        raise _bad("the API key is empty")
    if not url:
        if service == "simplelogin":
            raise _bad("url is required for simplelogin, such as https://app.simplelogin.io")
        url = ADDY_DEFAULT_URL
    base = check_url(url, _allow_loopback_for_tests)
    cls = SimpleLogin if service == "simplelogin" else Addy
    return cls(base, key, domain, extra_mailbox, timeout, _allow_loopback_for_tests)
