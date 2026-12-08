"""Account lookup defaults: cloud limit, cloud mask, flood ratio, and a sensor per level.

A missing or unusable value falls back to the factory default for that field.
The factory matches the previous fixed choices: Sentinel-2 for a barangay,
Landsat 8/9 for a municipality, and MODIS for a province or a region.
"""

import re

from gis_tools.base import ToolError
from gis_tools.sensors import (
    FACTORY_SENSOR,
    LEVEL_LABELS,
    LEVELS,
    SENSOR_BY_ID,
    SENSORS,
    level_allows,
    sensors_for,
)

PRODUCTS = ("index", "composite")
FACTORY_CLOUD = 20
FACTORY_BACKSCATTER = 1.15

_ALIAS_KEY = re.compile(r"[^a-z0-9]")
_ALIASES = {
    "sentinel2": "sentinel2",
    "sentinel": "sentinel2",
    "s2": "sentinel2",
    "landsat": "landsat",
    "landsat8": "landsat",
    "landsat89": "landsat",
    "landsat9": "landsat",
    "oli": "landsat",
    "landsat57": "landsat57",
    "landsat5": "landsat57",
    "landsat7": "landsat57",
    "tm": "landsat57",
    "etm": "landsat57",
    "modis": "modis",
}


def factory_lookup():
    sources = {
        product: {level: FACTORY_SENSOR[level] for level in LEVELS}
        for product in PRODUCTS
    }
    return {
        "cloud_cover": FACTORY_CLOUD,
        "mask_clouds": True,
        "backscatter_threshold": FACTORY_BACKSCATTER,
        "sources": sources,
    }


def lookup_catalog():
    return {
        "levels": [{"id": level, "label": LEVEL_LABELS[level]} for level in LEVELS],
        "products": [
            {"id": "index", "label": "Indices"},
            {"id": "composite", "label": "Composites"},
        ],
        "sensors": [
            {
                "id": sensor["id"],
                "label": sensor["label"],
                "pixel_m": sensor["pixel_m"],
                "levels": list(sensor["levels"]),
            }
            for sensor in SENSORS
        ],
    }


def coerce_lookup(raw):
    """Return a complete lookup. Bad fields are replaced, not rejected."""
    lookup = factory_lookup()
    if not isinstance(raw, dict):
        return lookup
    lookup["cloud_cover"] = _cloud(raw.get("cloud_cover"), FACTORY_CLOUD)
    if isinstance(raw.get("mask_clouds"), bool):
        lookup["mask_clouds"] = raw["mask_clouds"]
    lookup["backscatter_threshold"] = _backscatter(
        raw.get("backscatter_threshold"),
        FACTORY_BACKSCATTER,
    )
    incoming = raw.get("sources")
    if not isinstance(incoming, dict):
        return lookup
    for product in PRODUCTS:
        group = incoming.get(product)
        if not isinstance(group, dict):
            continue
        for level in LEVELS:
            sensor_id = canonical_sensor(group.get(level))
            if sensor_id and level_allows(level, sensor_id):
                lookup["sources"][product][level] = sensor_id
    return lookup


def canonical_sensor(value):
    key = _ALIAS_KEY.sub("", str(value or "").casefold())
    return _ALIASES.get(key)


def resolve_sensor_id(lookup, level, product, override):
    """Account choice, or the satellite the user named when that level allows it."""
    text = str(override or "").strip()
    if text:
        sensor_id = canonical_sensor(text)
        if sensor_id is None or sensor_id not in SENSOR_BY_ID:
            raise ToolError(f"Unknown satellite '{text}'. {allowed_sentence(level)}")
        if not level_allows(level, sensor_id):
            label = SENSOR_BY_ID[sensor_id]["label"]
            raise ToolError(f"{label} is not used for a {level}. {allowed_sentence(level)}")
        return sensor_id
    chosen = coerce_lookup(lookup)
    return chosen["sources"][product][level]


def allowed_sentence(level):
    labels = [f"{sensor['label']} ({sensor['pixel_m']} m)" for sensor in sensors_for(level)]
    if not labels:
        return f"No satellite is available for a {level}."
    if len(labels) == 1:
        choices = labels[0]
    else:
        choices = ", ".join(labels[:-1]) + f", or {labels[-1]}"
    return f"A {level} can use {choices}."


def _backscatter(value, fallback):
    if isinstance(value, bool):
        return fallback
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return fallback
    if number != number or number in (float("inf"), float("-inf")):
        return fallback
    # Stored accounts may still hold the old decibel cutoff, which is below 1.
    if number < 1 or number > 5:
        return fallback
    return round(number, 4)


def _cloud(value, fallback):
    if isinstance(value, bool):
        return fallback
    if isinstance(value, float):
        if not value.is_integer():
            return fallback
        number = int(value)
    else:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError, AttributeError):
            return fallback
    if number < 0 or number > 100:
        return fallback
    return number
