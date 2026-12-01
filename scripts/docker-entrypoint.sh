#!/bin/sh
# Download boundary files when they are missing, then start the server.
set -eu
python /app/scripts/fetch_boundaries.py
exec "$@"
