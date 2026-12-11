"""Paths and Earth Engine OAuth settings shared by Django and the GIS tools.

Tools read this module instead of Django settings, so the same registry can run
under the chat view, the HTTP tool routes, and the MCP server.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def boundary_dirs():
    dirs = []
    raw = os.environ.get("BOUNDARY_DIR", "").strip()
    if raw:
        dirs.append(Path(raw))
    dirs.append(ROOT / "data" / "boundaries")
    dirs.append(ROOT / "resources" / "ph_bounds")
    return dirs


def gee_client_id():
    return os.environ.get("GEE_OAUTH_CLIENT_ID", "").strip()


def gee_client_secret():
    return os.environ.get("GEE_OAUTH_CLIENT_SECRET", "").strip()


def gee_redirect_uri():
    return os.environ.get(
        "GEE_OAUTH_REDIRECT_URI",
        "http://localhost:8012/auth/gee/callback",
    ).strip()


def gee_configured():
    return bool(gee_client_id() and gee_client_secret())


def gee_service_account_path():
    """Premium Earth Engine key. An env path wins. Otherwise one JSON file in the premium folder."""
    raw = os.environ.get("GEE_SERVICE_ACCOUNT_FILE", "").strip()
    if raw:
        return raw
    folder = ROOT / "backend" / "subscription" / "premium_gee_access"
    found = sorted(path for path in folder.glob("*.json") if path.is_file())
    if len(found) == 1:
        return str(found[0])
    return ""
