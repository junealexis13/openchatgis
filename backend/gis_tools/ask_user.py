"""On-screen question for the chat.

The model calls this instead of asking in prose. The chat draws buttons, a
date picker, a number field, or a yes/no pair, then waits for the answer.
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from gis_tools.base import ToolError, ToolResult, ToolSpec
from gis_tools.registry import register


class AskArgs(BaseModel):
    kind: Literal["choice", "date", "number", "confirm"] = Field(
        description="choice shows buttons, date shows a calendar, number shows a value field, confirm shows yes and no."
    )
    label: str = Field(description="One short question shown above the control.")
    options: list[str] | None = Field(
        default=None,
        description="Button labels for kind choice. Provide 2 to 8. Omit for other kinds.",
    )
    minimum: float | None = Field(default=None, description="Optional lower bound for kind number.")
    maximum: float | None = Field(default=None, description="Optional upper bound for kind number.")
    unit: str | None = Field(
        default=None,
        description="Optional unit shown beside a number, such as percent.",
    )

    @field_validator("kind", mode="before")
    @classmethod
    def _kind(cls, value):
        key = str(value or "").strip().casefold().replace("-", "").replace("_", "").replace(" ", "")
        aliases = {
            "choice": "choice",
            "choose": "choice",
            "select": "choice",
            "buttons": "choice",
            "date": "date",
            "calendar": "date",
            "number": "number",
            "numeric": "number",
            "confirm": "confirm",
            "yesno": "confirm",
            "boolean": "confirm",
        }
        found = aliases.get(key)
        if found is None:
            raise ValueError("kind must be choice, date, number, or confirm")
        return found

    @field_validator("label", mode="before")
    @classmethod
    def _label(cls, value):
        text = " ".join(str(value or "").split())
        if not text:
            raise ValueError("label is required")
        return text[:180]

    @field_validator("unit", mode="before")
    @classmethod
    def _unit(cls, value):
        if value is None:
            return None
        text = " ".join(str(value).split())
        return text[:24] or None


def _run(args, _ctx):
    if args.kind == "choice":
        options = _choice_options(args.options)
        prompt = {
            "type": "choice",
            "label": args.label,
            "options": [{"label": item, "value": item} for item in options],
        }
    elif args.kind == "date":
        prompt = {"type": "date", "label": args.label}
    elif args.kind == "number":
        if args.minimum is not None and args.maximum is not None and args.minimum > args.maximum:
            raise ToolError("minimum cannot be greater than maximum.")
        prompt = {"type": "number", "label": args.label}
        if args.minimum is not None:
            prompt["min"] = args.minimum
        if args.maximum is not None:
            prompt["max"] = args.maximum
        if args.unit:
            prompt["unit"] = args.unit
    else:
        prompt = {
            "type": "confirm",
            "label": args.label,
            "options": [
                {"label": "Yes", "value": "Yes"},
                {"label": "No", "value": "No"},
            ],
        }
    return ToolResult(
        text=(
            "The chat is showing the control for this question: "
            + args.label
            + " Stop and wait for the user's answer. Do not guess."
        ),
        prompt=prompt,
    )


def _choice_options(raw):
    found = []
    for item in raw or []:
        text = " ".join(str(item).split())
        if text and text not in found:
            found.append(text[:160])
    if len(found) < 2:
        raise ToolError("kind choice needs at least 2 options.")
    if len(found) > 8:
        raise ToolError("kind choice accepts at most 8 options.")
    return found


register(
    ToolSpec(
        name="ask_user",
        description=(
            "Ask the user with an on-screen control and wait. "
            "Use kind choice when they must pick one option. "
            "Use kind date when a calendar date is required. "
            "Use kind number when a single numeric value is required. "
            "Use kind confirm for a yes or no question. "
            "Do not also ask the question in prose. Do not guess the answer."
        ),
        args_model=AskArgs,
        run=_run,
    )
)
