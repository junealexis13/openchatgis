# openchatgis

A plain chat window under a map canvas. You bring an LLM API key. The server uses it for that request and does not save it. Boundary lookup reads a Philippines GeoParquet. Indices and composites come from Google Earth Engine, after you sign in with Google or connect a service account. A barangay uses Sentinel-2. A municipality uses Landsat 8/9. A province or region uses MODIS.

The supported way to run it is Docker. The image is Python 3.12. The `.venv` in this repo is older and is not used.

## Run

```bash
cp .env.example .env
docker compose up --build
```

Open http://localhost:8012.

Pick a provider, type a model if you want something other than the default, and save an API key. The key stays in this browser.

## Earth Engine login

Open **Settings** and choose **Google account** or **Service account**. The credential stays in this browser and is sent with the chat request. The server does not save it.

A Google login does not create a service account. It gives this app a refresh token, and Earth Engine then issues short-lived access tokens. The refresh token stays in the browser.

One-time, for whoever deploys the app:

1. In Google Cloud, create an OAuth client of type **Web application**.
2. Enable the Earth Engine API on that project.
3. On the OAuth consent screen, add the Google account you will sign in with as a test user if the app is in testing.
4. Add this authorized redirect URI: `http://localhost:8012/auth/gee/callback`
5. Put the client id and secret in `.env` as `GEE_OAUTH_CLIENT_ID` and `GEE_OAUTH_CLIENT_SECRET`.

Then in the app, open **Settings**, choose **Google account**, enter the Cloud project id that is registered for Earth Engine, and click **Connect**.

To use a service account instead, choose **Service account**, paste the JSON key or choose the key file, and set the Cloud project id. If that field is empty, the key's `project_id` is used. The service account must be registered for Earth Engine, and the Earth Engine API must be enabled on its project. Google sign-in is not required for this option.

For a public hostname, change `GEE_OAUTH_REDIRECT_URI` to `https://your-host/auth/gee/callback`, add that URI on the OAuth client, and set `CSRF_TRUSTED_ORIGINS` to `https://your-host`. Set `BEHIND_PROXY=1` when a proxy terminates TLS.

The privacy policy and terms are served by the app at `/privacy` and `/terms`. On the OAuth consent screen, use `https://your-host/` as the homepage, `https://your-host/privacy` as the privacy policy, and `https://your-host/terms` as the terms. Set `LEGAL_CONTACT` to an email you read. Those pages describe this running copy. The code license, once you add one, is a separate file and is what lets other people copy the source.

## Ask for an index or a composite

Try: `NDVI of Barangay San Antonio, Makati`

Indices are NDVI, EVI, SAVI, and NDMI. Composites are true color, false color, agriculture, and geology. The assistant looks up the place and draws the boundary on the canvas. If several places match, it asks which one. If you did not give a date, it asks for one. Reply with a day such as `2024-03-15`. It then requests imagery around that day. An index reports the mean and adds a colored raster. A composite adds the color image.

A barangay uses Sentinel-2 at 10 m. A municipality uses Landsat 8/9 at 30 m. A province or region uses MODIS at 500 m.

## Boundary files

Put GeoParquet files in `data/boundaries/` or `resources/ph_bounds/`. Both directories are mounted into the container. `data/boundaries/` is checked first. If no recognized boundary file is already there, `init.sh` and `docker compose up` download the archive and extract it into `data/boundaries/`. Column names and file names are documented in [data/boundaries/README.md](data/boundaries/README.md). Change `backend/gis_tools/schema.py` if a new extract uses different columns.

The app still starts when the folder is empty. Lookup then says that no boundary file is loaded.

## Where the code lives

- `backend/static/js/` — page, chat, map, settings
- `backend/chat/agent.py` — the tool loop
- `backend/llm/providers.py` — OpenAI, Anthropic, xAI, Google, OpenRouter, and a custom OpenAI-compatible base URL
- `backend/gis_tools/` — boundary lookup, grouped index and composite tools, plus the registry
- `backend/gee/` — Google login and Earth Engine credentials
- `GET /api/tools` and `POST /api/tools/<name>` — the same tools over HTTP
- `/mcp` — the same tools over MCP

Add a tool by writing a file in `backend/gis_tools/`, registering a `ToolSpec`, and importing that module from `registry.ensure`.

## Notes

Tailwind and Leaflet load from CDNs, so the browser needs a network connection for the UI, for the OpenStreetMap basemap, and for Earth Engine tiles. LLM keys are not in `.env`.
