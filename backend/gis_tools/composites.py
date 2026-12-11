"""True color, false color, agriculture, and geology composites.

One tool covers every composite. The satellite comes from the account
default for that boundary level, unless the user named one. Bands are
already reflectance from 0 to 1.
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from gis_tools.base import ToolResult, ToolSpec
from gis_tools.imagery import (
    coverage_text,
    date_request,
    geotiff_url,
    image_metadata,
    map_url,
    named_download,
    outline_layer,
    run_for,
)
from gis_tools.registry import register

_COMPOSITES = {
    "rgb": {
        "label": "True color",
        "bands": ["red", "green", "blue"],
        "max": 0.3,
        "read": "Bands are red, green, and blue.",
    },
    "false_color": {
        "label": "False color",
        "bands": ["nir", "red", "green"],
        "max": 0.45,
        "read": "Bands are near-infrared, red, and green, so vegetation appears red.",
    },
    "agriculture": {
        "label": "Agriculture",
        "bands": ["swir1", "nir", "blue"],
        "max": 0.5,
        "read": "Bands are SWIR, near-infrared, and blue, so healthy vegetation appears green.",
    },
    "geology": {
        "label": "Geology",
        "bands": ["swir2", "swir1", "blue"],
        "max": 0.5,
        "read": "Bands are SWIR2, SWIR1, and blue.",
    },
}

_ALIASES = {
    "rgb": "rgb",
    "truecolor": "rgb",
    "naturalcolor": "rgb",
    "falsecolor": "false_color",
    "falsecolour": "false_color",
    "colorinfrared": "false_color",
    "colourinfrared": "false_color",
    "cir": "false_color",
    "agriculture": "agriculture",
    "geology": "geology",
}


class CompositeArgs(BaseModel):
    composite: Literal["rgb", "false_color", "agriculture", "geology"] = Field(
        description=(
            "Composite to build: rgb (true color), false_color "
            "(near-infrared, red, green), agriculture, or geology."
        )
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

    @field_validator("composite", mode="before")
    @classmethod
    def _normalize_composite(cls, value):
        key = str(value or "").strip().casefold().replace("-", "").replace("_", "").replace(" ", "")
        found = _ALIASES.get(key)
        if found is None:
            raise ValueError("composite must be rgb, false_color, agriculture, or geology")
        return found


def _run(args, ctx):
    spec = _COMPOSITES[args.composite]
    pending = date_request(spec["label"], args.date)
    if pending is not None:
        return pending

    def compute(_ee, prepared):
        painted = prepared["image"].visualize(
            bands=spec["bands"],
            min=0,
            max=spec["max"],
            gamma=1.2,
        )
        return {
            "tile_url": map_url(painted),
            "download": geotiff_url(
                painted,
                prepared.get("region"),
                prepared["sensor"]["scale"],
                spec["label"],
                3,
            ),
        }

    match, feature, extra = run_for(
        ctx,
        code=args.code,
        date=args.date,
        window_days=args.window_days,
        max_cloud=args.max_cloud,
        sensor=args.sensor,
        product="composite",
        compute=compute,
    )
    prepared = extra["prepared"]
    text = (
        f"{spec['label']} composite for {match.display}. "
        + coverage_text(
            prepared["sensor"],
            prepared["count"],
            prepared["start"],
            prepared["end"],
            prepared["cloud"],
        )
        + " "
        + spec["read"]
        + " The layer is on the map."
    )
    download = named_download(extra.get("download"), spec["label"], match.display, args.date)
    if download:
        text += " A GeoTIFF of this composite is ready to download."
    layer = {
        "type": "tile",
        "url": extra["tile_url"],
        "name": spec["label"],
        "metadata": image_metadata(
            prepared,
            product=spec["label"],
            requested_date=args.date,
        ),
    }
    if download:
        layer["download"] = download
    return ToolResult(
        text=text,
        map_layers=[layer, outline_layer(feature)],
    )


register(
    ToolSpec(
        name="compute_composite",
        description=(
            "Build one color composite for a boundary code and show it on the map. "
            "composite is rgb (true color), false_color (near-infrared, red, green), "
            "agriculture (SWIR, near-infrared, blue), or geology (SWIR2, SWIR1, blue). "
            "The satellite, cloud-cover limit, and cloud mask come from the account "
            "for this boundary level. Pass sensor or max_cloud only when the user names them. "
            "Requires a date the user supplied. Do not call this until resolve_boundary "
            "has returned one chosen code. Do not guess a date or a code."
        ),
        args_model=CompositeArgs,
        run=_run,
    )
)
