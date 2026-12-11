"""App tokens included with Premium. These are not model tokens.

A typical index question is one chat turn plus one index, 9 tokens.
150 tokens is about 16 of those questions in a paid month.
"""

PREMIUM_MONTHLY_TOKENS = 150
PREMIUM_PRICE_CENTS = 500
PREMIUM_CURRENCY = "usd"
PRICE_LOOKUP_KEY = "openchatgis_premium_monthly"
HOSTED_PROVIDER = "openai"
HOSTED_MODEL = "gpt-6-luna"
CHAT_COST = 1

GEE_TOOLS = frozenset({"compute_index", "compute_composite", "map_flood"})

_TOOL_COSTS = {
    "resolve_boundary": 0,
    "ask_user": 0,
    "compute_index": 8,
    "compute_composite": 8,
    "map_flood": 15,
}


def tool_cost(name, args=None):
    """Tokens for one tool call. A form that does not run Earth Engine costs nothing."""
    args = args or {}
    if name == "map_flood":
        if not args.get("confirmed"):
            return 0
        if not str(args.get("after_date") or "").strip() or not str(args.get("before_date") or "").strip():
            return 0
        return _TOOL_COSTS["map_flood"]
    if name in {"compute_index", "compute_composite"}:
        if not str(args.get("date") or "").strip():
            return 0
        return _TOOL_COSTS[name]
    return _TOOL_COSTS.get(name, 0)
