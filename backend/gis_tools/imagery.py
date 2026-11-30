"""Shared Earth Engine surface reflectance for indices and composites.

Barangay uses Sentinel-2 at 10 m. Municipality uses Landsat 8/9 at 30 m.
Province and region use MODIS at 500 m. Every sensor is renamed to
blue, green, red, nir, swir1, swir2 in reflectance units from 0 to 1.
The date stays required so the model has to ask instead of picking one.
"""

from datetime import datetime, timedelta

from gee.credentials import GeeError, run_with_ee
from gis_tools.base import ToolError, ToolResult
from gis_tools.boundaries import catalog

BANDS = ["blue", "green", "red", "nir", "swir1", "swir2"]

_SENTINEL2 = {
    "id": "sentinel2",
    "label": "Sentinel-2",
    "pixel_m": 10,
    "scale": 10,
    "scene_noun": "Sentinel-2 scene(s)",
    "uses_scene_cloud": True,
}
_LANDSAT = {
    "id": "landsat",
    "label": "Landsat 8/9",
    "pixel_m": 30,
    "scale": 30,
    "scene_noun": "Landsat 8/9 scene(s)",
    "uses_scene_cloud": True,
}
_MODIS = {
    "id": "modis",
    "label": "MODIS",
    "pixel_m": 500,
    "scale": 500,
    "scene_noun": "MODIS 8-day composite(s)",
    "uses_scene_cloud": False,
}
_BY_LEVEL = {
    "barangay": _SENTINEL2,
    "municipality": _LANDSAT,
    "province": _MODIS,
    "region": _MODIS,
}


def sensor_for(level):
    found = _BY_LEVEL.get(level)
    if found is None:
        raise ToolError(
            f"No imagery sensor for level '{level}'. "
            "Expected barangay, municipality, province, or region."
        )
    chosen = dict(found)
    chosen["level"] = level
    return chosen


def parse_date(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise ToolError("date must be YYYY-MM-DD. Ask the user for a date. Do not guess.") from exc


def date_request(product, value):
    """A date picker for the chat when the user has not given a usable date."""
    text = (value or "").strip()
    prompt = {"type": "date", "label": f"Which date should be used for {product}?"}
    if not text:
        return ToolResult(
            text=(
                f"A date is required for {product}. A date picker is on screen. "
                "Stop and wait for the user. Do not guess a date."
            ),
            prompt=prompt,
        )
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return ToolResult(
            text=(
                "date must be YYYY-MM-DD. A date picker is on screen. "
                "Stop and wait for the user. Do not guess."
            ),
            prompt=prompt,
        )
    return None


def clamp_window(days):
    return min(max(int(days), 1), 60)


def clamp_cloud(cloud):
    return min(max(int(cloud), 0), 100)


def load_match(code):
    cleaned = (code or "").strip()
    if not cleaned:
        raise ToolError("code is required. Call resolve_boundary first.")
    match = catalog.get_by_code(cleaned)
    if match is None:
        raise ToolError(
            "Unknown boundary code. Call resolve_boundary again and use a code it returned."
        )
    feature = catalog.geojson_for(match)
    if not feature:
        raise ToolError(f"No geometry stored for {match.display}.")
    return match, feature


def outline_layer(feature):
    return {
        "type": "geojson",
        "geojson": feature,
        "fit": True,
        "style": {"color": "#222222", "weight": 2, "fill": False},
    }


def coverage_text(sensor, count, start, end, cloud):
    text = f"{count} {sensor['scene_noun']} between {start} and {end}"
    if sensor["uses_scene_cloud"]:
        text += f" with cloud cover at or below {cloud}%"
    text += (
        f". Source: {sensor['label']} at {sensor['pixel_m']} m "
        f"for this {sensor['level']}."
    )
    if sensor["id"] == "modis":
        text += " Cloudy and shadowed pixels were masked with the MODIS state flags."
    elif sensor["id"] == "landsat":
        text += " Cloud, cirrus, and shadow pixels were masked with QA_PIXEL."
    else:
        text += " Cloud, cirrus, and shadow pixels were masked with the scene class layer."
    return text


def map_url(image, vis=None):
    map_id = image.getMapId(vis or {})
    return map_id["tile_fetcher"].url_format


def mean_of(ee, image, geom, scale, band):
    stats = image.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=geom,
        scale=scale,
        maxPixels=int(1e13),
        bestEffort=True,
    ).getInfo() or {}
    return stats.get(band)


def run_for(ctx, *, code, date, window_days, max_cloud, compute):
    day = parse_date(date)
    match, feature = load_match(code)
    window = clamp_window(window_days)
    cloud = clamp_cloud(max_cloud)

    def _call(ee):
        prepared = _median(ee, feature["geometry"], day, window, cloud, match.level)
        extra = compute(ee, prepared)
        if not isinstance(extra, dict):
            extra = {}
        extra["prepared"] = {
            "count": prepared["count"],
            "start": prepared["start"],
            "end": prepared["end"],
            "sensor": prepared["sensor"],
            "cloud": cloud,
        }
        return extra

    try:
        extra = run_with_ee(ctx.gee_refresh_token, ctx.gee_project, _call)
    except GeeError as exc:
        raise ToolError(str(exc)) from exc
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"Earth Engine request failed: {exc}") from exc
    return match, feature, extra


def _median(ee, geometry, day, window, cloud, level):
    sensor = sensor_for(level)
    geom = ee.Geometry(geometry)
    start = (day - timedelta(days=window)).isoformat()
    end = (day + timedelta(days=window + 1)).isoformat()
    if sensor["id"] == "sentinel2":
        collection = _sentinel2(ee, geom, start, end, cloud)
    elif sensor["id"] == "landsat":
        collection = _landsat(ee, geom, start, end, cloud)
    else:
        collection = _modis(ee, geom, start, end)
    count = int(collection.size().getInfo() or 0)
    if count == 0:
        raise ToolError(_empty_message(sensor, start, end, cloud))
    return {
        "image": collection.median().clip(geom),
        "geom": geom,
        "count": count,
        "start": start,
        "end": end,
        "sensor": sensor,
    }


def _empty_message(sensor, start, end, cloud):
    if sensor["id"] == "sentinel2":
        return (
            f"No Sentinel-2 scenes between {start} and {end} "
            f"with cloud cover at or below {cloud}%. "
            "Sentinel-2 surface reflectance starts in 2017. Ask for a different date."
        )
    if sensor["id"] == "landsat":
        return (
            f"No Landsat 8/9 scenes between {start} and {end} "
            f"with cloud cover at or below {cloud}%. "
            "Landsat 8 starts in 2013. Ask for a different date."
        )
    return (
        f"No MODIS 8-day composites between {start} and {end}. "
        "MODIS surface reflectance starts in 2000. Ask for a different date."
    )


def _valid_reflectance(ee, image):
    valid = image.gte(0).And(image.lte(1.5)).reduce(ee.Reducer.min())
    return image.updateMask(valid)


def _sentinel2(ee, geom, start, end, cloud):
    def prep(image):
        scl = image.select("SCL")
        bad = (
            scl.eq(0).Or(scl.eq(1)).Or(scl.eq(3))
            .Or(scl.eq(8)).Or(scl.eq(9)).Or(scl.eq(10))
        )
        scaled = (
            image.select(["B2", "B3", "B4", "B8", "B11", "B12"])
            .multiply(0.0001)
            .rename(BANDS)
        )
        return _valid_reflectance(ee, scaled.updateMask(bad.Not()))

    return (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(geom)
        .filterDate(start, end)
        .filter(ee.Filter.lte("CLOUDY_PIXEL_PERCENTAGE", cloud))
        .map(prep)
    )


def _landsat(ee, geom, start, end, cloud):
    def prep(image):
        qa = image.select("QA_PIXEL")
        bad = (
            qa.bitwiseAnd(1 << 1).neq(0)
            .Or(qa.bitwiseAnd(1 << 2).neq(0))
            .Or(qa.bitwiseAnd(1 << 3).neq(0))
            .Or(qa.bitwiseAnd(1 << 4).neq(0))
        )
        scaled = (
            image.select(["SR_B2", "SR_B3", "SR_B4", "SR_B5", "SR_B6", "SR_B7"])
            .multiply(0.0000275)
            .add(-0.2)
            .rename(BANDS)
        )
        return _valid_reflectance(ee, scaled.updateMask(bad.Not()))

    landsat8 = ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
    landsat9 = ee.ImageCollection("LANDSAT/LC09/C02/T1_L2")
    return (
        landsat8.merge(landsat9)
        .filterBounds(geom)
        .filterDate(start, end)
        .filter(ee.Filter.lte("CLOUD_COVER", cloud))
        .map(prep)
    )


def _modis(ee, geom, start, end):
    def prep(image):
        qa = image.select("StateQA")
        cloud_state = qa.bitwiseAnd(3)
        shadow = qa.rightShift(2).bitwiseAnd(1)
        cirrus = qa.rightShift(8).bitwiseAnd(3)
        bad = cloud_state.eq(1).Or(cloud_state.eq(3)).Or(shadow.neq(0)).Or(cirrus.eq(3))
        scaled = (
            image.select([
                "sur_refl_b03",
                "sur_refl_b04",
                "sur_refl_b01",
                "sur_refl_b02",
                "sur_refl_b06",
                "sur_refl_b07",
            ])
            .multiply(0.0001)
            .rename(BANDS)
        )
        return _valid_reflectance(ee, scaled.updateMask(bad.Not()))

    terra = ee.ImageCollection("MODIS/061/MOD09A1")
    aqua = ee.ImageCollection("MODIS/061/MYD09A1")
    return terra.merge(aqua).filterBounds(geom).filterDate(start, end).map(prep)
