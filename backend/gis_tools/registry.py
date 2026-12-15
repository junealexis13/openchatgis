"""Tool registry. Importing a tool module registers it.

Chat, HTTP, and MCP all go through `call` so a new tool is one file plus an
import in `ensure`.
"""

from gis_tools.base import ToolContext, ToolResult

_TOOLS = {}
_loaded = False


def register(spec):
    _TOOLS[spec.name] = spec
    return spec


def ensure():
    global _loaded
    if _loaded:
        return
    _loaded = True
    from gis_tools import ask_user  # noqa: F401
    from gis_tools import boundary_lookup  # noqa: F401
    from gis_tools import indices  # noqa: F401
    from gis_tools import composites  # noqa: F401
    from gis_tools import flood  # noqa: F401
    from gis_tools import standing_crop  # noqa: F401


def all_tools():
    ensure()
    return list(_TOOLS.values())


def get(name):
    ensure()
    return _TOOLS.get(name)


def call(name, args, ctx=None):
    spec = get(name)
    if spec is None:
        return ToolResult(text=f"Unknown tool '{name}'.", ok=False)
    return spec.run(args, ctx or ToolContext())
