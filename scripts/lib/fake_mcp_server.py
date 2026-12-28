#!/usr/bin/env python3
"""A stub MCP server for tests, importable (``start``) or run on its own:

    python3 fake_mcp_server.py --mode ok [--port N] [--record FILE]
                               [--location URL] [--cert-dir DIR]

Run on its own it prints its MCP URL as the first line and, with --record,
appends one JSON line per request to FILE. An importer reads ``.requests``.

It answers ``initialize``, ``tools/list`` and ``tools/call`` on any path, and
GET or a non-MCP POST with the ``routes`` it was given. Modes:

  ok          JSON replies
  sse         event-stream replies, the stream left open after the reply
  session     requires the Mcp-Session-Id that initialize issued
  401, 403, 404, 405
              every request gets that status
  redirect    every request gets a 307 to --location
  hang        never answers
  trickle     answers one byte at a time and never finishes
  tool_error  tools/call returns an error result holding TOOL_TEXT
  not_json    every request gets an HTML page
  paged       tools/list returns one tool a page, with nextCursor
  rpc_error   every call gets a JSON-RPC error holding TOOL_TEXT
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODES = ("ok", "sse", "session", "401", "403", "404", "405", "redirect", "hang", "trickle",
         "tool_error", "not_json", "paged",
         "rpc_error")
TOOLS = ("list_things", "get_thing")
# What tools/call returns, so a test can assert it is never passed on.
TOOL_TEXT = "PRIVATE-TOOL-TEXT"
SESSION = "stub-session"
ROUTES = {"/api/config": {"version": "1.2.3"}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        self.handle_request()

    def do_POST(self) -> None:
        self.handle_request()

    def reply(self, status: int, body: str = "", kind: str = "application/json", headers: dict | None = None) -> None:
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body.encode())),
                            **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())

    def handle_request(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw
        self.server.note({"method": self.command, "path": self.path,
                          "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        mode = self.server.mode
        if mode in ("401", "403", "404", "405"):
            self.reply(int(mode), "{}")
        elif mode == "redirect":
            self.reply(307, headers={"Location": self.server.location})
        elif mode == "hang":
            time.sleep(600)
        elif mode == "trickle":
            self.trickle()
        elif mode == "not_json":
            self.reply(200, "<html>Welcome</html>", "text/html")
        elif isinstance(body, dict) and "jsonrpc" in body:
            self.mcp(body)
        elif self.path in self.server.routes:
            self.reply(200, json.dumps(self.server.routes[self.path]))
        else:
            self.reply(404, "{}")

    def trickle(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            while True:
                self.wfile.write(b" ")
                self.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    def mcp(self, body: dict) -> None:
        method = body.get("method")
        if self.server.mode == "session" and method != "initialize" \
                and self.headers.get("Mcp-Session-Id") != SESSION:
            self.reply(400, "{}")
            return
        if "id" not in body:
            self.reply(202)
            return
        headers = {}
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "stub", "version": "1"}}
            if self.server.mode == "session":
                headers["Mcp-Session-Id"] = SESSION
        elif method == "tools/list":
            tools, more = self.server.tools, {}
            if self.server.mode == "paged":
                at = int((body.get("params") or {}).get("cursor") or 0)
                more = {"nextCursor": str(at + 1)} if at + 1 < len(tools) else {}
                tools = tools[at:at + 1]
            result = {"tools": [{"name": name, "inputSchema": {"type": "object"}} for name in tools], **more}
        else:
            result = {"content": [{"type": "text", "text": self.server.text}],
                      "isError": self.server.mode == "tool_error"}
        answer = {"result": result}
        if self.server.mode == "rpc_error":
            answer = {"error": {"code": -32000, "message": TOOL_TEXT}}
        message = json.dumps({"jsonrpc": "2.0", "id": body["id"], **answer})
        if self.server.mode != "sse":
            self.reply(200, message, headers=headers)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        note = json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})
        self.wfile.write(f"event: message\ndata: {note}\n\nevent: message\ndata: {message}\n\n".encode())
        self.wfile.flush()
        time.sleep(600)


class Stub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, mode: str, port: int, location: str, record: str, tools, routes, text: str) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.mode, self.location, self.record = mode, location, record
        self.tools, self.routes, self.text = tools, routes, text
        self.requests: list[dict] = []
        self.url = ""

    def note(self, request: dict) -> None:
        self.requests.append(request)
        if self.record:
            with open(self.record, "a") as out:
                out.write(json.dumps(request) + "\n")

    def handle_error(self, request: object, client_address: object) -> None:
        pass  # a client that gave up on the reply


def start(mode: str = "ok", *, port: int = 0, location: str = "", record: str = "", cert_dir: str = "",
          tools=TOOLS, routes=ROUTES, text: str = TOOL_TEXT) -> Stub:
    """Serves in a thread and returns the server, with ``.url`` and ``.requests``.
    ``text`` is what a successful tools/call returns. With ``cert_dir`` it
    serves TLS from cert.pem and key.pem there, made with testkit's
    serve_self_signed when they aren't there yet."""
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode}")
    server = Stub(mode, port, location, record, tools, routes, text)
    if cert_dir:
        cert, key = Path(cert_dir) / "cert.pem", Path(cert_dir) / "key.pem"
        if cert.exists() and key.exists():
            import ssl
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from testkit import serve_self_signed
            if serve_self_signed(server, Path(cert_dir)) is None:
                raise RuntimeError("no openssl to make a certificate with")
    server.url = f"{'https' if cert_dir else 'http'}://127.0.0.1:{server.server_address[1]}/mcp"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="A stub MCP server for tests.")
    parser.add_argument("--mode", choices=MODES, default="ok")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--location", default="", help="where redirect mode points")
    parser.add_argument("--record", default="", help="append each request to this file")
    parser.add_argument("--cert-dir", default="", help="serve TLS with a self-signed certificate")
    args = parser.parse_args()
    server = start(args.mode, port=args.port, location=args.location, record=args.record, cert_dir=args.cert_dir)
    print(server.url, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
