"""ASGI entry. Django serves the app. /mcp is the GIS tool MCP server.

The MCP session manager only accepts requests after its lifespan starts, so
startup enters that context before Django begins serving.
"""

import os
from contextlib import AsyncExitStack

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django_app = get_asgi_application()

from gis_tools.mcp_server import mcp_app  # noqa: E402


async def application(scope, receive, send):
    if scope.get("type") == "lifespan":
        await _lifespan(receive, send)
        return
    if scope.get("type") == "http" and str(scope.get("path", "")).startswith("/mcp"):
        if mcp_app is None:
            await _mcp_unavailable(send)
            return
        await mcp_app(scope, receive, send)
        return
    await django_app(scope, receive, send)


async def _lifespan(receive, send):
    message = await receive()
    if message["type"] != "lifespan.startup":
        return
    stack = AsyncExitStack()
    try:
        if mcp_app is not None:
            await stack.enter_async_context(mcp_app.router.lifespan_context(mcp_app))
    except Exception as exc:
        await stack.aclose()
        await send({"type": "lifespan.startup.failed", "message": str(exc)})
        return
    await send({"type": "lifespan.startup.complete"})
    try:
        message = await receive()
    finally:
        await stack.aclose()
    if message["type"] == "lifespan.shutdown":
        await send({"type": "lifespan.shutdown.complete"})


async def _mcp_unavailable(send):
    body = b"MCP server failed to start. Check the server log."
    await send(
        {
            "type": "http.response.start",
            "status": 503,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        }
    )
    await send({"type": "http.response.body", "body": body})
