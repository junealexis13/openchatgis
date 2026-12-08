"""Sentinel-1 flood extent for one boundary, at any admin level.

The sensor does not change with the boundary. Barangay, municipality,
province, and region all use Sentinel-1 GRD at 10 m. The method is the
backscatter workflow: one orbit, a dry mosaic and a flood mosaic, then
the change in dB. A pixel is flooded when that change is below the
account backscatter threshold. Permanent water, small objects, and steep
slopes are removed.
"""

from datetime import timedelta

from pydantic import BaseModel, Field, field_validator

from gee.credentials import GeeError, run_with_ee
from gis_tools.base import ToolError, ToolResult, ToolSpec
from gis_tools.imagery import date_request, load_match, map_url, outline_layer, parse_date
from gis_tools.lookup import coerce_lookup
from gis_tools.registry import register

_COLLECTION = "COPERNICUS/S1_GRD"
_POLARIZATION = "VH"
_PASSES = ("ASCENDING", "DESCENDING")
_BLUE = "1d4ed8"


class FloodArgs(BaseModel):
    code: str = Field(description="Boundary code returned by resolve_boundary in this turn. Any admin level.")
    after_date: str = Field(
        default="",
        description="Flood date YYYY-MM-DD from the user. Leave empty if they have not given one. Do not guess.",
    )
    before_date: str = Field(
        default="",
        description="Dry reference date YYYY-MM-DD from the user. Leave empty if they have not given one. Do not guess.",
    )
    window_days: int = Field(
        default=12,
        description="Days before and after each date to search for Sentinel-1 scenes.",
    )
    difference_threshold: float | None = Field(
        default=None,
        description=(
            "Set only when the user names a backscatter change threshold in dB. "
            "Leave unset to use the account default. "
            "Flood is where the flood mosaic minus the dry mosaic is below this value."
        ),
    )

    @field_validator("after_date", "before_date", mode="before")
    @classmethod
    def _blank_date(cls, value):
        if value is None:
            return ""
        return value

    @field_validator("difference_threshold", mode="before")
    @classmethod
    def _threshold(cls, value):
        if value is None or value == "":
            return None
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError("difference_threshold must be a finite number")
        return number


def _clamp_window(days):
    return min(max(int(days), 1), 30)


def _window(day, window):
    start = (day - timedelta(days=window)).isoformat()
    end = (day + timedelta(days=window + 1)).isoformat()
    return start, end


def _collection(ee, geom, start, end, orbit):
    return (
        ee.ImageCollection(_COLLECTION)
        .filterBounds(geom)
        .filterDate(start, end)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.eq("resolution_meters", 10))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", _POLARIZATION))
        .filter(ee.Filter.eq("orbitProperties_pass", orbit))
        .select(_POLARIZATION)
    )


def _tag(ee, collection):
    def mark(image):
        image = ee.Image(image)
        return image.set({
            "ocg_date": ee.Date(image.get("system:time_start")).format("YYYY-MM-dd"),
            "ocg_id": image.id(),
        })

    return collection.map(mark)


def _choose_pass(counts):
    ranked = []
    for orbit in _PASSES:
        key = orbit.lower()
        before_n = int(counts.get(f"{key}_before") or 0)
        after_n = int(counts.get(f"{key}_after") or 0)
        if before_n > 0 and after_n > 0:
            ranked.append((after_n, before_n, orbit))
    if not ranked:
        return None
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return ranked[0]


def _scene_rows(dates, assets, period):
    rows = []
    for date, asset in zip(dates or [], assets or []):
        text_date = str(date or "").strip()
        text_asset = str(asset or "").strip()
        if not text_date and not text_asset:
            continue
        rows.append({
            "date": text_date,
            "asset": text_asset,
            "sensor": "Sentinel-1",
            "id": text_asset,
            "period": period,
        })
    return rows


def _smooth(image):
    return image.focal_mean(50, "circle", "meters")


def _resolve_threshold(ctx, override):
    if override is not None:
        return round(float(override), 4)
    lookup = coerce_lookup(getattr(ctx, "lookup", None))
    return lookup["backscatter_threshold"]


def _flood_mask(ee, before, after, geom, threshold):
    change = _smooth(after.mosaic()).subtract(_smooth(before.mosaic()))
    flooded = change.lt(threshold).clip(geom)
    seasonality = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("seasonality")
    permanent = seasonality.unmask(0).gte(10)
    flooded = flooded.where(permanent, 0).selfMask()
    neighbors = flooded.connectedPixelCount(1024, True)
    flooded = flooded.updateMask(neighbors.gte(8))
    slope = ee.Terrain.slope(ee.Image("USGS/SRTMGL1_003")).unmask(0)
    return flooded.updateMask(slope.lt(5)).selfMask()


def _compute(ee, geometry, before_day, after_day, window, threshold):
    geom = ee.Geometry(geometry)
    before_start, before_end = _window(before_day, window)
    after_start, after_end = _window(after_day, window)
    counts = ee.Dictionary({
        "ascending_before": _collection(ee, geom, before_start, before_end, "ASCENDING").size(),
        "ascending_after": _collection(ee, geom, after_start, after_end, "ASCENDING").size(),
        "descending_before": _collection(ee, geom, before_start, before_end, "DESCENDING").size(),
        "descending_after": _collection(ee, geom, after_start, after_end, "DESCENDING").size(),
    }).getInfo() or {}
    chosen = _choose_pass(counts)
    if chosen is None:
        raise ToolError(
            "No Sentinel-1 orbit has scenes in both the dry window "
            f"({before_start} to {before_end}) and the flood window "
            f"({after_start} to {after_end}). "
            "Ask for a wider window or different dates."
        )
    after_count, before_count, orbit = chosen
    before = _tag(ee, _collection(ee, geom, before_start, before_end, orbit))
    after = _tag(ee, _collection(ee, geom, after_start, after_end, orbit))
    flooded = _flood_mask(ee, before, after, geom, threshold)
    area = (
        ee.Image.pixelArea()
        .updateMask(flooded.mask())
        .reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=geom,
            scale=10,
            maxPixels=int(1e13),
            bestEffort=True,
            tileScale=4,
        )
        .get("area")
    )
    before_list = before.limit(40, "system:time_start")
    after_list = after.limit(40, "system:time_start")
    info = ee.Dictionary({
        "area_m2": area,
        "before_dates": before_list.aggregate_array("ocg_date"),
        "before_assets": before_list.aggregate_array("ocg_id"),
        "after_dates": after_list.aggregate_array("ocg_date"),
        "after_assets": after_list.aggregate_array("ocg_id"),
    }).getInfo() or {}
    scenes = _scene_rows(info.get("before_dates"), info.get("before_assets"), "before")
    scenes.extend(_scene_rows(info.get("after_dates"), info.get("after_assets"), "after"))
    raw_area = info.get("area_m2")
    area_km2 = 0.0 if raw_area is None else float(raw_area) / 1e6
    try:
        tile_url = map_url(flooded, {"min": 1, "max": 1, "palette": [_BLUE]})
    except Exception:
        tile_url = None
    return {
        "tile_url": tile_url,
        "area_km2": area_km2,
        "orbit": orbit,
        "before_count": before_count,
        "after_count": after_count,
        "before_start": before_start,
        "before_end": before_end,
        "after_start": after_start,
        "after_end": after_end,
        "scenes": scenes,
    }


def _area_text(area_km2):
    if area_km2 is None:
        return "Flooded area could not be reduced for this polygon."
    if area_km2 <= 0:
        return "No pixels passed the flood threshold."
    if area_km2 < 1:
        return f"Flooded area is {area_km2:.3f} square kilometers."
    return f"Flooded area is {area_km2:.2f} square kilometers."


def _metadata(match, args, prepared):
    scenes = prepared["scenes"]
    return {
        "product": "Flood",
        "sensor": "Sentinel-1",
        "date": f"{prepared['after_start']} to {prepared['after_end']}",
        "asset": _COLLECTION,
        "requested_date": args.after_date,
        "requested_before": args.before_date,
        "pixel_m": 10,
        "level": match.level,
        "composite": "mosaic",
        "polarization": _POLARIZATION,
        "orbit": prepared["orbit"],
        "backscatter_threshold": prepared["backscatter_threshold"],
        "difference_threshold": prepared["backscatter_threshold"],
        "window_start": prepared["after_start"],
        "window_end": prepared["after_end"],
        "before_window_start": prepared["before_start"],
        "before_window_end": prepared["before_end"],
        "scene_count": prepared["before_count"] + prepared["after_count"],
        "before_scene_count": prepared["before_count"],
        "after_scene_count": prepared["after_count"],
        "collections": [_COLLECTION],
        "scenes": scenes,
    }


def _run(args, ctx):
    pending = date_request("the flood", args.after_date)
    if pending is not None:
        return pending
    pending = date_request("the dry reference", args.before_date)
    if pending is not None:
        return pending

    after_day = parse_date(args.after_date)
    before_day = parse_date(args.before_date)
    window = _clamp_window(args.window_days)
    threshold = _resolve_threshold(ctx, args.difference_threshold)
    match, feature = load_match(args.code)

    def _call(ee):
        extra = _compute(
            ee,
            feature["geometry"],
            before_day,
            after_day,
            window,
            threshold,
        )
        extra["backscatter_threshold"] = threshold
        return extra

    try:
        prepared = run_with_ee(
            ctx.gee_refresh_token,
            ctx.gee_project,
            _call,
            ctx.gee_service_account,
        )
    except GeeError as exc:
        raise ToolError(str(exc)) from exc
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"Earth Engine request failed: {exc}") from exc

    area_km2 = prepared.get("area_km2")
    orbit = str(prepared.get("orbit") or "").lower()
    covered = (
        f"Dry reference: {prepared['before_count']} Sentinel-1 scene(s) "
        f"between {prepared['before_start']} and {prepared['before_end']}. "
        f"Flood: {prepared['after_count']} Sentinel-1 scene(s) "
        f"between {prepared['after_start']} and {prepared['after_end']}. "
        f"Orbit: {orbit}. Backscatter threshold: {threshold:g} dB. "
        f"Source: Sentinel-1 at 10 m for this {match.level}."
    )
    if prepared.get("tile_url") and area_km2 and area_km2 > 0:
        closing = " The flood layer is on the map."
    else:
        closing = " The boundary is on the map."
    text = f"{_area_text(area_km2)} Place: {match.display}. {covered}{closing}"
    layers = []
    if prepared.get("tile_url"):
        layers.append({
            "type": "tile",
            "url": prepared["tile_url"],
            "name": "Flood",
            "metadata": _metadata(match, args, prepared),
            "legend": {
                "min": "Flood",
                "max": "Flood",
                "colors": ["#" + _BLUE, "#" + _BLUE],
                "label": "Flood",
            },
        })
    layers.append(outline_layer(feature))
    return ToolResult(text=text, map_layers=layers)


register(
    ToolSpec(
        name="map_flood",
        description=(
            "Map Sentinel-1 flood extent for a boundary code and show it on the map. "
            "Uses the backscatter workflow at 10 m for every admin level: "
            "barangay, municipality, province, or region. "
            "Requires a flood date (after_date) and a dry reference date (before_date) "
            "the user supplied. Leave either date empty if the user has not given it. "
            "Do not call this until resolve_boundary has returned one chosen code. "
            "Do not guess a date, a code, an orbit, or a polarization. "
            "Leave difference_threshold unset unless the user names a number. "
            "The account backscatter threshold is used otherwise. "
            "Do not use compute_index or compute_composite for a flood request."
        ),
        args_model=FloodArgs,
        run=_run,
    )
)
