"""NDVI, EVI, SAVI, and NDMI for one boundary.

One tool covers every index. The satellite comes from the account default
for that boundary level, unless the user named one. Formulas run on
reflectance scaled to 0-1.
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from gis_tools.base import ToolResult, ToolSpec
from gis_tools.imagery import coverage_text, date_request, image_metadata, map_url, mean_of, outline_layer, run_for
from gis_tools.registry import register

_GREEN = ["d73027", "fdae61", "ffffbf", "a6d96a", "1a9850"]
_MOISTURE = ["8c510a", "d8b365", "f6e8c3", "5ab4ac", "01665e"]


def _ndvi(image):
    return image.normalizedDifference(["nir", "red"]).rename("NDVI")


def _evi(image):
    nir = image.select("nir")
    red = image.select("red")
    blue = image.select("blue")
    return (
        nir.subtract(red)
        .multiply(2.5)
        .divide(nir.add(red.multiply(6)).subtract(blue.multiply(7.5)).add(1))
        .rename("EVI")
    )


def _savi(image):
    nir = image.select("nir")
    red = image.select("red")
    soil = 0.5
    return (
        nir.subtract(red)
        .divide(nir.add(red).add(soil))
        .multiply(1 + soil)
        .rename("SAVI")
    )


def _ndmi(image):
    return image.normalizedDifference(["nir", "swir1"]).rename("NDMI")


_INDEXES = {
    "ndvi": {
        "label": "NDVI",
        "band": "NDVI",
        "formula": _ndvi,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
    },
    "evi": {
        "label": "EVI",
        "band": "EVI",
        "formula": _evi,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
    },
    "savi": {
        "label": "SAVI",
        "band": "SAVI",
        "formula": _savi,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
        "note": "(L=0.5)",
    },
    "ndmi": {
        "label": "NDMI",
        "band": "NDMI",
        "formula": _ndmi,
        "min": -0.4,
        "max": 0.6,
        "palette": _MOISTURE,
    },
}


class IndexArgs(BaseModel):
    index: Literal["ndvi", "evi", "savi", "ndmi"] = Field(
        description="Index to compute: ndvi, evi, savi, or ndmi."
    )
    code: str = Field(description="Boundary code returned by resolve_boundary in this turn.")
    date: str = Field(
        default="",
        description="Center date YYYY-MM-DD from the user. Leave empty if they have not given one. Do not guess.",
    )
    window_days: int = Field(
        default=20,
        description="Days before and after the date to search for scenes.",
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
            "Leave empty to use the account default for this boundary level. "
            "A barangay can use Sentinel-2, Landsat 8/9, Landsat 5/7, or MODIS. "
            "A municipality, province, or region can use Landsat 8/9, Landsat 5/7, or MODIS."
        ),
    )

    @field_validator("date", mode="before")
    @classmethod
    def _blank_date(cls, value):
        if value is None:
            return ""
        return value

    @field_validator("sensor", mode="before")
    @classmethod
    def _blank_sensor(cls, value):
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

    @field_validator("index", mode="before")
    @classmethod
    def _normalize_index(cls, value):
        key = str(value or "").strip().casefold().replace("-", "").replace("_", "").replace(" ", "")
        if key not in _INDEXES:
            raise ValueError("index must be ndvi, evi, savi, or ndmi")
        return key


def _run(args, ctx):
    spec = _INDEXES[args.index]
    pending = date_request(spec["label"], args.date)
    if pending is not None:
        return pending

    def compute(ee, prepared):
        image = spec["formula"](prepared["image"])
        return {
            "tile_url": map_url(
                image,
                {"min": spec["min"], "max": spec["max"], "palette": spec["palette"]},
            ),
            "mean": mean_of(
                ee,
                image,
                prepared["geom"],
                prepared["sensor"]["scale"],
                spec["band"],
                crs=prepared.get("crs"),
            ),
        }

    match, feature, extra = run_for(
        ctx,
        code=args.code,
        date=args.date,
        window_days=args.window_days,
        max_cloud=args.max_cloud,
        sensor=args.sensor,
        product="index",
        compute=compute,
    )
    prepared = extra["prepared"]
    mean = extra.get("mean")
    if mean is None:
        mean_text = f"Mean {spec['label']} could not be reduced for this polygon."
    elif spec.get("note"):
        mean_text = f"Mean {spec['label']} is {float(mean):.3f} {spec['note']}."
    else:
        mean_text = f"Mean {spec['label']} is {float(mean):.3f}."
    text = (
        f"{mean_text} Place: {match.display}. "
        + coverage_text(
            prepared["sensor"],
            prepared["count"],
            prepared["start"],
            prepared["end"],
            prepared["cloud"],
        )
        + f" The {spec['label']} layer is on the map."
    )
    return ToolResult(
        text=text,
        map_layers=[
            {
                "type": "tile",
                "url": extra["tile_url"],
                "name": spec["label"],
                "metadata": image_metadata(
                    prepared,
                    product=spec["label"],
                    requested_date=args.date,
                ),
                "legend": {
                    "min": spec["min"],
                    "max": spec["max"],
                    "colors": ["#" + color for color in spec["palette"]],
                    "label": spec["label"],
                },
            },
            outline_layer(feature),
        ],
    )


register(
    ToolSpec(
        name="compute_index",
        description=(
            "Compute one spectral index for a boundary code and show it on the map. "
            "index is ndvi, evi, savi, or ndmi. "
            "The satellite, cloud-cover limit, and cloud mask come from the account "
            "for this boundary level. Pass sensor or max_cloud only when the user names them. "
            "Requires a date the user supplied. Do not call this until resolve_boundary "
            "has returned one chosen code. Do not guess a date or a code."
        ),
        args_model=IndexArgs,
        run=_run,
    )
)
