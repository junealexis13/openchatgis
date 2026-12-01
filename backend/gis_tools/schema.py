"""Column contract for Philippines boundary GeoParquet files.

Edit this file when a new extract uses different column names. The loader in
boundaries.py treats a file as "generic" when it has a `name` column, and as
the bundled PH extract when it has Reg_Name / Prov_Name / Mun_Name / Brgy_Name.
"""

LEVELS = ("region", "province", "municipality", "barangay")

LEVEL_ALIASES = {
    "city": "municipality",
    "cities": "municipality",
    "mun": "municipality",
    "municipality": "municipality",
    "province": "province",
    "prov": "province",
    "region": "region",
    "reg": "region",
    "barangay": "barangay",
    "brgy": "barangay",
    "baranggay": "barangay",
}

# First existing name in a boundary directory wins.
FILE_CANDIDATES = {
    "region": ("regions.parquet", "reg_bound.parquet", "reg_boundary.parquet"),
    "province": ("provinces.parquet", "prov_bound.parquet", "prov_boundary.parquet"),
    "municipality": (
        "municipalities.parquet",
        "muni_bound.parquet",
        "cities.parquet",
        "mun_boundary.parquet",
    ),
    "barangay": ("barangays.parquet", "brgy_bound.parquet", "brgy_boundary.parquet"),
}

COMBINED_FILENAME = "philippines.parquet"

GENERIC_NAME = "name"
GENERIC_CODE = "code"
GENERIC_PARENT_NAME = "parent_name"
GENERIC_PARENT_CODE = "parent_code"
GENERIC_LEVEL = "level"
GEOMETRY_COLUMN = "geometry"

PH_NAME_COLUMN = {
    "region": "Reg_Name",
    "province": "Prov_Name",
    "municipality": "Mun_Name",
    "barangay": "Brgy_Name",
}

PH_PARENT_COLUMNS = {
    "region": (),
    "province": ("Reg_Name",),
    "municipality": ("Prov_Name", "Reg_Name"),
    "barangay": ("Mun_Name", "Prov_Name", "Reg_Name"),
}

PH_ID_COLUMN = "id_"
AREA_COLUMN = "area_ha"
BBOX_COLUMN = "geometry_bbox"
