"""Account page, Checkout, the billing portal, and the Stripe webhook."""

import logging

from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from accounts.supabase_auth import ensure_session
from subscription.access import page_flags
from subscription.allowance import PREMIUM_MONTHLY_TOKENS
from subscription.ledger import LedgerError, load_account, recent_usage
from subscription.stripe_billing import (
    BillingError,
    handle_webhook,
    price_label,
    start_checkout,
    start_portal,
    stripe_configured,
)

log = logging.getLogger("subscription.views")

SOURCE_URL = "https://github.com/junealexis13/openchatgis"

_KIND_LABELS = {
    "chat": "Chat",
    "resolve_boundary": "Boundary lookup",
    "compute_index": "Index",
    "compute_composite": "Composite",
    "map_flood": "Flood map",
    "ask_user": "Question",
}


@ensure_csrf_cookie
@require_GET
def account_page(request):
    account = ensure_session(request)
    if account is None:
        return redirect("/sign-in")
    user_id = account.get("id") or ""
    try:
        record = load_account(user_id)
        usage = recent_usage(user_id)
        storage_ok = True
    except LedgerError:
        record = {
            "plan": "basic",
            "status": "none",
            "stripe_customer_id": "",
            "current_period_end": None,
            "remaining": 0,
            "allowance": 0,
            "period_end": None,
        }
        usage = []
        storage_ok = False
    flags = page_flags(user_id) if storage_ok else {"hosted_model": False, "hosted_gee": False}
    premium = record["plan"] == "premium" and record["status"] in {"active", "past_due"}
    return render(
        request,
        "account.html",
        {
            "source_url": SOURCE_URL,
            "page": "account",
            "email": account.get("email") or "",
            "premium": premium,
            "plan_label": "Premium" if premium else "Basic",
            "status_note": _status_note(record),
            "remaining": record["remaining"],
            "allowance": record["allowance"] or (PREMIUM_MONTHLY_TOKENS if premium else 0),
            "period_label": _when(record["current_period_end"] or record["period_end"]),
            "hosted_model": flags["hosted_model"],
            "hosted_gee": flags["hosted_gee"],
            "model_note": _model_note(flags["hosted_model"]),
            "gee_note": _gee_note(flags["hosted_gee"]),
            "usage": [_usage_row(row) for row in usage],
            "can_upgrade": storage_ok and stripe_configured() and not premium,
            "can_manage": storage_ok and stripe_configured() and bool(record["stripe_customer_id"]),
            "price_label": price_label() if stripe_configured() else "5 USD per month",
            "notice": _notice(request, storage_ok),
            "monthly_tokens": PREMIUM_MONTHLY_TOKENS,
        },
    )


@require_POST
def billing_checkout(request):
    account = ensure_session(request)
    if account is None:
        return redirect("/sign-in")
    user_id = account.get("id") or ""
    try:
        record = load_account(user_id)
    except LedgerError:
        return redirect("/account?checkout=unavailable")
    if record["plan"] == "premium" and record["status"] in {"active", "past_due"}:
        return redirect("/account")
    try:
        url = start_checkout(user_id, account.get("email") or "", _origin(request))
    except BillingError:
        return redirect("/account?checkout=unavailable")
    return redirect(url)


@require_POST
def billing_portal(request):
    account = ensure_session(request)
    if account is None:
        return redirect("/sign-in")
    try:
        url = start_portal(account.get("id") or "", _origin(request))
    except BillingError:
        return redirect("/account?checkout=unavailable")
    return redirect(url)


@csrf_exempt
@require_POST
def billing_webhook(request):
    # Signature verification is the authenticity check. Restrict this path to
    # Stripe's published addresses on the reverse proxy when one is in front.
    try:
        handle_webhook(request.body, request.META.get("HTTP_STRIPE_SIGNATURE", ""))
    except BillingError as exc:
        message = str(exc)
        status = 400 if "signature" in message.lower() or "payload" in message.lower() else 500
        if status == 500:
            log.info("stripe webhook failed")
        return HttpResponse(status=status)
    return JsonResponse({"received": True})


def _origin(request):
    return request.build_absolute_uri("/").rstrip("/")


def _notice(request, storage_ok):
    if not storage_ok:
        return "The plan could not be loaded. Try again in a moment."
    checkout = request.GET.get("checkout")
    if checkout == "success":
        return "Payment received. The plan updates when Stripe confirms it. Refresh if it still says Basic."
    if checkout == "cancel":
        return "Checkout was canceled. No charge was made."
    if checkout == "unavailable":
        return "Payments are not available right now."
    return ""


def _status_note(record):
    if record["status"] == "past_due":
        return "The last payment did not go through. Hosted tokens still work until the subscription ends. Update the card in billing."
    if record["status"] == "suspended":
        return "Hosted access is paused because of a refund or a dispute."
    if record["status"] == "canceled":
        return "The subscription has ended."
    return ""


def _model_note(hosted):
    if hosted:
        return "Chat uses gpt-6-luna with the site key while tokens remain."
    return "Chat uses the API key saved in this browser."


def _gee_note(hosted):
    if hosted:
        return "Map requests use the site Earth Engine service account while tokens remain."
    return "Map requests use the Earth Engine login saved in this browser."


def _usage_row(row):
    created = row["created_at"]
    when = created.strftime("%d %b %Y %H:%M UTC") if created is not None else ""
    return {
        "label": _KIND_LABELS.get(row["kind"], row["kind"]),
        "tokens": row["tokens"],
        "ok": row["ok"],
        "hosted": row["hosted"],
        "when": when,
    }


def _when(value):
    if value is None:
        return ""
    return value.strftime("%d %b %Y")
