"""MCP server over the same GIS tool registry.

Chat calls the Python functions directly. This module exposes those tools at
/mcp for anything that speaks Model Context Protocol. Boundary lookup works
without an Earth Engine token. Index and composite calls from MCP have no
per-user token, so they return the not-connected error.
"""

import logging

from gis_tools.base import ToolContext
from gis_tools.registry import call

log = logging.getLogger("gis_tools.mcp")

mcp = None
mcp_app = None


def _boundary(query: str, level: str = "", parent: str = "") -> str:
    """Look up a Philippines administrative boundary by name."""
    result = call(
        "resolve_boundary",
        {"query": query, "level": level or None, "parent": parent or None},
        ToolContext(),
    )
    return result.text


def _index(index: str, code: str, date: str, window_days: int = 20, max_cloud: int = 20) -> str:
    """Compute NDVI, EVI, SAVI, or NDMI for a boundary code. Needs a YYYY-MM-DD date."""
    result = call(
        "compute_index",
        {
            "index": index,
            "code": code,
            "date": date,
            "window_days": window_days,
            "max_cloud": max_cloud,
        },
        ToolContext(),
    )
    return result.text


def _composite(
    composite: str, code: str, date: str, window_days: int = 20, max_cloud: int = 20
) -> str:
    """Build an RGB, false color, agriculture, or geology composite. Needs a YYYY-MM-DD date."""
    result = call(
        "compute_composite",
        {
            "composite": composite,
            "code": code,
            "date": date,
            "window_days": window_days,
            "max_cloud": max_cloud,
        },
        ToolContext(),
    )
    return result.text


def _build():
    from mcp.server.fastmcp import FastMCP

    try:
        server = FastMCP(
            "openchatgis",
            instructions=(
                "Philippines boundary lookup, spectral indices (NDVI, EVI, SAVI, NDMI), "
                "and color composites (RGB, false color, agriculture, geology)."
            ),
            stateless_http=True,
            json_response=True,
            host="0.0.0.0",
        )
    except TypeError:
        server = FastMCP("openchatgis")
    server.add_tool(_boundary, name="resolve_boundary", description=_boundary.__doc__)
    server.add_tool(_index, name="compute_index", description=_index.__doc__)
    server.add_tool(_composite, name="compute_composite", description=_composite.__doc__)
    return server


try:
    mcp = _build()
    mcp_app = mcp.streamable_http_app()
except Exception:
    log.exception("MCP server did not start. /api/tools still works.")
    mcp = None
    mcp_app = None
