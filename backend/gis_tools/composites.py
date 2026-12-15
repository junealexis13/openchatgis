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
            "Leave empty to use the account default for this boundary level. "
            "A barangay can use Sentinel-2, Landsat 8/9, Landsat 5/7, or MODIS. "
            "A municipality, province, or region can use Landsat 8/9, Landsat 5/7, or MODIS."
        ),
    )

    @field_validator("start_date", "end_date", "scene_id", mode="before")
    @classmethod
    def _blank_text(cls, value):
        if value is None:
            return ""
        return str(value).strip()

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
    product = f"{spec['label']} composite"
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
            product="composite",
        )
        return scene_request(product, match, sensor, listing)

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
        start=args.start_date,
        end=args.end_date,
        scene_id=args.scene_id,
        max_cloud=args.max_cloud,
        sensor=args.sensor,
        product="composite",
        compute=compute,
    )
    prepared = extra["prepared"]
    scene = prepared["scene"]
    text = (
        f"{spec['label']} composite for {match.display}. "
        + coverage_text(prepared["sensor"], scene)
        + " "
        + spec["read"]
        + " The layer is on the map."
    )
    download = named_download(
        extra.get("download"), spec["label"], match.display, scene.get("date")
    )
    if download:
        text += " A GeoTIFF of this composite is ready to download."
    layer = {
        "type": "tile",
        "url": extra["tile_url"],
        "name": spec["label"],
        "metadata": image_metadata(prepared, product=spec["label"]),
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
            "Call it first without dates: the inputs panel shows a date range form. "
            "Call it again with start_date and end_date from the user: it lists the scenes "
            "in that range so the user picks one. Call it a third time with the same dates "
            "and the exact scene_id the user selected: it builds the composite from that one scene. "
            "Do not call this until resolve_boundary has returned one chosen code. "
            "Do not guess dates, a scene, or a code."
        ),
        args_model=CompositeArgs,
        run=_run,
    )
)
