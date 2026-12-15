"""Shared Earth Engine surface reflectance for indices and composites.

The account picks the satellite for each administrative level. Every sensor
is renamed to blue, green, red, nir, swir1, swir2 in reflectance units
from 0 to 1. The user gives a date range, then picks one scene from the
list, so the model never chooses the date or the image.
"""

import math
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse, urlunparse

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


MAX_RANGE_DAYS = 366
MAX_SCENES = 40


def _valid_day(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def range_request(product, start, end):
    """A start and end date form, unless the user already gave a usable range."""
    first = _valid_day(start)
    last = _valid_day(end)
    problem = ""
    if first and last:
        if last < first:
            problem = "The end date is before the start date. "
        elif (last - first).days > MAX_RANGE_DAYS:
            problem = f"The date range is longer than {MAX_RANGE_DAYS} days. "
        else:
            return None
    elif (start or "").strip() or (end or "").strip():
        problem = "Both dates must be YYYY-MM-DD. "
    prompt = {
        "type": "form",
        "label": f"Date range for {product}",
        "intro": (
            "Scenes taken between these dates are listed next, "
            "so you can pick the one image to use."
        ),
        "submit": "List the scenes",
        "reply": f"Product: {product}\nStart date: {{start_date}}\nEnd date: {{end_date}}",
        "fields": [
            {
                "name": "start_date",
                "label": "Start date",
                "type": "date",
                "value": first.isoformat() if first else "",
                "required": True,
            },
            {
                "name": "end_date",
                "label": "End date",
                "type": "date",
                "value": last.isoformat() if last else "",
                "required": True,
            },
        ],
    }
    return ToolResult(
        text=(
            problem
            + f"A start and end date are required for {product}. The date range form is in "
            "the inputs panel. Stop and wait for the user. Do not guess dates."
        ),
        prompt=prompt,
    )


def scene_request(product, match, sensor, listing):
    """The scene list for the user to pick one image from."""
    start = listing["start"]
    end = listing["end"]
    rows = listing["scenes"]
    intro = f"{sensor['label']} scenes from {start} to {end}"
    if sensor["uses_scene_cloud"]:
        intro += f" with cloud cover at or below {listing['cloud']}%"
    intro += "."
    if listing["count"] > len(rows):
        intro += f" Showing the {len(rows)} newest of {listing['count']}."
    options = []
    lines = []
    for row in rows:
        options.append({
            "value": row["id"],
            "label": row.get("asset") or row["id"],
            "name": row.get("asset") or row["id"],
            "date": row.get("date") or "",
            "sensor": row.get("sensor") or "",
            "cloud": row.get("cloud_percent"),
        })
        cloud = row.get("cloud_percent")
        cloud_text = f"{cloud}% cloud" if cloud is not None else "cloud n/a"
        lines.append(f"{row['id']} ({row.get('date') or '?'}, {cloud_text})")
    prompt = {
        "type": "scenes",
        "label": f"Pick one image for {product} in {match.display}",
        "intro": intro,
        "submit": "Use this image",
        "reply": (
            f"Product: {product}\nPlace: {match.display}\n"
            f"Start date: {start}\nEnd date: {end}\nSelected scene: {{scene}}"
        ),
        "options": options,
    }
    return ToolResult(
        text=(
            f"{len(rows)} scene(s) are listed in the inputs panel for {product}. "
            "Stop and wait for the user to pick one. Do not pick a scene yourself. "
            "When they do, call the same tool again with the same start_date and end_date "
            "and scene_id set to the exact ID they selected. Scenes: "
            + "; ".join(lines)
        ),
        prompt=prompt,
    )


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


def coverage_text(sensor, scene):
    name = scene.get("asset") or scene.get("id") or "the selected scene"
    text = f"Scene {name}"
    if scene.get("date"):
        text += f" from {scene['date']}"
    cloud = scene.get("cloud_percent")
    if cloud is not None:
        text += f", {cloud}% cloud cover"
    text += (
        f". Source: {sensor['label']} at {sensor['pixel_m']} m "
        f"for this {sensor['level']}."
    )
    if sensor.get("mask_clouds", True):
        text += " " + sensor["mask_note"]
    else:
        text += " Cloudy and shadowed pixels were left in the image."
    return text


def image_metadata(prepared, *, product):
    """Summary shown on the map, plus the picked scene for the popup."""
    sensor = prepared["sensor"]
    scene = prepared.get("scene") or {}
    metadata = {
        "product": product,
        "sensor": scene.get("sensor") or sensor["label"],
        "date": scene.get("date") or "",
        "asset": scene.get("asset") or scene.get("id") or "",
        "scene_id": scene.get("id") or "",
        "requested_range": f"{prepared['start']} to {prepared['end']}",
        "pixel_m": sensor["pixel_m"],
        "level": sensor["level"],
        "composite": "single scene",
        "scene_count": 1,
        "collections": list(sensor.get("collections") or []),
        "scenes": [scene] if scene else [],
        "source": sensor["label"],
        "cloud_mask": bool(sensor.get("mask_clouds", True)),
    }
    if scene.get("cloud_percent") is not None:
        metadata["cloud_percent"] = scene["cloud_percent"]
    if sensor.get("uses_scene_cloud"):
        metadata["max_cloud"] = prepared["cloud"]
    return metadata


def map_url(image, vis=None):
    map_id = image.getMapId(vis or {})
    return map_id["tile_fetcher"].url_format


def geotiff_url(image, region, scale, name, bytes_per_pixel):
    """Earth Engine link for one GeoTIFF of this raster, clipped to the boundary.

    The download cap is 32 MB and 10000 pixels on a side. A place that would
    exceed that is saved at a coarser step. A failure here leaves the map up
    and simply omits the download.
    """
    try:
        if not isinstance(region, dict) or not region.get("coordinates"):
            return None
        chosen = _fit_scale(region, scale, bytes_per_pixel)
        stem = _tiff_stem(name)
        for _attempt in range(3):
            try:
                url = image.getDownloadURL({
                    "name": stem,
                    "region": region,
                    "scale": chosen,
                    "crs": "EPSG:4326",
                    "format": "GEO_TIFF",
                    "filePerBand": False,
                })
            except Exception:
                chosen = min(int(chosen) * 2, 5000)
                continue
            if isinstance(url, str) and earth_engine_download_url(url):
                return {"url": url, "name": stem + ".tif", "scale": int(chosen)}
            return None
        return None
    except Exception:
        return None


def named_download(download, *parts):
    if not isinstance(download, dict) or not download.get("url"):
        return None
    named = dict(download)
    named["name"] = tiff_filename(*parts)
    return named


def tiff_filename(*parts):
    text = _tiff_stem(*parts)
    for suffix in ("-tiff", "-tif"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    return (text or "map") + ".tif"


def earth_engine_download_url(value):
    """Accept only an Earth Engine GeoTIFF link. Anything else is refused."""
    parsed = urlparse(str(value or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host != "earthengine.googleapis.com":
        return None
    if parsed.username or parsed.password or ":getPixels" not in parsed.path:
        return None
    return urlunparse(parsed)


def _fit_scale(region, scale, bytes_per_pixel):
    native = max(int(scale or 10), 1)
    points = []
    _collect_coords(region.get("coordinates"), points)
    if len(points) < 2:
        return native
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    mid_lat = (min(ys) + max(ys)) / 2
    width_m = abs(max(xs) - min(xs)) * 111_320 * max(math.cos(math.radians(mid_lat)), 0.2)
    height_m = abs(max(ys) - min(ys)) * 110_540
    if width_m <= 0 or height_m <= 0:
        return native
    # Stay under Earth Engine's 10000-pixel edge and 32 MB download cap.
    edge = math.ceil(max(width_m, height_m) / 9000)
    budget = 24 * 1024 * 1024
    per_pixel = max(int(bytes_per_pixel or 1), 1)
    area = math.ceil(math.sqrt((width_m * height_m * per_pixel) / budget))
    return max(native, edge, area, 1)


def _collect_coords(node, found):
    if isinstance(node, (list, tuple)):
        if (
            len(node) >= 2
            and isinstance(node[0], (int, float))
            and isinstance(node[1], (int, float))
            and not isinstance(node[0], bool)
        ):
            found.append((float(node[0]), float(node[1])))
            return
        for item in node:
            _collect_coords(item, found)


def _tiff_stem(*parts):
    raw = "-".join(str(part) for part in parts if part)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", raw).strip("-").lower()
    return (cleaned or "map")[:80]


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


def _setup(ctx, code, start, end, max_cloud, sensor, product):
    lookup = coerce_lookup(getattr(ctx, "lookup", None))
    first = parse_date(start)
    last = parse_date(end)
    if last < first:
        raise ToolError("end_date is before start_date. Ask the user for the range again.")
    match, feature = load_match(code)
    cloud = lookup["cloud_cover"] if max_cloud is None else clamp_cloud(max_cloud)
    chosen = sensor_for(
        match.level,
        resolve_sensor_id(lookup, match.level, product, sensor),
        mask_clouds=lookup["mask_clouds"],
    )
    return match, feature, first, last, cloud, chosen


def _with_ee(ctx, call):
    try:
        return run_with_ee(
            ctx.gee_refresh_token,
            ctx.gee_project,
            call,
            ctx.gee_service_account,
        )
    except GeeError as exc:
        raise ToolError(str(exc)) from exc
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"Earth Engine request failed: {exc}") from exc


def list_scenes(ctx, *, code, start, end, max_cloud, sensor, product):
    """Scenes over the boundary in the range, newest first, for the user to pick."""
    match, feature, first, last, cloud, chosen = _setup(
        ctx, code, start, end, max_cloud, sensor, product
    )

    def _call(ee):
        loaded = _collection(ee, feature["geometry"], first, last, cloud, chosen)
        collection = loaded["collection"]
        count = int(collection.size().getInfo() or 0)
        if count == 0:
            raise ToolError(_empty_message(chosen, first.isoformat(), last.isoformat(), cloud))
        scenes = [row for row in _scene_rows(ee, collection, MAX_SCENES) if row.get("id")]
        if not scenes:
            raise ToolError("Earth Engine did not return the scene list. Try again.")
        return {"count": count, "scenes": scenes}

    listing = _with_ee(ctx, _call)
    listing.update({
        "start": first.isoformat(),
        "end": last.isoformat(),
        "cloud": cloud,
    })
    return match, chosen, listing


def run_for(ctx, *, code, start, end, scene_id, max_cloud, sensor, product, compute):
    match, feature, first, last, cloud, chosen = _setup(
        ctx, code, start, end, max_cloud, sensor, product
    )
    wanted = (scene_id or "").strip()
    if not wanted:
        raise ToolError("scene_id is required. List the scenes and let the user pick one.")

    def _call(ee):
        prepared = _single(ee, feature["geometry"], first, last, cloud, chosen, wanted)
        extra = compute(ee, prepared)
        if not isinstance(extra, dict):
            extra = {}
        extra["prepared"] = {
            "start": prepared["start"],
            "end": prepared["end"],
            "sensor": prepared["sensor"],
            "cloud": cloud,
            "scene": prepared["scene"],
        }
        return extra

    return match, feature, _with_ee(ctx, _call)


def _collection(ee, geometry, first, last, cloud, sensor):
    geom = ee.Geometry(geometry)
    start = first.isoformat()
    end = (last + timedelta(days=1)).isoformat()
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
    return {"collection": collection, "geom": clip_geom, "crs": crs}


def _single(ee, geometry, first, last, cloud, sensor, scene_id):
    loaded = _collection(ee, geometry, first, last, cloud, sensor)
    picked = loaded["collection"].filter(ee.Filter.eq("ocg_id", scene_id))
    rows = _scene_rows(ee, picked, 1)
    if not rows:
        raise ToolError(
            f"Scene {scene_id} is not in {sensor['label']} imagery between "
            f"{first.isoformat()} and {last.isoformat()} within the cloud limit. "
            "List the scenes again and let the user pick one."
        )
    image = ee.Image(picked.first())
    crs = loaded["crs"]
    if crs is not None:
        image = image.setDefaultProjection(crs)
    clip_geom = loaded["geom"]
    return {
        "image": image.clip(clip_geom),
        "geom": clip_geom,
        "region": geometry,
        "crs": crs,
        "start": first.isoformat(),
        "end": last.isoformat(),
        "sensor": sensor,
        "scene": rows[0],
    }


def _scene_rows(ee, collection, limit):
    def to_feature(image):
        image = ee.Image(image)
        return ee.Feature(None, {
            "date": image.get("ocg_date"),
            "asset": image.get("ocg_asset"),
            "sensor": image.get("ocg_sensor"),
            "id": image.get("ocg_id"),
            "cloud": image.get("ocg_cloud"),
        })

    listed = (
        collection.sort("system:time_start", False)
        .limit(limit)
        .toList(limit)
        .map(to_feature)
    )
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
            # Terra and Aqua share YYYY_MM_DD ids, so the sensor keeps them apart.
            "ocg_id": ee.String(sensor_name.replace(" ", "_") + "/").cat(image.id()),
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
