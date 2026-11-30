"""Build a short-lived Earth Engine client from a browser-held refresh token.

ee.Initialize replaces process-global credentials, so every call holds _lock
for the whole Earth Engine round trip. Requests wait instead of mixing tokens.
"""

import threading

from runtime_config import gee_client_id, gee_client_secret, gee_configured

_lock = threading.Lock()

SCOPES = [
    "https://www.googleapis.com/auth/earthengine",
    "https://www.googleapis.com/auth/cloud-platform",
]


class GeeError(Exception):
    pass


def connection_note(refresh_token, project):
    if not gee_configured():
        return (
            "Earth Engine OAuth client is not configured on this server, "
            "so indices and composites cannot run. Tell the user the deployer must set "
            "GEE_OAUTH_CLIENT_ID and GEE_OAUTH_CLIENT_SECRET."
        )
    if not (refresh_token or "").strip() or not (project or "").strip():
        return (
            "Earth Engine is not connected for this user. Tell them to click "
            "Earth Engine, sign in with Google, and set the Cloud project id. "
            "Do not invent an index value or describe a composite you did not compute."
        )
    return "Earth Engine is connected for this user."


def run_with_ee(refresh_token, project, fn):
    client_id = gee_client_id()
    client_secret = gee_client_secret()
    token = (refresh_token or "").strip()
    project_id = (project or "").strip()
    if not client_id or not client_secret:
        raise GeeError(
            "Earth Engine OAuth client is not configured on the server."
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
