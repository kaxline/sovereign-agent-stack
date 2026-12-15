#!/usr/bin/env python3
"""Let a client wake a parked MCP server, and tune the parked probe per server.

Compatibility overlay (not upstream). Copies mcp_wake.py and the hermes_profiles.py
it reads into tools/ and:

- reads ``mcp_servers.<name>.parked_retry_interval`` when a server parks
  (tools/mcp/connection.py from v1.0.0, tools/mcp/server_run.py on v0.23.6), and marks the task parked
  while it waits;
- parks a server after one failed initial attempt when another profile has
  just parked it after the full initial ladder (same file);
- starts the wake watcher with the MCP loop (tools/mcp/runtime.py from v1.0.0, tools/mcp/loop.py on v0.23.6);
- adds ``POST /v1/mcp/servers/{name}/reconnect`` to the API server
  (gateway/platforms/api_server.py).

See mcp_wake.py for the design and docs/extending.md for the contract.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from overlay_patch import BOOTSTRAP, ROOT, edit, install

MARKER = "# assistant-stack: mcp wake"
TAG = "[patch-mcp-wake]"


def _interval(consts: str = "_core") -> str:
    return f"_assistant_mcp_wake.parked_retry_interval(self._config, {consts}._PARKED_RETRY_INTERVAL)"


_INTERVAL = _interval()
# v1.0.0 split tools/mcp/server_run.py into connection.py (MCPServerTask) and runtime.py (the loop),
# and the module constants moved from _core to _models.
_CONNECTION = ROOT / "tools" / "mcp" / "connection.py"


def _server_run_path():
    # v0.23.6 moved tools/mcp_tool_server_run.py to tools/mcp/server_run.py (no shim).
    new = ROOT / "tools" / "mcp" / "server_run.py"
    return new if new.is_file() else ROOT / "tools" / "mcp_tool_server_run.py"


def _patch_connection() -> None:
    """v1.0.0: the same edits as _patch_server_run, on tools/mcp/connection.py."""
    wake_import = f"from tools import mcp_wake as _assistant_mcp_wake  {MARKER}\n"
    interval = _interval("_models")
    ladder = ("        budget.initial_retries += 1\n"
              "        if budget.initial_retries > _models._MAX_INITIAL_CONNECT_RETRIES:\n")
    ladder_new = (
        "        if budget.initial_retries == 0 and _assistant_mcp_wake.peer_parked(\n"
        f"                self.name, self._config):  {MARKER}\n"
        "            self._log_park(\n"
        "                \"MCP server '%s' failed initial connection and another profile parked it after \"\n"
        "                \"its retries, parking without retries (state: connecting → parked): %s: %s\",\n"
        "                self.name, type(root).__name__, root)\n"
        "            return await self._park_initial_failure(exc, \"after initial connection failures\", budget)\n"
        + ladder
        + "            _assistant_mcp_wake.note_initial_park(self.name, self._config)\n")
    wait_old = ("            outcome = await self._wait_for_reconnect_or_shutdown(\n"
                "                timeout=None if quiet else self._next_park_probe_timeout()\n"
                "            )\n")
    wait_new = (f"            self._assistant_parked = True  {MARKER}\n"
                "            try:\n"
                "                outcome = await self._wait_for_reconnect_or_shutdown(\n"
                "                    timeout=None if quiet else self._next_park_probe_timeout()\n"
                "                )\n"
                "            finally:\n"
                "                self._assistant_parked = False\n")
    sampling = "from tools.mcp import elicitation as _sampling\n"
    edit(_CONNECTION, [
        (sampling, sampling + wake_import),
        ("        base = _models._PARKED_RETRY_INTERVAL\n", f"        base = {interval}\n"),
        (wait_old, wait_new),
        # The three "will self-probe after %ds" warnings.
        ("_models._PARKED_RETRY_INTERVAL,\n", f"{interval},\n", 3),
        (ladder, ladder_new),
    ], MARKER, TAG, label="parked retry interval")


def _patch_server_run() -> None:
    if _CONNECTION.is_file():
        return _patch_connection()
    wake_import = f"from tools import mcp_wake as _assistant_mcp_wake  {MARKER}\n"
    ladder = ("        budget.initial_retries += 1\n"
              "        if budget.initial_retries > _core._MAX_INITIAL_CONNECT_RETRIES:\n")
    # _on_initial_connect_error: skip the ladder when another profile just ran it.
    ladder_new = (
        "        if budget.initial_retries == 0 and _assistant_mcp_wake.peer_parked(\n"
        f"                self.name, self._config):  {MARKER}\n"
        "            self._log_park(\n"
        "                \"MCP server '%s' failed initial connection and another profile parked it after \"\n"
        "                \"its retries, parking without retries (state: connecting → parked): %s: %s\",\n"
        "                self.name, type(root).__name__, root)\n"
        "            return await self._park_initial_failure(exc, \"after initial connection failures\", budget)\n"
        + ladder
        + "            _assistant_mcp_wake.note_initial_park(self.name, self._config)\n")
    # MCPServerRunMixin._park: the timed wait inside its ``while True`` loop. v0.23.6 backs the wait off per
    # failed probe in _next_park_probe_timeout, so the per-server interval replaces that method's base instead.
    wait_old = ("            outcome = await self._wait_for_reconnect_or_shutdown(\n"
                "                timeout=_core._PARKED_RETRY_INTERVAL)\n")
    wait_new = (f"            self._assistant_parked = True  {MARKER}\n"
                "            try:\n"
                "                outcome = await self._wait_for_reconnect_or_shutdown(\n"
                f"                    timeout={_INTERVAL})\n"
                "            finally:\n"
                "                self._assistant_parked = False\n")
    wait_262_old = ("            outcome = await self._wait_for_reconnect_or_shutdown(\n"
                    "                timeout=None if quiet else self._next_park_probe_timeout())\n")
    wait_262_new = (f"            self._assistant_parked = True  {MARKER}\n"
                    "            try:\n"
                    "                outcome = await self._wait_for_reconnect_or_shutdown(\n"
                    "                    timeout=None if quiet else self._next_park_probe_timeout())\n"
                    "            finally:\n"
                    "                self._assistant_parked = False\n")
    path = _server_run_path()
    if "_next_park_probe_timeout" in path.read_text(encoding="utf-8"):
        interval_edits = [
            ("        base = _core._PARKED_RETRY_INTERVAL\n", f"        base = {_INTERVAL}\n"),
            (wait_262_old, wait_262_new),
            # The three "will self-probe every %ds" warnings.
            ("self.name, _core._MAX_RECONNECT_RETRIES, _core._PARKED_RETRY_INTERVAL)\n",
             f"self.name, _core._MAX_RECONNECT_RETRIES, {_INTERVAL})\n"),
            ("self.name, _core._MAX_RECONNECT_RETRIES, _core._PARKED_RETRY_INTERVAL, type(root).__name__, root)",
             f"self.name, _core._MAX_RECONNECT_RETRIES, {_INTERVAL}, type(root).__name__, root)"),
            ("self.name, _core._PARKED_RETRY_INTERVAL,\n                type(root).__name__, root)",
             f"self.name, {_INTERVAL},\n                type(root).__name__, root)"),
        ]
        sampling_new = "from tools.mcp import sampling as _sampling\n"
    else:
        interval_edits = [
            (wait_old, wait_new),
            ("_core._PARKED_RETRY_INTERVAL, type(root).__name__, root)", f"{_INTERVAL}, type(root).__name__, root)", 2),
            ("self.name, _core._MAX_RECONNECT_RETRIES, _core._PARKED_RETRY_INTERVAL)\n",
             f"self.name, _core._MAX_RECONNECT_RETRIES, {_INTERVAL})\n"),
        ]
        sampling_new = "from tools import mcp_tool_sampling as _sampling\n"
    edit(path, [(sampling_new, sampling_new + wake_import), *interval_edits, (ladder, ladder_new)],
         MARKER, TAG, label="parked retry interval")


def _patch_loop() -> None:
    start = "        _origin._mcp_thread.start()\n"
    new = ROOT / "tools" / "mcp" / "loop.py"  # v0.23.6; tools/mcp_tool_loop.py before
    path = new if new.is_file() else ROOT / "tools" / "mcp_tool_loop.py"
    if (ROOT / "tools" / "mcp" / "runtime.py").is_file():  # v1.0.0
        start, path = "        _store.thread.start()\n", ROOT / "tools" / "mcp" / "runtime.py"
    edit(path, [
        (start,
         start
         + f"        from tools import mcp_wake as _assistant_mcp_wake  {MARKER}\n"
         + "        _assistant_mcp_wake.start_watcher()\n"),
    ], MARKER, TAG, label="wake watcher")


def _patch_api_server() -> None:
    route = '            ("GET", "/v1/toolsets", self._handle_toolsets),\n'
    table = "    def _http_route_table(self) -> list[tuple]:\n"
    handler = (
        f"    @_require_auth  {MARKER}\n"
        '    async def _handle_mcp_reconnect(self, request: "web.Request") -> "web.Response":\n'
        '        """POST /v1/mcp/servers/{name}/reconnect: wake a parked MCP server for every profile\n'
        '        and process (202), or 404 when no profile configures it. See tools/mcp_wake.py."""\n'
        "        from tools import mcp_wake\n"
        '        body, status = mcp_wake.handle_reconnect(request.match_info.get("name", ""))\n'
        "        return web.json_response(body, status=status)\n\n"
    )
    edit(ROOT / "gateway" / "platforms" / "api_server.py", [
        (route,
         route + f'            ("POST", "/v1/mcp/servers/{{name}}/reconnect", self._handle_mcp_reconnect),  {MARKER}\n'),
        (table, handler + table),
    ], MARKER, TAG, label="reconnect endpoint")


def main() -> None:
    install(BOOTSTRAP / "mcp_wake.py", ROOT / "tools" / "mcp_wake.py", TAG)
    # /bootstrap/hermes_profiles.py in the hermes service (scripts/lib/hermes_profiles.py).
    spec = importlib.util.find_spec("hermes_profiles")
    source = Path(spec.origin) if spec and spec.origin else BOOTSTRAP / "hermes_profiles.py"
    install(source, ROOT / "tools" / "hermes_profiles.py", TAG)
    _patch_server_run()
    _patch_loop()
    _patch_api_server()


if __name__ == "__main__":
    main()
