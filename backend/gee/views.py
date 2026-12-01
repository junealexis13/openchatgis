"""Google OAuth for Earth Engine.

The refresh token is handed to the browser and is not stored on the server.
The OAuth `state` is a signed value, so the callback does not need the session
cookie to survive the redirect through Google.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from django.core import signing
from django.http import HttpResponse, HttpResponseRedirect
from django.views.decorators.http import require_GET

from gee.credentials import SCOPES
from runtime_config import gee_client_id, gee_client_secret, gee_redirect_uri

_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_STATE_SALT = "openchatgis.gee"
_STATE_MAX_AGE = 15 * 60
_NONCE_RE = re.compile(r"^[A-Za-z0-9]{16,80}$")


@require_GET
def gee_start(request):
    client_id = gee_client_id()
    if not client_id or not gee_client_secret():
        return _page(
            "Earth Engine is not configured",
            "Set GEE_OAUTH_CLIENT_ID and GEE_OAUTH_CLIENT_SECRET in the server environment, then try again.",
            error="Earth Engine OAuth client is not configured on the server.",
        )
    redirect = gee_redirect_uri()
    here = _request_origin(request)
    there = _redirect_origin(redirect)
    if here and there and here != there:
        return _page(
            "Open Earth Engine login from the redirect address",
            f"This tab is {here}, and Google sends the login back to {there}. Open {there} and click Connect from that address.",
            error="Earth Engine login was started from a different address than the OAuth redirect.",
        )
    nonce = request.GET.get("nonce", "")
    if not _NONCE_RE.fullmatch(nonce):
        return _page(
            "Earth Engine login failed",
            "Start the login with the Connect button.",
            error="Earth Engine login did not include a valid nonce.",
        )
    popup = request.GET.get("popup") == "1"
    state = signing.dumps({"n": nonce, "p": 1 if popup else 0}, salt=_STATE_SALT)
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    )
    return HttpResponseRedirect(f"{_AUTH_URL}?{query}")


@require_GET
def gee_callback(request):
    parsed = _read_state(request.GET.get("state", ""))
    popup = bool(parsed and parsed["popup"])
    nonce = parsed["nonce"] if parsed else ""
    error = request.GET.get("error")
    if error:
        return _page(
            "Earth Engine was not connected",
            f"Google returned: {error}",
            error=error,
            nonce=nonce,
            popup=popup,
        )
    if not parsed:
        return _page(
            "Earth Engine login failed",
            "This login could not be verified. Close this window and click Connect again.",
            error="OAuth state could not be verified.",
            popup=popup,
        )
    code = request.GET.get("code", "")
    if not code:
        return _page(
            "Earth Engine login failed",
            "Google did not return a code.",
            error="Missing authorization code.",
            nonce=nonce,
            popup=popup,
        )
    try:
        token = _exchange(code)
    except Exception as exc:
        return _page(
            "Earth Engine login failed",
            "The server could not exchange the Google code. Check the OAuth client id, secret, and redirect URI.",
            error=str(exc)[:300],
            nonce=nonce,
            popup=popup,
        )
    refresh = token.get("refresh_token") or ""
    if not refresh:
        return _page(
            "Earth Engine did not return a refresh token",
            "Remove openchatgis from your Google Account permissions and connect again.",
            error="Google did not return a refresh token.",
            nonce=nonce,
            popup=popup,
        )
    return _page(
        "Earth Engine connected",
        "Returning to the original tab.",
        refresh_token=refresh,
        nonce=nonce,
        popup=popup,
    )


def _read_state(value):
    if not value:
        return None
    try:
        data = signing.loads(value, salt=_STATE_SALT, max_age=_STATE_MAX_AGE)
    except signing.BadSignature:
        return None
    if not isinstance(data, dict):
        return None
    nonce = data.get("n")
    if not isinstance(nonce, str) or not _NONCE_RE.fullmatch(nonce):
        return None
    return {"nonce": nonce, "popup": data.get("p") == 1}


def _request_origin(request):
    host = request.get_host()
    if not host:
        return ""
    return f"{request.scheme}://{host}".lower()


def _redirect_origin(uri):
    parsed = urllib.parse.urlsplit(uri)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def _exchange(code):
    body = urllib.parse.urlencode(
        {
            "code": code,
            "client_id": gee_client_id(),
            "client_secret": gee_client_secret(),
            "redirect_uri": gee_redirect_uri(),
            "grant_type": "authorization_code",
        }
    ).encode()
    req = urllib.request.Request(
        _TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(detail) from exc


def _page(title, message, refresh_token="", error=None, nonce="", popup=False):
    payload = json.dumps(
        {
            "type": "openchatgis-gee",
            "refreshToken": refresh_token,
            "error": error,
            "nonce": nonce,
        }
    )
    popup_flag = "true" if popup else "false"
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
</head>
<body style="font-family: Georgia, serif; background:#141311; color:#eceae4; margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; padding:24px;">
  <div style="max-width:28rem;">
  <p style="font-weight:700; font-size:1.5rem; margin:0 0 8px; color:#c4a574;">{_esc(title)}</p>
  <p style="margin:0; font-family: ui-sans-serif, system-ui, sans-serif; line-height:1.5;">{_esc(message)}</p>
  <p id="stay" hidden style="margin-top:12px; font-family: ui-sans-serif, system-ui, sans-serif; color:#9a958c;">This window stayed open. Close it and continue in the original openchatgis tab.</p>
  </div>
  <script>
    const payload = {payload};
    const isPopup = {popup_flag} || window.name === "openchatgis-gee";
    let sameTab = false;
    try {{
      sameTab = Boolean(payload.nonce) && sessionStorage.getItem("openchatgis.geeNonce") === payload.nonce;
      if (payload.refreshToken && sameTab) {{
        localStorage.setItem("openchatgis.geeRefreshToken", payload.refreshToken);
        sessionStorage.setItem("openchatgis.geeJustSaved", "1");
        sessionStorage.removeItem("openchatgis.geeNonce");
      }}
    }} catch (err) {{}}
    try {{
      const channel = new BroadcastChannel("openchatgis-gee");
      channel.postMessage(payload);
      channel.close();
    }} catch (err) {{}}
    try {{
      if (window.opener && !window.opener.closed) {{
        window.opener.postMessage(payload, window.location.origin);
        window.opener.focus();
      }}
    }} catch (err) {{}}
    if (payload.refreshToken && isPopup) {{
      window.close();
      setTimeout(function () {{
        const stay = document.getElementById("stay");
        if (stay) stay.hidden = false;
      }}, 300);
    }} else if (payload.refreshToken) {{
      location.replace("/");
    }}
  </script>
</body>
</html>"""
    return HttpResponse(html)


def _esc(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
