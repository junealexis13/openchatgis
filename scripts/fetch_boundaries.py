#!/usr/bin/env python3
"""Download boundary GeoParquet files when the loader would not find any."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from gis_tools.schema import COMBINED_FILENAME, FILE_CANDIDATES  # noqa: E402

DRIVE_ID = "1Ed54fg_E9lgYc1kJwR-6VmF2Kp23wJOQ"
DEFAULT_URL = (
    "https://drive.usercontent.google.com/download"
    f"?id={DRIVE_ID}&export=download&confirm=t"
)
ARCHIVE_MEMBERS = (
    "reg_boundary.parquet",
    "prov_boundary.parquet",
    "mun_boundary.parquet",
    "brgy_boundary.parquet",
)


def boundary_dirs():
    dirs = []
    raw = os.environ.get("BOUNDARY_DIR", "").strip()
    if raw:
        dirs.append(Path(raw))
    dirs.append(ROOT / "data" / "boundaries")
    dirs.append(ROOT / "resources" / "ph_bounds")
    return dirs


def boundaries_present():
    dirs = [path for path in boundary_dirs() if path.is_dir()]
    has_combined = any((path / COMBINED_FILENAME).is_file() for path in dirs)
    for names in FILE_CANDIDATES.values():
        found = any((path / name).is_file() for path in dirs for name in names)
        if not found and not has_combined:
            return False
    return True


def destination():
    raw = os.environ.get("BOUNDARY_DIR", "").strip()
    path = Path(raw) if raw else ROOT / "data" / "boundaries"
    path.mkdir(parents=True, exist_ok=True)
    return path


def archive_url():
    return os.environ.get("BOUNDARY_ARCHIVE_URL", "").strip() or DEFAULT_URL


def download(url, dest):
    request = Request(url, headers={"User-Agent": "openchatgis"})
    print(f"Downloading boundary archive from {url}", flush=True)
    with urlopen(request, timeout=300) as response:
        content_type = response.headers.get("Content-Type", "")
        if "text/html" in content_type:
            raise SystemExit("Boundary download returned a web page instead of a zip.")
        total = int(response.headers.get("Content-Length") or 0)
        got = 0
        next_report = 32 * 1024 * 1024
        with dest.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                got += len(chunk)
                if got >= next_report:
                    if total:
                        print(f"  {got / 1e6:.0f} / {total / 1e6:.0f} MB", flush=True)
                    else:
                        print(f"  {got / 1e6:.0f} MB", flush=True)
                    next_report += 32 * 1024 * 1024
    with dest.open("rb") as handle:
        if handle.read(2) != b"PK":
            raise SystemExit("Downloaded file is not a zip archive.")
    print(f"  {got / 1e6:.0f} MB downloaded", flush=True)


def extract(zip_path, dest):
    import zipfile

    found = []
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            name = Path(info.filename).name
            if info.is_dir() or name not in ARCHIVE_MEMBERS:
                continue
            target = dest / name
            print(f"Extracting {name}", flush=True)
            with archive.open(info) as source, target.open("wb") as handle:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
            found.append(name)
    missing = [name for name in ARCHIVE_MEMBERS if name not in found]
    if missing:
        raise SystemExit("Archive is missing " + ", ".join(missing))


def main():
    if boundaries_present():
        print("Boundary GeoParquet files are already present. Skipping download.")
        return 0
    dest = destination()
    print("Boundary GeoParquet files were not found.")
    fd, name = tempfile.mkstemp(prefix="boundaries-", suffix=".zip")
    os.close(fd)
    zip_path = Path(name)
    try:
        download(archive_url(), zip_path)
        extract(zip_path, dest)
    finally:
        zip_path.unlink(missing_ok=True)
    print(f"Boundary files are in {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
