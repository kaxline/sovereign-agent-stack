#!/usr/bin/env python3
"""A stub Home Assistant for tests, importable (``start``) or run on its own:

    python3 fake_home_assistant.py [--port N] [--record FILE] [--token TOKEN]
                                   [--version V] [--admin] [--no-mcp]
                                   [--entities FILE] [--script NAME]...

Run on its own it prints its base URL as the first line and, with --record,
appends one JSON line per request to FILE. An importer reads ``.requests``.
It needs fake_mcp_server.py beside it or on PYTHONPATH.

The reply shapes were captured from Home Assistant 2026.12.3. It serves
``GET /api/config``, the MCP server at ``/api/mcp/assist`` and
``POST /api/mcp/<any other id>``, which answers 403 to a normal user and 404
to an administrator. --no-mcp leaves out the MCP server integration.

An entity is {"names", "domain", "state", "areas"?, "attributes"?}. The live
context lists entities only, never scripts, and is an error when there are
none. --entities reads a JSON list of them.
"""

from __future__ import annotations

import argparse
import json
import threading
from pathlib import Path

import fake_mcp_server as mcp_fake

VERSION = "2026.12.3"
TOOLS = ("assist_satellite__broadcast", "homeassistant__GetLiveContext", "intent__HassTurnOn",
         "intent__HassTurnOff", "intent__HassSetPosition", "intent__HassStopMoving",
         "intent__HassCancelAllTimers", "llm__GetDateTime", "todo__get_items", "todo__HassListAddItem")
NOTHING_EXPOSED = ("Only if the user wants to control a device, tell them to expose entities to their "
                   "voice assistant in Home Assistant.")
LEAD = "Live Context: An overview of the areas and the devices in this smart home:"


def live_context(entities) -> tuple[str, bool]:
    """(text, isError) of homeassistant__GetLiveContext."""
    if not entities:
        return json.dumps({"error": NOTHING_EXPOSED}), True
    lines = [LEAD]
    for entity in entities:
        lines += [f"- names: {entity['names']}", f"  domain: {entity['domain']}", f"  state: {entity['state']}"]
        if "areas" in entity:
            lines.append(f"  areas: {entity['areas']}")
        if entity.get("attributes"):
            lines.append("  attributes:")
            lines += [f"    {key}: {value}" for key, value in entity["attributes"].items()]
    return json.dumps({"result": "\n".join(lines) + "\n"}), False


class Handler(mcp_fake.Handler):
    def handle_request(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw
        stub = self.server
        stub.note({"method": self.command, "path": self.path,
                   "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        if stub.token and self.headers.get("Authorization") != "Bearer " + stub.token:
            self.reply(401, "401: Unauthorized", "text/plain")
        elif self.command == "GET" and self.path == "/api/config":
            self.reply(200, json.dumps({"location_name": "Home", "version": stub.version}))
        elif self.command == "POST" and stub.mcp and self.path == "/api/mcp/assist":
            self.assist(body)
        elif self.command == "POST" and stub.mcp and self.path.startswith("/api/mcp/"):
            if stub.unknown_status:
                self.reply(stub.unknown_status, "", "text/plain")
            elif stub.admin:
                self.reply(404, f"Unknown LLM API '{self.path.rpartition('/')[2]}'", "text/plain")
            else:
                self.reply(403, "403: Forbidden", "text/plain")
        else:
            self.reply(404, "404: Not Found", "text/plain")

    def assist(self, body: dict) -> None:
        stub = self.server
        if "id" not in body:
            self.reply(202)
            return
        if body["method"] == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "home-assistant", "version": stub.version}}
        elif body["method"] == "tools/list":
            names = [*self.server.tools, *(f"script__{name}" for name in stub.scripts)]
            result = {"tools": [{"name": name, "inputSchema": {"type": "object"}} for name in names]}
        else:
            text, error = stub.live or live_context(stub.entities)
            result = {"content": [{"type": "text", "text": text}], "isError": error}
        self.reply(200, json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}))


class HomeStub(mcp_fake.Stub):
    def __init__(self, port: int, record: str) -> None:
        super().__init__("ok", port, "", record, (), {}, "")
        self.RequestHandlerClass = Handler


def start(*, port: int = 0, record: str = "", token: str = "", version: str = VERSION, admin: bool = False,
          mcp: bool = True, entities=(), scripts=(), live: tuple[str, bool] | None = None,
          unknown_status: int = 0, tools=TOOLS) -> HomeStub:
    """Serves in a thread and returns the server, with ``.url`` and ``.requests``.
    With ``token`` any other Authorization gets 401. ``live`` replaces the live
    context's (text, isError), and ``unknown_status`` the answer to an unknown
    MCP id."""
    server = HomeStub(port, record)
    server.token, server.version, server.admin, server.mcp = token, version, admin, mcp
    server.entities, server.scripts = list(entities), list(scripts)
    server.live, server.unknown_status, server.tools = live, unknown_status, tools
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="A stub Home Assistant for tests.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--record", default="", help="append each request to this file")
    parser.add_argument("--token", default="", help="refuse any other token")
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--admin", action="store_true", help="answer as to an administrator's token")
    parser.add_argument("--no-mcp", action="store_true", help="leave out the MCP server integration")
    parser.add_argument("--entities", default="", help="JSON file with the exposed entities")
    parser.add_argument("--script", action="append", default=[], help="an exposed script; repeatable")
    args = parser.parse_args()
    entities = json.loads(Path(args.entities).read_text()) if args.entities else []
    server = start(port=args.port, record=args.record, token=args.token, version=args.version, admin=args.admin,
                   mcp=not args.no_mcp, entities=entities, scripts=args.script)
    print(server.url, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
