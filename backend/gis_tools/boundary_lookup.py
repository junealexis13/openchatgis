"""Find a Philippines admin boundary by name."""

from pydantic import BaseModel, Field

from gis_tools.base import ToolError, ToolResult, ToolSpec
from gis_tools.boundaries import catalog
from gis_tools.registry import register


class BoundaryArgs(BaseModel):
    query: str = Field(description="Place name to find, such as a barangay, city, or province.")
    level: str | None = Field(
        default=None,
        description="Optional level: region, province, municipality, or barangay. Use municipality for a city.",
    )
    parent: str | None = Field(
        default=None,
        description="City, municipality, province, or region the place sits in, if the user named one.",
    )


def _run(args, _ctx):
    try:
        matches = catalog.search(args.query, level=args.level, parent=args.parent)
    except (FileNotFoundError, LookupError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    if not matches:
        raise ToolError(
            f"No boundary matched '{args.query}'. Ask the user for the municipality or province."
        )
    features = []
    geojsons = catalog.geojson_for_many(matches)
    lines = []
    for index, match in enumerate(matches, start=1):
        info = match.public()
        area = f" area_ha={info['area_ha']}" if "area_ha" in info else ""
        bbox = f" bbox={info['bbox']}" if "bbox" in info else ""
        lines.append(
            f"{index}. code={info['code']} display={info['display']} level={info['level']} score={info['score']}{area}{bbox}"
        )
        feature = geojsons.get(match.code)
        if feature:
            features.append(feature)
    prompt = None
    if len(matches) == 1:
        advice = (
            "One match. If the user wants an index or a composite and did not give a date, "
            "call ask_user with kind date. Do not guess a date. "
            "If they already gave a date, call compute_index or compute_composite with this code. "
            "If this is a flood request, call map_flood once with this code. "
            "Pass a date only when the user already named it. "
            "That call shows one form for the flood date, the dry reference date, "
            "the search window, and the backscatter threshold. Stop after it. Do not call ask_user."
        )
    else:
        advice = (
            "More than one match. Buttons are on screen for each place. "
            "Stop and wait. Do not pick one. Do not call ask_user. "
            "Do not call compute_index, compute_composite, or map_flood until they choose."
        )
        prompt = {
            "type": "choice",
            "label": "Which place do you mean?",
            "options": [
                {
                    "label": f"{match.level}: {match.display}",
                    "value": f"{match.level}: {match.display}",
                }
                for match in matches
            ],
        }
    layers = []
    if features:
        layers.append(
            {
                "type": "geojson",
                "geojson": {"type": "FeatureCollection", "features": features},
                "fit": True,
                "style": {"color": "#eceae4", "weight": 2, "fill": False},
            }
        )
    header = f"resolve_boundary returned {len(matches)} match(es) for '{args.query}'."
    return ToolResult(
        text=header + "\n" + "\n".join(lines) + "\n" + advice,
        map_layers=layers,
        prompt=prompt,
    )


register(
    ToolSpec(
        name="resolve_boundary",
        description=(
            "Look up a Philippines administrative boundary by name. "
            "Returns candidate places with a code to pass to other tools. "
            "Use this before any index or composite request."
        ),
        args_model=BoundaryArgs,
        run=_run,
    )
)
