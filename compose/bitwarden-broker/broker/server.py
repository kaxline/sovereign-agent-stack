"""The broker's HTTP API: TCP on loopback for the agent side, a Unix socket for values.

The broker shares the ``hermes`` container's network namespace, so agent code
can reach the TCP port. No TCP route returns a password, TOTP code, seed or
session key: ``/fill`` writes the value into the page itself and returns only
digests of it (``digest_redaction.build_entry``). The Unix socket at
``BITWARDEN_SYNC_SOCKET`` (mode 600, never bound on TCP) carries the calls
that handle values: ``POST /unlock`` and ``POST /lock`` for ``manual``
accounts (``python3 -m broker.unlock``), and ``POST /save-login``, which
stores a login a client's user approved (``python3 -m broker.save_login``,
run by scripts/vault.sh save-login).

The ``/signin/*`` routes drive the signer's own Chromium over the socket at
``BITWARDEN_SIGNIN_SOCKET`` (broker/signin.py): the password and the TOTP code
go to the signer, never to a reply, and ``/signin/finish`` writes the site's
session into the agent's tab. ``/health`` reports the signer's state.

Request bodies are JSON objects of at most 64 KiB, with no duplicate keys and
no keys a route does not take. Every error body is ``{"error": "<code>"}`` with
a fixed code. The access log has one line per request: method, route, status
and the handle when the body names one. Bodies, item names, sites and bw's
output are never logged.

A sync thread runs ``bw sync`` per unlocked account every
``BITWARDEN_SYNC_MINUTES``, unlocks ``stored`` accounts again after a lock or a
failed start, and, when ``BITWARDEN_IDLE_LOCK_MINUTES`` is above 0, locks a
``manual`` account that has gone that long since its last fill or unlock.
After each sync, pending access requests for a host now in scope are marked
done, and denylist entries for items no longer in scope are dropped, so a later
grant of the same item lists it again.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import math
import os
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import browsers, bwcli, cdp, digest_redaction, signin
from .accounts import load_all
from .bwcli import AlreadySaved, Bw, BwError
from .origins import normalize_origin
from .requests_store import RequestError, Store
from .signin_client import SignerClient
from .vault import HANDLE_PREFIX, Denylist, Vault, parse_handle

ACCESS_LOG = logging.getLogger("broker.access")
LOG = logging.getLogger("broker.server")

MAX_BODY = 64 * 1024
MAX_DRAIN = 1 << 20
FILL_TIMEOUT = 10.0
DEFAULT_LISTEN = "127.0.0.1:8099"
# 32 bytes of hex from scripts/setup.sh; shorter is a placeholder.
API_TOKEN_MIN = 32
DEFAULT_SOCKET = "/run/bitwarden-sync/sync.sock"
DEFAULT_SIGNIN_SOCKET = "/run/bitwarden-signin/signin.sock"
MAX_TEXT = 4096  # the signer's limit for typed text
# Fill errors for which no setter ran in the page, so no redaction entry is returned.
# Every other outcome returns one, write_unconfirmed and a timeout included. An entry
# carries its HMAC key, so whoever reads the response can brute-force a short value
# such as a TOTP code from it; the spec accepts that (Redaction). Leaving it out here
# keeps a bad target id from handing out entries for any in-scope item.
NOTHING_WRITTEN = (cdp.TARGET_NOT_FOUND, cdp.ORIGIN_MISMATCH, cdp.NO_FIELD)
METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")
# GET /items syncs when the local vault may be older than this many seconds.
ITEMS_SYNC_INTERVAL = 60.0

# POST /sync runs at most once at a time and at most once per this many
# seconds (Config.sync_min_seconds); a call inside the interval gets the last
# result back.
SYNC_MIN_INTERVAL = 30.0
_STATUS_CODES = {400: "bad_request", 404: "not_found", 405: "method_not_allowed", 408: "timeout",
                 413: "too_large", 414: "too_large", 431: "too_large", 501: "method_not_allowed"}


class ConfigError(Exception):
    pass


def _browsers(raw: str | None) -> dict:
    """browsers.load, with its refusal as a ConfigError so main() says "not
    starting" and exits 2 instead of printing a traceback."""
    try:
        return browsers.load(raw)
    except browsers.ProviderError as exc:
        raise ConfigError(str(exc)) from None


class HttpError(Exception):
    def __init__(self, status: int, code: str, extra: dict | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.extra = extra or {}  # fixed, value-free fields beside "error" (already_saved's handle)


@dataclass(frozen=True)
class Config:
    instances_dir: Path
    data_dir: Path
    secrets_dir: Path
    sync_seconds: float
    idle_seconds: float
    listen: tuple[str, int]
    api_token: str
    browsers: dict
    socket_path: Path
    signin_socket: Path
    bw_path: str
    sync_min_seconds: float = SYNC_MIN_INTERVAL
    # GET /items syncs first when the local vault may be older than this. The agent
    # chooses what to sign in to from that listing, so an item added or changed on the
    # server should not be invisible for a whole BITWARDEN_SYNC_MINUTES.
    items_sync_seconds: float = ITEMS_SYNC_INTERVAL

    @classmethod
    def from_env(cls, env) -> Config:
        dirs = {}
        for name in ("BITWARDEN_INSTANCES_DIR", "BITWARDEN_DATA_DIR", "BITWARDEN_SECRETS_DIR"):
            if not env.get(name):
                raise ConfigError(f"{name} is required")
            dirs[name] = Path(env[name])
        config = cls(
            instances_dir=dirs["BITWARDEN_INSTANCES_DIR"],
            data_dir=dirs["BITWARDEN_DATA_DIR"],
            secrets_dir=dirs["BITWARDEN_SECRETS_DIR"],
            sync_seconds=_minutes(env, "BITWARDEN_SYNC_MINUTES", "10", allow_zero=False),
            idle_seconds=_minutes(env, "BITWARDEN_IDLE_LOCK_MINUTES", "0", allow_zero=True),
            listen=_listen(env.get("BITWARDEN_LISTEN") or DEFAULT_LISTEN),
            api_token=_api_token(env.get("BITWARDEN_API_TOKEN_FILE") or ""),
            browsers=_browsers(env.get("BROWSER_PROVIDERS")),
            socket_path=Path(env.get("BITWARDEN_SYNC_SOCKET") or DEFAULT_SOCKET),
            signin_socket=Path(env.get("BITWARDEN_SIGNIN_SOCKET") or DEFAULT_SIGNIN_SOCKET),
            bw_path=env.get("BITWARDEN_BW") or "bw",
            # Test hook: scripts/test-bitwarden-*.py set 0 to sync back to back.
            sync_min_seconds=_seconds(env, "BITWARDEN_SYNC_MIN_SECONDS", SYNC_MIN_INTERVAL),
            items_sync_seconds=_seconds(env, "BITWARDEN_ITEMS_SYNC_SECONDS", ITEMS_SYNC_INTERVAL),
        )
        if not config.api_token and not ipaddress.ip_address(config.listen[0]).is_loopback:
            raise ConfigError("BITWARDEN_LISTEN off loopback needs BITWARDEN_API_TOKEN_FILE: "
                              "without it anything on the network could call the API")
        return config


def _seconds(env, name: str, default: float) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise ConfigError(f"{name} must be a number of seconds")
    return value


def _minutes(env, name: str, default: str, allow_zero: bool) -> float:
    raw = (env.get(name) or "").strip() or default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        raise ConfigError(f"{name} must be a number of minutes{'' if allow_zero else ' above 0'}")
    return value * 60


def _listen(raw: str) -> tuple[str, int]:
    """The API's address and port.

    An address off loopback (0.0.0.0 on the credentials network) is allowed, and
    then a bearer token is required: ``Config.from_env`` refuses one without the
    other, so the API is never reachable from a network with no check on it.
    """
    host, sep, port = raw.strip().rpartition(":")
    host = host.strip("[]")
    try:
        ipaddress.ip_address(host)
        number = int(port)
    except ValueError:
        host, number = "", -1
    if not sep or not host or not 0 <= number <= 65535:
        raise ConfigError("BITWARDEN_LISTEN must be an address and port, such as 127.0.0.1:8099")
    return host, number


def _api_token(path: str) -> str:
    """The bearer token every TCP request must carry, from BITWARDEN_API_TOKEN_FILE.

    Empty when no file is configured, which only a loopback listen allows.
    """
    if not path:
        return ""
    try:
        token = Path(path).read_text(encoding="utf-8", errors="strict").strip()
    except (OSError, UnicodeDecodeError):
        raise ConfigError(f"BITWARDEN_API_TOKEN_FILE ({path}) cannot be read") from None
    if len(token) < API_TOKEN_MIN or any(c.isspace() for c in token):
        raise ConfigError(f"the token in {path} must be at least {API_TOKEN_MIN} characters "
                          "with no whitespace")
    return token


def _fields(body, required=(), optional=()) -> dict:
    if not isinstance(body, dict):
        raise HttpError(400, "bad_request")
    keys = set(body)
    if not set(required) <= keys or keys - set(required) - set(optional):
        raise HttpError(400, "bad_request")
    return body


def _tab(target_id, browser) -> None:
    """The agent tab a fill or a handover writes into: a target id in a named provider."""
    if not isinstance(target_id, str) or not isinstance(browser, str) or not browser:
        raise HttpError(400, "bad_request")


def _ref(ref) -> int:
    if not isinstance(ref, int) or isinstance(ref, bool) or ref <= 0:
        raise HttpError(400, "bad_request")
    return ref


def _parse_json(raw: bytes):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError("duplicate key")
            out[key] = value
        return out

    def constant(_name):
        raise ValueError("not JSON")

    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise HttpError(400, "bad_request")
    return body


class Broker:
    def __init__(self, config: Config):
        self.config = config
        # The instance store plus broker/local-account.json (make vault-init).
        accounts, self.refused = load_all(config.instances_dir, config.data_dir / "broker", config.secrets_dir)
        self.account_errors = [r.message for r in self.refused]
        self.accounts = {a.slug: a for a in accounts}
        self.bws = {a.slug: Bw(a, config.data_dir / "bw", config.secrets_dir, bw_path=config.bw_path)
                    for a in accounts}
        store_dir = config.data_dir / "broker"
        # A store that does not load stops the broker: starting empty would drop requests or
        # serve released items again.
        try:
            self.denylist = Denylist(store_dir / "denylist.json")
        except (OSError, ValueError):
            raise ConfigError("denylist.json cannot be loaded; fix or move it") from None
        try:
            self.requests = Store(store_dir / "requests.json", accounts=self.accounts)
        except (OSError, ValueError):
            raise ConfigError("requests.json cannot be loaded; fix or move it") from None
        self.vault = Vault(self.bws, self.denylist)
        self._guard = threading.Lock()
        self._activity: dict[str, float] = {}
        self._last_sync: dict[str, float] = {}
        self._unlocking = {slug: threading.Lock() for slug in self.bws}
        self._syncing = {slug: threading.Lock() for slug in self.bws}  # one bw sync per account at a time
        self._sync_call = threading.Lock()  # one POST /sync at a time
        self._sync_result: tuple[float, dict] | None = None  # (monotonic end, result) of the last POST /sync
        self.signin = signin.SignIn(self.vault, self.bws, SignerClient(config.signin_socket),
                                    touch=self._touch, resync=self._resync)

    # --- TCP routes ---------------------------------------------------------

    def get_accounts(self, _body) -> list:
        return [{"slug": slug, "mode": a.mode, "scope": a.scope_kind, "state": self.bws[slug].state,
                 "error_class": self.bws[slug].error_class, "logged_in": self.bws[slug].logged_in,
                 "retry_after": self.bws[slug].retry_after()} for slug, a in sorted(self.accounts.items())]

    def get_items(self, _body) -> list:
        self._sync_if_stale()
        return [{"handle": m.handle, "label": m.label, "username": m.username, "origins": list(m.origins),
                 "has_totp": m.has_totp, "sign_in_only": not m.in_page_fill} for m in self.vault.items()]

    def get_health(self, _body) -> dict:
        return {"status": "ok", "accounts": [{"slug": s, "state": self.bws[s].state} for s in sorted(self.bws)],
                "signer": self.signin.status(),
                "account_errors": list(self.account_errors),
                "refused": [{"file": r.file, "error": r.cause, "message": r.message} for r in self.refused]}

    def post_fill(self, body) -> dict:
        _fields(body, required=("handle", "target_id", "browser"), optional=("field", "base"))
        field = body.get("field", "password")
        if field not in cdp.FIELDS:
            raise HttpError(400, "invalid_field")
        base = body.get("base")
        if not digest_redaction.valid_base(base):
            raise HttpError(400, "invalid_base")
        target_id, handle = body["target_id"], body["handle"]
        _tab(target_id, body["browser"])
        if not isinstance(handle, str):
            raise HttpError(400, "bad_request")
        endpoint = self._endpoint(body["browser"])
        meta = self.vault.get(handle)
        if meta is None:
            raise HttpError(404, "unknown_handle")
        if not meta.in_page_fill:
            raise HttpError(409, "sign_in_only")
        if field == "totp" and not meta.has_totp:
            raise HttpError(400, "no_totp")
        bw = self.bws[meta.account]
        value = None
        try:
            try:
                value = bwcli.read_secret(bw, meta.item_id, field, resync=lambda: self._resync(meta.account))
            except bwcli.SecretUnavailable as exc:
                code = exc.code
            else:
                code = None
            if code is not None:
                raise HttpError(bwcli.READ_STATUS[code], code)
            # A release can land while bw ran; it wins.
            if self.vault.get(handle) is None:
                raise HttpError(404, "unknown_handle")
            result = cdp.fill(endpoint, target_id, meta.origins, value, timeout=FILL_TIMEOUT, field=field)
            self._touch(meta.account)
            redaction = None
            if result.filled or result.error not in NOTHING_WRITTEN:
                redaction = digest_redaction.build_entry(value, base)
            return {"filled": result.filled, "origin": result.origin, "error": result.error,
                    "redaction": redaction}
        finally:
            value = None

    # --- Sign-in routes -----------------------------------------------------

    def post_signin_start(self, body) -> dict:
        _fields(body, required=("handle", "target_id", "browser"))
        _tab(body["target_id"], body["browser"])
        if not isinstance(body["handle"], str):
            raise HttpError(400, "bad_request")
        endpoint = self._endpoint(body["browser"])
        return self._signin(lambda: self.signin.start(body["handle"], body["target_id"], endpoint))

    def post_signin_snapshot(self, body) -> dict:
        _fields(body)
        return self._signin(self.signin.snapshot)

    def post_signin_click(self, body) -> dict:
        _fields(body, required=("ref",))
        return self._signin(lambda: self.signin.click(_ref(body["ref"])))

    def post_signin_type(self, body) -> dict:
        _fields(body, required=("ref", "text"))
        text = body["text"]
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise HttpError(400, "bad_request")
        return self._signin(lambda: self.signin.type(_ref(body["ref"]), text))

    def post_signin_fill(self, body) -> dict:
        _fields(body, required=("ref",), optional=("field",))
        field = body.get("field", "password")
        if field not in cdp.FIELDS:
            raise HttpError(400, "bad_request")
        return self._signin(lambda: self.signin.fill(_ref(body["ref"]), field))

    def post_signin_finish(self, body) -> dict:
        _fields(body, required=("target_id", "browser"))
        _tab(body["target_id"], body["browser"])
        endpoint = self._endpoint(body["browser"])
        return self._signin(lambda: self.signin.finish(body["target_id"], endpoint))

    def post_signin_cancel(self, body) -> dict:
        _fields(body)
        return self._signin(self.signin.cancel)

    def _endpoint(self, browser: str) -> str:
        """The named provider's endpoint for the credential client.

        An unknown name is the agent naming a browser this install does not have:
        ``unknown_browser``, not a fill that tried and failed. A known provider that
        cannot be read right now returns "", and cdp reports ``cdp_unavailable``.
        """
        provider = self.config.browsers.get(browser)
        if provider is None:
            raise HttpError(400, "unknown_browser")
        return provider.endpoint()

    def _signin(self, call):
        try:
            return call()
        except signin.SignInError as exc:
            raise HttpError(exc.status, exc.code) from None

    def post_sync(self, body) -> dict:
        """Sync every account now. A call while another runs gets ``{"synced": false,
        "reason": "busy"}``; one within SYNC_MIN_INTERVAL of the last gets that result
        with ``"reason": "recent"``. Accounts the sync loop is syncing are listed under ``busy``."""
        _fields(body)
        if not self._sync_call.acquire(blocking=False):
            return {"synced": False, "reason": "busy"}
        try:
            last = self._sync_result
            if last is not None and time.monotonic() - last[0] < self.config.sync_min_seconds:
                return dict(last[1], reason="recent")
            synced, busy = [], []
            for slug in sorted(self.bws):
                done = self.sync_account(slug)
                if done is None:
                    busy.append(slug)
                elif done:
                    synced.append(slug)
            self._mark_done()
            result = {"synced": synced, "busy": busy} if busy else {"synced": synced}
            self._sync_result = (time.monotonic(), result)
            return result
        finally:
            self._sync_call.release()

    def post_requests(self, body) -> dict:
        _fields(body, required=("site",), optional=("account", "reason"))
        account = body.get("account")
        if account is None and len(self.accounts) == 1:
            account = next(iter(self.accounts))
        self.requests.expire()
        try:
            request_id = self.requests.add(account, body["site"], body.get("reason"))
        except RequestError as exc:
            raise HttpError(429 if exc.code == "too_many" else 400, exc.code) from None
        return {"request_id": request_id}

    def get_requests(self, _body) -> dict:
        self.requests.expire()
        return {"pending": self.requests.pending(), "recent": self.requests.recent()}

    def post_release(self, body) -> dict:
        _fields(body, required=("handle",))
        handle = body["handle"]
        parsed = parse_handle(handle)
        if parsed is None or parsed[0] not in self.bws:
            raise HttpError(404, "unknown_handle")
        if self.vault.get(handle) is None and handle not in self.denylist:
            raise HttpError(404, "unknown_handle")
        # Denylisted at once, so /items and /fill refuse it. The person moves the item out of
        # the agent's folder or collection in Bitwarden; a sync that no longer finds it in scope
        # drops the entry.
        self.denylist.add(handle)
        return {"released": True}

    # --- Unix socket routes -------------------------------------------------

    def post_save_login(self, body) -> dict:
        """Store a login a client's user approved (scripts/vault.sh save-login). Socket only: agent
        code holds the TCP token, and a save must follow the person's answer, not the agent's call."""
        _fields(body, required=("slug", "origin", "identifier", "label", "password"), optional=("replace",))
        password = body.pop("password")
        try:
            slug = body["slug"]
            if not isinstance(slug, str) or slug not in self.accounts:
                raise HttpError(404, "unknown_account")
            origin, identifier, label = body["origin"], body["identifier"], body["label"]
            replace = body.get("replace", False)
            if not (isinstance(password, str) and password and isinstance(identifier, str) and identifier.strip()
                    and isinstance(label, str) and isinstance(replace, bool) and isinstance(origin, str)
                    and urlsplit(origin).scheme in ("https", "http") and normalize_origin(origin)):
                raise HttpError(400, "bad_request")
            name = label.strip() or (urlsplit(origin).hostname or "")
            try:
                item_id, created = self.bws[slug].save_login(name, origin, identifier.strip(), password, replace)
            except AlreadySaved as exc:
                raise HttpError(409, "already_saved", {"handle": f"bwbroker:{slug}/{exc.item_id}"}) from None
            except BwError as exc:
                code = "account_locked" if exc.error_class in ("locked", "auth") else "unavailable"
                raise HttpError(503, code) from None
        finally:
            password = None
        self._touch(slug)
        self._mark_done()
        return {"handle": f"bwbroker:{slug}/{item_id}", "created": created}

    def _manual(self, slug):
        account = self.accounts.get(slug) if isinstance(slug, str) else None
        if account is None or account.unlock != "manual":
            raise HttpError(404, "unknown_account")
        return self.bws[slug]

    def post_unlock(self, body) -> dict:
        _fields(body, required=("slug", "password"))
        password = body.pop("password")
        try:
            if not isinstance(password, str) or not password:
                raise HttpError(400, "bad_request")
            bw = self._manual(body["slug"])
            stage = error_class = None
            try:
                bw.login()
            except BwError as exc:
                stage, error_class = "login", exc.error_class
            if stage is None:
                try:
                    bw.unlock(password)
                except BwError as exc:
                    stage, error_class = "unlock", exc.error_class
        finally:
            password = None
        if stage == "unlock" and error_class == "auth":
            bw.lock()  # a mistyped password leaves the account locked, not in error
            raise HttpError(401, "wrong_password")
        # unlock() can raise after the session is set, when the first listing fails;
        # the account is then unlocked with an empty or old list.
        if bw.state != "unlocked":
            raise HttpError(503, "login_failed" if stage == "login" else "unavailable")
        self._touch(bw.account.slug)
        self._prune(bw.account.slug)
        self._mark_done()
        return {"unlocked": True}

    def post_lock(self, body) -> dict:
        _fields(body, required=("slug",))
        self._manual(body["slug"]).lock()
        return {"locked": True}

    # --- Sync, unlock and idle lock -----------------------------------------

    def _touch(self, slug: str) -> None:
        with self._guard:
            self._activity[slug] = time.monotonic()

    def login_manual(self, slug: str) -> None:
        """Sign a ``manual`` account in at start. It stays locked; a refusal shows in its state."""
        try:
            self.bws[slug].login()
        except BwError:
            LOG.info("%s: sign-in failed (%s)", slug, self.bws[slug].error_class or "unknown")

    def unlock_stored(self, slug: str) -> bool:
        """Unlock a ``stored`` account with its stored master password; True if it is unlocked."""
        bw = self.bws[slug]
        guard = self._unlocking[slug]
        if not guard.acquire(blocking=False):
            return bw.state == "unlocked"  # another thread is unlocking it now
        try:
            if bw.state != "unlocked":
                try:
                    bw.unlock()
                except BwError:
                    pass
            if bw.state != "unlocked":
                LOG.info("%s: unlock failed (%s)", slug, bw.error_class or "unknown")
                return False
            self._touch(slug)
            self._prune(slug)
            return True
        finally:
            guard.release()

    def _sync_if_stale(self) -> None:
        """Sync any account whose local vault may be older than ``items_sync_seconds``.

        An account that has never synced counts as stale. ``sync_account`` answers None
        when the sync loop is already syncing one, which needs no second run.
        """
        now = time.monotonic()
        with self._guard:
            stale = [slug for slug in sorted(self.bws)
                     if now - self._last_sync.get(slug, -math.inf) >= self.config.items_sync_seconds]
        for slug in stale:
            self.sync_account(slug)

    def _resync(self, slug: str) -> bool:
        """Sync one account for a sign-in that read no value. True when its vault is now fresh."""
        done = self.sync_account(slug)
        if done is None:
            # The sync loop is syncing this account now. Waiting for it is the whole
            # point of the call; refusing on data about to be replaced is not.
            with self._syncing[slug]:
                return True
        return done

    def sync_account(self, slug: str) -> bool | None:
        """True when the account synced, False when it failed, None when another
        sync of it is running."""
        lock = self._syncing[slug]
        if not lock.acquire(blocking=False):
            LOG.info("%s: sync already running", slug)
            return None
        try:
            return self._sync_account(slug)
        finally:
            lock.release()

    def _sync_account(self, slug: str) -> bool:
        bw, account = self.bws[slug], self.accounts[slug]
        with self._guard:
            self._last_sync[slug] = time.monotonic()
        if bw.state != "unlocked":
            return account.unlock == "stored" and self.unlock_stored(slug)
        started = time.monotonic()
        try:
            bw.sync()
            ok = True
            LOG.info("%s: synced (%.1fs)", slug, time.monotonic() - started)
        except BwError:
            ok = False
            LOG.info("%s: sync failed (%s)", slug, bw.error_class or "unknown")
        if bw.state != "unlocked" and account.unlock == "stored":
            return self.unlock_stored(slug)  # the session expired
        if ok:
            self._prune(slug)
        return ok

    def _prune(self, slug: str) -> None:
        """Drop denylist entries for this account's items that the last listing no longer has."""
        present = self.bws[slug].cached_ids()
        if present is None:
            return
        prefix = f"{HANDLE_PREFIX}{slug}/"
        for handle in self.denylist.handles():
            if handle.startswith(prefix) and handle[len(prefix):] not in present:
                self.denylist.remove(handle)

    def _mark_done(self) -> None:
        hosts = {urlsplit(origin).hostname for meta in self.vault.items() for origin in meta.origins}
        for host in sorted(h for h in hosts if h):
            self.requests.mark_done(host)

    def run_loop(self, stop: threading.Event) -> None:
        sync_s, idle_s = self.config.sync_seconds, self.config.idle_seconds
        tick = max(0.1, min(60.0, sync_s, idle_s if idle_s > 0 else 60.0))
        start = time.monotonic()
        while not stop.wait(tick):
            for slug in sorted(self.bws):
                if stop.is_set():
                    return
                try:
                    self._loop_account(slug, start, sync_s, idle_s)
                except Exception as exc:  # noqa: BLE001 - one account's failure must not stop the loop
                    LOG.warning("%s: sync loop error (%s)", slug, type(exc).__name__)
            try:
                self._mark_done()
                self.requests.expire()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("request upkeep error (%s)", type(exc).__name__)

    def _loop_account(self, slug: str, start: float, sync_s: float, idle_s: float) -> None:
        bw, account = self.bws[slug], self.accounts[slug]
        now = time.monotonic()
        with self._guard:
            last_used = self._activity.get(slug, now)
            last_sync = self._last_sync.get(slug, start)
        if account.unlock == "manual" and idle_s > 0 and bw.state == "unlocked" and now - last_used >= idle_s:
            bw.lock()
            LOG.info("%s: locked after %g idle minutes", slug, idle_s / 60)
        elif now - last_sync >= sync_s:
            self.sync_account(slug)

    # --- Serving ------------------------------------------------------------

    def start(self) -> Running:
        tcp_host, tcp_port = self.config.listen
        tcp = (_TcpServer6 if ":" in tcp_host else _TcpServer)((tcp_host, tcp_port), _TcpHandler)
        tcp.broker = self
        try:
            unix = _unix_server(self.config.socket_path)
        except BaseException:
            tcp.server_close()
            raise
        unix.broker = self
        stop = threading.Event()
        threads = [threading.Thread(target=tcp.serve_forever, name="tcp", daemon=True),
                   threading.Thread(target=unix.serve_forever, name="unix", daemon=True),
                   threading.Thread(target=self.run_loop, args=(stop,), name="sync", daemon=True),
                   # A session the signer kept from a previous broker run would refuse the
                   # next sign-in with busy; ending it does not hold up serving.
                   threading.Thread(target=self.signin.end_stale, name="signin-end", daemon=True)]
        threads += [threading.Thread(target=self.unlock_stored, args=(slug,), name=f"unlock-{slug}", daemon=True)
                    for slug, a in sorted(self.accounts.items()) if a.unlock == "stored"]
        threads += [threading.Thread(target=self.login_manual, args=(slug,), name=f"login-{slug}", daemon=True)
                    for slug, a in sorted(self.accounts.items()) if a.unlock != "stored"]
        for t in threads:
            t.start()
        LOG.info("listening on %s:%d with %d accounts", tcp_host, tcp.server_address[1], len(self.accounts))
        return Running(tcp, unix, self.config.socket_path, stop)


class Running:
    def __init__(self, tcp, unix, socket_path: Path, stop: threading.Event):
        self.tcp, self.unix, self.socket_path, self.stop_event = tcp, unix, socket_path, stop

    @property
    def port(self) -> int:
        return self.tcp.server_address[1]

    def stop(self) -> None:
        self.stop_event.set()
        for server in (self.tcp, self.unix):
            server.shutdown()
            server.server_close()
        try:
            os.unlink(self.socket_path)
        except OSError:
            pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "bitwarden-broker"
    sys_version = ""
    timeout = 30  # seconds a client may take to send its request
    routes: dict = {}

    def _check(self) -> None:
        """Refuse a request before routing; the TCP handler adds its checks."""

    def _drain(self) -> None:
        """Read a body the request was refused before reading, so closing does not reset the connection."""
        if self.headers.get("Transfer-Encoding"):
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if 0 < length <= MAX_DRAIN:
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _dispatch(self) -> None:
        self._route = self._handle = None
        self._body_read = False
        try:
            path = urlsplit(self.path).path
        except ValueError:
            path = ""
        route = self.routes.get(path)
        if route is not None:
            self._route = path
        try:
            self._check()
            if route is None:
                raise HttpError(404, "not_found")
            name = route.get(self.command)
            if name is None:
                raise HttpError(405, "method_not_allowed")
            body = self._body() if self.command == "POST" else None
            if isinstance(body, dict) and isinstance(body.get("handle"), str):
                self._handle = body["handle"]
            status, payload = 200, getattr(self.server.broker, name)(body)
        except HttpError as exc:
            status, payload = exc.status, {"error": exc.code, **exc.extra}
            if not self._body_read:
                self._drain()
        except Exception as exc:  # noqa: BLE001 - the text could hold anything; only the type is logged
            LOG.warning("%s %s failed (%s)", self.command, self._route, type(exc).__name__)
            status, payload = 500, {"error": "internal"}
        self._send(status, payload)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _dispatch

    def _body(self):
        if self.headers.get("Transfer-Encoding"):
            raise HttpError(400, "bad_request")
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise HttpError(400, "bad_request") from None
        if length < 0:
            raise HttpError(400, "bad_request")
        if length > MAX_BODY:
            raise HttpError(413, "too_large")
        self._body_read = True
        raw = self.rfile.read(length) if length else b""
        if len(raw) != length:
            raise HttpError(400, "bad_request")
        return _parse_json(raw) if raw else {}

    def _send(self, status: int, payload) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except OSError:
            pass
        self._log(status)

    def send_error(self, code, message=None, explain=None) -> None:
        """Replace the stdlib's HTML error page, which repeats the request line."""
        self._route = getattr(self, "_route", None)
        self._handle = None
        self._send(code, {"error": _STATUS_CODES.get(code, "bad_request")})

    def _log(self, status: int) -> None:
        method = self.command if self.command in METHODS else "-"
        handle = self._handle
        shown = handle if handle and parse_handle(handle) and len(handle) <= 200 and handle.isprintable() \
            and " " not in handle else None
        ACCESS_LOG.info("%s %s %d%s", method, self._route or "-", status, f" {shown}" if shown else "")

    def log_message(self, format, *args) -> None:  # noqa: A002 - the stdlib's signature
        pass


class _TcpHandler(_Handler):
    def _check(self) -> None:
        """A bearer token, no Origin, and JSON bodies.

        The broker is on the internal credentials network with hermes, so the token
        is what separates it from anything else that lands on that network; hermes
        mounts the same file the broker reads. A web page cannot reach it: an
        Authorization header makes a cross-origin request preflight, and OPTIONS has
        no route. Agent code in hermes can read the token file, as it could call the
        API through the shared namespace before (docs/bitwarden.md).
        """
        token = self.server.broker.config.api_token
        if token:
            given = (self.headers.get("Authorization") or "").strip()
            scheme, _, value = given.partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(value.strip(), token):
                raise HttpError(401, "unauthorized")
        if self.headers.get("Origin") is not None:
            raise HttpError(403, "origin_refused")
        if self.command == "POST":
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                raise HttpError(415, "unsupported_media_type")

    routes = {
        "/accounts": {"GET": "get_accounts"},
        "/items": {"GET": "get_items"},
        "/fill": {"POST": "post_fill"},
        "/sync": {"POST": "post_sync"},
        "/requests": {"GET": "get_requests", "POST": "post_requests"},
        "/release": {"POST": "post_release"},
        "/health": {"GET": "get_health"},
        "/signin/start": {"POST": "post_signin_start"},
        "/signin/snapshot": {"POST": "post_signin_snapshot"},
        "/signin/click": {"POST": "post_signin_click"},
        "/signin/type": {"POST": "post_signin_type"},
        "/signin/fill": {"POST": "post_signin_fill"},
        "/signin/finish": {"POST": "post_signin_finish"},
        "/signin/cancel": {"POST": "post_signin_cancel"},
    }


class _UnixHandler(_Handler):
    routes = {
        "/unlock": {"POST": "post_unlock"},
        "/lock": {"POST": "post_lock"},
        "/save-login": {"POST": "post_save_login"},
        "/health": {"GET": "get_health"},
    }


class _TcpServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        LOG.warning("tcp connection error")


class _TcpServer6(_TcpServer):
    address_family = socket.AF_INET6


class _UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        LOG.warning("socket connection error")


def _unix_server(path: Path) -> _UnixServer:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None:
        if not stat.S_ISSOCK(mode):
            raise ConfigError(f"{path} exists and is not a socket")
        os.unlink(path)  # left by a broker that did not stop cleanly
    old = os.umask(0o177)  # the socket is created mode 600
    try:
        server = _UnixServer(str(path), _UnixHandler)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    return server


def main() -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    try:
        broker = Broker(Config.from_env(os.environ))
        for error in broker.account_errors:
            LOG.warning("account refused: %s", error)
        running = broker.start()
    except ConfigError as exc:
        LOG.error("not starting: %s", exc)
        return 2
    except OSError as exc:
        LOG.error("not starting: cannot listen (%s)", type(exc).__name__)
        return 2
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.wait(1):
        pass
    running.stop()
    LOG.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
