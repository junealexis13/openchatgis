"""Agricultural standing crop for one boundary.

NDVI from the chosen optical scene is kept only on ESA WorldCover cropland.
Those pixels are classed by growth stage. Cropland outside the four ranges
is counted in the statistics and left off the map.
"""

import csv
import io
import re

from pydantic import BaseModel, Field, field_validator

from gis_tools.base import ToolResult, ToolSpec
from gis_tools.imagery import (
    coverage_text,
    geotiff_url,
    image_metadata,
    list_scenes,
    map_url,
    named_download,
    outline_layer,
    range_request,
    run_for,
    scene_request,
)
from gis_tools.registry import register

_WORLDCOVER = "ESA/WorldCover/v200/2021"
_WORLDCOVER_LABEL = "ESA WorldCover v200 2021 class 40"
_CROPLAND = 40
_OUTSIDE = 5

_CLASSES = (
    {
        "code": 1,
        "name": "Harvested / Bare Soil",
        "min": 0.10,
        "max": 0.30,
        "color": "#c4a574",
        "rgb": [196, 165, 116],
    },
    {
        "code": 2,
        "name": "Vegetative Growth",
        "min": 0.30,
        "max": 0.45,
        "color": "#8fbc6a",
        "rgb": [143, 188, 106],
    },
    {
        "code": 3,
        "name": "Reproductive Stage",
        "min": 0.45,
        "max": 0.52,
        "color": "#1b7a3a",
        "rgb": [27, 122, 58],
    },
    {
        "code": 4,
        "name": "Maturity / Senescence",
        "min": 0.52,
        "max": 0.88,
        "color": "#e0a106",
        "rgb": [224, 161, 6],
    },
)


class StandingCropArgs(BaseModel):
    code: str = Field(description="Boundary code returned by resolve_boundary in this turn.")
    start_date: str = Field(
        default="",
        description="First day YYYY-MM-DD of the range the user gave. Leave empty if they have not given one. Do not guess.",
    )
    end_date: str = Field(
        default="",
        description="Last day YYYY-MM-DD of the range the user gave. Leave empty if they have not given one. Do not guess.",
    )
    scene_id: str = Field(
        default="",
        description=(
            "Exact scene ID the user selected from the scene list. "
            "Leave empty until they pick one. Never invent or pick one yourself."
        ),
    )
    max_cloud: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description=(
            "Set only when the user names a cloud percentage from 0 to 100. "
            "Leave unset to use the account default. MODIS does not filter scenes by this percentage."
        ),
    )
    sensor: str = Field(
        default="",
        description=(
            "Set only when the user names a satellite in this conversation. "
            "Leave empty to use the account index default for this boundary level. "
            "A barangay can use Sentinel-2, Landsat 8/9, Landsat 5/7, or MODIS. "
            "A municipality, province, or region can use Landsat 8/9, Landsat 5/7, or MODIS."
        ),
    )

    @field_validator("start_date", "end_date", "scene_id", "sensor", mode="before")
    @classmethod
    def _blank_text(cls, value):
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("max_cloud", mode="before")
    @classmethod
    def _blank_cloud(cls, value):
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ValueError("max_cloud must be a percentage from 0 to 100")
        return value


def _class_image(ee, ndvi):
    """Integer classes 1-4, plus 5 where cropland NDVI falls outside those ranges."""
    coded = ee.Image(0)
    for spec in _CLASSES:
        coded = coded.where(ndvi.gt(spec["min"]).And(ndvi.lte(spec["max"])), spec["code"])
    return (
        coded.where(coded.eq(0).And(ndvi.mask()), _OUTSIDE)
        .updateMask(ndvi.mask())
        .toByte()
        .rename("class")
    )


def _paint(ee, classes):
    """Exact class colors. Values between the stops are not blended."""
    image = ee.Image.constant([0, 0, 0]).byte()
    mask = ee.Image(0)
    for spec in _CLASSES:
        hit = classes.eq(spec["code"])
        image = image.where(hit, ee.Image.constant(spec["rgb"]).byte())
        mask = mask.Or(hit)
    return image.updateMask(mask)


def hectares_by_code(stats):
    """Square meters from a grouped pixel-area reduction, as hectares by class code."""
    found = {spec["code"]: 0.0 for spec in _CLASSES}
    found[_OUTSIDE] = 0.0
    groups = stats.get("groups") if isinstance(stats, dict) else None
    if not isinstance(groups, list):
        return found
    for group in groups:
        if not isinstance(group, dict):
            continue
        raw_code = group.get("class")
        if raw_code is None:
            raw_code = group.get("group")
        try:
            code = int(raw_code)
        except (TypeError, ValueError):
            continue
        raw = group.get("sum")
        if raw is None:
            raw = group.get("area")
        try:
            hectares = float(raw) / 10000.0
        except (TypeError, ValueError):
            continue
        if code in found and hectares > 0:
            found[code] = hectares
    return found


def _percent(hectares, total):
    if total <= 0:
        return 0.0
    return hectares / total * 100.0


def class_rows(stats):
    """One row per mapped class, then cropland that fell outside the ranges."""
    areas = hectares_by_code(stats)
    total = sum(areas.values())
    rows = []
    for spec in _CLASSES:
        hectares = areas[spec["code"]]
        rows.append({
            "code": spec["code"],
            "name": spec["name"],
            "min": spec["min"],
            "max": spec["max"],
            "color": spec["color"],
            "hectares": hectares,
            "percent": _percent(hectares, total),
            "mapped": True,
        })
    outside = areas[_OUTSIDE]
    rows.append({
        "code": _OUTSIDE,
        "name": "Outside classes",
        "min": None,
        "max": None,
        "color": "",
        "hectares": outside,
        "percent": _percent(outside, total),
        "mapped": False,
    })
    return rows, total


def statistics_csv(rows, *, place, date, sensor):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "class",
        "ndvi_min",
        "ndvi_max",
        "area_ha",
        "percent_of_cropland",
        "place",
        "date",
        "sensor",
        "worldcover",
    ])
    for row in rows:
        writer.writerow([
            row["name"],
            "" if row["min"] is None else f"{row['min']:.2f}",
            "" if row["max"] is None else f"{row['max']:.2f}",
            f"{row['hectares']:.2f}",
            f"{row['percent']:.2f}",
            place,
            date,
            sensor,
            _WORLDCOVER_LABEL,
        ])
    return buffer.getvalue()


def _csv_name(*parts):
    raw = "-".join(str(part) for part in parts if part)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", raw).strip("-").lower()
    return (cleaned or "standing-crop")[:80] + ".csv"


def _hectares_text(value):
    if value >= 10:
        return f"{value:.0f} hectares"
    return f"{value:.1f} hectares"


def _summary(rows, total):
    if total <= 0:
        return "No ESA WorldCover cropland fell inside this boundary."
    sentences = []
    outside = ""
    for row in rows:
        amount = (
            f"{_hectares_text(row['hectares'])}, {row['percent']:.1f} percent of cropland."
        )
        if row["mapped"]:
            sentences.append(f"{row['name']} covers {amount}")
        else:
            outside = f"Cropland outside these NDVI ranges covers {amount}"
    return " ".join(sentences + [outside])


def _areas(ee, classes, geom, scale, crs):
    stacked = ee.Image.pixelArea().addBands(classes)
    kwargs = {}
    if crs is not None:
        kwargs["crs"] = crs
    return stacked.reduceRegion(
        reducer=ee.Reducer.sum().group(groupField=1, groupName="class"),
        geometry=geom,
        scale=scale,
        maxPixels=int(1e13),
        bestEffort=True,
        tileScale=4,
        **kwargs,
    ).getInfo() or {}


def _run(args, ctx):
    product = "standing crop"
    pending = range_request(product, args.start_date, args.end_date)
    if pending is not None:
        return pending
    if not args.scene_id:
        match, sensor, listing = list_scenes(
            ctx,
            code=args.code,
            start=args.start_date,
            end=args.end_date,
            max_cloud=args.max_cloud,
            sensor=args.sensor,
            product="index",
        )
        return scene_request(product, match, sensor, listing)

    def compute(ee, prepared):
        ndvi = prepared["image"].normalizedDifference(["nir", "red"]).rename("NDVI")
        cropland = ee.Image(_WORLDCOVER).select("Map").eq(_CROPLAND)
        ndvi = ndvi.updateMask(cropland)
        classes = _class_image(ee, ndvi)
        scale = prepared["sensor"]["scale"]
        stats = _areas(ee, classes, prepared["geom"], scale, prepared.get("crs"))
        shown = classes.updateMask(classes.lte(4))
        try:
            tile_url = map_url(_paint(ee, classes), {"min": 0, "max": 255})
        except Exception:
            tile_url = None
        return {
            "tile_url": tile_url,
            "stats": stats,
            "scale": scale,
            "download": geotiff_url(
                shown,
                prepared.get("region"),
                scale,
                "standing-crop",
                1,
            ),
        }

    match, feature, extra = run_for(
        ctx,
        code=args.code,
        start=args.start_date,
        end=args.end_date,
        scene_id=args.scene_id,
        max_cloud=args.max_cloud,
        sensor=args.sensor,
        product="index",
        compute=compute,
    )
    prepared = extra["prepared"]
    scene = prepared["scene"]
    sensor = prepared["sensor"]
    rows, total = class_rows(extra.get("stats") or {})
    date = scene.get("date") or ""
    csv_text = statistics_csv(
        rows,
        place=match.display,
        date=date,
        sensor=sensor["label"],
    )
    csv_payload = {
        "name": _csv_name("standing-crop", match.display, date),
        "text": csv_text,
    }
    download = named_download(
        extra.get("download"), "standing-crop", match.display, date
    )
    text = (
        f"{_summary(rows, total)} Place: {match.display}. "
        + coverage_text(sensor, scene)
        + f" Cropland mask: {_WORLDCOVER_LABEL}. "
        + f"Areas were sampled at {int(extra.get('scale') or sensor['scale'])} m."
    )
    if extra.get("tile_url"):
        text += " The standing crop layer is on the map."
    else:
        text += " The boundary is on the map."
    if download:
        text += " A GeoTIFF of the class raster is ready to download."
    text += " A CSV of standing crop statistics is ready to download."
    meta = image_metadata(prepared, product="Standing crop")
    meta["source"] = f"{sensor['label']}; {_WORLDCOVER_LABEL}"
    meta["worldcover"] = _WORLDCOVER_LABEL
    legend = {
        "label": "Standing crop",
        "swatches": [{"color": spec["color"], "name": spec["name"]} for spec in _CLASSES],
        "bars": [
            {
                "name": row["name"],
                "color": row["color"],
                "hectares": round(row["hectares"], 2),
                "percent": round(row["percent"], 2),
            }
            for row in rows
            if row["mapped"]
        ],
    }
    layers = []
    if extra.get("tile_url"):
        layer = {
            "type": "tile",
            "url": extra["tile_url"],
            "name": "Standing crop",
            "metadata": meta,
            "legend": legend,
            "csv": csv_payload,
        }
        if download:
            layer["download"] = download
        layers.append(layer)
        layers.append(outline_layer(feature))
    else:
        outline = outline_layer(feature)
        outline["csv"] = csv_payload
        layers.append(outline)
    return ToolResult(text=text, map_layers=layers)


register(
    ToolSpec(
        name="map_standing_crop",
        description=(
            "Map agricultural standing crop for a boundary code and show it on the map. "
            "NDVI from one optical scene is masked to ESA WorldCover 2021 cropland "
            "(class 40) and classed as harvested or bare soil (NDVI > 0.10 and <= 0.30), "
            "vegetative growth (NDVI > 0.30 and <= 0.45), reproductive stage "
            "(NDVI > 0.45 and <= 0.52), and maturity or senescence (NDVI > 0.52 and <= 0.88). "
            "The satellite, cloud-cover limit, and cloud mask come from the account "
            "index setting for this boundary level. Pass sensor or max_cloud only when the user names them. "
            "Call it first without dates: the inputs panel shows a date range form. "
            "Call it again with start_date and end_date from the user: it lists the scenes "
            "in that range so the user picks one. Call it a third time with the same dates "
            "and the exact scene_id the user selected: it computes the map from that one scene. "
            "Do not call this until resolve_boundary has returned one chosen code. "
            "Do not guess dates, a scene, or a code. Do not use compute_index for standing crop."
        ),
        args_model=StandingCropArgs,
        run=_run,
    )
)
