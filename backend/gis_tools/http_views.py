"""HTTP twin of the tool registry: GET /api/tools and POST /api/tools/<name>."""

import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.supabase_auth import ensure_session, lookup_for_session
from gee.credentials import service_account_text
from gis_tools.base import ToolContext
from gis_tools.imagery import earth_engine_download_url, tiff_filename
from gis_tools.registry import all_tools, call, get
from subscription.access import Meter

_MAX_BODY = 2_000_000
_MAX_TIFF = 40 * 1024 * 1024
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
    user = ensure_session(request)
    if user is None:
        return JsonResponse({"error": "Sign in required."}, status=401)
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
    client_ctx = ToolContext(
        gee_refresh_token=str(body.get("gee_refresh_token") or ""),
        gee_project=str(body.get("gee_project") or ""),
        gee_service_account=service_account_text(body.get("gee_service_account")),
        lookup=lookup_for_session(request),
    )
    meter = Meter(user.get("id") or "", client_ctx)
    ctx, event_id, blocked = meter.before_tool(name, args, client_ctx)
    if blocked:
        return JsonResponse({"ok": False, "text": blocked, "map_layers": []}, status=402)
    result = call(name, args, ctx)
    meter.after_tool(event_id, result)
    body = {"ok": result.ok, "text": result.text, "map_layers": result.map_layers}
    if result.prompt:
        body["prompt"] = result.prompt
    return JsonResponse(body, status=200 if result.ok else 400)


@require_POST
def geotiff_view(request):
    """Stream a GeoTIFF that Earth Engine already prepared for this map."""
    if ensure_session(request) is None:
        return JsonResponse({"error": "Sign in required."}, status=401)
    if len(request.body) > 8000:
        return JsonResponse({"error": "request too large"}, status=413)
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "invalid json"}, status=400)
    url = earth_engine_download_url(payload.get("url"))
    if not url:
        return JsonResponse({"error": "That download link is not available."}, status=400)
    name = tiff_filename(payload.get("name"))
    try:
        upstream = _open_geotiff(url)
    except Exception:
        return JsonResponse({"error": "Earth Engine did not return the GeoTIFF."}, status=502)
    kind = str(upstream.headers.get("Content-Type") or "")
    if "json" in kind or kind.startswith("text/"):
        upstream.close()
        return JsonResponse({"error": "Earth Engine did not return the GeoTIFF."}, status=502)
    length = upstream.headers.get("Content-Length")
    if length and length.isdigit() and int(length) > _MAX_TIFF:
        upstream.close()
        return JsonResponse({"error": "That GeoTIFF is too large to download."}, status=413)

    def chunks():
        sent = 0
        try:
            while True:
                block = upstream.read(64 * 1024)
                if not block:
                    break
                sent += len(block)
                if sent > _MAX_TIFF:
                    break
                yield block
        finally:
            upstream.close()

    response = StreamingHttpResponse(chunks(), content_type="image/tiff")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _redirect_ok(newurl):
            raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _redirect_ok(value):
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        return False
    if host in {"earthengine.googleapis.com", "storage.googleapis.com"}:
        return True
    return host.endswith(".googleusercontent.com")


def _open_geotiff(url):
    opener = urllib.request.build_opener(_SafeRedirect)
    request = urllib.request.Request(url, headers={"Accept": "image/tiff,*/*"})
    return opener.open(request, timeout=180)
