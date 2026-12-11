"""Short tool-calling loop. LangChain supplies the model and message types.

Map layers are emitted as events and are not fed back to the model, so a
boundary polygon never lands in the prompt.
"""

import json
import uuid

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

from gee.credentials import connection_note
from gis_tools.base import ToolContext, ToolResult
from gis_tools.boundaries import catalog
from gis_tools.registry import all_tools, call
from llm.providers import build_model

_MAX_ROUNDS = 8

_SYSTEM = """You are openchatgis, a GIS assistant. The user is looking at a map canvas, with the chat below it.

Rules:
- Use resolve_boundary for any place. Never invent coordinates, names, or codes.
- Pass level when the user states one (barangay, municipality, city, province, region). City means municipality.
- Pass parent when the user names the city, municipality, or province a place sits in.
- If resolve_boundary returns more than one match, the inputs panel shows a button for each place. Stop. Do not pick one. Do not call ask_user for that choice. Do not call compute_index, compute_composite, or map_flood yet.
- Indices call compute_index. Vegetation: ndvi, evi, savi, mvi, cmri, mmri, lai. Moisture: ndmi, msi, nmdi. Water: mndwi, ndwi, awei. Physical assessment: ndbi, isa. ndwi is McFeeters (green and near-infrared). ndmi is moisture, including Gao NDWI. awei is AWEIsh. isa is the optical built-up index; ibi means isa. lai, ndbi, and isa are those keys when the user names them. If the user asks for a mangrove index and does not name mvi, cmri, or mmri, call ask_user with kind choice and those three labels. Do not guess which mangrove index. Composites are rgb, false_color, agriculture, and geology. Call compute_composite. rgb is true color. false_color is near-infrared, red, and green.
- Flood, Sentinel-1, or SAR requests call map_flood after resolve_boundary, in the same turn when there is one match. It works at every admin level. Do not use compute_index or compute_composite for a flood. Do not ask the user to choose a sensor, an orbit, or a polarization. Do not call ask_user for a flood. Do not ask for flood inputs in prose. Permanent water and steep slopes are removed by the tool.
- The first map_flood call shows one form in the inputs panel for every input at once: flood date (after_date), dry reference date (before_date), search window (window_days), and difference threshold (difference_threshold). Pass a date only when the user already named it, so the form can show that date. Leave the other date empty. Leave window_days and difference_threshold unset unless the user already named them. Then stop. The form is the whole question. Do not compute yet and do not ask one field at a time.
- When the user submits that form, the message lists Flood date, Dry reference date, Search window, and Difference threshold. Call resolve_boundary if you need the code again, then one map_flood with all four values. That call computes the map. Do not ask again.
- If the user wants an index or a composite and did not give a date, call ask_user with kind date. Do not guess a date. Do not ask for it in prose.
- Use ask_user for any other question that needs a choice, a yes or no, or a single number. The inputs panel draws the control. After ask_user, stop and wait.
- Call compute_index, compute_composite, or map_flood only with a code resolve_boundary returned in this turn. An index or a composite also needs a date the user supplied.
- The account chooses the satellite for each level, separately for an index and for a composite, and it sets the cloud-cover limit and the cloud mask. Do not ask the user to pick a satellite. Pass sensor only when they name one. Pass max_cloud only when they name a cloud percentage. Otherwise leave both unset. Flood mapping always uses Sentinel-1 descending VH. Pass difference_threshold when the flood form includes one, or when the user names a ratio. Otherwise leave it unset so the account default is used. The usual ratio is 1.15.
- The map updates from the tools. Do not paste tile URLs or codes.
- Write plain sentences. No markdown, no bullet lists, no tables.
- If a tool returns an error, say what went wrong and what the user can do next.
"""


def run_agent(
    *,
    messages,
    provider,
    model,
    api_key,
    base_url,
    gee_refresh_token,
    gee_project,
    gee_service_account="",
    lookup=None,
    meter=None,
):
    llm = build_model(provider, model, api_key, base_url)
    specs = all_tools()
    bound = llm.bind_tools(_langchain_tools(specs))
    ctx = ToolContext(
        gee_refresh_token=gee_refresh_token or "",
        gee_project=gee_project or "",
        gee_service_account=gee_service_account or "",
        lookup=lookup,
    )
    if meter is not None:
        note = meter.connection_note(ctx)
    else:
        note = connection_note(ctx.gee_refresh_token, ctx.gee_project, ctx.gee_service_account)
    system = (
        _SYSTEM
        + "\nBoundary files: "
        + catalog.summary()
        + "\n"
        + note
    )
    lc_messages = [SystemMessage(content=system)]
    for message in messages:
        if message["role"] == "user":
            lc_messages.append(HumanMessage(content=message["content"]))
        elif message["role"] == "assistant":
            lc_messages.append(AIMessage(content=message["content"]))

    answered = False
    for _round in range(_MAX_ROUNDS):
        gathered = None
        try:
            for chunk in bound.stream(lc_messages):
                piece = message_text(chunk)
                if piece:
                    yield ("token", {"text": piece})
                gathered = chunk if gathered is None else gathered + chunk
        except Exception:
            if gathered is not None:
                raise
            gathered = bound.invoke(lc_messages)
            piece = message_text(gathered)
            if piece:
                yield ("token", {"text": piece})

        calls = tool_calls_of(gathered)
        if not calls:
            answered = True
            break

        lc_messages.append(AIMessage(content=message_text(gathered), tool_calls=calls))
        waiting = False
        for spec_call in calls:
            if waiting:
                break
            args = spec_call["args"]
            if spec_call["name"] == "map_flood":
                args = dict(args)
                args["confirmed"] = _flood_form_submitted(messages)
            if meter is not None:
                ctx_for_call, event_id, blocked = meter.before_tool(spec_call["name"], args, ctx)
            else:
                ctx_for_call, event_id, blocked = ctx, None, None
            start = {"name": spec_call["name"], "state": "start"}
            if spec_call["name"] == "map_flood" and not args.get("confirmed"):
                start["label"] = "asking for flood inputs"
            yield ("tool", start)
            if blocked:
                result = ToolResult(text=blocked, ok=False)
            else:
                result = call(spec_call["name"], args, ctx_for_call)
                if meter is not None:
                    meter.after_tool(event_id, result)
            if result.prompt:
                waiting = True
                state = "wait"
            elif result.ok:
                state = "done"
            else:
                state = "error"
            yield (
                "tool",
                {
                    "name": spec_call["name"],
                    "state": state,
                    "detail": result.text[:400],
                },
            )
            if result.map_layers:
                yield ("map", {"layers": result.map_layers})
            if result.prompt:
                yield ("prompt", result.prompt)
            lc_messages.append(
                ToolMessage(content=result.text, tool_call_id=spec_call["id"])
            )
        if waiting:
            answered = True
            break

    if not answered:
        yield ("token", {"text": "Stopped after 8 tool rounds."})
    yield ("done", {})


def _langchain_tools(specs):
    tools = []
    for spec in specs:
        def _unused(**_kwargs):
            return ""

        _unused.__name__ = spec.name
        tools.append(
            StructuredTool.from_function(
                func=_unused,
                name=spec.name,
                description=spec.description,
                args_schema=spec.args_model,
            )
        )
    return tools


def _flood_form_submitted(messages):
    """True only when the latest user message is the one flood form."""
    last = ""
    for message in reversed(messages or []):
        if message.get("role") == "user":
            last = message.get("content") or ""
            break
    required = (
        "Flood date:",
        "Dry reference date:",
        "Search window:",
    )
    if not all(part in last for part in required):
        return False
    return "Difference threshold:" in last or "Backscatter threshold:" in last


def message_text(message):
    if message is None:
        return ""
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            if block.get("type") in (None, "text"):
                parts.append(block.get("text") or "")
        else:
            text = getattr(block, "text", None)
            if text:
                parts.append(str(text))
    return "".join(parts)


def tool_calls_of(message):
    raw = getattr(message, "tool_calls", None) or []
    calls = []
    for call in raw:
        if isinstance(call, dict):
            name = call.get("name")
            args = call.get("args")
            call_id = call.get("id")
        else:
            name = getattr(call, "name", None)
            args = getattr(call, "args", None)
            call_id = getattr(call, "id", None)
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        if not name:
            continue
        calls.append({"name": name, "args": args, "id": call_id or str(uuid.uuid4())})
    return calls
