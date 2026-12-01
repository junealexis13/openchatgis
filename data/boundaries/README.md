# Boundary files

openchatgis reads these on first use. Restart is not required. The loader
notices new or replaced `.parquet` files.

Looked-in directories, first match wins:

1. `BOUNDARY_DIR`, if you set it
2. `data/boundaries/` (this folder)
3. `resources/ph_bounds/` (the files already in this repo)

## Per-level files

Any of these names:

| Level | Names |
| --- | --- |
| region | `regions.parquet`, `reg_bound.parquet`, `reg_boundary.parquet` |
| province | `provinces.parquet`, `prov_bound.parquet`, `prov_boundary.parquet` |
| municipality | `municipalities.parquet`, `muni_bound.parquet`, `cities.parquet`, `mun_boundary.parquet` |
| barangay | `barangays.parquet`, `brgy_bound.parquet`, `brgy_boundary.parquet` |

`init.sh` and `docker compose up` download `reg_boundary.parquet`, `prov_boundary.parquet`, `mun_boundary.parquet`, and `brgy_boundary.parquet` into this folder when no recognized boundary file is already present. Set `BOUNDARY_ARCHIVE_URL` to use a different zip.

Or one combined `philippines.parquet` with a `level` column. Per-level files win when both exist.

## Columns

Generic files use `name`, `code`, `parent_name`, `parent_code`, `level`, and a GeoParquet `geometry` column.

The Philippines extract in `resources/ph_bounds` uses:

- region: `Reg_Name`, `area_ha`, `geometry`
- province: `Prov_Name`, `Reg_Name`, `area_ha`, `geometry`
- municipality: `Mun_Name`, `Prov_Name`, `Reg_Name`, `area_ha`, `geometry`
- barangay: `Brgy_Name`, `Mun_Name`, `Prov_Name`, `Reg_Name`, `id_`, `area_ha`, `geometry`

`geometry_bbox` is used when present so the index does not have to read every polygon.

To point the loader at different column names, edit `backend/gis_tools/schema.py`.
