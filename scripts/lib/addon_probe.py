#!/usr/bin/env python3
"""Checks that an MCP server accepts a connection, before addon.sh stores it.

It runs as ``python3 -I`` in a one-off container of the hermes service, so it
sees the networks and certificates Hermes does. The request is one JSON object
on stdin:

  {"id", "slug", "base", "values": {non-secret settings},
   "levels": {"ro"?: {"url", "headers"}, "rw"?: {"url", "headers"}},
   "check": {"tool", "arguments"?} | {"script"} | null,
   "script": "/stack/addons/<id>/check.py" | null, "errors": [names]}

The reply is one line on stdout, exit 0 or 1:

  {"phase":"done","result":{...},"writeIncludes":[{"key","label","count"}]}
  {"phase":"error","error":NAME,"message":TEXT}

Nothing else is printed. Messages hold no key and no tool output. Each request
is sent once, redirects aren't followed, and the whole run ends within
20 seconds, with error "timeout" when it hasn't finished.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import ssl
import sys
import threading
from urllib.parse import parse_qsl, quote, urljoin, urlsplit, urlunsplit

# Leaves room under 20 seconds for the interpreter and the imports to start.
LIMIT = 18.0
PROTOCOL_VERSION = "2025-06-18"
HERMES = "/opt/hermes"
UNSENDABLE = "A key or setting holds characters that can't be sent in a request."

_out = 1  # the real stdout, once quiet() has moved it
_emit_lock = threading.Lock()
_secrets: set[str] = set()  # header values, and the keys after their scheme
_url_secrets: set[str] = set()  # what URLs carry: always secret
_public: set[str] = set()  # the non-secret settings


class Failure(Exception):
    """An error line: a name and a message."""

    def __init__(self, name: str, message: str) -> None:
        super().__init__(name, message)
        self.name, self.message = name, message


class Refusal(Failure):
    """What Server.refuse makes; the name has to be in the request's errors."""


def quiet() -> None:
    """Keeps a private copy of stdout for the reply line and sends stdout and
    stderr to /dev/null, so nothing check.py, a library or a child process
    prints reaches the caller."""
    global _out
    _out = os.dup(1)
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)
    os.dup2(null, 2)


def secrets_in(headers: dict) -> None:
    for value in headers.values():
        value = str(value)
        _secrets.add(value)
        _secrets.add(value.partition(" ")[2])  # the key after "Bearer "
        secrets_in_url(value)


def secrets_in_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        _url_secrets.update(v for _, v in parse_qsl(parts.query))
        _url_secrets.update(v for v in (parts.username, parts.password) if v)
    except ValueError:
        pass


def redact(text: str) -> str:
    # Longest first, so a whole header goes before the key inside it. Anything
    # under 4 characters is a flag such as "ro", not a key.
    # A header that only repeats a non-secret setting isn't a key.
    for secret in sorted((_secrets - _public) | _url_secrets, key=len, reverse=True):
        if len(secret) < 4:
            continue
        for form in (secret, secret.lower(), quote(secret, safe="")):
            text = text.replace(form, "***")
    return text


def emit(line: dict) -> None:
    """Writes the one line and ends the process. The lock is never released, so
    the timer and the main thread can't both write."""
    _emit_lock.acquire()
    data = (json.dumps(line) + "\n").encode()
    while data:
        data = data[os.write(_out, data):]
    os._exit(0 if line["phase"] == "done" else 1)


def error_line(name: str, message: str) -> dict:
    return {"phase": "error", "error": name, "message": redact(message)}


def shown(url: str) -> str:
    """A URL for a message: no user, password, query or fragment."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))


def transport_failure(exc: Exception, url: str) -> Failure:
    import httpx

    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ssl.SSLCertVerificationError):
            return Failure("certificate_untrusted",
                           f"The certificate of {shown(url)} isn't trusted. Fix the server's certificate.")
        seen = seen.__cause__ or seen.__context__
    if isinstance(exc, httpx.TimeoutException):
        return Failure("timeout", f"{shown(url)} didn't answer in time.")
    if isinstance(exc, httpx.LocalProtocolError):
        return Failure("check_failed", UNSENDABLE)
    return Failure("server_unreachable", f"Couldn't reach {shown(url)}. Check the URL.")


def same_origin(url: str, other: str) -> bool:
    def origin(address: str) -> tuple:
        parts = urlsplit(address)
        return parts.scheme, parts.hostname, parts.port or {"http": 80, "https": 443}.get(parts.scheme)

    return origin(url) == origin(other)


def status_failure(response, url: str, mcp: bool) -> Failure | None:
    status = response.status_code
    if 200 <= status < 300:
        return None
    if 300 <= status < 400:
        target = urlsplit(urljoin(url, response.headers.get("location", "")))
        origin = f"{target.scheme}://{target.netloc.rpartition('@')[2]}"
        if same_origin(url, target.geturl()):
            return Failure("server_unreachable", f"{shown(url)} redirects to another path on the same server. "
                           "Check the path in the URL setting, such as a trailing slash.")
        return Failure("server_unreachable", f"{shown(url)} redirects to {origin}. "
                       "If that address is your server, put it in the URL setting.")
    if status == 401:
        return Failure("login_refused", "The server refused the key.")
    if status == 403:
        return Failure("no_access", "The server accepted the key but denied access.")
    if mcp and status in (404, 405):
        return Failure("no_mcp", f"There is no MCP server at {shown(url)}. Check the URL.")
    return Failure("check_failed", f"{shown(url)} answered with status {status}.")


def event_reply(lines, request_id: int):
    """The reply to REQUEST_ID in an event stream, read no further than it."""
    data: list[str] = []
    for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            message = json.loads("\n".join(data))
            data = []
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
    return None


class Server:
    """One level's MCP server, as check.py sees it. ``headers`` may be changed;
    every request reads it when it is sent."""

    def __init__(self, probe: Probe, level: str) -> None:
        import httpx

        self._probe = probe
        self._url = probe.levels[level]["url"]
        self.headers: dict[str, str] = dict(probe.levels[level].get("headers") or {})
        # A client per level, so one level's cookies don't go with another's.
        self._client = httpx.Client(follow_redirects=False, verify=probe.verify, timeout=probe.limit)
        self._session: dict[str, str] = {}
        self._tools: list[str] | None = None
        self._initialized = False
        self._id = 0

    def _exchange(self, method: str, url: str, read, *, mcp: bool = False, **kwargs):
        """Sends one request and returns read(response), with failures named."""
        import httpx

        secrets_in(self.headers)
        try:
            headers = httpx.Headers({"Accept": "application/json, text/event-stream"} if mcp else {})
            headers.update(self.headers)
            if mcp:
                headers.update(self._session)
            with self._client.stream(method, url, headers=headers, **kwargs) as response:
                return read(response)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise transport_failure(exc, url) from None
        except UnicodeError:
            raise Failure("check_failed", UNSENDABLE) from None

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> dict:
        body: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._id += 1
            body["id"] = self._id
        not_mcp = Failure("no_mcp", f"{shown(self._url)} didn't answer as an MCP server. Check the URL.")

        def read(response):
            failure = status_failure(response, self._url, mcp=True)
            if failure:
                raise failure
            if notify:
                return {}
            try:
                if response.headers.get("content-type", "").startswith("text/event-stream"):
                    message = event_reply(response.iter_lines(), body["id"])
                else:
                    response.read()
                    message = response.json()
            except ValueError:
                raise not_mcp from None
            if isinstance(message, dict) and "error" in message:
                raise Failure("check_failed", f"The server returned an error to {method}.")
            if not isinstance(message, dict) or not isinstance(message.get("result"), dict):
                raise not_mcp
            if method == "initialize":
                self._session["MCP-Protocol-Version"] = str(message["result"].get("protocolVersion")
                                                            or PROTOCOL_VERSION)
                if "mcp-session-id" in response.headers:
                    self._session["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            return message["result"]

        return self._exchange("POST", self._url, read, mcp=True, json=body)

    def _initialize(self) -> None:
        if self._initialized:
            return
        self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                 "clientInfo": {"name": "addon-check", "version": "1"}})
        self._rpc("notifications/initialized", notify=True)
        self._initialized = True

    def tools(self) -> list[str]:
        self._initialize()
        if self._tools is None:
            names: list[str] = []
            cursor = None
            while True:
                result = self._rpc("tools/list", {"cursor": cursor} if cursor else None)
                names += [tool["name"] for tool in result.get("tools") or []]
                cursor = result.get("nextCursor")
                if not cursor:
                    break
            self._tools = names
        return list(self._tools)

    def call(self, tool: str, arguments: dict | None = None, *, allow_error: bool = False) -> str:
        """The text the tool returned. A result with isError raises, unless
        allow_error, for a server that reports an expected state that way."""
        self._initialize()
        result = self._rpc("tools/call", {"name": tool, "arguments": arguments or {}})
        if result.get("isError") and not allow_error:
            raise Failure("check_failed", f"The tool {tool} returned an error. Check the URL and the login details.")
        return "\n".join(part.get("text", "") for part in result.get("content") or [] if part.get("type") == "text")

    def _base_url(self, path: str) -> str:
        return self._probe.base.rstrip("/") + "/" + path.lstrip("/")

    def get(self, path: str) -> object:
        url = self._base_url(path)

        def read(response):
            failure = status_failure(response, url, mcp=False)
            if failure:
                raise failure
            response.read()
            try:
                return response.json()
            except ValueError:
                raise Failure("check_failed", f"{shown(url)} didn't answer with JSON. Check the URL.") from None

        return self._exchange("GET", url, read)

    def post(self, path: str, body: object) -> int:
        return self._exchange("POST", self._base_url(path), lambda response: response.status_code, json=body)

    def level(self, name: str) -> Server | None:
        return self._probe.server(name)

    def refuse(self, name: str, message: str) -> Exception:
        return Refusal(name, str(message))


class Probe:
    def __init__(self, request: dict, limit: float) -> None:
        self.base = request["base"]
        self.levels = request["levels"]
        self.limit = limit
        self.verify = tls_verify(self.base)
        self._servers: dict[str, Server] = {}

    def server(self, level: str) -> Server | None:
        if level not in self.levels:
            return None
        if level not in self._servers:
            self._servers[level] = Server(self, level)
        return self._servers[level]


def tls_verify(base: str):
    """Hermes' own TLS trust, else httpx's default. Verification stays on."""
    try:
        from agent.ssl_verify import build_client_ssl_context
    except ImportError:
        return True
    return build_client_ssl_context(ssl_verify=True, base_url=base)


def script_reply(path: str, server: Server, values: dict) -> dict:
    """Runs check.py and returns the done line its return value makes."""
    spec = importlib.util.spec_from_file_location("addon_check_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    returned = module.check(server, values)

    wrong = Failure("check_failed", "The add-on's check returned something other than a result and counts.")
    if not isinstance(returned, dict):
        raise wrong
    result = returned.get("result", {})
    includes = returned.get("write_includes", [])
    if not isinstance(result, dict) or not isinstance(includes, list):
        raise wrong
    for item in includes:
        if not (isinstance(item, dict) and isinstance(item.get("key"), str) and isinstance(item.get("label"), str)
                and type(item.get("count")) is int and item["count"] >= 0):
            raise wrong
    # Flat values only, as for a hook's result.
    flat = {key: value for key, value in result.items() if isinstance(key, str)
            and (isinstance(value, (str, int)) or (isinstance(value, float) and math.isfinite(value)))}
    line = {"phase": "done", "result": flat,
            "writeIncludes": [{key: item[key] for key in ("key", "label", "count")} for item in includes]}
    # The keys and values only: a field name such as "label" is no leak.
    texts = [str(part) for pair in flat.items() for part in pair]
    texts += [item[name] for item in line["writeIncludes"] for name in ("key", "label")]
    if any(redact(text) != text for text in texts):
        raise Failure("check_failed", "The add-on's check put a key in its result.")
    return line


def run(request: dict, limit: float) -> dict:
    probe = Probe(request, limit)
    plain = probe.server("rw") or probe.server("ro")
    if plain is None:
        raise Failure("check_failed", "There is no key to check.")
    if request.get("script"):
        return script_reply(request["script"], plain, request.get("values") or {})
    for level in ("ro", "rw"):
        server = probe.server(level)
        if server:
            server.tools()
    check = request.get("check") or {}
    if check.get("tool"):
        plain.call(check["tool"], check.get("arguments"))
    return {"phase": "done", "result": {}, "writeIncludes": []}


def answer(limit: float) -> dict:
    """The line for the request on stdin."""
    errors: list = []
    try:
        sys.dont_write_bytecode = True
        sys.path.insert(0, HERMES)  # -I leaves it out
        request = json.load(sys.stdin)
        errors = request.get("errors") or []
        _public.update(str(value) for value in (request.get("values") or {}).values())
        for value in _public:
            secrets_in_url(value)
        for level in request["levels"].values():
            secrets_in(level.get("headers") or {})
            secrets_in_url(level["url"])
        secrets_in_url(request["base"])
        return run(request, limit)
    except Refusal as exc:
        if exc.name in errors:
            return error_line(exc.name, exc.message)
        return error_line("check_failed", "The add-on's check refused the server.")
    except Failure as exc:
        return error_line(exc.name, exc.message)
    except BaseException as exc:  # SystemExit from check.py too; its text may hold a key
        return error_line("check_failed", f"The check stopped with {type(exc).__name__}.")


def main() -> None:
    quiet()
    try:
        limit = float(os.environ.get("ADDON_PROBE_TIMEOUT") or LIMIT)
    except ValueError:
        limit = LIMIT
    # A thread, not a per-request timeout: it also ends a server that trickles
    # bytes and a check.py that blocks or swallows exceptions.
    # Its line is fixed text: redacting here would read a set the main thread writes.
    late = {"phase": "error", "error": "timeout", "message": "The check didn't finish in time."}
    timer = threading.Timer(limit, emit, [late])
    timer.daemon = True
    timer.start()
    try:
        line = answer(limit)
    except BaseException:  # building an error line can fail too: fixed text, nothing redacted
        line = {"phase": "error", "error": "check_failed", "message": "The check failed."}
    emit(line)


if __name__ == "__main__":
    main()
