"""Build a short-lived Earth Engine client from a browser-held credential.

The browser sends either a Google refresh token or a service account JSON key.
ee.Initialize replaces process-global credentials, so every call holds _lock
for the whole Earth Engine round trip. Requests wait instead of mixing tokens.
"""

import json
import threading
from pathlib import Path

from runtime_config import gee_client_id, gee_client_secret, gee_configured, gee_service_account_path

_lock = threading.Lock()

SCOPES = [
    "https://www.googleapis.com/auth/earthengine",
    "https://www.googleapis.com/auth/cloud-platform",
]


class GeeError(Exception):
    pass


def service_account_text(value):
    if isinstance(value, dict):
        return json.dumps(value)
    return str(value or "")


def secret_values(refresh_token="", service_account_json=""):
    values = []
    token = (refresh_token or "").strip()
    if token:
        values.append(token)
    raw = (service_account_json or "").strip()
    if raw:
        values.append(raw)
        info = _parse_service_account(raw)
        key = str(info.get("private_key") or "") if info else ""
        if key:
            values.append(key)
    secret = gee_client_secret()
    if secret:
        values.append(secret)
    return values


def connection_note(refresh_token, project, service_account_json=""):
    raw = (service_account_json or "").strip()
    if raw:
        if _service_account_ready(raw, project):
            return "Earth Engine is connected for this user with a service account."
        return (
            "The service account key is missing or incomplete. Tell the user to "
            "paste a Google service account JSON key in Settings and set the Cloud project id. "
            "Do not invent an index value or describe a composite you did not compute."
        )
    if not gee_configured():
        return (
            "Earth Engine Google sign-in is not configured on this server, "
            "so that login cannot run. A service account key in Settings still works. "
            "Otherwise tell the user the deployer must set "
            "GEE_OAUTH_CLIENT_ID and GEE_OAUTH_CLIENT_SECRET."
        )
    if not (refresh_token or "").strip() or not (project or "").strip():
        return (
            "Earth Engine is not connected for this user. Tell them to open Settings, "
            "then either sign in with Google or paste a service account JSON key, "
            "and set the Cloud project id. "
            "Do not invent an index value or describe a composite you did not compute."
        )
    return "Earth Engine is connected for this user."


def server_service_account():
    """The site Earth Engine key for Premium. Empty strings mean it is not configured."""
    path = gee_service_account_path()
    if not path:
        return "", ""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError:
        return "", ""
    if not _service_account_ready(raw, ""):
        return "", ""
    info = _parse_service_account(raw) or {}
    return raw, str(info.get("project_id") or "").strip()


def server_connection_note():
    return (
        "Earth Engine is connected with the site service account for this Premium request. "
        "Do not ask the user to paste a key or a Cloud project id."
    )


def run_with_ee(refresh_token, project, fn, service_account_json=""):
    raw = (service_account_json or "").strip()
    if raw:
        info = _require_service_account(raw)
        project_id = (project or "").strip() or str(info.get("project_id") or "").strip()
        if not project_id:
            raise GeeError(
                "Cloud project id is missing. Set it in Settings, or use a key that includes project_id."
            )
        import ee
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        with _lock:
            ee.Initialize(credentials=creds, project=project_id)
            return fn(ee)

    client_id = gee_client_id()
    client_secret = gee_client_secret()
    token = (refresh_token or "").strip()
    project_id = (project or "").strip()
    if not client_id or not client_secret:
        raise GeeError(
            "Earth Engine Google sign-in is not configured on the server. "
            "Use a service account key, or ask the deployer to set the OAuth client."
        )
    if not token or not project_id:
        raise GeeError(
            "Earth Engine is not connected, or the Cloud project id is missing."
        )

    import ee
    from google.oauth2.credentials import Credentials

    creds = Credentials(
        token=None,
        refresh_token=token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )
    with _lock:
        ee.Initialize(credentials=creds, project=project_id)
        return fn(ee)


def _parse_service_account(raw):
    try:
        info = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(info, dict):
        return None
    return info


def _service_account_ready(raw, project):
    info = _parse_service_account(raw)
    if not info:
        return False
    if info.get("type") != "service_account":
        return False
    if not info.get("private_key") or not info.get("client_email"):
        return False
    project_id = (project or "").strip() or str(info.get("project_id") or "").strip()
    return bool(project_id)


def _require_service_account(raw):
    info = _parse_service_account(raw)
    if info is None:
        raise GeeError("Service account key is not valid JSON.")
    if info.get("type") != "service_account" or not info.get("private_key") or not info.get("client_email"):
        raise GeeError("Use a Google service account JSON key with client_email and private_key.")
    return info
