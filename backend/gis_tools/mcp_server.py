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


def _index(
    index: str,
    code: str,
    start_date: str,
    end_date: str,
    scene_id: str = "",
    max_cloud: int | None = None,
    sensor: str = "",
) -> str:
    """Compute one spectral index for a boundary code from one scene.

    Pass a YYYY-MM-DD start_date and end_date without scene_id to list the
    scenes in that range. Call again with one listed scene_id to compute.

    Vegetation: ndvi, evi, savi, mvi, cmri, mmri, lai.
    Moisture: ndmi, msi, nmdi.
    Water: mndwi, ndwi, awei.
    Physical assessment: ndbi, isa.
    """
    args = {
        "index": index,
        "code": code,
        "start_date": start_date,
        "end_date": end_date,
        "scene_id": scene_id,
        "sensor": sensor,
    }
    if max_cloud is not None:
        args["max_cloud"] = max_cloud
    result = call("compute_index", args, ToolContext())
    return result.text


def _composite(
    composite: str,
    code: str,
    start_date: str,
    end_date: str,
    scene_id: str = "",
    max_cloud: int | None = None,
    sensor: str = "",
) -> str:
    """Build an RGB, false color, agriculture, or geology composite from one scene.

    Pass a YYYY-MM-DD start_date and end_date without scene_id to list the
    scenes in that range. Call again with one listed scene_id to build it.
    """
    args = {
        "composite": composite,
        "code": code,
        "start_date": start_date,
        "end_date": end_date,
        "scene_id": scene_id,
        "sensor": sensor,
    }
    if max_cloud is not None:
        args["max_cloud"] = max_cloud
    result = call("compute_composite", args, ToolContext())
    return result.text


def _standing_crop(
    code: str,
    start_date: str = "",
    end_date: str = "",
    scene_id: str = "",
    max_cloud: int | None = None,
    sensor: str = "",
) -> str:
    """Map agricultural standing crop from one optical scene.

    NDVI is masked to ESA WorldCover cropland and classed into harvested or
    bare soil, vegetative growth, reproductive stage, and maturity or senescence.
    Pass a YYYY-MM-DD start_date and end_date without scene_id to list scenes.
    Call again with one listed scene_id to map it.
    """
    args = {
        "code": code,
        "start_date": start_date,
        "end_date": end_date,
        "scene_id": scene_id,
        "sensor": sensor,
    }
    if max_cloud is not None:
        args["max_cloud"] = max_cloud
    result = call("map_standing_crop", args, ToolContext())
    return result.text


def _flood(
    code: str,
    after_date: str,
    before_date: str,
    window_days: int = 12,
    difference_threshold: float | None = None,
) -> str:
    """Map Sentinel-1 descending VH flood extent. Needs flood and dry reference dates."""
    args = {
        "code": code,
        "after_date": after_date,
        "before_date": before_date,
        "window_days": window_days,
        "confirmed": True,
    }
    if difference_threshold is not None:
        args["difference_threshold"] = difference_threshold
    result = call("map_flood", args, ToolContext())
    return result.text


def _build():
    from mcp.server.fastmcp import FastMCP

    try:
        server = FastMCP(
            "openchatgis",
            instructions=(
                "Philippines boundary lookup, spectral indices "
                "(vegetation: NDVI, EVI, SAVI, MVI, CMRI, MMRI, LAI; "
                "moisture: NDMI, MSI, NMDI; "
                "water: MNDWI, NDWI, AWEI; "
                "physical assessment: NDBI, ISA), "
                "color composites (RGB, false color, agriculture, geology), "
                "agricultural standing crop on ESA WorldCover cropland, "
                "and Sentinel-1 flood extent at any admin level."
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
    server.add_tool(_flood, name="map_flood", description=_flood.__doc__)
    server.add_tool(_standing_crop, name="map_standing_crop", description=_standing_crop.__doc__)
    return server


try:
    mcp = _build()
    mcp_app = mcp.streamable_http_app()
except Exception:
    log.exception("MCP server did not start. /api/tools still works.")
    mcp = None
    mcp_app = None
