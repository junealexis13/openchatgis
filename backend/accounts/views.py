"""Email and password sign-in against Supabase Auth.

Sign-up stores a short profile with the account and does not send a
confirmation email.
"""

import json

from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from accounts.supabase_auth import (
    account_flags,
    accounts_configured,
    auth_error_message,
    confirm_user_email,
    configured,
    create_confirmed_user,
    ensure_session,
    needs_confirmation,
    new_client,
    save_session,
    save_user_lookup,
    secret_key,
    user_metadata,
)
from gis_tools.indices import index_catalog
from gis_tools.lookup import coerce_lookup, factory_lookup, lookup_catalog

_MAX_BODY = 8_000
SIGNUP_ROLES = ("Student", "Researcher", "Government", "Private sector", "Other")
SOURCE_URL = "https://github.com/junealexis13/openchatgis"


@ensure_csrf_cookie
@require_GET
def account_page(request):
    account = ensure_session(request)
    if account is None:
        return redirect("/sign-in")
    return render(
        request,
        "account.html",
        {
            "source_url": SOURCE_URL,
            "page": "account",
            "email": account.get("email") or "",
        },
    )


@ensure_csrf_cookie
def signin_page(request):
    if ensure_session(request):
        return redirect("/")
    return render(request, "auth.html", {"configured": configured()})


@ensure_csrf_cookie
def signup_page(request):
    if ensure_session(request):
        return redirect("/")
    return render(
        request,
        "signup.html",
        {"configured": accounts_configured(), "roles": SIGNUP_ROLES},
    )


@require_http_methods(["GET", "PUT"])
def lookup_view(request):
    if request.method == "PUT":
        return _save_lookup(request)
    account = ensure_session(request)
    catalog = lookup_catalog()
    catalog["indices"] = index_catalog()
    if account is None:
        return JsonResponse({
            "signed_in": False,
            "lookup": factory_lookup(),
            "catalog": catalog,
        })
    meta = user_metadata(request.session.get("sb_access") or "")
    if meta is None:
        return JsonResponse({"error": "Could not load lookup defaults."}, status=502)
    return JsonResponse({
        "signed_in": True,
        "lookup": coerce_lookup(meta.get("lookup")),
        "catalog": catalog,
    })


@require_GET
def session_view(request):
    if not configured():
        return JsonResponse({"email": None, "configured": False})
    user = ensure_session(request)
    if user is None:
        return JsonResponse({"email": None, "configured": True})
    flags = account_flags(user["id"])
    return JsonResponse({"email": user["email"], "configured": True, **flags})


@require_POST
def signin_view(request):
    email, password, _payload, error = _credentials(request)
    if error is not None:
        return error
    return _open_session(request, email, password)


@require_POST
def signup_view(request):
    email, password, payload, error = _credentials(request)
    if error is not None:
        return error
    profile, error = _profile(payload)
    if error is not None:
        return error
    if not secret_key():
        return JsonResponse({"error": "Account creation is not available right now."}, status=503)
    try:
        created = create_confirmed_user(email, password, profile)
    except Exception as exc:
        return JsonResponse({"error": auth_error_message(exc)}, status=400)
    user = getattr(created, "user", None)
    if user is None or not getattr(user, "email", None):
        return JsonResponse({"error": "The account could not be created. Try again."}, status=400)
    return _open_session(request, email, password)


@require_POST
def signout_view(request):
    access = request.session.get("sb_access") or ""
    refresh = request.session.get("sb_refresh") or ""
    if configured() and access and refresh:
        try:
            client = new_client()
            client.auth.set_session(access, refresh)
            client.auth.sign_out()
        except Exception:
            pass
    request.session.flush()
    return JsonResponse({"ok": True})


def _save_lookup(request):
    if ensure_session(request) is None:
        return JsonResponse({"error": "Sign in required."}, status=401)
    if not configured():
        return JsonResponse({"error": "Account storage is not configured on this server."}, status=503)
    if len(request.body) > _MAX_BODY:
        return JsonResponse({"error": "request too large"}, status=413)
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "invalid json"}, status=400)
    lookup = coerce_lookup(payload)
    try:
        save_user_lookup(request.session.get("sb_access") or "", lookup)
    except Exception:
        return JsonResponse({"error": "Could not save those lookup defaults."}, status=502)
    return JsonResponse({"lookup": lookup})


def _open_session(request, email, password):
    try:
        result = _password_session(email, password)
    except Exception as exc:
        if not needs_confirmation(exc) or not secret_key():
            return JsonResponse({"error": auth_error_message(exc)}, status=400)
        try:
            confirmed = confirm_user_email(email)
        except Exception as confirm_exc:
            return JsonResponse({"error": auth_error_message(confirm_exc)}, status=400)
        if not confirmed:
            return JsonResponse({"error": auth_error_message(exc)}, status=400)
        try:
            result = _password_session(email, password)
        except Exception as retry_exc:
            return JsonResponse({"error": auth_error_message(retry_exc)}, status=400)
    if result.session is None or result.user is None or not result.user.email:
        return JsonResponse({"error": "Sign-in did not work. Try again."}, status=400)
    save_session(request, result.session, result.user, rotate=True)
    return JsonResponse({"email": result.user.email})


def _password_session(email, password):
    return new_client().auth.sign_in_with_password({"email": email, "password": password})


def _profile(payload):
    if payload.get("agreed") is not True:
        return None, JsonResponse({"error": "Agree to the terms and the privacy policy."}, status=400)
    name = _clean_line(payload.get("name"))
    organization = _clean_line(payload.get("organization"))
    role = _clean_line(payload.get("role"))
    purpose = _clean_note(payload.get("purpose"))
    if not name:
        return None, JsonResponse({"error": "Enter your name."}, status=400)
    if len(name) > 80:
        return None, JsonResponse({"error": "Use a shorter name."}, status=400)
    if not organization:
        return None, JsonResponse({"error": "Enter an organization."}, status=400)
    if len(organization) > 120:
        return None, JsonResponse({"error": "Use a shorter organization."}, status=400)
    if role not in SIGNUP_ROLES:
        return None, JsonResponse({"error": "Choose a role."}, status=400)
    if purpose is None:
        return None, JsonResponse({"error": "Use a shorter note."}, status=400)
    profile = {"full_name": name, "organization": organization, "role": role}
    if purpose:
        profile["purpose"] = purpose
    return profile, None


def _credentials(request):
    email, payload, error = _payload(request)
    if error is not None:
        return None, None, None, error
    password = str(payload.get("password") or "")
    if not _email_ok(email) or not password:
        return None, None, None, JsonResponse({"error": "Enter an email and a password."}, status=400)
    if len(password) < 8:
        return None, None, None, JsonResponse({"error": "Use a password of at least 8 characters."}, status=400)
    if len(password) > 72:
        return None, None, None, JsonResponse({"error": "Use a password of at most 72 characters."}, status=400)
    return email, password, payload, None


def _payload(request):
    if not configured():
        return None, None, JsonResponse({"error": "Sign-in is not available right now."}, status=503)
    if len(request.body) > _MAX_BODY:
        return None, None, JsonResponse({"error": "request too large"}, status=413)
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None, None, JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return None, None, JsonResponse({"error": "invalid json"}, status=400)
    email = str(payload.get("email") or "").strip().lower()
    return email, payload, None


def _email_ok(email):
    if len(email) > 320 or email.count("@") != 1:
        return False
    local, domain = email.split("@", 1)
    return bool(local and domain and "." in domain and " " not in email)


def _clean_line(value):
    return " ".join(str(value or "").split())


def _clean_note(value):
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > 400:
        return None
    return text
