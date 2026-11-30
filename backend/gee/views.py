"""Google OAuth for Earth Engine.

The refresh token is handed to the browser and is not stored on the server.
The session cookie only keeps the short-lived `state` value for this redirect.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from django.http import HttpResponse, HttpResponseRedirect
from django.views.decorators.http import require_GET

from gee.credentials import SCOPES
from runtime_config import gee_client_id, gee_client_secret, gee_redirect_uri

_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"


@require_GET
def gee_start(request):
    client_id = gee_client_id()
    if not client_id or not gee_client_secret():
        return _page(
            "Earth Engine is not configured",
            "Set GEE_OAUTH_CLIENT_ID and GEE_OAUTH_CLIENT_SECRET in the server environment, then try again.",
            error="Earth Engine OAuth client is not configured on the server.",
        )
    from django.utils.crypto import get_random_string

    state = get_random_string(32)
    request.session["gee_oauth_state"] = state
    request.session["gee_oauth_popup"] = request.GET.get("popup") == "1"
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": gee_redirect_uri(),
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
    popup = bool(request.session.pop("gee_oauth_popup", False))
    error = request.GET.get("error")
    if error:
        return _page(
            "Earth Engine was not connected",
            f"Google returned: {error}",
            error=error,
            popup=popup,
        )
    expected = request.session.pop("gee_oauth_state", "")
    if not expected or request.GET.get("state") != expected:
        return _page(
            "Earth Engine login failed",
            "The login state did not match. Close this window and try Connect again.",
            error="OAuth state did not match.",
            popup=popup,
        )
    code = request.GET.get("code", "")
    if not code:
        return _page(
            "Earth Engine login failed",
            "Google did not return a code.",
            error="Missing authorization code.",
            popup=popup,
        )
    try:
        token = _exchange(code)
    except Exception as exc:
        return _page(
            "Earth Engine login failed",
            "The server could not exchange the Google code. Check the OAuth client id, secret, and redirect URI.",
            error=str(exc)[:300],
            popup=popup,
        )
    refresh = token.get("refresh_token") or ""
    if not refresh:
        return _page(
            "Earth Engine did not return a refresh token",
            "Remove openchatgis from your Google Account permissions and connect again.",
            error="Google did not return a refresh token.",
            popup=popup,
        )
    return _page(
        "Earth Engine connected",
        "Returning to the original tab.",
        refresh_token=refresh,
        popup=popup,
    )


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


def _page(title, message, refresh_token="", error=None, popup=False):
    payload = json.dumps(
        {
            "type": "openchatgis-gee",
            "refreshToken": refresh_token,
            "error": error,
        }
    )
    popup_flag = "true" if popup else "false"
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
</head>
<body style="font-family: system-ui, sans-serif; background:#f4f4f4; color:#111; margin:24px;">
  <p style="font-weight:700; margin:0 0 8px;">{_esc(title)}</p>
  <p style="margin:0;">{_esc(message)}</p>
  <p id="stay" hidden style="margin-top:12px;">This window stayed open. Close it and continue in the original openchatgis tab.</p>
  <script>
    const payload = {payload};
    const isPopup = {popup_flag} || window.name === "openchatgis-gee";
    try {{
      if (payload.refreshToken) {{
        localStorage.setItem("openchatgis.geeRefreshToken", payload.refreshToken);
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
