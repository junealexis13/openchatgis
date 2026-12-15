"""Spectral indices for one boundary.

One tool covers every index. The satellite comes from the account default
for that boundary level, unless the user named one. Formulas run on
reflectance scaled to 0-1.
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
    mean_of,
    named_download,
    outline_layer,
    range_request,
    run_for,
    scene_request,
)
from gis_tools.registry import register

_GREEN = ["d73027", "fdae61", "ffffbf", "a6d96a", "1a9850"]
_MOISTURE = ["8c510a", "d8b365", "f6e8c3", "5ab4ac", "01665e"]
_STRESS = ["01665e", "5ab4ac", "f6e8c3", "d8b365", "8c510a"]
_WATER = ["8c510a", "d8b365", "f6e8c3", "67a9cf", "2166ac"]
_URBAN = ["1a9850", "a6d96a", "ffffbf", "fdae61", "d73027"]

_GROUPS = (
    ("vegetation", "Vegetation"),
    ("moisture", "Moisture"),
    ("water", "Water"),
    ("physical", "Physical assessment"),
)

_ALIASES = {
    "aweish": "awei",
    "ibi": "isa",
}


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


def _ndwi(image):
    return image.normalizedDifference(["green", "nir"]).rename("NDWI")


def _mndwi(image):
    return image.normalizedDifference(["green", "swir1"]).rename("MNDWI")


def _awei(image):
    blue = image.select("blue")
    green = image.select("green")
    nir = image.select("nir")
    swir1 = image.select("swir1")
    swir2 = image.select("swir2")
    return (
        blue.add(green.multiply(2.5))
        .subtract(nir.add(swir1).multiply(1.5))
        .subtract(swir2.multiply(0.25))
        .rename("AWEI")
    )


def _mvi(image):
    nir = image.select("nir")
    green = image.select("green")
    swir1 = image.select("swir1")
    return nir.subtract(green).divide(swir1.subtract(green)).rename("MVI")


def _cmri(image):
    return _ndvi(image).subtract(_ndwi(image)).rename("CMRI")


def _mmri(image):
    return _ndvi(image).abs().subtract(_mndwi(image).abs()).rename("MMRI")


def _lai(image):
    return _evi(image).multiply(3.618).subtract(0.118).rename("LAI")


def _msi(image):
    return image.select("swir1").divide(image.select("nir")).rename("MSI")


def _nmdi(image):
    nir = image.select("nir")
    swir1 = image.select("swir1")
    swir2 = image.select("swir2")
    gap = swir1.subtract(swir2)
    return nir.subtract(gap).divide(nir.add(gap)).rename("NMDI")


def _ndbi(image):
    return image.normalizedDifference(["swir1", "nir"]).rename("NDBI")


def _isa(image):
    ndbi = _ndbi(image)
    savi = _savi(image)
    mndwi = _mndwi(image)
    pair = savi.add(mndwi).divide(2)
    return ndbi.subtract(pair).divide(ndbi.add(pair)).rename("ISA")


_INDEXES = {
    "ndvi": {
        "group": "vegetation",
        "label": "NDVI",
        "band": "NDVI",
        "formula": _ndvi,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
        "use": "Greenness from how strongly leaves reflect near-infrared and absorb red. Used to compare vegetation cover and condition. Higher values are denser, greener vegetation.",
        "equation": "(NIR − red) / (NIR + red)",
        "source": "Rouse, J. W., Haas, R. H., Schell, J. A., & Deering, D. W. (1974). Monitoring vegetation systems in the Great Plains with ERTS. In S. C. Freden, E. P. Mercanti, & M. A. Becker (Eds.), *Third Earth Resources Technology Satellite-1 Symposium* (Vol. 1, pp. 309–317). National Aeronautics and Space Administration.",
    },
    "evi": {
        "group": "vegetation",
        "label": "EVI",
        "band": "EVI",
        "formula": _evi,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
        "use": "Greenness that saturates less in dense canopy and is less sensitive to soil and haze. Used where NDVI levels off in thick vegetation.",
        "equation": "2.5 × (NIR − red) / (NIR + 6 × red − 7.5 × blue + 1)",
        "source": "Huete, A., Didan, K., Miura, T., Rodriguez, E. P., Gao, X., & Ferreira, L. G. (2002). Overview of the radiometric and biophysical performance of the MODIS vegetation indices. *Remote Sensing of Environment, 83*(1–2), 195–213. https://doi.org/10.1016/S0034-4257(02)00096-2",
    },
    "savi": {
        "group": "vegetation",
        "label": "SAVI",
        "band": "SAVI",
        "formula": _savi,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
        "note": "(L=0.5)",
        "use": "Greenness adjusted for bright soil. Used for sparse vegetation. The soil factor L is 0.5.",
        "equation": "1.5 × (NIR − red) / (NIR + red + 0.5)",
        "source": "Huete, A. R. (1988). A soil-adjusted vegetation index (SAVI). *Remote Sensing of Environment, 25*(3), 295–309. https://doi.org/10.1016/0034-4257(88)90106-X",
    },
    "mvi": {
        "group": "vegetation",
        "label": "MVI",
        "band": "MVI",
        "formula": _mvi,
        "min": 0,
        "max": 12,
        "palette": _GREEN,
        "use": "Separates mangrove from other vegetation and from water using near-infrared, green, and shortwave infrared. Used to map mangrove canopy. Higher values are more likely mangrove.",
        "equation": "(NIR − green) / (SWIR1 − green)",
        "source": "Baloloy, A. B., Blanco, A. C., Sta. Ana, R. R. C., & Nadaoka, K. (2020). Development and application of a new mangrove vegetation index (MVI) for rapid and accurate mangrove mapping. *ISPRS Journal of Photogrammetry and Remote Sensing, 166*, 95–117. https://doi.org/10.1016/j.isprsjprs.2020.06.001",
    },
    "cmri": {
        "group": "vegetation",
        "label": "CMRI",
        "band": "CMRI",
        "formula": _cmri,
        "min": -0.5,
        "max": 1.0,
        "palette": _GREEN,
        "use": "Separates mangrove from other vegetation by subtracting an open-water index from NDVI. Used where mangrove is mixed with nearby plants. Higher values favor mangrove.",
        "equation": "NDVI − NDWI",
        "source": "Gupta, K., Mukhopadhyay, A., Giri, S., Chanda, A., Datta Majumdar, S., Samanta, S., Mitra, D., Samal, R. N., Pattnaik, A. K., & Hazra, S. (2018). An index for discrimination of mangroves from non-mangroves using LANDSAT 8 OLI imagery. *MethodsX, 5*, 1129–1139. https://doi.org/10.1016/j.mex.2018.09.011",
    },
    "mmri": {
        "group": "vegetation",
        "label": "MMRI",
        "band": "MMRI",
        "formula": _mmri,
        "min": -0.2,
        "max": 0.8,
        "palette": _GREEN,
        "use": "Separates mangrove from the gap between greenness and open-water response. Used for mangrove extent. Higher values favor mangrove.",
        "equation": "|NDVI| − |MNDWI|",
        "source": "Diniz, C., Cortinhas, L., Nerino, G., Rodrigues, J., Sadeck, L., Adami, M., & Souza-Filho, P. W. M. (2019). Brazilian mangrove status: Three decades of satellite data analysis. *Remote Sensing, 11*(7), Article 808. https://doi.org/10.3390/rs11070808",
    },
    "lai": {
        "group": "vegetation",
        "label": "LAI",
        "band": "LAI",
        "formula": _lai,
        "min": 0,
        "max": 6,
        "palette": _GREEN,
        "note": "(empirical estimate from EVI, not a biophysical retrieval)",
        "use": "Estimates leaf area from EVI. Used as a rough foliage amount for agricultural canopy, not a biophysical retrieval.",
        "equation": "3.618 × EVI − 0.118",
        "source": "Boegh, E., Soegaard, H., Broge, N., Hasager, C. B., Jensen, N. O., Schelde, K., & Thomsen, A. (2002). Airborne multispectral data for quantifying leaf area index, nitrogen concentration, and photosynthetic efficiency in agriculture. *Remote Sensing of Environment, 81*(2–3), 179–193. https://doi.org/10.1016/S0034-4257(01)00342-X",
    },
    "ndmi": {
        "group": "moisture",
        "label": "NDMI",
        "band": "NDMI",
        "formula": _ndmi,
        "min": -0.4,
        "max": 0.6,
        "palette": _MOISTURE,
        "use": "Canopy moisture from near-infrared and shortwave infrared. Used to compare vegetation water content. Higher values are wetter. This is the moisture index, not the open-water NDWI.",
        "equation": "(NIR − SWIR1) / (NIR + SWIR1)",
        "source": "Gao, B.-C. (1996). NDWI—A normalized difference water index for remote sensing of vegetation liquid water from space. *Remote Sensing of Environment, 58*(3), 257–266. https://doi.org/10.1016/S0034-4257(96)00067-3",
    },
    "msi": {
        "group": "moisture",
        "label": "MSI",
        "band": "MSI",
        "formula": _msi,
        "min": 0.4,
        "max": 2.0,
        "palette": _STRESS,
        "use": "Leaf moisture stress from shortwave infrared relative to near-infrared. Used to flag drier canopies. Higher values mean less moisture.",
        "equation": "SWIR1 / NIR",
        "source": "Hunt, E. R., Jr., & Rock, B. N. (1989). Detection of changes in leaf water content using near- and middle-infrared reflectances. *Remote Sensing of Environment, 30*(1), 43–54. https://doi.org/10.1016/0034-4257(89)90046-1",
    },
    "nmdi": {
        "group": "moisture",
        "label": "NMDI",
        "band": "NMDI",
        "formula": _nmdi,
        "min": -0.2,
        "max": 0.8,
        "palette": _MOISTURE,
        "use": "Moisture in soil and vegetation from the gap between two shortwave infrared bands. Used for drought and canopy water. Read it with the land cover in mind: bare soil and vegetation do not mean the same thing.",
        "equation": "(NIR − (SWIR1 − SWIR2)) / (NIR + (SWIR1 − SWIR2))",
        "source": "Wang, L., & Qu, J. J. (2007). NMDI: A normalized multi-band drought index for monitoring soil and vegetation moisture with satellite remote sensing. *Geophysical Research Letters, 34*(20), Article L20405. https://doi.org/10.1029/2007GL031021",
    },
    "mndwi": {
        "group": "water",
        "label": "MNDWI",
        "band": "MNDWI",
        "formula": _mndwi,
        "min": -0.4,
        "max": 0.6,
        "palette": _WATER,
        "note": "(high values are water)",
        "use": "Open water, using shortwave infrared so built-up land is less often marked as water. Used for water extent. High values are water.",
        "equation": "(green − SWIR1) / (green + SWIR1)",
        "source": "Xu, H. (2006). Modification of normalised difference water index (NDWI) to enhance open water features in remotely sensed imagery. *International Journal of Remote Sensing, 27*(14), 3025–3033. https://doi.org/10.1080/01431160600589179",
    },
    "ndwi": {
        "group": "water",
        "label": "NDWI",
        "band": "NDWI",
        "formula": _ndwi,
        "min": -0.4,
        "max": 0.6,
        "palette": _WATER,
        "note": "(high values are water)",
        "use": "Open water from green and near-infrared. Used to outline surface water. High values are water. This is McFeeters’ index, not the moisture index.",
        "equation": "(green − NIR) / (green + NIR)",
        "source": "McFeeters, S. K. (1996). The use of the Normalized Difference Water Index (NDWI) in the delineation of open water features. *International Journal of Remote Sensing, 17*(7), 1425–1432. https://doi.org/10.1080/01431169608948714",
    },
    "awei": {
        "group": "water",
        "label": "AWEI",
        "band": "AWEI",
        "formula": _awei,
        "min": -0.5,
        "max": 0.5,
        "palette": _WATER,
        "note": "(water is positive)",
        "use": "Open water from a shadow-resistant mix of visible, near-infrared, and shortwave bands (AWEIsh). Used where shadow or dark surfaces confuse simpler water indices. Water is positive.",
        "equation": "blue + 2.5 × green − 1.5 × (NIR + SWIR1) − 0.25 × SWIR2",
        "source": "Feyisa, G. L., Meilby, H., Fensholt, R., & Proud, S. R. (2014). Automated Water Extraction Index: A new technique for surface water mapping using Landsat imagery. *Remote Sensing of Environment, 140*, 23–35. https://doi.org/10.1016/j.rse.2013.08.029",
    },
    "ndbi": {
        "group": "physical",
        "label": "NDBI",
        "band": "NDBI",
        "formula": _ndbi,
        "min": -0.4,
        "max": 0.4,
        "palette": _URBAN,
        "use": "Built-up land from shortwave infrared and near-infrared. Used to highlight urban surfaces. High values are built-up.",
        "equation": "(SWIR1 − NIR) / (SWIR1 + NIR)",
        "source": "Zha, Y., Gao, J., & Ni, S. (2003). Use of normalized difference built-up index in automatically mapping urban areas from TM imagery. *International Journal of Remote Sensing, 24*(3), 583–594. https://doi.org/10.1080/01431160304987",
    },
    "isa": {
        "group": "physical",
        "label": "ISA",
        "band": "ISA",
        "formula": _isa,
        "min": -0.4,
        "max": 0.4,
        "palette": _URBAN,
        "use": "Impervious surface from the index-based built-up index, combining built-up, vegetation, and water responses. Used as an optical stand-in for impervious cover, without a thermal band. High values are built-up.",
        "equation": "(NDBI − (SAVI + MNDWI) / 2) / (NDBI + (SAVI + MNDWI) / 2)",
        "source": "Xu, H. (2008). A new index for delineating built-up land features in satellite imagery. *International Journal of Remote Sensing, 29*(14), 4269–4276. https://doi.org/10.1080/01431160802039957",
    },
}


def index_catalog():
    """Groups for Settings. Formulas stay on the server."""
    groups = []
    for group_id, label in _GROUPS:
        items = [
            {
                "id": key,
                "label": spec["label"],
                "use": spec["use"],
                "equation": spec["equation"],
                "source": spec["source"],
            }
            for key, spec in _INDEXES.items()
            if spec["group"] == group_id
        ]
        groups.append({"id": group_id, "label": label, "indices": items})
    return groups


def _grouped_keys():
    parts = []
    for group_id, label in _GROUPS:
        keys = [key for key, spec in _INDEXES.items() if spec["group"] == group_id]
        parts.append(f"{label}: {', '.join(keys)}")
    return "; ".join(parts) + "."


class IndexArgs(BaseModel):
    index: Literal[
        "ndvi",
        "evi",
        "savi",
        "mvi",
        "cmri",
        "mmri",
        "lai",
        "ndmi",
        "msi",
        "nmdi",
        "mndwi",
        "ndwi",
        "awei",
        "ndbi",
        "isa",
    ] = Field(
        description=(
            "Index key. "
            + _grouped_keys()
            + " ndwi is McFeeters (green and near-infrared), not ndmi. "
            "awei is AWEIsh. isa is the optical built-up index. "
            "aweish is accepted as awei. ibi is accepted as isa."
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

    @field_validator("index", mode="before")
    @classmethod
    def _normalize_index(cls, value):
        key = str(value or "").strip().casefold().replace("-", "").replace("_", "").replace(" ", "")
        key = _ALIASES.get(key, key)
        if key not in _INDEXES:
            raise ValueError("index must be " + ", ".join(_INDEXES))
        return key


def _run(args, ctx):
    spec = _INDEXES[args.index]
    product = f"{spec['label']} index"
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
            "download": geotiff_url(
                image,
                prepared.get("region"),
                prepared["sensor"]["scale"],
                spec["band"],
                8,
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
    mean = extra.get("mean")
    if mean is None:
        mean_text = f"Mean {spec['label']} could not be reduced for this polygon."
    elif spec.get("note"):
        mean_text = f"Mean {spec['label']} is {float(mean):.3f} {spec['note']}."
    else:
        mean_text = f"Mean {spec['label']} is {float(mean):.3f}."
    text = (
        f"{mean_text} Place: {match.display}. "
        + coverage_text(prepared["sensor"], scene)
        + f" The {spec['label']} layer is on the map."
    )
    download = named_download(
        extra.get("download"), spec["band"], match.display, scene.get("date")
    )
    if download:
        text += " A GeoTIFF of this index is ready to download."
    layer = {
        "type": "tile",
        "url": extra["tile_url"],
        "name": spec["label"],
        "metadata": image_metadata(prepared, product=spec["label"]),
        "legend": {
            "min": spec["min"],
            "max": spec["max"],
            "colors": ["#" + color for color in spec["palette"]],
            "label": spec["label"],
        },
    }
    if download:
        layer["download"] = download
    return ToolResult(
        text=text,
        map_layers=[layer, outline_layer(feature)],
    )


register(
    ToolSpec(
        name="compute_index",
        description=(
            "Compute one spectral index for a boundary code and show it on the map. "
            "index is one of "
            + _grouped_keys()
            + " ndwi is McFeeters (green and near-infrared), not ndmi. "
            "awei is AWEIsh. isa is the optical built-up index. "
            "aweish is accepted as awei. ibi is accepted as isa. "
            "The satellite, cloud-cover limit, and cloud mask come from the account "
            "for this boundary level. Pass sensor or max_cloud only when the user names them. "
            "Call it first without dates: the inputs panel shows a date range form. "
            "Call it again with start_date and end_date from the user: it lists the scenes "
            "in that range so the user picks one. Call it a third time with the same dates "
            "and the exact scene_id the user selected: it computes the index from that one scene. "
            "Do not call this until resolve_boundary has returned one chosen code. "
            "Do not guess dates, a scene, or a code."
        ),
        args_model=IndexArgs,
        run=_run,
    )
)
