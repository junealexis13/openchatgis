"""Satellites that can feed an index or a composite.

Every sensor is renamed to blue, green, red, nir, swir1, swir2.
Barangay may use any of them. Municipality, province, and region stay at
30 m or coarser, so Sentinel-2 is not offered there.
"""

LEVELS = ("barangay", "municipality", "province", "region")

LEVEL_LABELS = {
    "barangay": "Barangay",
    "municipality": "Municipality",
    "province": "Province",
    "region": "Region",
}

COARSE_LEVELS = ("barangay", "municipality", "province", "region")

SENSORS = (
    {
        "id": "sentinel2",
        "label": "Sentinel-2",
        "pixel_m": 10,
        "scale": 10,
        "optical": "sentinel2",
        "scene_noun": "Sentinel-2 scene(s)",
        "uses_scene_cloud": True,
        "collections": ["COPERNICUS/S2_SR_HARMONIZED"],
        "bands": ["B2", "B3", "B4", "B8", "B11", "B12"],
        "levels": ("barangay",),
        "mask_note": "Cloud, cirrus, and shadow pixels were masked with the scene class layer.",
        "empty": "Sentinel-2 surface reflectance starts in 2017. Ask for a different date.",
    },
    {
        "id": "landsat",
        "label": "Landsat 8/9",
        "pixel_m": 30,
        "scale": 30,
        "optical": "landsat",
        "scene_noun": "Landsat 8/9 scene(s)",
        "uses_scene_cloud": True,
        "collections": ["LANDSAT/LC08/C02/T1_L2", "LANDSAT/LC09/C02/T1_L2"],
        "bands": ["SR_B2", "SR_B3", "SR_B4", "SR_B5", "SR_B6", "SR_B7"],
        "levels": COARSE_LEVELS,
        "mask_note": "Cloud, cirrus, and shadow pixels were masked with QA_PIXEL.",
        "empty": "Landsat 8 starts in 2013. Ask for a different date.",
    },
    {
        "id": "landsat57",
        "label": "Landsat 5/7",
        "pixel_m": 30,
        "scale": 30,
        "optical": "landsat",
        "scene_noun": "Landsat 5/7 scene(s)",
        "uses_scene_cloud": True,
        "collections": ["LANDSAT/LT05/C02/T1_L2", "LANDSAT/LE07/C02/T1_L2"],
        "bands": ["SR_B1", "SR_B2", "SR_B3", "SR_B4", "SR_B5", "SR_B7"],
        "levels": COARSE_LEVELS,
        "mask_note": "Cloud, cirrus, and shadow pixels were masked with QA_PIXEL.",
        "empty": "Landsat 5 starts in 1984 and Landsat 7 in 1999. Ask for a different date.",
    },
    {
        "id": "modis",
        "label": "MODIS",
        "pixel_m": 500,
        "scale": 500,
        "optical": "modis",
        "scene_noun": "MODIS 8-day composite(s)",
        "uses_scene_cloud": False,
        "collections": ["MODIS/061/MOD09A1", "MODIS/061/MYD09A1"],
        "bands": [
            "sur_refl_b03",
            "sur_refl_b04",
            "sur_refl_b01",
            "sur_refl_b02",
            "sur_refl_b06",
            "sur_refl_b07",
        ],
        "levels": COARSE_LEVELS,
        "mask_note": "Cloudy and shadowed pixels were masked with the MODIS state flags.",
        "empty": "MODIS surface reflectance starts in 2000. Ask for a different date.",
    },
)

SENSOR_BY_ID = {sensor["id"]: sensor for sensor in SENSORS}

FACTORY_SENSOR = {
    "barangay": "sentinel2",
    "municipality": "landsat",
    "province": "modis",
    "region": "modis",
}


def sensors_for(level):
    return [sensor for sensor in SENSORS if level in sensor["levels"]]


def level_allows(level, sensor_id):
    sensor = SENSOR_BY_ID.get(sensor_id)
    return sensor is not None and level in sensor["levels"]
