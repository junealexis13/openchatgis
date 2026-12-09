"""Shared Earth Engine surface reflectance for indices and composites.

The account picks the satellite for each administrative level. Every sensor
is renamed to blue, green, red, nir, swir1, swir2 in reflectance units
from 0 to 1. The date stays required so the model has to ask instead of
picking one.
"""

from datetime import datetime, timedelta

from gee.credentials import GeeError, run_with_ee
from gis_tools.base import ToolError, ToolResult
from gis_tools.boundaries import catalog
from gis_tools.lookup import allowed_sentence, coerce_lookup, resolve_sensor_id
from gis_tools.sensors import LEVELS, SENSOR_BY_ID

BANDS = ["blue", "green", "red", "nir", "swir1", "swir2"]


def sensor_for(level, sensor_id, *, mask_clouds=True):
    if level not in LEVELS:
        raise ToolError(
            f"No imagery sensor for level '{level}'. "
            "Expected barangay, municipality, province, or region."
        )
    found = SENSOR_BY_ID.get(sensor_id)
    if found is None or level not in found["levels"]:
        label = found["label"] if found else sensor_id
        raise ToolError(f"{label} is not used for a {level}. {allowed_sentence(level)}")
    chosen = dict(found)
    chosen["level"] = level
    chosen["mask_clouds"] = bool(mask_clouds)
    chosen["collections"] = list(found["collections"])
    chosen["bands"] = list(found.get("bands") or [])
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
                f"A date is required for {product}. A date picker is in the inputs panel. "
                "Stop and wait for the user. Do not guess a date."
            ),
            prompt=prompt,
        )
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return ToolResult(
            text=(
                "date must be YYYY-MM-DD. A date picker is in the inputs panel. "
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
        "style": {"color": "#eceae4", "weight": 2, "fill": False},
    }


def coverage_text(sensor, count, start, end, cloud):
    text = f"{count} {sensor['scene_noun']} between {start} and {end}"
    if sensor["uses_scene_cloud"]:
        text += f" with cloud cover at or below {cloud}%"
    text += (
        f". Source: {sensor['label']} at {sensor['pixel_m']} m "
        f"for this {sensor['level']}."
    )
    if sensor.get("mask_clouds", True):
        text += " " + sensor["mask_note"]
    else:
        text += " Cloudy and shadowed pixels were left in the composite."
    return text


def image_metadata(prepared, *, product, requested_date):
    """Summary shown on the map, plus one record per scene for the popup."""
    sensor = prepared["sensor"]
    scenes = list(prepared.get("scenes") or [])
    sensors = []
    for scene in scenes:
        name = scene.get("sensor") or ""
        if name and name not in sensors:
            sensors.append(name)
    dates = [scene["date"] for scene in scenes if scene.get("date")]
    if len(scenes) == 1:
        shown_date = scenes[0].get("date") or requested_date
        shown_asset = scenes[0].get("asset") or ""
        shown_sensor = scenes[0].get("sensor") or sensor["label"]
    else:
        shown_date = dates[0] if dates and dates[0] == dates[-1] else (
            f"{dates[0]} to {dates[-1]}" if dates else requested_date
        )
        shown_asset = " + ".join(sensor.get("collections") or [])
        shown_sensor = sensors[0] if len(sensors) == 1 else sensor["label"]
    metadata = {
        "product": product,
        "sensor": shown_sensor,
        "date": shown_date,
        "asset": shown_asset,
        "requested_date": requested_date,
        "pixel_m": sensor["pixel_m"],
        "level": sensor["level"],
        "composite": "median",
        "window_start": prepared["start"],
        "window_end": prepared["end"],
        "scene_count": prepared["count"],
        "collections": list(sensor.get("collections") or []),
        "scenes": scenes,
        "source": sensor["label"],
        "cloud_mask": bool(sensor.get("mask_clouds", True)),
    }
    if sensor.get("uses_scene_cloud"):
        metadata["max_cloud"] = prepared["cloud"]
    if prepared["count"] > len(scenes):
        metadata["scenes_listed"] = len(scenes)
    return metadata


def map_url(image, vis=None):
    map_id = image.getMapId(vis or {})
    return map_id["tile_fetcher"].url_format


def mean_of(ee, image, geom, scale, band, crs=None):
    # crs is set for MODIS. geom is already in that projection; asking
    # reduceRegion to build it from EPSG:4326 hits the same intersection error.
    kwargs = {}
    if crs is not None:
        kwargs["crs"] = crs
    stats = image.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=geom,
        scale=scale,
        maxPixels=int(1e13),
        bestEffort=True,
        **kwargs,
    ).getInfo() or {}
    return stats.get(band)


def run_for(ctx, *, code, date, window_days, max_cloud, sensor, product, compute):
    lookup = coerce_lookup(getattr(ctx, "lookup", None))
    day = parse_date(date)
    match, feature = load_match(code)
    window = clamp_window(window_days)
    cloud = lookup["cloud_cover"] if max_cloud is None else clamp_cloud(max_cloud)
    chosen = sensor_for(
        match.level,
        resolve_sensor_id(lookup, match.level, product, sensor),
        mask_clouds=lookup["mask_clouds"],
    )

    def _call(ee):
        prepared = _median(ee, feature["geometry"], day, window, cloud, chosen)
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
        extra = run_with_ee(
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
    return match, feature, extra


def _median(ee, geometry, day, window, cloud, sensor):
    geom = ee.Geometry(geometry)
    start = (day - timedelta(days=window)).isoformat()
    end = (day + timedelta(days=window + 1)).isoformat()
    crs = None
    clip_geom = geom
    kind = sensor["optical"]
    if kind == "sentinel2":
        collection = _sentinel2(ee, geom, start, end, cloud, sensor)
    elif kind == "landsat":
        collection = _landsat(ee, geom, start, end, cloud, sensor)
    elif kind == "modis":
        crs, clip_geom = _modis_region(ee, geom)
        collection = _modis(ee, clip_geom, start, end, sensor)
    else:
        raise ToolError(f"No imagery loader for {sensor['label']}.")
    count = int(collection.size().getInfo() or 0)
    if count == 0:
        raise ToolError(_empty_message(sensor, start, end, cloud))
    try:
        scenes = _scene_rows(ee, collection)
    except Exception:
        scenes = []
    image = collection.median()
    if crs is not None:
        image = image.setDefaultProjection(crs)
    return {
        "image": image.clip(clip_geom),
        "geom": clip_geom,
        "crs": crs,
        "count": count,
        "start": start,
        "end": end,
        "sensor": sensor,
        "scenes": scenes,
    }


def _scene_rows(ee, collection):
    def to_feature(image):
        image = ee.Image(image)
        return ee.Feature(None, {
            "date": image.get("ocg_date"),
            "asset": image.get("ocg_asset"),
            "sensor": image.get("ocg_sensor"),
            "id": image.get("ocg_id"),
            "cloud": image.get("ocg_cloud"),
        })

    listed = collection.sort("system:time_start").limit(40).toList(40).map(to_feature)
    payload = ee.FeatureCollection(listed).getInfo() or {}
    rows = []
    for feature in payload.get("features") or []:
        props = feature.get("properties") or {}
        date = _text(props.get("date"))
        asset = _text(props.get("asset"))
        sensor = _pretty_sensor(_text(props.get("sensor")))
        image_id = _text(props.get("id"))
        if not date and not asset and not sensor:
            continue
        row = {
            "date": date,
            "asset": asset or image_id,
            "sensor": sensor,
        }
        if image_id:
            row["id"] = image_id
        cloud = _cloud(props.get("cloud"))
        if cloud is not None:
            row["cloud_percent"] = cloud
        rows.append(row)
    return rows


def _text(value):
    if value is None:
        return ""
    return str(value).strip()


def _cloud(value):
    if value is None or value == "":
        return None
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _pretty_sensor(value):
    key = value.upper().replace(" ", "_")
    return {
        "SENTINEL-2A": "Sentinel-2A",
        "SENTINEL-2B": "Sentinel-2B",
        "SENTINEL-2C": "Sentinel-2C",
        "LANDSAT_5": "Landsat 5",
        "LANDSAT_7": "Landsat 7",
        "LANDSAT_8": "Landsat 8",
        "LANDSAT_9": "Landsat 9",
        "MODIS_TERRA": "MODIS Terra",
        "MODIS_AQUA": "MODIS Aqua",
    }.get(key, value)


def _empty_message(sensor, start, end, cloud):
    if sensor["uses_scene_cloud"]:
        lead = (
            f"No {sensor['label']} scenes between {start} and {end} "
            f"with cloud cover at or below {cloud}%. "
        )
    else:
        noun = sensor["scene_noun"].replace("(s)", "s")
        lead = f"No {noun} between {start} and {end}. "
    return lead + sensor["empty"]


def _valid_reflectance(ee, image):
    valid = image.gte(0).And(image.lte(1.5)).reduce(ee.Reducer.min())
    return image.updateMask(valid)


def _sentinel2(ee, geom, start, end, cloud, sensor):
    mask_clouds = sensor["mask_clouds"]

    def prep(image):
        scaled = image.select(sensor["bands"]).multiply(0.0001).rename(BANDS)
        if mask_clouds:
            scl = image.select("SCL")
            bad = (
                scl.eq(0).Or(scl.eq(1)).Or(scl.eq(3))
                .Or(scl.eq(8)).Or(scl.eq(9)).Or(scl.eq(10))
            )
            scaled = scaled.updateMask(bad.Not())
        return _valid_reflectance(ee, scaled).set({
            "ocg_date": ee.Date(image.get("system:time_start")).format("YYYY-MM-dd"),
            "ocg_asset": image.get("PRODUCT_ID"),
            "ocg_sensor": image.get("SPACECRAFT_NAME"),
            "ocg_id": image.id(),
            "ocg_cloud": image.get("CLOUDY_PIXEL_PERCENTAGE"),
        })

    return (
        ee.ImageCollection(sensor["collections"][0])
        .filterBounds(geom)
        .filterDate(start, end)
        .filter(ee.Filter.lte("CLOUDY_PIXEL_PERCENTAGE", cloud))
        .map(prep)
    )


def _landsat(ee, geom, start, end, cloud, sensor):
    mask_clouds = sensor["mask_clouds"]

    def prep(image):
        scaled = (
            image.select(sensor["bands"])
            .multiply(0.0000275)
            .add(-0.2)
            .rename(BANDS)
        )
        if mask_clouds:
            qa = image.select("QA_PIXEL")
            bad = (
                qa.bitwiseAnd(1 << 1).neq(0)
                .Or(qa.bitwiseAnd(1 << 2).neq(0))
                .Or(qa.bitwiseAnd(1 << 3).neq(0))
                .Or(qa.bitwiseAnd(1 << 4).neq(0))
            )
            scaled = scaled.updateMask(bad.Not())
        return _valid_reflectance(ee, scaled).set({
            "ocg_date": image.get("DATE_ACQUIRED"),
            "ocg_asset": image.get("LANDSAT_PRODUCT_ID"),
            "ocg_sensor": image.get("SPACECRAFT_ID"),
            "ocg_id": image.id(),
            "ocg_cloud": image.get("CLOUD_COVER"),
        })

    merged = None
    for collection_id in sensor["collections"]:
        part = ee.ImageCollection(collection_id)
        merged = part if merged is None else merged.merge(part)
    return (
        merged.filterBounds(geom)
        .filterDate(start, end)
        .filter(ee.Filter.lte("CLOUD_COVER", cloud))
        .map(prep)
    )


def _modis_region(ee, geom):
    """Polygon and CRS for a MODIS query.

    MOD09A1 and MYD09A1 footprints use SR-ORG:6974, the MODIS sinusoidal grid.
    filterBounds and reduceRegion then call Collection.reduceColumns, which
    tries to intersect that footprint with a geodesic EPSG:4326 polygon and
    raises "Unable to compute intersection of geometries". A planar copy,
    transformed into the image projection, keeps the intersection in one CRS.
    """
    projection = (
        ee.ImageCollection("MODIS/061/MOD09A1")
        .first()
        .select("sur_refl_b01")
        .projection()
    )
    region = ee.Geometry(geom, geodesic=False).transform(projection, 500)
    return projection, region


def _modis(ee, geom, start, end, sensor):
    mask_clouds = sensor["mask_clouds"]

    def prep(image, sensor_name):
        scaled = image.select(sensor["bands"]).multiply(0.0001).rename(BANDS)
        if mask_clouds:
            qa = image.select("StateQA")
            cloud_state = qa.bitwiseAnd(3)
            shadow = qa.rightShift(2).bitwiseAnd(1)
            cirrus = qa.rightShift(8).bitwiseAnd(3)
            bad = cloud_state.eq(1).Or(cloud_state.eq(3)).Or(shadow.neq(0)).Or(cirrus.eq(3))
            scaled = scaled.updateMask(bad.Not())
        stamped = _valid_reflectance(ee, scaled)
        return stamped.set({
            "ocg_date": ee.Date(image.get("system:time_start")).format("YYYY-MM-dd"),
            "ocg_asset": image.id(),
            "ocg_sensor": sensor_name,
            "ocg_id": image.id(),
        })

    def terra(image):
        return prep(image, "MODIS Terra")

    def aqua(image):
        return prep(image, "MODIS Aqua")

    def load(collection_id, wrap):
        return (
            ee.ImageCollection(collection_id)
            .filterDate(start, end)
            .filterBounds(geom)
            .map(wrap)
        )

    terra_id, aqua_id = sensor["collections"]
    return load(terra_id, terra).merge(load(aqua_id, aqua))
