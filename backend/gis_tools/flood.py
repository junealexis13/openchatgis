"""Sentinel-1 flood extent for one boundary, at any admin level.

The sensor does not change with the boundary. Barangay, municipality,
province, and region all use Sentinel-1 GRD at 10 m, VH, descending.
Each period is mosaicked, smoothed, and compared as a ratio: after
divided by before. A pixel is flooded when that ratio is above the
threshold. Permanent water and slopes of 5 degrees or more are removed.
"""

import json
import math
from datetime import timedelta

from pydantic import BaseModel, Field, field_validator

from gee.credentials import GeeError, run_with_ee
from gis_tools.base import ToolError, ToolResult, ToolSpec
from gis_tools.boundaries import catalog
from gis_tools.imagery import load_match, map_url, outline_layer, parse_date
from gis_tools.lookup import coerce_lookup
from gis_tools.registry import register

_COLLECTION = "COPERNICUS/S1_GRD"
_POLARIZATION = "VH"
_PASS = "DESCENDING"
_BLUE = "0000FF"
_WATER = "JRC/GSW1_4/GlobalSurfaceWater"
_DEM = "WWF/HydroSHEDS/03VFDEM"
_SAR_VIS = {"min": -25, "max": 0, "gamma": 1.2}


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
            "Set only when the user names a flood ratio, or when the flood form includes one. "
            "Leave unset to use the account default, usually 1.15. "
            "Flood is where the after mosaic divided by the before mosaic is above this value."
        ),
    )
    confirmed: bool = Field(
        default=False,
        description=(
            "Leave false. The chat sets this after the user submits the one flood form. "
            "Do not set it. Setting it does not skip the form."
        ),
    )

    @field_validator("after_date", "before_date", mode="before")
    @classmethod
    def _blank_date(cls, value):
        if value is None:
            return ""
        return value

    @field_validator("window_days", mode="before")
    @classmethod
    def _window_days(cls, value):
        if value is None or value == "":
            return 12
        if isinstance(value, str):
            digits = []
            current = ""
            for char in value:
                if char.isdigit():
                    current += char
                elif current:
                    digits.append(current)
                    current = ""
            if current:
                digits.append(current)
            if not digits:
                return 12
            return int(digits[0])
        return value

    @field_validator("difference_threshold", mode="before")
    @classmethod
    def _threshold(cls, value):
        if value is None or value == "":
            return None
        if isinstance(value, str):
            value = value.replace("dB", "").replace("db", "").strip()
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError("difference_threshold must be a finite number")
        return number

    @field_validator("confirmed", mode="before")
    @classmethod
    def _confirmed(cls, value):
        if isinstance(value, str):
            return value.strip().casefold() in ("1", "true", "yes")
        return bool(value)


def _clamp_window(days):
    return min(max(int(days), 1), 30)


def _named_match(code):
    cleaned = (code or "").strip()
    if not cleaned:
        raise ToolError("code is required. Call resolve_boundary first.")
    match = catalog.get_by_code(cleaned)
    if match is None:
        raise ToolError(
            "Unknown boundary code. Call resolve_boundary again and use a code it returned."
        )
    return match


def _valid_date(value):
    text = (value or "").strip()
    if not text:
        return ""
    try:
        parse_date(text)
    except ToolError:
        return ""
    return text


def _parameter_form(match, after, before, window, threshold):
    """One form for every flood input, each with what it means."""
    shown = f"{threshold:g}"
    return {
        "type": "form",
        "label": f"Sentinel-1 flood for {match.display}",
        "intro": (
            "Sentinel-1 VH, descending. The after mosaic is divided by the before mosaic. "
            "Permanent water and slopes of 5 degrees or more are removed."
        ),
        "submit": "Map the flood",
        "reply": (
            "Flood date: {after_date}\n"
            "Dry reference date: {before_date}\n"
            "Search window: {window_days} days\n"
            "Difference threshold: {difference_threshold}"
        ),
        "fields": [
            {
                "name": "after_date",
                "label": "Flood date",
                "help": (
                    "The day water was on the ground. Sentinel-1 scenes around this day "
                    "are mosaicked into the flood image."
                ),
                "type": "date",
                "value": after,
                "required": True,
            },
            {
                "name": "before_date",
                "label": "Dry reference date",
                "help": (
                    "A day this place was dry. Scenes around this day are the baseline mosaic."
                ),
                "type": "date",
                "value": before,
                "required": True,
            },
            {
                "name": "window_days",
                "label": "Search window",
                "help": (
                    "Days before and after each date to search. Sentinel-1 does not image "
                    "a place every day, so the exact date often has no scene. "
                    "12 days is the usual span. Use 1 to 30."
                ),
                "type": "number",
                "value": str(window),
                "min": 1,
                "max": 30,
                "step": 1,
                "unit": "days",
                "required": True,
            },
            {
                "name": "difference_threshold",
                "label": "Difference threshold",
                "help": (
                    "After mosaic divided by the before mosaic. A pixel counts as flooded "
                    "when that ratio is above this number. 1.15 is the usual cutoff. "
                    "A higher number keeps only a stronger darkening. "
                    "The field starts at the account default unless a value was already given."
                ),
                "type": "number",
                "value": shown,
                "min": 1,
                "max": 5,
                "step": 0.01,
                "required": True,
            },
        ],
    }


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
            "ocg_id": image.get("system:index"),
        })

    return collection.map(mark)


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
    lookup = coerce_lookup(getattr(ctx, "lookup", None))
    if override is None:
        return lookup["backscatter_threshold"]
    checked = coerce_lookup({"backscatter_threshold": override})
    return checked["backscatter_threshold"]


_EE_GEOMETRY_LIMIT = 80_000
_OBJECT_AREA_M2 = 250_000_000
_TARGET_PIXELS = 5_000_000
_RETRYABLE = (
    "input stream",
    "chunkedencoding",
    "connection aborted",
    "connection reset",
    "broken pipe",
    "timed out",
    "timeout",
    "memory limit",
    "too many pixels",
    "computation timed out",
    "user memory",
)


def _retryable(exc):
    text = str(exc).lower()
    return any(part in text for part in _RETRYABLE)


def _public_ee_error(exc):
    text = str(exc).strip() or "Earth Engine request failed."
    lowered = text.lower()
    if "input stream" in lowered or "chunkedencoding" in lowered or "connection" in lowered:
        return (
            "Earth Engine closed the connection while mapping this flood "
            "(Error in input stream). The map was retried on a lighter request. "
            "Try a smaller place, a shorter search window, or different dates."
        )
    if "memory" in lowered or "timed out" in lowered or "timeout" in lowered:
        return (
            "Earth Engine ran out of time or memory on this flood map. "
            "Try a smaller place or a shorter search window."
        )
    if text.startswith("Earth Engine"):
        return text
    return f"Earth Engine request failed: {text}"


def _polygons_only(geom):
    from shapely.geometry import GeometryCollection, MultiPolygon
    from shapely.ops import unary_union

    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    if isinstance(geom, GeometryCollection):
        parts = [part for part in geom.geoms if part.geom_type in ("Polygon", "MultiPolygon")]
        if not parts:
            return geom
        if len(parts) == 1:
            return parts[0]
        merged = unary_union(parts)
        if isinstance(merged, (GeometryCollection,)):
            return MultiPolygon([part for part in parts if part.geom_type == "Polygon"])
        return merged
    return geom


def _cap_parts(geom, limit=120):
    from shapely.geometry import MultiPolygon

    if geom.geom_type == "Polygon":
        parts = [geom]
    elif geom.geom_type == "MultiPolygon":
        parts = list(geom.geoms)
    else:
        return geom
    parts = [part for part in parts if not part.is_empty and part.area > 0]
    if not parts:
        return geom
    if len(parts) > limit:
        parts.sort(key=lambda part: part.area, reverse=True)
        parts = parts[:limit]
    if len(parts) == 1:
        return parts[0]
    return MultiPolygon(parts)


def _engine_geojson(geometry):
    """2D GeoJSON small enough that Earth Engine accepts the request body."""
    from shapely import force_2d, set_precision
    from shapely.geometry import mapping, shape
    from shapely.validation import make_valid

    geom = _cap_parts(_polygons_only(make_valid(force_2d(shape(geometry)).buffer(0))))
    if geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
        raise ToolError("This boundary has no usable polygon for Earth Engine.")
    geom = _cap_parts(_polygons_only(make_valid(set_precision(geom, 1e-5))))
    if geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
        raise ToolError("This boundary has no usable polygon for Earth Engine.")
    tolerance = 0.0
    current = geom
    encoded = mapping(current)
    for _ in range(8):
        candidate = current if tolerance == 0 else current.simplify(tolerance, preserve_topology=True)
        if candidate.is_empty:
            candidate = current
        candidate = _polygons_only(make_valid(candidate))
        if candidate.is_empty:
            candidate = current
        encoded = mapping(candidate)
        packed = json.dumps(encoded, separators=(",", ":"))
        if len(packed) <= _EE_GEOMETRY_LIMIT or tolerance >= 0.05:
            return json.loads(packed)
        tolerance = 0.0005 if tolerance == 0 else min(tolerance * 2.5, 0.05)
        current = candidate
    return json.loads(json.dumps(encoded, separators=(",", ":")))


def _bbox_area_m2(geometry):
    from shapely.geometry import shape

    minx, miny, maxx, maxy = shape(geometry).bounds
    if not all(math.isfinite(value) for value in (minx, miny, maxx, maxy)):
        return 0.0
    mid_lat = (miny + maxy) / 2
    meters_x = abs(maxx - minx) * 111_320 * max(math.cos(math.radians(mid_lat)), 0.2)
    meters_y = abs(maxy - miny) * 110_540
    return meters_x * meters_y


def _effort(geometry):
    """Sample step, and whether a full object filter is cheap enough."""
    area = _bbox_area_m2(geometry)
    if area <= 0:
        return 10, "objects"
    scale = math.sqrt(area / _TARGET_PIXELS)
    scale = int(math.ceil(max(30, min(200, scale)) / 10.0) * 10)
    speckle = "objects" if area <= _OBJECT_AREA_M2 else "light"
    return scale, speckle


def _info(computed):
    try:
        return computed.getInfo()
    except Exception as exc:
        if not _retryable(exc):
            raise
        return computed.getInfo()


def _flood_mask(ee, before_mosaic, after_mosaic, threshold, speckle):
    # 50 m focal mean, then after / before. Water darkens VH, so the ratio rises.
    before_view = _smooth(before_mosaic)
    after_view = _smooth(after_mosaic)
    flooded = after_view.divide(before_view).gt(threshold)
    seasonality = ee.Image(_WATER).select("seasonality")
    permanent = seasonality.unmask(0).gte(10)
    flooded = flooded.where(permanent, 0).selfMask()
    if speckle == "objects":
        neighbors = flooded.connectedPixelCount(1024, True)
        flooded = flooded.updateMask(neighbors.gte(8))
    else:
        # Tile-local speckle removal. connectedPixelCount over a province or a
        # region is what makes Earth Engine drop the connection.
        flooded = flooded.focal_min(20, "circle", "meters").focal_max(20, "circle", "meters")
    slope = ee.Terrain.slope(ee.Image(_DEM))
    return flooded.updateMask(slope.lt(5)).selfMask(), before_view, after_view


def _tile(image, vis):
    try:
        return map_url(image, vis)
    except Exception:
        return None


def _flood_paint(ee, flooded):
    """Opaque blue where the mask is flooded, transparent everywhere else.

    A palette stretch of a 0/1 mask was coming back as an empty tile, so the
    after side of the swipe never showed the flood. These pixels are already
    blue; the map only has to draw 0..255.
    """
    return ee.Image.constant([0, 0, 255]).byte().updateMask(flooded.unmask(0))


def _assemble(ee, geom, before, after, threshold, scale, speckle):
    # Clip before the focal kernel so a province is not smoothed at full scene size.
    before_mosaic = before.mosaic().clip(geom)
    after_mosaic = after.mosaic().clip(geom)
    flooded, before_view, after_view = _flood_mask(
        ee, before_mosaic, after_mosaic, threshold, speckle
    )
    # One attempt here. A dropped connection is retried once, at a coarser step,
    # by the caller. Retrying this same graph first is what makes production hang.
    stats = ee.Image.pixelArea().updateMask(flooded.mask()).reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=geom,
        scale=scale,
        maxPixels=int(1e8),
        bestEffort=True,
        tileScale=8,
    ).getInfo() or {}
    raw_area = stats.get("area")
    area_km2 = 0.0 if raw_area is None else float(raw_area) / 1e6
    scenes = []
    try:
        before_list = before.limit(40, "system:time_start")
        after_list = after.limit(40, "system:time_start")
        listed = _info(ee.Dictionary({
            "before_dates": before_list.aggregate_array("ocg_date"),
            "before_assets": before_list.aggregate_array("ocg_id"),
            "after_dates": after_list.aggregate_array("ocg_date"),
            "after_assets": after_list.aggregate_array("ocg_id"),
        })) or {}
        scenes = _scene_rows(listed.get("before_dates"), listed.get("before_assets"), "before")
        scenes.extend(_scene_rows(listed.get("after_dates"), listed.get("after_assets"), "after"))
    except Exception:
        scenes = []
    # min equal to max on a one-color palette leaves these tiles blank.
    overlay = _tile(
        _flood_paint(ee, flooded),
        {"min": 0, "max": 255, "format": "png"},
    )
    return {
        "tile_url": overlay,
        "before_url": _tile(before_view, _SAR_VIS),
        "after_url": _tile(after_view, _SAR_VIS),
        "area_km2": area_km2,
        "scenes": scenes,
        "scale": scale,
    }


def _compute(ee, geometry, before_day, after_day, window, threshold):
    payload = _engine_geojson(geometry)
    # geodesic=False keeps the boundary and the Sentinel-1 footprint in one
    # planar intersection. A geodesic polygon is a common cause of a rejected
    # Earth Engine request on detailed coasts.
    geom = ee.Geometry(payload, geodesic=False)
    before_start, before_end = _window(before_day, window)
    after_start, after_end = _window(after_day, window)
    before_col = _collection(ee, geom, before_start, before_end, _PASS)
    after_col = _collection(ee, geom, after_start, after_end, _PASS)
    counts = _info(ee.Dictionary({
        "before": before_col.size(),
        "after": after_col.size(),
    })) or {}
    before_count = int(counts.get("before") or 0)
    after_count = int(counts.get("after") or 0)
    if before_count < 1 or after_count < 1:
        raise ToolError(
            "No descending Sentinel-1 scenes in both the dry window "
            f"({before_start} to {before_end}) and the flood window "
            f"({after_start} to {after_end}). "
            "Ask for a wider window or different dates."
        )
    before = _tag(ee, before_col)
    after = _tag(ee, after_col)
    scale, speckle = _effort(payload)
    try:
        prepared = _assemble(ee, geom, before, after, threshold, scale, speckle)
    except ToolError:
        raise
    except Exception as exc:
        if not _retryable(exc):
            raise
        coarse = min(200, max(scale * 4, 40))
        prepared = _assemble(ee, geom, before, after, threshold, coarse, "light")
    prepared.update({
        "orbit": _PASS,
        "before_count": before_count,
        "after_count": after_count,
        "before_start": before_start,
        "before_end": before_end,
        "after_start": after_start,
        "after_end": after_end,
    })
    return prepared


def _area_text(area_km2):
    if area_km2 is None:
        return "Flooded area could not be reduced for this polygon."
    if area_km2 <= 0:
        return "No pixels passed the flood threshold."
    hectares = area_km2 * 100
    if hectares >= 100:
        return f"Flooded area is {hectares:.0f} hectares ({area_km2:.2f} square kilometers)."
    if hectares >= 10:
        return f"Flooded area is {hectares:.0f} hectares."
    return f"Flooded area is {hectares:.1f} hectares."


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
        "area_sample_m": int(prepared.get("scale") or 10),
        "level": match.level,
        "composite": "mosaic",
        "polarization": _POLARIZATION,
        "orbit": prepared["orbit"],
        "difference_threshold": prepared["difference_threshold"],
        "smoothing_m": 50,
        "permanent_water": "JRC seasonality >= 10 months removed",
        "slope": "HydroSHEDS slope below 5 degrees kept",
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
    after = _valid_date(args.after_date)
    before = _valid_date(args.before_date)
    # The chat forces confirmed only after the one form is submitted.
    # Dates alone do not start Earth Engine, so a flood request asks once, then computes.
    if not args.confirmed or not after or not before:
        match = _named_match(args.code)
        threshold = _resolve_threshold(ctx, args.difference_threshold)
        return ToolResult(
            text=(
                "One form is on screen for every Sentinel-1 flood parameter: "
                "flood date (after_date), dry reference date (before_date), "
                "search window (window_days), and difference threshold (difference_threshold). "
                "Stop and wait. Do not call map_flood again and do not ask for these one at a time. "
                "When the user submits the form, pass all four values in a single map_flood call."
            ),
            prompt=_parameter_form(
                match,
                after,
                before,
                _clamp_window(args.window_days),
                threshold,
            ),
        )

    after_day = parse_date(after)
    before_day = parse_date(before)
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
        extra["difference_threshold"] = threshold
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
        raise ToolError(_public_ee_error(exc)) from exc

    area_km2 = prepared.get("area_km2")
    scale = int(prepared.get("scale") or 30)
    sampled = f" Flooded area was sampled at {scale} m."
    covered = (
        f"Dry reference: {prepared['before_count']} Sentinel-1 scene(s) "
        f"between {prepared['before_start']} and {prepared['before_end']}. "
        f"Flood: {prepared['after_count']} Sentinel-1 scene(s) "
        f"between {prepared['after_start']} and {prepared['after_end']}. "
        f"Descending VH. Difference threshold: {threshold:g}. "
        f"Permanent water and slopes of 5 degrees or more were removed. "
        f"Source: Sentinel-1 at 10 m for this {match.level}.{sampled}"
    )
    compared = prepared.get("before_url") and prepared.get("after_url")
    if compared:
        closing = (
            " Drag the divider on the map to compare before and after. "
            "Flooded pixels are drawn on the after side."
        )
    elif prepared.get("tile_url") and area_km2 and area_km2 > 0:
        closing = " The flood layer is on the map."
    else:
        closing = " The boundary is on the map."
    text = f"{_area_text(area_km2)} Place: {match.display}. {covered}{closing}"
    meta = _metadata(match, args, prepared)
    legend = {
        "label": "Flood",
        "swatches": [{"color": "#" + _BLUE, "name": "Flooded"}],
    }
    layers = []
    if compared:
        layers.append({
            "type": "compare",
            "before_url": prepared["before_url"],
            "after_url": prepared["after_url"],
            "overlay_url": prepared.get("tile_url") or "",
            "name": "Sentinel-1 flood",
            "metadata": meta,
            "legend": legend,
        })
    elif prepared.get("tile_url"):
        layers.append({
            "type": "tile",
            "url": prepared["tile_url"],
            "name": "Flood",
            "metadata": meta,
            "legend": legend,
        })
    layers.append(outline_layer(feature))
    return ToolResult(text=text, map_layers=layers)


register(
    ToolSpec(
        name="map_flood",
        description=(
            "Map Sentinel-1 flood extent for a boundary code and show it on the map. "
            "Uses descending VH at 10 m for every admin level: "
            "barangay, municipality, province, or region. "
            "The after mosaic is divided by the before mosaic. "
            "Permanent water and slopes of 5 degrees or more are removed. "
            "On the first call this shows one form for every parameter at once: "
            "flood date, dry reference date, search window, and difference threshold. "
            "Pass a date only when the user already named it, so the form can show it. "
            "Leave window_days and difference_threshold unset unless the user already named them. "
            "Stop when the form is showing. Do not ask for the parameters one at a time, "
            "and do not call this again until the user submits the form. "
            "The submitted message lists Flood date, Dry reference date, Search window, "
            "and Difference threshold. Pass all four together in that next call. "
            "Do not call this until resolve_boundary has returned one chosen code. "
            "Do not guess a date, a code, an orbit, or a polarization. "
            "Do not use compute_index or compute_composite for a flood request."
        ),
        args_model=FloodArgs,
        run=_run,
    )
)
