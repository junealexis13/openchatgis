"""Load boundary names from GeoParquet and fetch geometry for a chosen row.

Name indexes stay in memory. Geometry is read only for the rows the tool
returns, then simplified so the canvas payload stays small.
"""

import json
import logging
import re
import threading
from dataclasses import dataclass

from gis_tools.schema import (
    AREA_COLUMN,
    BBOX_COLUMN,
    COMBINED_FILENAME,
    FILE_CANDIDATES,
    GENERIC_CODE,
    GENERIC_LEVEL,
    GENERIC_NAME,
    GENERIC_PARENT_NAME,
    GEOMETRY_COLUMN,
    LEVEL_ALIASES,
    LEVELS,
    PH_ID_COLUMN,
    PH_NAME_COLUMN,
    PH_PARENT_COLUMNS,
)
from runtime_config import boundary_dirs

log = logging.getLogger("gis_tools.boundaries")

_SPACE = re.compile(r"\s+")
_PREFIXES = (
    "barangay ",
    "brgy ",
    "city of ",
    "municipality of ",
    "province of ",
    "region ",
)


def normalize_level(value):
    if value is None:
        return None
    key = str(value).strip().casefold()
    if not key:
        return None
    return LEVEL_ALIASES.get(key)


def normalize_text(value):
    text = str(value or "").casefold()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return _SPACE.sub(" ", text).strip()


def _strip_prefix(text):
    for prefix in _PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix) + 1:
            return text[len(prefix) :].strip()
    return text


@dataclass
class Match:
    code: str
    level: str
    name: str
    display: str
    parents: list
    score: int
    bbox: list | None
    area_ha: float | None
    path: str
    filters: list
    ordinal: int

    def public(self):
        payload = {
            "code": self.code,
            "level": self.level,
            "name": self.name,
            "display": self.display,
            "parents": self.parents,
            "score": self.score,
        }
        if self.bbox:
            payload["bbox"] = [round(v, 5) for v in self.bbox]
        if self.area_ha is not None:
            payload["area_ha"] = round(self.area_ha, 2)
        return payload


class Catalog:
    def __init__(self):
        self._lock = threading.Lock()
        self._signature = None
        self._indexes = {}
        self._missing = list(LEVELS)
        self._geom_cache = {}

    def summary(self):
        self._ensure()
        parts = []
        for level in LEVELS:
            rows = self._indexes.get(level) or []
            if rows:
                parts.append(f"{level} ({len(rows)})")
            else:
                parts.append(f"{level} (missing)")
        return ", ".join(parts)

    def search(self, query, level=None, parent=None, limit=5):
        self._ensure()
        wanted = normalize_level(level) if level else None
        if level and wanted is None:
            raise ValueError(
                "level must be region, province, municipality, or barangay."
            )
        levels = [wanted] if wanted else list(LEVELS)
        missing = [name for name in levels if not self._indexes.get(name)]
        if missing and len(missing) == len(levels):
            raise FileNotFoundError(
                "No boundary file is loaded for "
                + ", ".join(missing)
                + ". Put GeoParquet files in data/boundaries or resources/ph_bounds."
            )

        needle = _strip_prefix(normalize_text(query))
        if not needle:
            raise ValueError("query is empty.")

        from rapidfuzz import fuzz, process

        pool = []
        for name in levels:
            for record in self._indexes.get(name) or []:
                if parent and not _parent_ok(record, parent):
                    continue
                pool.append(record)
        if parent and not pool:
            raise LookupError(
                f"No places under parent '{parent}'. Ask the user to check the city, municipality, or province."
            )
        if not pool:
            raise LookupError("No boundary rows are loaded.")

        choices = [record["display_n"] for record in pool]
        found = process.extract(
            needle,
            choices,
            scorer=fuzz.token_set_ratio,
            limit=max(limit * 3, 8),
            processor=None,
        )
        matches = []
        for _choice, score, index in found:
            if score < 75:
                continue
            matches.append(_match_from(pool[index], int(score)))
            if len(matches) >= limit:
                break
        if not matches:
            return []
        return _prefer_unique(matches)

    def geojson_for(self, match):
        found = self.geojson_for_many([match])
        return found.get(match.code)

    def geojson_for_many(self, matches):
        pending = []
        found = {}
        for match in matches:
            cached = self._geom_cache.get(match.code)
            if cached is not None:
                found[match.code] = cached
            else:
                pending.append(match)
        grouped = {}
        for match in pending:
            grouped.setdefault(match.path, []).append(match)
        for path, group in grouped.items():
            for code, feature in _read_group(path, group).items():
                self._geom_cache[code] = feature
                found[code] = feature
        while len(self._geom_cache) > 64:
            self._geom_cache.pop(next(iter(self._geom_cache)))
        return found

    def get_by_code(self, code):
        self._ensure()
        for rows in self._indexes.values():
            for record in rows:
                if record["code"] == code:
                    return _match_from(record, 100)
        return None

    def _ensure(self):
        signature = _file_signature()
        with self._lock:
            if signature == self._signature and self._indexes:
                return
            indexes = {}
            missing = []
            sources = _resolve_sources()
            for level in LEVELS:
                path = sources.get(level)
                combined = sources.get("combined")
                if path is None and combined is None:
                    missing.append(level)
                    indexes[level] = []
                    continue
                try:
                    indexes[level] = _load_level(level, path, combined)
                except Exception:
                    log.exception("failed to load %s boundaries", level)
                    indexes[level] = []
                    missing.append(level)
            self._indexes = indexes
            self._missing = missing
            self._signature = signature
            self._geom_cache = {}
            log.info("boundary index: %s", _format_summary(indexes))


def _format_summary(indexes):
    parts = []
    for level in LEVELS:
        rows = indexes.get(level) or []
        parts.append(f"{level} ({len(rows)})" if rows else f"{level} (missing)")
    return ", ".join(parts)


def _prefer_unique(matches):
    if len(matches) < 2:
        return matches
    top, second = matches[0], matches[1]
    if top.score >= 90 and top.score - second.score >= 8:
        return [top]
    return matches


def _match_from(record, score):
    return Match(
        code=record["code"],
        level=record["level"],
        name=record["name"],
        display=record["display"],
        parents=list(record["parents"]),
        score=score,
        bbox=record["bbox"],
        area_ha=record["area_ha"],
        path=record["path"],
        filters=list(record["filters"]),
        ordinal=record["ordinal"],
    )


def _parent_ok(record, parent):
    from rapidfuzz import fuzz

    want = normalize_text(parent)
    if not want:
        return True
    for value in record["parents"]:
        have = normalize_text(value)
        if not have:
            continue
        if want in have or have in want:
            return True
        # Single-character differences such as Makati and Makato should not match.
        if fuzz.ratio(want, have) >= 92:
            return True
    return False


def _file_signature():
    found = []
    for directory in boundary_dirs():
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.parquet")):
            stat = path.stat()
            found.append((str(path), stat.st_mtime, stat.st_size))
    return tuple(found)


def _resolve_sources():
    found = {}
    for directory in boundary_dirs():
        if not directory.is_dir():
            continue
        for level, names in FILE_CANDIDATES.items():
            if level in found:
                continue
            for name in names:
                path = directory / name
                if path.is_file():
                    found[level] = path
                    break
    if "combined" not in found:
        for directory in boundary_dirs():
            path = directory / COMBINED_FILENAME
            if path.is_file():
                found["combined"] = path
                break
    return found


def _load_level(level, path, combined):
    import pyarrow.parquet as pq

    if path is not None:
        columns = _columns_for(pq.read_schema(path).names, level, combined=False)
        table = pq.read_table(path, columns=columns)
        return _records_from_table(table, level, path, combined=False)
    columns = _columns_for(pq.read_schema(combined).names, level, combined=True)
    table = pq.read_table(combined, columns=columns)
    return _records_from_table(table, level, combined, combined=True)


def _columns_for(names, level, combined):
    present = set(names)
    if GENERIC_NAME in present:
        wanted = [GENERIC_NAME, GENERIC_CODE, GENERIC_PARENT_NAME, GENERIC_LEVEL, AREA_COLUMN, BBOX_COLUMN]
    elif PH_NAME_COLUMN[level] in present:
        wanted = [
            PH_NAME_COLUMN[level],
            *PH_PARENT_COLUMNS[level],
            PH_ID_COLUMN,
            AREA_COLUMN,
            BBOX_COLUMN,
        ]
    else:
        raise ValueError(
            f"Unrecognized columns for {level}. Expected '{GENERIC_NAME}' or '{PH_NAME_COLUMN[level]}'."
        )
    if combined and GENERIC_LEVEL not in wanted:
        wanted.append(GENERIC_LEVEL)
    return [column for column in wanted if column in present]


def _records_from_table(table, level, path, combined):
    names = set(table.column_names)
    mode = "generic" if GENERIC_NAME in names else "ph"
    rows = _table_rows(table)
    records = []
    seen = {}
    path_text = str(path)
    for row in rows:
        if combined and mode == "generic":
            row_level = normalize_level(row.get(GENERIC_LEVEL))
            if row_level != level:
                continue
        built = _record_from_row(row, level, mode, names)
        if built is None:
            continue
        code = built["code"]
        ordinal = seen.get(code, 0)
        seen[code] = ordinal + 1
        if ordinal:
            code = f"{code}|{ordinal}"
        built["code"] = code
        built["ordinal"] = ordinal
        built["path"] = path_text
        built["level"] = level
        records.append(built)
    return records


def _table_rows(table):
    if BBOX_COLUMN not in table.column_names:
        return table.to_pylist()
    bbox = table.column(BBOX_COLUMN).combine_chunks()
    flat = table.drop([BBOX_COLUMN]).to_pylist()
    try:
        xmin = bbox.field("xmin").to_pylist()
        ymin = bbox.field("ymin").to_pylist()
        xmax = bbox.field("xmax").to_pylist()
        ymax = bbox.field("ymax").to_pylist()
    except Exception:
        return table.to_pylist()
    for index, row in enumerate(flat):
        row["bbox"] = [xmin[index], ymin[index], xmax[index], ymax[index]]
    return flat


def _record_from_row(row, level, mode, names):
    if mode == "ph":
        name_col = PH_NAME_COLUMN[level]
        name = _clean(row.get(name_col))
        if not name:
            return None
        parent_pairs = []
        for column in PH_PARENT_COLUMNS[level]:
            value = _clean(row.get(column))
            if value:
                parent_pairs.append((column, value))
        raw_id = row.get(PH_ID_COLUMN) if PH_ID_COLUMN in names else None
        if _usable_id(raw_id):
            code = f"{level}|{int(raw_id)}"
            filters = [(PH_ID_COLUMN, "==", int(raw_id))]
        else:
            code = "|".join([level, name, *[value for _col, value in parent_pairs]])
            filters = [(name_col, "==", name), *[(col, "==", value) for col, value in parent_pairs]]
    else:
        name = _clean(row.get(GENERIC_NAME))
        if not name:
            return None
        parent = _clean(row.get(GENERIC_PARENT_NAME))
        parent_pairs = [(GENERIC_PARENT_NAME, parent)] if parent else []
        raw_code = _clean(row.get(GENERIC_CODE))
        if raw_code:
            code = f"{level}|{raw_code}"
            filters = [(GENERIC_CODE, "==", raw_code)]
        else:
            code = "|".join([level, name, *([parent] if parent else [])])
            filters = [(GENERIC_NAME, "==", name)]
            if parent:
                filters.append((GENERIC_PARENT_NAME, "==", parent))
    parents = [value for _col, value in parent_pairs]
    bbox = _bbox_from_row(row)
    if bbox and any(value is None for value in bbox):
        bbox = None
    area = row.get(AREA_COLUMN)
    try:
        area = float(area) if area is not None else None
    except (TypeError, ValueError):
        area = None
    return {
        "code": code,
        "name": name,
        "display": ", ".join([name, *parents]),
        "display_n": normalize_text(", ".join([name, *parents])),
        "parents": parents,
        "filters": filters,
        "bbox": [float(value) for value in bbox] if bbox else None,
        "area_ha": area,
        "ordinal": 0,
    }


def _clean(value):
    if value is None:
        return ""
    return str(value).strip()


def _usable_id(value):
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float) and value.is_integer():
        return True
    return False


def _bbox_from_row(row):
    bbox = row.get("bbox")
    if isinstance(bbox, dict):
        bbox = [bbox.get("xmin"), bbox.get("ymin"), bbox.get("xmax"), bbox.get("ymax")]
    nested = row.get(BBOX_COLUMN)
    if not bbox and isinstance(nested, dict):
        bbox = [nested.get("xmin"), nested.get("ymin"), nested.get("xmax"), nested.get("ymax")]
    if not bbox and all(key in row for key in ("xmin", "ymin", "xmax", "ymax")):
        bbox = [row["xmin"], row["ymin"], row["xmax"], row["ymax"]]
    return bbox


def _read_group(path, group):
    import pyarrow.parquet as pq
    from shapely import wkb
    from shapely.geometry import mapping

    columns = {GEOMETRY_COLUMN}
    disjunction = []
    for match in group:
        for column, _op, _value in match.filters:
            columns.add(column)
        if match.filters:
            disjunction.append(list(match.filters))
    table = pq.read_table(
        path,
        columns=list(columns),
        filters=disjunction or None,
    )
    rows = table.to_pylist()
    found = {}
    for match in group:
        hits = [row for row in rows if _row_matches(row, match.filters)]
        if not hits:
            continue
        index = match.ordinal if match.ordinal < len(hits) else 0
        blob = hits[index].get(GEOMETRY_COLUMN)
        if not blob:
            continue
        geom = _simplify(wkb.loads(blob))
        found[match.code] = {
            "type": "Feature",
            "geometry": mapping(geom),
            "properties": {"name": match.display, "level": match.level},
        }
    return found


def _row_matches(row, filters):
    for column, _op, value in filters:
        have = row.get(column)
        if isinstance(have, float) and isinstance(value, int) and have.is_integer():
            have = int(have)
        if have != value:
            return False
    return True


def _simplify(geom):
    from shapely.geometry import mapping

    tolerance = 0.0003
    current = geom
    for _ in range(6):
        candidate = current.simplify(tolerance, preserve_topology=True)
        if candidate.is_empty:
            candidate = current
        encoded = json.dumps(mapping(candidate), separators=(",", ":"))
        if len(encoded) <= 350_000 or tolerance >= 0.02:
            return candidate
        tolerance *= 2.5
        current = candidate
    return current


catalog = Catalog()
