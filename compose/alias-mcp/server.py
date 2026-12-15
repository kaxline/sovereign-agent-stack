"""Email alias MCP for the email-alias add-on. See docs/email-aliases.md.

Stateless: each request names its SimpleLogin or addy.io account in X-Alias-*
headers, which Hermes fills from the connected instance (the key comes from
the profile's .env). The server stores nothing and never logs headers.
The agent gets create, list and disable; deleting is left to clients
(scripts/alias.sh).
"""

from __future__ import annotations

import os

import anyio
from mcp.server.fastmcp import Context, FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

import alias_api

# Tests run the stub services on the host; compose never sets this.
ALLOW_LOOPBACK = os.environ.get("ALIAS_ALLOW_LOOPBACK") == "1"

mcp = FastMCP(
    "Email aliases",
    instructions=(
        "Make a separate email alias for each site you sign up to, on the person's alias "
        "service (SimpleLogin or addy.io). Mail to an alias reaches the person's mailbox. "
        "Only make an alias when signing up to a site the person asked for."
    ),
    host=os.environ.get("MCP_HOST", "0.0.0.0"),
    port=int(os.environ.get("MCP_PORT", "8080")),
    streamable_http_path="/mcp",
    stateless_http=True,
    log_level="WARNING",
)


def _client(ctx: Context) -> alias_api.Client:
    request = ctx.request_context.request
    headers = request.headers if request is not None else {}
    service = (headers.get("x-alias-service") or "").strip()
    key = headers.get("x-alias-key") or ""
    if not service or not key:
        raise alias_api.AliasError("bad_input", "this alias server has no account: X-Alias-Service "
                                   "or X-Alias-Key is missing")
    return alias_api.client(service, (headers.get("x-alias-url") or "").strip(), key,
                            domain=headers.get("x-alias-domain") or "",
                            extra_mailbox=headers.get("x-alias-extra-mailbox") or "",
                            _allow_loopback_for_tests=ALLOW_LOOPBACK)


async def _run(ctx: Context, action) -> dict:
    try:
        cl = _client(ctx)
        return await anyio.to_thread.run_sync(lambda: action(cl))
    except alias_api.AliasError as e:
        return {"error": e.name, "message": str(e)}
    except Exception:  # noqa: BLE001  never a traceback in a tool result
        return {"error": "service_error", "message": "the alias server failed unexpectedly"}


@mcp.tool()
async def alias_create(origin: str, ctx: Context) -> dict:
    """Get an email alias to sign up to one site. `origin` is the site's URL
    (http or https); only its host is used. If you already made an alias for
    that host and it is still on, you get the same one back (`reused: true`);
    otherwise a new random alias is made. Mail to the alias reaches the
    person's mailbox. Use the address only for signing up to that site, and
    tell the person which address you used. If this fails for any reason,
    stop and tell the person what failed; never sign up with the person's own
    address instead. When several alias accounts are connected (servers named
    alias-<account>), use the one the person named; if they named none, ask
    which account to use. Returns `address`, `id`, `origin`, `created`,
    `enabled` and `reused`, or `error` and `message`."""
    return await _run(ctx, lambda cl: cl.create(origin))


@mcp.tool()
async def alias_list(ctx: Context) -> dict:
    """List the aliases you made on this account, newest first, each with
    `id`, `address`, `origin` (the site's host), `created` (YYYY-MM-DD) and
    `enabled`. The person's other aliases are not shown."""
    return await _run(ctx, lambda cl: {"aliases": cl.list()})


@mcp.tool()
async def alias_disable(id: str, ctx: Context) -> dict:  # noqa: A002  (the tool's argument name)
    """Turn off one alias you made, by its `id` from alias_list; mail to it
    stops arriving. Only aliases you made can be turned off (others give
    `not_found`). Turn one off only when the person asks. Returns the alias
    with `enabled: false`, or `error` and `message`."""
    return await _run(ctx, lambda cl: cl.disable(id))


@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
