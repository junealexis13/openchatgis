"""Supabase Auth.

Sign-in uses the publishable key. Creating an account uses the secret key on
this server only, with the email marked confirmed, so Supabase does not send
a confirmation message. The secret key is never sent to the browser.
"""

import base64
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from supabase import create_client

log = logging.getLogger("accounts")

_SESSION_KEYS = ("sb_access", "sb_refresh", "sb_expires", "sb_email", "sb_user_id")


def project_url():
    return os.environ.get("PROJECT_URL", "").strip().rstrip("/")


def publishable_key():
    key = os.environ.get("SUPABASE_AUTH_PUBKEY", "").strip()
    if key.startswith("sb_secret_") or "service_role" in key or _jwt_role(key) == "service_role":
        return ""
    return key


def secret_key():
    key = os.environ.get("SUPABASE_AUTH_SECRET", "").strip()
    if key.startswith("sb_secret_"):
        return key
    if _jwt_role(key) == "service_role":
        return key
    return ""


def configured():
    return bool(project_url() and publishable_key())


def accounts_configured():
    return configured() and bool(secret_key())


def new_client():
    return create_client(project_url(), publishable_key())


def admin_client():
    return create_client(project_url(), secret_key())


def guest_key():
    return "".join(os.environ.get("GUEST_KEY", "").split())


def account_flags(user_id):
    """Guest and admin flags from public.profiles. A failed read grants neither.

    A guest whose guest_expiry has passed is no longer a guest. The row is
    updated so is_guest stays off after the hourly database job as well.
    """
    flags = {"is_guest": False, "is_admin": False}
    if not user_id or not project_url() or not secret_key():
        return flags
    try:
        result = (
            admin_client()
            .table("profiles")
            .select("is_guest,is_admin,guest_expiry")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
    except Exception:
        log.info("profile flags could not be read")
        return flags
    row = getattr(result, "data", None) if result is not None else None
    if not isinstance(row, dict):
        return flags
    is_guest = row.get("is_guest") is True
    if is_guest and _guest_expired(row.get("guest_expiry")):
        _clear_guest(user_id)
        is_guest = False
    return {"is_guest": is_guest, "is_admin": row.get("is_admin") is True}


def _guest_expired(value):
    if value is None or value == "":
        return False
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment <= datetime.now(timezone.utc)


def _clear_guest(user_id):
    try:
        admin_client().table("profiles").update({"is_guest": False}).eq("id", user_id).execute()
    except Exception:
        log.info("expired guest flag could not be cleared")


def _jwt_role(key):
    if not key.startswith("eyJ") or key.count(".") < 2:
        return ""
    try:
        payload = key.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, json.JSONDecodeError):
        return ""
    return str(data.get("role") or "")


def auth_error_message(exc):
    text = str(getattr(exc, "message", "") or exc or "").strip()
    code = str(getattr(exc, "code", "") or "")
    status = getattr(exc, "status", None)
    original = getattr(exc, "original_error", None)
    response = getattr(original, "response", None)
    if response is not None and not status:
        status = response.status_code
    log.info("supabase auth rejected the request: %s %s", status or "", code or "no-code")
    lowered = text.lower()
    if "invalid login" in lowered or "invalid credentials" in lowered or code == "invalid_credentials":
        return "Email or password is incorrect."
    if "email not confirmed" in lowered or code == "email_not_confirmed":
        return "Confirm the email before signing in."
    if code in {"email_exists", "user_already_exists"} or ("already" in lowered and "registered" in lowered):
        return "An account with that email already exists. Sign in instead."
    if code == "email_address_invalid" or ("email address" in lowered and "invalid" in lowered):
        return "That email address is not valid."
    if "password" in lowered and any(word in lowered for word in ("character", "least", "weak", "pwned")):
        return "Choose a different password."
    if status == 403:
        return "Sign-in is not available right now."
    return "That did not work. Try again."


def needs_confirmation(exc):
    text = str(getattr(exc, "message", "") or "").lower()
    code = str(getattr(exc, "code", "") or "")
    return code == "email_not_confirmed" or "email not confirmed" in text


def create_confirmed_user(email, password, profile):
    """Create an account that can sign in immediately. No email is sent."""
    return admin_client().auth.admin.create_user(
        {
            "email": email,
            "password": password,
            "email_confirm": True,
            "user_metadata": profile,
        }
    )


def confirm_user_email(email):
    """Mark an existing account confirmed without sending mail."""
    user = _find_user(email)
    if user is None:
        return False
    admin_client().auth.admin.update_user_by_id(str(user["id"]), {"email_confirm": True})
    log.info("confirmed an existing account without sending email")
    return True


def _find_user(email):
    query = urllib.parse.urlencode({"filter": email})
    request = urllib.request.Request(
        f"{project_url()}/auth/v1/admin/users?{query}",
        headers={
            "apikey": secret_key(),
            "Authorization": f"Bearer {secret_key()}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        log.info("supabase admin user lookup failed: %s", exc.code)
        raise RuntimeError("admin lookup failed") from exc
    users = payload.get("users") if isinstance(payload, dict) else None
    if not isinstance(users, list):
        return None
    wanted = email.strip().lower()
    for user in users:
        if isinstance(user, dict) and str(user.get("email") or "").strip().lower() == wanted:
            return user
    return None


def save_session(request, session, user, *, rotate):
    if rotate:
        request.session.cycle_key()
    request.session["sb_access"] = session.access_token
    request.session["sb_refresh"] = session.refresh_token
    request.session["sb_expires"] = int(session.expires_at or 0)
    request.session["sb_email"] = user.email or ""
    request.session["sb_user_id"] = str(user.id)


def clear_session(request):
    for key in _SESSION_KEYS:
        request.session.pop(key, None)


def user_metadata(access_token):
    """Read the signed-in user's metadata. None means the read failed."""
    if not access_token or not configured():
        return None
    request = urllib.request.Request(
        f"{project_url()}/auth/v1/user",
        headers={
            "apikey": publishable_key(),
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        log.info("supabase user read failed: %s", exc.code)
        return None
    except Exception:
        log.info("supabase user read failed")
        return None
    user = _user_payload(payload)
    meta = user.get("user_metadata") if isinstance(user, dict) else None
    if not isinstance(meta, dict):
        return {}
    return meta


def save_user_lookup(access_token, lookup):
    """Merge lookup into user_metadata. Other profile fields stay in place."""
    if not access_token or not configured():
        raise RuntimeError("lookup save failed")
    body = json.dumps({"data": {"lookup": lookup}}).encode()
    request = urllib.request.Request(
        f"{project_url()}/auth/v1/user",
        data=body,
        headers={
            "apikey": publishable_key(),
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        log.info("supabase lookup save failed: %s", exc.code)
        raise RuntimeError("lookup save failed") from exc
    except Exception as exc:
        log.info("supabase lookup save failed")
        raise RuntimeError("lookup save failed") from exc
    user = _user_payload(payload)
    meta = user.get("user_metadata") if isinstance(user, dict) else None
    saved = meta.get("lookup") if isinstance(meta, dict) else None
    if not isinstance(saved, dict):
        raise RuntimeError("lookup save failed")
    return saved


def lookup_for_session(request):
    """Lookup defaults for this session. A failed read uses the factory defaults."""
    from gis_tools.lookup import coerce_lookup, factory_lookup

    account = ensure_session(request)
    if account is None:
        return factory_lookup()
    meta = user_metadata(request.session.get("sb_access") or "")
    if meta is None:
        log.info("lookup defaults could not be read; using the factory defaults")
        return factory_lookup()
    return coerce_lookup(meta.get("lookup"))


def _user_payload(payload):
    if not isinstance(payload, dict):
        return {}
    user = payload.get("user")
    if isinstance(user, dict):
        return user
    return payload


def ensure_session(request):
    """Return the signed-in email and id, refreshing the access token when it is due."""
    if not configured():
        return None
    access = request.session.get("sb_access") or ""
    refresh = request.session.get("sb_refresh") or ""
    email = request.session.get("sb_email") or ""
    try:
        expires = int(request.session.get("sb_expires") or 0)
    except (TypeError, ValueError):
        expires = 0
    if not access or not refresh or not email:
        return None
    if expires - 60 > time.time():
        return {"email": email, "id": request.session.get("sb_user_id") or ""}
    try:
        result = new_client().auth.refresh_session(refresh)
    except Exception:
        clear_session(request)
        return None
    if result.session is None or result.user is None or not result.user.email:
        clear_session(request)
        return None
    save_session(request, result.session, result.user, rotate=False)
    return {"email": result.user.email, "id": str(result.user.id)}
