"""Shared shape for every GIS tool.

A tool is a name, a description, a pydantic args model, and a run function.
The chat agent, the HTTP routes, and the MCP server all call ToolSpec.run.
"""

from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from gee.credentials import secret_values


def scrub(text, *secrets):
    cleaned = str(text)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(str(secret), "[redacted]")
    return cleaned


@dataclass
class ToolContext:
    gee_refresh_token: str = ""
    gee_project: str = ""
    gee_service_account: str = ""
    lookup: dict | None = None


@dataclass
class ToolResult:
    text: str
    map_layers: list = field(default_factory=list)
    ok: bool = True
    prompt: dict | None = None


class ToolError(Exception):
    pass


class ToolSpec:
    def __init__(self, name, description, args_model, run):
        self.name = name
        self.description = description
        self.args_model = args_model
        self._run = run

    @property
    def input_schema(self):
        schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        return schema

    def run(self, args, ctx=None):
        ctx = ctx or ToolContext()
        if not isinstance(self.args_model, type) or not issubclass(self.args_model, BaseModel):
            return ToolResult(text=f"{self.name} is misconfigured.", ok=False)
        try:
            parsed = self.args_model.model_validate(args or {})
        except ValidationError as exc:
            return ToolResult(
                text=f"Invalid arguments for {self.name}: {exc.errors()}",
                ok=False,
            )
        try:
            result = self._run(parsed, ctx)
        except ToolError as exc:
            return ToolResult(text=self._clean(exc, ctx), ok=False)
        except Exception as exc:
            return ToolResult(text=self._clean(f"{self.name} failed: {exc}", ctx), ok=False)
        if not isinstance(result, ToolResult):
            return ToolResult(text=str(result))
        result.text = self._clean(result.text, ctx, limit=8000)
        return result

    @staticmethod
    def _clean(text, ctx, limit=1500):
        return scrub(text, *secret_values(ctx.gee_refresh_token, ctx.gee_service_account))[:limit]
