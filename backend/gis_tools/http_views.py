"""HTTP twin of the tool registry: GET /api/tools and POST /api/tools/<name>."""

import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from gee.credentials import service_account_text
from gis_tools.base import ToolContext
from gis_tools.registry import all_tools, call, get

_MAX_BODY = 2_000_000
_CONTEXT_KEYS = {"gee_refresh_token", "gee_project", "gee_service_account", "arguments"}


@csrf_exempt
@require_GET
def tools_view(request):
    return JsonResponse(
        {
            "tools": [
                {
                    "name": spec.name,
                    "description": spec.description,
                    "input_schema": spec.input_schema,
                }
                for spec in all_tools()
            ]
        }
    )


@csrf_exempt
@require_POST
def tool_call_view(request, name):
    if len(request.body) > _MAX_BODY:
        return JsonResponse({"error": "request too large"}, status=413)
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"error": "invalid json"}, status=400)
    if get(name) is None:
        return JsonResponse({"error": f"Unknown tool '{name}'."}, status=404)
    if isinstance(body.get("arguments"), dict):
        args = body["arguments"]
    else:
        args = {key: value for key, value in body.items() if key not in _CONTEXT_KEYS}
    ctx = ToolContext(
        gee_refresh_token=str(body.get("gee_refresh_token") or ""),
        gee_project=str(body.get("gee_project") or ""),
        gee_service_account=service_account_text(body.get("gee_service_account")),
    )
    result = call(name, args, ctx)
    body = {"ok": result.ok, "text": result.text, "map_layers": result.map_layers}
    if result.prompt:
        body["prompt"] = result.prompt
    return JsonResponse(body, status=200 if result.ok else 400)
