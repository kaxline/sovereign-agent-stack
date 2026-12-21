"""Harnesses and synthetic vaults for the Bitwarden broker tests.

scripts/test-bitwarden-broker.py and scripts/test-bitwarden-access.py import
this module. ``Run`` is a temp layout with scripts/fixtures/fake-bw.py as bw and
a synthetic vault; ``Broker`` runs ``python3 -m broker.server`` against it;
``FakeCdp`` is a fake DevTools server (needs websockets, so its tests run in the
Hermes image); ``StubSigner`` and ``FakeSigner`` stand in for the sign-in
service. The module-level secrets are generated per process; tests search
captured output for ``SECRETS``.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import logging
import os
import secrets
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "compose" / "bitwarden-broker"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect, fail  # noqa: E402

from broker import accounts, bwcli, vault  # noqa: E402

FAKE_BW = ROOT / "scripts" / "fixtures" / "fake-bw.py"

MASTER = secrets.token_urlsafe(18)
CLIENT_SECRET = secrets.token_urlsafe(24)
WRONG_PASSWORD = "wrong-" + secrets.token_urlsafe(18)
ITEM_PASSWORDS = {name: secrets.token_urlsafe(16) for name in "ABCDEFGH"}
ITEM_PASSWORDS["H"] += "\n"  # a password that really ends in a newline
LEAKY_ENV = "leaky-" + secrets.token_urlsafe(18)
TOTP_SEED = base64.b32encode(secrets.token_bytes(10)).decode("ascii")
API_TOKEN = secrets.token_hex(32)
BROWSER_TOKEN = secrets.token_hex(32)
SECRETS = [MASTER, CLIENT_SECRET, WRONG_PASSWORD, TOTP_SEED, LEAKY_ENV, *(v.strip() for v in ITEM_PASSWORDS.values())]
BROKER_DIR = str(ROOT / "compose" / "bitwarden-broker" / "broker")

FOLDER_AGENT = "0f0a0000-0000-4000-8000-00000000000a"
FOLDER_OTHER = "0f0b0000-0000-4000-8000-00000000000b"
COLLECTION = "0c0c0000-0000-4000-8000-00000000000c"
ORG = "0e0e0000-0000-4000-8000-00000000000e"


_KEEP = object()  # login_item: "leave the generated password alone"


def item_id(name: str) -> str:
    return f"{name.lower() * 8}-0000-4000-8000-000000000000"


def login_item(name, folder=None, collections=(), uris=(), totp=None, kind=1, in_page=True, fields=None,
               password=_KEEP):
    """in_page sets agent-in-page-fill (true by default, so /fill tests exercise the in-page path).

    ``password=None`` builds a login with no password, as Bitwarden returns for an item in a
    collection the account holds with Hide Passwords: username and item readable, password not.
    """
    item = {
        "object": "item",
        "id": item_id(name),
        "organizationId": ORG if collections else None,
        "folderId": folder,
        "collectionIds": list(collections),
        "type": kind,
        "name": f"Item {name}",
        "notes": None,
        "creationDate": "2026-11-01T00:00:00.000Z",
    }
    if kind == 1:
        item["login"] = {
            "username": f"user-{name.lower()}@example.com",
            "password": ITEM_PASSWORDS[name] if password is _KEEP else password,
            "totp": totp,
            "uris": None if uris is None else [{"match": m, "uri": u} for u, m in uris],
        }
        item["fields"] = ([{"name": "agent-in-page-fill", "value": "true", "type": 2}] if in_page else []) + list(
            fields or [])
    return item


def vault_data(**extra) -> dict:
    data = {
        "email": "agent@example.com",
        "client_secret": CLIENT_SECRET,
        "master_password": MASTER,
        "folders": [{"id": FOLDER_AGENT, "name": "Agent"}, {"id": FOLDER_OTHER, "name": "Other"}],
        "collections": [{"id": COLLECTION, "name": "Agent", "organizationId": ORG}],
        "items": [
            login_item("A", FOLDER_AGENT, uris=[("https://login.example.com/signin", None)], totp=TOTP_SEED),
            login_item("B", FOLDER_OTHER, uris=[("https://other.example.com", None)]),
            login_item("C", None, collections=[COLLECTION], uris=[("https://shop.example.com", 0)]),
            # No http(s) URI at all.
            login_item("D", FOLDER_AGENT, uris=[("androidapp://com.example.app", None), ("example.net", None)]),
            # Review Focus 1: only the last URI is a fill target.
            login_item("E", FOLDER_AGENT, uris=[
                ("androidapp://com.example.mixed", None),
                ("https://never.example.com", 5),
                ("mixed.example.org", None),
                ("https://good.example.com:443/login", None),
            ]),
            login_item("F", FOLDER_AGENT, kind=2),
            login_item("G", FOLDER_AGENT, uris=None),
            login_item("H", FOLDER_OTHER, uris=[]),
        ],
        "rate_limit_after": None,
        "retry_after": None,
    }
    data.update(extra)
    return data


class Run:
    """A temp layout (instances, bw data, secrets, fake vault) plus capture of everything emitted."""

    def __init__(self, tmp: Path, **vault_extra):
        self.tmp = tmp
        self.data_root = tmp / "bw"
        self.secrets_root = tmp / "secrets"
        self.vault_file = tmp / "vault.json"
        self.log_file = tmp / "fake-bw.log"
        self.stderr_file = tmp / "fake-bw-stderr.log"
        self.vault_file.write_text(json.dumps(vault_data(**vault_extra)), encoding="utf-8")
        self.extra_env = {"FAKE_BW_VAULT": str(self.vault_file), "FAKE_BW_LOG": str(self.log_file),
                          "FAKE_BW_STDERR_LOG": str(self.stderr_file)}
        self.errors: list[str] = []

    def account(self, slug, scope="folder:Agent", unlock="stored", master=MASTER):
        kind, _, value = scope.partition(":")
        secret_dir = self.secrets_root / slug
        secret_dir.mkdir(parents=True, exist_ok=True)
        (secret_dir / "client_secret").write_text(CLIENT_SECRET + "\n", encoding="utf-8")
        if unlock == "stored":
            (secret_dir / "master_password").write_text(master + "\n", encoding="utf-8")
        return accounts.Account(
            slug=slug, mode="cloud", server="https://vault.bitwarden.com", scope_kind=kind,
            scope_value=value or None, unlock=unlock, client_id="user.00000000-0000-4000-8000-000000000001",
            path=self.tmp / f"{slug}.json",
        )

    def bw(self, account) -> bwcli.Bw:
        return bwcli.Bw(account, self.data_root, self.secrets_root, bw_path=str(FAKE_BW), extra_env=self.extra_env)

    def offered_stderr(self) -> str:
        return self.stderr_file.read_text(encoding="utf-8") if self.stderr_file.exists() else ""

    def log_lines(self) -> list[dict]:
        if not self.log_file.exists():
            return []
        return [json.loads(line) for line in self.log_file.read_text(encoding="utf-8").splitlines()]

    def record(self, exc: BaseException) -> None:
        self.errors.append(str(exc))
        self.errors.append(repr(exc))
        self.errors.append("".join(traceback.format_exception(exc)))
        self.errors.append(reachable_text(exc))

    def expect_clean(self, extra_text: str = "", extra_secrets=()) -> None:
        texts = [extra_text, *self.errors]
        if self.log_file.exists():
            texts.append(self.log_file.read_text(encoding="utf-8"))
        for path in self.tmp.rglob("*"):
            # The fake's own state and vault stand in for Bitwarden's servers, and
            # secrets/ holds the inputs.
            if (path.is_file() and path.name not in ("vault.json", "fake-bw-state.json", "fake-bw-stderr.log")
                    and "secrets" not in path.parts):
                texts.append(path.read_text(encoding="utf-8", errors="replace"))
        blob = "\n".join(texts)
        for value in (*SECRETS, *extra_secrets):
            expect(value not in blob, "a synthetic secret appeared in captured output")


def reachable_text(exc: BaseException) -> str:
    """repr of everything a handler can reach from ``exc``: the chain, each exception's
    attributes, and the locals of every broker frame in each traceback."""
    out, seen, todo = [], set(), [exc]
    while todo:
        e = todo.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        out.append(repr(e.args))
        out.append(repr(vars(e)))
        for attr in ("stdout", "stderr", "output", "doc"):
            out.append(repr(getattr(e, attr, None)))
        tb = e.__traceback__
        while tb is not None:
            frame = tb.tb_frame
            if frame.f_code.co_filename.startswith(BROKER_DIR):
                out.append(repr(dict(frame.f_locals)))
            tb = tb.tb_next
        todo.extend((e.__context__, e.__cause__))
    return "\n".join(out)


def write_instance(directory: Path, slug: str, values, secrets_dir: Path | None = None,
                   client_id: str | None = "user.syn") -> None:
    """instances/<slug>.json as addon_store writes it, and secrets/<slug>/client_id unless client_id is None."""
    text = values if isinstance(values, str) else json.dumps(values, indent=2) + "\n"
    (directory / f"{slug}.json").write_text(text, encoding="utf-8")
    if secrets_dir is not None and client_id is not None:
        (secrets_dir / slug).mkdir(parents=True, exist_ok=True)
        (secrets_dir / slug / "client_id").write_text(client_id + "\n", encoding="utf-8")


class StubSigner:
    """A signer that answers every call 200 with an empty body and records the paths only.

    The bodies carry the password, so keeping them would put a secret in the test's own
    memory and in the text expect_clean searches.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []

    def call(self, method, path, body):
        self.calls.append(path)
        return 200, {}

TARGET = "A1B2C3D4E5F60718293A4B5C6D7E8F90"

SESSION = "5E55104D"


class FakeCdp:
    """A provider endpoint on one port: CDP over a websocket and no HTTP route at all.

    The broker reaches a browser only through the WebSocket URL it was given, so a
    provider serving neither /json/list nor /json/version has to work.

    ``page`` picks what the fill function reports: ok, navigated, no_field, cleared (a setter
    ran and a page handler emptied the field), write_failed, exception or hang. Before each real reply it sends an event and two decoy replies that
    claim success: one with the right id and another session, and a stale one with an older id.
    Runs in the Hermes image (websockets 15) or, with BITWARDEN_TEST_IMAGE, in the broker image
    (Debian trixie's websockets 15.0.1). It serves HTTP through either process_request signature.
    """

    def __init__(self, targets, page="ok"):
        self.targets = targets
        self.page = page
        self.messages: list[dict] = []
        self.connections = 0
        self.port = 0
        self.closed_on_attach = False

    async def start(self):
        import websockets
        self.server = await websockets.serve(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def handle(self, ws):
        self.connections += 1
        async for raw in ws:
            msg = json.loads(raw)
            self.messages.append(msg)
            # An unrelated event before every reply: the client must match replies by id.
            await ws.send(json.dumps({"method": "Target.targetInfoChanged", "params": {"targetInfo": {}}}))
            decoy = {"sessionId": "DEC0Y", "result": {"type": "object", "objectId": "9.9.9", "value": {"filled": 1}}}
            await ws.send(json.dumps({"id": msg["id"], "sessionId": "DEC0Y" if not msg.get("sessionId") else "0THER",
                                      "result": decoy}))
            await ws.send(json.dumps({"id": msg["id"] - 1, **({"sessionId": msg["sessionId"]} if msg.get("sessionId")
                                      else {}), "result": decoy}))
            reply = {"id": msg["id"]}
            if msg.get("sessionId"):
                reply["sessionId"] = msg["sessionId"]
            method, params = msg.get("method"), msg.get("params", {})
            if method == "Target.getTargetInfo":
                target = next((x for x in self.targets if x["id"] == params.get("targetId")), None)
                if target is None:
                    reply["error"] = {"code": -32602, "message": "No target with given id found"}
                else:
                    reply["result"] = {"targetInfo": {"targetId": target["id"], "url": target["url"],
                                                      "type": target.get("type", "page"), "attached": False}}
            elif method == "Target.attachToTarget":
                if not self.closed_on_attach and any(t["id"] == params.get("targetId") for t in self.targets):
                    reply["result"] = {"sessionId": SESSION}
                else:
                    reply["error"] = {"code": -32602, "message": "No target with given id found"}
            elif method == "Runtime.evaluate":
                reply["result"] = {"result": {"type": "object", "className": "HTMLDocument", "objectId": "1.2.3"}}
            elif method == "Runtime.callFunctionOn":
                values = " ".join(str(a.get("value")) for a in params.get("arguments", []))
                if self.page == "hang":
                    continue
                if self.page == "exception":
                    reply["result"] = {
                        "result": {"type": "object", "subtype": "error", "description": f"Error: rejected {values}"},
                        "exceptionDetails": {"text": f"Uncaught Error: rejected {values}",
                                             "exception": {"description": f"Error: rejected {values}"}},
                    }
                else:
                    outcome = {"ok": {"filled": 1, "wrote": 1}, "no_field": {"filled": 0},
                               "cleared": {"filled": 0, "wrote": 1},
                               "navigated": {"refused": "origin_changed"},
                               "write_failed": {"refused": "write_failed"}}[self.page]
                    reply["result"] = {"result": {"type": "object", "value": outcome}}
            else:
                reply["result"] = {}
            await ws.send(json.dumps(reply))

    def methods(self) -> list[str]:
        return [m.get("method") for m in self.messages]


@contextlib.contextmanager
def fake_cdp(targets, page="ok"):
    import asyncio
    import threading

    fake = FakeCdp(targets, page)
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def serve():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(fake.start())
        ready.set()
        loop.run_forever()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    expect(ready.wait(10), "fake CDP server started")
    try:
        yield fake
    finally:
        async def stop():
            fake.server.close()
            await fake.server.wait_closed()
        asyncio.run_coroutine_threadsafe(stop(), loop).result(10)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(10)

BROKER_PKG = ROOT / "compose" / "bitwarden-broker"
CLIENT_ID = "user.00000000-0000-4000-8000-000000000001"
STACK_FOLDER = "0f0d0000-0000-4000-8000-00000000000d"
STACK_VALUE = "stack-" + secrets.token_urlsafe(18)
BASE = 1_000_003


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def handle(slug: str, name: str) -> str:
    return f"bwbroker:{slug}/{item_id(name)}"


def stack_vault(**extra) -> dict:
    """vault_data plus a "Stack" folder holding one stack secret and one secure note."""
    data = vault_data(**extra)
    data["folders"].append({"id": STACK_FOLDER, "name": "Stack"})
    data["items"].append({"object": "item", "id": "5555aaaa-0000-4000-8000-000000000000", "type": 1,
                          "name": "llm-proxy/openai", "folderId": STACK_FOLDER, "collectionIds": [],
                          "organizationId": None, "login": {"username": None, "password": STACK_VALUE,
                                                            "totp": None, "uris": None}})
    data["items"].append({"object": "item", "id": "5555bbbb-0000-4000-8000-000000000000", "type": 2,
                          "name": "a note", "folderId": STACK_FOLDER, "collectionIds": [], "notes": "n"})
    return data


class Broker:
    """``python3 -m broker.server`` in a subprocess, with the fake bw behind a wrapper script.

    Every TCP response body is kept in ``bodies`` so a test can search them, and the
    server's stdout and stderr go to ``broker-stderr.log`` under the run's temp dir,
    which ``Run.expect_clean`` scans.
    """

    def __init__(self, run: Run, sync_minutes: str = "10", idle_minutes: str = "0", vault: dict | None = None):
        self.run = run
        if vault is not None:
            run.vault_file.write_text(json.dumps(vault), encoding="utf-8")
        self.instances_dir = run.tmp / "instances"
        self.instances_dir.mkdir(exist_ok=True)
        self.socket = run.tmp / "sync" / "sync.sock"
        self.signin_socket = run.tmp / "signin" / "signin.sock"
        self.stderr_path = run.tmp / "broker-stderr.log"
        self.port = free_port()
        # The browser provider the fills use: its URL goes in a file, which the
        # broker reads per call, so a test can point it at a fake started later.
        self.browser_url_file = run.tmp / "stack.url"
        self.browser_url_file.write_text(f"ws://127.0.0.1:{free_port()}/devtools/browser/credentials",
                                         encoding="utf-8")
        self.browser_token_file = run.tmp / "stack.token"
        self.browser_token_file.write_text(BROWSER_TOKEN, encoding="utf-8")
        self.api_token_file = run.tmp / "api-token"
        self.api_token_file.write_text(API_TOKEN, encoding="utf-8")
        self.bodies: list[str] = []
        self.proc = None
        wrapper = run.tmp / "bw-wrapper"
        exports = "".join(f"export {k}='{v}'\n" for k, v in run.extra_env.items())
        wrapper.write_text(f'#!/bin/sh\n{exports}exec "{sys.executable}" "{FAKE_BW}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(run.tmp),
            "PYTHONDONTWRITEBYTECODE": "1",
            "BITWARDEN_INSTANCES_DIR": str(self.instances_dir),
            "BITWARDEN_DATA_DIR": str(run.tmp),
            "BITWARDEN_SECRETS_DIR": str(run.secrets_root),
            "BITWARDEN_SYNC_MINUTES": sync_minutes,
            "BITWARDEN_IDLE_LOCK_MINUTES": idle_minutes,
            "BITWARDEN_LISTEN": f"127.0.0.1:{self.port}",
            "BITWARDEN_SYNC_SOCKET": str(self.socket),
            "BITWARDEN_SIGNIN_SOCKET": str(self.signin_socket),
            "BITWARDEN_BW": str(wrapper),
            "BITWARDEN_SYNC_MIN_SECONDS": "0",  # test_sync_coalesced sets 30
            "BITWARDEN_API_TOKEN_FILE": str(self.api_token_file),
            "BROWSER_PROVIDERS": json.dumps({
                "stack": {"url_file": str(self.browser_url_file),
                          "token_file": str(self.browser_token_file)},
            }),
        }

    def point_browser(self, port: int, client: str = "credentials") -> None:
        """Point the ``stack`` provider at ``port`` for the next call."""
        self.browser_url_file.write_text(f"ws://127.0.0.1:{port}/devtools/browser/{client}",
                                         encoding="utf-8")

    def add_account(self, slug, scope="folder:Agent", unlock="stored", extra=None) -> None:
        """An instance file as addon_store writes it, and secrets/<slug>/ with the client_id."""
        self.run.account(slug, scope=scope, unlock=unlock)
        write_instance(self.instances_dir, slug, {"mode": "cloud", "region": "us", "scope": scope,
                                                  "unlock": unlock, **(extra or {})},
                       self.run.secrets_root, CLIENT_ID)

    def start(self, unlocked=(), expect_exit=False) -> None:
        import subprocess
        log = open(self.stderr_path, "a", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "-m", "broker.server"], cwd=BROKER_PKG, env=self.env,
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        log.close()
        if expect_exit:
            try:
                code = self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.stop()
                fail("broker kept running when it should have refused to start")
            expect(code != 0, "broker exited 0 when it should have refused to start")
            self.proc = None
            return
        self.wait_for(lambda: self.try_call("GET", "/health") is not None, "broker answered /health")
        for slug in unlocked:
            # The state turns unlocked before the first listing ends; every test scope has items.
            self.wait_for(lambda: self.state(slug) == "unlocked"
                          and any(h.startswith(f"bwbroker:{slug}/") for h in self.handles()), f"{slug} unlocked")

    def stop(self) -> None:
        import subprocess
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(10)
            fail("broker did not stop on SIGTERM")
        self.proc = None

    def wait_for(self, predicate, msg: str, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                fail(f"{msg}: broker exited with {self.proc.returncode}:\n{self.stderr()}")
            if predicate():
                return
            time.sleep(0.05)
        fail(f"timed out waiting: {msg}")

    def try_call(self, method, path, body=None):
        try:
            return self.call(method, path, body)
        except OSError:
            return None

    def call(self, method, path, body=None, raw: bytes | None = None, headers=None, timeout=30):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            data = raw if raw is not None else (None if body is None else json.dumps(body).encode("utf-8"))
            sent = {"Content-Type": "application/json", "Authorization": f"Bearer {API_TOKEN}",
                    **(headers or {})}
            conn.request(method, path, body=data, headers={k: v for k, v in sent.items() if v is not None})
            resp = conn.getresponse()
            text = resp.read().decode("utf-8", "replace")
        finally:
            conn.close()
        self.bodies.append(text)
        try:
            return resp.status, json.loads(text) if text else None
        except ValueError:
            fail(f"{method} {path}: response is not JSON")

    def slow_call(self, request_line: str, body: bytes, headers: dict | None = None):
        """Send the headers and all but 1 KiB of the body, wait until the broker has answered, then send the rest.

        A broker that answers without reading the body closes with body bytes still
        unread, so the kernel resets the connection and the reply is lost.
        """
        import socket
        sent = {"Host": "127.0.0.1", "Content-Type": "application/json", "Authorization": f"Bearer {API_TOKEN}",
                "Content-Length": str(len(body)), **(headers or {})}
        head = "".join(f"{k}: {v}\r\n" for k, v in sent.items() if v is not None)
        with socket.create_connection(("127.0.0.1", self.port), timeout=30) as s:
            s.sendall(f"{request_line} HTTP/1.1\r\n{head}\r\n".encode() + body[:-1024])
            time.sleep(0.3)
            s.sendall(body[-1024:])
            raw = b""
            while chunk := s.recv(65536):
                raw += chunk
        status_line, _, rest = raw.partition(b"\r\n")
        return int(status_line.split()[1]), json.loads(rest.partition(b"\r\n\r\n")[2])

    def sock_call(self, method, path, body=None):
        from broker.unlock import UnixHTTPConnection
        conn = UnixHTTPConnection(str(self.socket), timeout=30)
        try:
            data = None if body is None else json.dumps(body).encode("utf-8")
            conn.request(method, path, body=data, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            text = resp.read().decode("utf-8")
        finally:
            conn.close()
        return resp.status, json.loads(text)

    def state(self, slug: str) -> str | None:
        got = self.try_call("GET", "/accounts")
        if got is None or got[0] != 200:
            return None
        return next((a["state"] for a in got[1] if a["slug"] == slug), None)

    def handles(self) -> list[str]:
        status, items = self.call("GET", "/items")
        expect(status == 200, f"/items {status}")
        return [i["handle"] for i in items]

    def stderr(self) -> str:
        return self.stderr_path.read_text(encoding="utf-8") if self.stderr_path.exists() else ""

    def expect_clean(self, extra_secrets=()) -> None:
        expect("Traceback" not in self.stderr(), f"broker printed a traceback:\n{self.stderr()}")
        self.run.expect_clean("\n".join(self.bodies), extra_secrets)


@contextlib.contextmanager
def broker_run(**kwargs):
    with tempfile.TemporaryDirectory() as tmp:
        run = Run(Path(tmp))
        b = Broker(run, **kwargs)
        try:
            yield b
        finally:
            b.stop()


def fill_body(h, field="password", base=BASE, browser="stack", target=TARGET) -> dict:
    body = {"handle": h, "target_id": target, "browser": browser, "field": field}
    if base is not None:
        body["base"] = base
    return body

SIGNIN_ORIGIN = "https://login.example.com"


def ax_node(ref, role, name="", text="") -> dict:
    return {"ref": ref, "role": role, "name": name, "text": text}


def ax_page(origin, *nodes) -> dict:
    return {"origin": origin, "nodes": list(nodes)}

UNKNOWN_PAGE = ax_page(SIGNIN_ORIGIN, ax_node(1, "StaticText", "", "Nothing to sign in to"))


class FakeSigner:
    """The signer's socket API with scripted pages, on a Unix socket.

    ``pages`` is what the session shows: ``/session/open`` returns the first,
    ``/session/click`` and ``/session/navigate`` move to the next and return it,
    and the other session routes return the current one. A page answering
    ``timeout`` ends the session, as the signer's does. A page from ``ax_error`` answers with that
    code instead. ``refuse`` maps a session route other than open and end to a
    ``(code, status)`` it always answers with, for a route the page alone
    cannot make fail. Every request is kept in ``calls`` as ``(route, body)``.

    ``session_on_failed_open`` False models the signer's Chromium failing to
    start: the open answers its error with no session behind it, as
    signer/server.py:_open does when _start_browser raises.
    """

    def __init__(self, path, pages=(), health="ready", export=None, open_session=False, refuse=None,
                 session_on_failed_open=True):
        self.path = Path(path)
        self.pages = list(pages) or [UNKNOWN_PAGE]
        self.health = health
        self.export = export or {"origin": SIGNIN_ORIGIN, "cookies": [], "localStorage": [],
                                 "sessionStorage": []}
        self.calls: list[tuple[str, dict]] = []
        self.refuse = dict(refuse or {})
        self.session_on_failed_open = session_on_failed_open
        self.session = open_session
        self.index = 0
        self.server = None
        self.lock = threading.Lock()

    # --- the API -----------------------------------------------------------

    def reply(self, route, body) -> tuple[int, dict]:
        with self.lock:
            self.calls.append((route, body))
            if route == "/health":
                return 200, {"status": "busy" if self.session and self.health == "ready" else self.health}
            if route == "/session/end":
                ended, self.session, self.index = self.session, False, 0
                return 200, {"ended": ended}
            if route == "/session/open":
                if self.session:
                    return 409, {"error": "busy"}
                self.index = 0
                status, body = self._page()
                self.session = "error" not in body or self.session_on_failed_open
                return status, body
            if not self.session:
                return 409, {"error": "no_session"}
            if route in self.refuse:
                code, status = self.refuse[route]
                return status, {"error": code}
            if route == "/session/export":
                return 200, dict(self.export)
            if route in ("/session/click", "/session/navigate"):
                self.index = min(self.index + 1, len(self.pages) - 1)
            status, body = self._page()
            if body.get("error") == "timeout":
                self.session, self.index = False, 0
            return status, body

    def _page(self) -> tuple[int, dict]:
        page = self.pages[self.index]
        if "error" in page:
            return page["status"], {"error": page["error"]}
        return 200, json.loads(json.dumps(page))

    def routes(self) -> list[str]:
        return [route for route, _ in self.calls]

    def bodies(self, route: str) -> list[dict]:
        return [body for name, body in self.calls if name == route]

    # --- serving -----------------------------------------------------------

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.server = _SignerServer(str(self.path), _SignerHandler)
        self.server.fake = self
        threading.Thread(target=self.server.serve_forever, name="fake-signer", daemon=True).start()

    def stop(self) -> None:
        if self.server is None:
            return
        self.server.shutdown()
        self.server.server_close()
        self.server = None
        try:
            os.unlink(self.path)
        except OSError:
            pass


class _SignerHandler(BaseHTTPRequestHandler):
    def address_string(self) -> str:
        return "unix"

    def log_message(self, format, *args) -> None:  # noqa: A002 - the stdlib's signature
        pass

    def _dispatch(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            body = {}
        status, payload = self.server.fake.reply(self.path.split("?")[0], body)
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _dispatch


class _SignerServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


@contextlib.contextmanager
def fake_signer(b: Broker, **kwargs):
    fake = FakeSigner(b.signin_socket, **kwargs)
    fake.start()
    try:
        yield fake
    finally:
        fake.stop()


def image_only(fn):
    """Mark a test that needs websockets or Chromium, so it runs only in the image drivers."""
    fn.image_only = True
    return fn


def collect_tests(namespace: dict, *, image: bool) -> list:
    """The ``test_*`` functions of a test file's namespace, in file order.

    ``image=False`` gives the host tests and ``image=True`` the ones marked
    ``@image_only``. A new test needs no entry in a list: it runs on the host
    unless it is marked.
    """
    found = [fn for name, fn in namespace.items()
             if name.startswith("test_") and callable(fn)]
    return [fn for fn in found if bool(getattr(fn, "image_only", False)) == image]


@contextlib.contextmanager
def captured():
    """Capture stdout, stderr and every log record at DEBUG."""
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            yield buf
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)


def broker_cli(b: Broker, *args):
    # The same two variables the broker container sets, which is where vault.sh runs this.
    env = {"PATH": b.env["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "BITWARDEN_LISTEN": b.env["BITWARDEN_LISTEN"],
           "BITWARDEN_API_TOKEN_FILE": b.env["BITWARDEN_API_TOKEN_FILE"]}
    out = subprocess.run([sys.executable, "-m", "broker.cli", *args], cwd=BROKER_PKG, env=env,
                         capture_output=True, text=True, timeout=60)
    b.bodies.append(out.stdout + out.stderr)
    return out.returncode, out.stdout, out.stderr


def unlock_cli(b: Broker, *args, stdin: str = ""):
    env = {"PATH": b.env["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "BITWARDEN_SYNC_SOCKET": str(b.socket)}
    out = subprocess.run([sys.executable, "-m", "broker.unlock", *args], cwd=BROKER_PKG, env=env,
                         input=stdin, capture_output=True, text=True, timeout=60)
    b.bodies.append(out.stdout + out.stderr)
    return out.returncode, out.stdout + out.stderr
