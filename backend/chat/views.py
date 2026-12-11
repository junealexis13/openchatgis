"""Chat page and the SSE endpoint.

The API key and Earth Engine credential are read from the JSON body and
are not written to disk or to the log.
"""

import asyncio
import json
import logging
import os
import threading

from asgiref.sync import sync_to_async
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie

from accounts.supabase_auth import ensure_session, lookup_for_session
from chat.agent import run_agent
from gee.credentials import secret_values, service_account_text
from gis_tools.base import ToolContext, scrub
from llm.providers import build_model, public_providers
from subscription.access import AccessError, Meter, page_flags

log = logging.getLogger("chat")

_MAX_BODY = 1_000_000
SOURCE_URL = "https://github.com/junealexis13/openchatgis"


@ensure_csrf_cookie
def index(request):
    account = ensure_session(request)
    flags = {"hosted_model": False, "hosted_gee": False}
    if account is not None:
        flags = page_flags(account.get("id") or "")
    return render(
        request,
        "index.html",
        {
            "source_url": SOURCE_URL,
            "signed_in": account is not None,
            "account_email": (account or {}).get("email", ""),
            "hosted_model": flags["hosted_model"],
            "hosted_gee": flags["hosted_gee"],
        },
    )


def privacy_view(request):
    context = _legal_context()
    context["page"] = "privacy"
    return render(request, "privacy.html", context)


def terms_view(request):
    context = _legal_context()
    context["page"] = "terms"
    return render(request, "terms.html", context)


def _legal_context():
    contact = os.environ.get("LEGAL_CONTACT", "June Alexis").strip() or "June Alexis"
    return {"contact": contact, "source_url": SOURCE_URL}


def providers_view(request):
    return JsonResponse({"providers": public_providers()})


@csrf_exempt
async def chat_view(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST only"}, status=405)
    if await sync_to_async(ensure_session)(request) is None:
        return JsonResponse({"error": "Sign in required."}, status=401)
    raw = request.body
    if len(raw) > _MAX_BODY:
        return JsonResponse({"error": "request too large"}, status=413)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "invalid json"}, status=400)

    api_key = "".join(str(payload.get("api_key") or "").split())
    provider = str(payload.get("provider") or "")
    model = str(payload.get("model") or "")
    base_url = str(payload.get("base_url") or "")
    gee_token = str(payload.get("gee_refresh_token") or "")
    gee_sa = service_account_text(payload.get("gee_service_account"))
    gee_project = str(payload.get("gee_project") or "")
    messages = _clean_messages(payload.get("messages"))
    if not messages or messages[-1]["role"] != "user":
        return JsonResponse({"error": "Send a user message."}, status=400)
    lookup = await sync_to_async(lookup_for_session)(request)
    user = await sync_to_async(ensure_session)(request)
    if user is None:
        return JsonResponse({"error": "Sign in required."}, status=401)

    def _open_meter():
        return Meter(
            (user or {}).get("id") or "",
            ToolContext(
                gee_refresh_token=gee_token,
                gee_project=gee_project,
                gee_service_account=gee_sa,
                lookup=lookup,
            ),
        )

    meter = await sync_to_async(_open_meter)()
    try:
        started = await sync_to_async(meter.begin_chat)(provider, model, api_key, base_url)
    except AccessError as exc:
        return JsonResponse({"error": str(exc)}, status=402)
    try:
        build_model(started.provider, started.model, started.api_key, started.base_url)
    except ValueError as exc:
        await sync_to_async(meter.fail_chat)(started.event_id)
        return JsonResponse({"error": str(exc)}, status=400)

    async def generate():
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def worker():
            failed = False
            try:
                for event, data in run_agent(
                    messages=messages,
                    provider=started.provider,
                    model=started.model,
                    api_key=started.api_key,
                    base_url=started.base_url,
                    gee_refresh_token=gee_token,
                    gee_project=gee_project,
                    gee_service_account=gee_sa,
                    lookup=lookup,
                    meter=meter,
                ):
                    asyncio.run_coroutine_threadsafe(queue.put((event, data)), loop).result()
            except Exception as exc:
                failed = True
                message = _error_text(
                    exc,
                    api_key,
                    started.api_key,
                    *meter.secret_materials(),
                    *secret_values(gee_token, gee_sa),
                )
                log.error("chat failed: %s", message)
                asyncio.run_coroutine_threadsafe(
                    queue.put(("error", {"message": message})),
                    loop,
                ).result()
            finally:
                if failed:
                    meter.fail_chat(started.event_id)
                asyncio.run_coroutine_threadsafe(queue.put(None), loop).result()

        threading.Thread(target=worker, daemon=True).start()
        yield ":" + (" " * 2048) + "\n\n"
        while True:
            item = await queue.get()
            if item is None:
                break
            event, data = item
            yield f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"

    response = StreamingHttpResponse(generate(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


def _error_text(exc, *secrets):
    texts = []
    current = exc
    seen = set()
    while current is not None and id(current) not in seen and len(texts) < 3:
        seen.add(id(current))
        text = scrub(current, *secrets).strip()
        if text and text not in texts:
            texts.append(text)
        current = current.__cause__ or current.__context__
    return " — ".join(texts)[:400] or "Chat failed."


def _clean_messages(raw):
    if not isinstance(raw, list):
        return []
    cleaned = []
    for item in raw[-40:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        text = content.strip()
        if not text:
            continue
        cleaned.append({"role": role, "content": text[:20000]})
    return cleaned
