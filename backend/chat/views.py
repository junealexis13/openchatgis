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

from accounts.supabase_auth import account_flags, ensure_session, guest_key, lookup_for_session
from chat.agent import run_agent
from gee.credentials import secret_values, service_account_text
from gis_tools.base import scrub
from llm.providers import OPENAI_MODELS, PROVIDERS, build_model, public_providers

log = logging.getLogger("chat")

_MAX_BODY = 1_000_000
SOURCE_URL = "https://github.com/junealexis13/openchatgis"


@ensure_csrf_cookie
def index(request):
    account = ensure_session(request)
    return render(
        request,
        "index.html",
        {
            "source_url": SOURCE_URL,
            "signed_in": account is not None,
            "account_email": (account or {}).get("email", ""),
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
    return {
        "contact": contact,
        "source_url": SOURCE_URL,
    }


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
    flags = await sync_to_async(account_flags)(user["id"])
    if flags["is_guest"]:
        api_key = guest_key()
        if not api_key:
            return JsonResponse({"error": "Guest access is not available right now."}, status=503)
        provider = "openai"
        base_url = ""
        if model not in OPENAI_MODELS:
            model = PROVIDERS["openai"]["default_model"]
    elif not api_key:
        return JsonResponse({"error": "API key is required."}, status=400)
    try:
        build_model(provider, model, api_key, base_url)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    async def generate():
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def worker():
            try:
                for event, data in run_agent(
                    messages=messages,
                    provider=provider,
                    model=model,
                    api_key=api_key,
                    base_url=base_url,
                    gee_refresh_token=gee_token,
                    gee_project=gee_project,
                    gee_service_account=gee_sa,
                    lookup=lookup,
                ):
                    asyncio.run_coroutine_threadsafe(queue.put((event, data)), loop).result()
            except Exception as exc:
                message = _error_text(
                    exc,
                    api_key,
                    *secret_values(gee_token, gee_sa),
                )
                log.error("chat failed: %s", message)
                asyncio.run_coroutine_threadsafe(
                    queue.put(("error", {"message": message})),
                    loop,
                ).result()
            finally:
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
