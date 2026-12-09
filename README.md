# openchatgis

openchatgis is a map with a chat under it. You name a place in the Philippines, and it looks that place up, draws the boundary, and can pull a satellite image from Google Earth Engine.

The language model is not part of this app. You bring your own API key. The key goes out with the message you just sent, and the server does not keep a copy. Your Earth Engine login works the same way.

The source is at [github.com/junealexis13/openchatgis](https://github.com/junealexis13/openchatgis). The code is under the [MIT License](LICENSE).

## Run it

Docker is the easy way.

```bash
cp .env.example .env
docker compose up --build
```

Open http://localhost:8012 when the container is up.

Before you chat, fill in the Supabase values in `.env`: `PROJECT_URL`, `SUPABASE_AUTH_PUBKEY`, and `SUPABASE_AUTH_SECRET`. Sign-up and sign-in go through Supabase. The secret key stays on the server. It creates the account with the email already confirmed, so Supabase does not send a confirmation message. Do not put that secret in the browser.

The image is built on Python 3.12. If you have an old `.venv` sitting in this folder, the container ignores it.

If you would rather skip Docker, `./init.sh` makes a virtualenv with Python 3.12 or 3.13 and starts the same app on port 8012.

In the app, open Settings, pick a provider, type a model name if you want something other than the default, and save your API key. The key stays in this browser.

## Connect Earth Engine

This is also in Settings. You can sign in with a Google account, or you can paste a service account key. The credential stays in this browser and is attached to the chat request. The server does not store it.

A Google sign-in does not give you a service account. It gives this app a refresh token, and Earth Engine turns that into short-lived access tokens. The refresh token stays in the browser.

Whoever is putting the app up does this once:

1. In Google Cloud, create an OAuth client of type **Web application**.
2. Turn on the Earth Engine API for that project.
3. If the app is still in testing, add the Google account you will sign in with as a test user.
4. Register this authorized redirect URI: `http://localhost:8012/auth/gee/callback`
5. Put the client id and client secret in `.env` as `GEE_OAUTH_CLIENT_ID` and `GEE_OAUTH_CLIENT_SECRET`.

Then open Settings, choose **Google account**, enter the Cloud project id that is registered for Earth Engine, and click **Connect**.

A service account works too. Choose **Service account**, paste the JSON key or pick the key file, and set the Cloud project id. If you leave that field blank, the app uses the `project_id` inside the key. The service account has to be registered for Earth Engine already, and the Earth Engine API has to be on for its project. You do not sign in with Google for this option.

On a public hostname, set `GEE_OAUTH_REDIRECT_URI` to `https://your-host/auth/gee/callback`, register that URI on the OAuth client, and set `CSRF_TRUSTED_ORIGINS` to `https://your-host`. If a reverse proxy is terminating TLS, set `BEHIND_PROXY=1`.

## Ask for an index or a composite

You can write something like: `NDVI of Barangay San Antonio, Makati`

The indices are NDVI, EVI, SAVI, and NDMI. The composites are true color, false color, agriculture, and geology.

The assistant matches the name against the boundary files and draws the boundary on the map. If more than one place matches, it asks which one you mean. If you left out a date, it asks for one. A day like `2024-03-15` is enough. It then asks for imagery in a window around that day. An index comes back as a mean value and a colored raster. A composite comes back as the color image.

The satellite depends on how big the place is:

- A barangay comes from Sentinel-2 at 10 m.
- A municipality comes from Landsat 8/9 at 30 m.
- A province or a region comes from MODIS at 500 m.

Flood extent uses Sentinel-1 at 10 m at every level. You need a flood date and a dry reference date.

## Boundary files

GeoParquet files go in `data/boundaries/` or `resources/ph_bounds/`. Both folders are mounted into the container. `data/boundaries/` is checked first. If neither place already has a recognized boundary file, `init.sh` and `docker compose up` download the archive and unpack it into `data/boundaries/`.

File names and column names are in [data/boundaries/README.md](data/boundaries/README.md). If a new extract uses different column names, change the mapping in `backend/gis_tools/schema.py`.

The app still starts if the folder is empty. Lookup will tell you that no boundary file has been loaded.

## Where the code lives

- `backend/static/js/` is the page, the chat, the map, and settings.
- `backend/chat/agent.py` is the tool-calling loop.
- `backend/llm/providers.py` is OpenAI, Anthropic, xAI, Google, OpenRouter, and a custom OpenAI-compatible base URL.
- `backend/gis_tools/` is boundary lookup, the index and composite tools, Sentinel-1 flood mapping, and the registry.
- `backend/gee/` is Google sign-in and Earth Engine credentials.
- `GET /api/tools` and `POST /api/tools/<name>` are the same tools over HTTP.
- `/mcp` is the same tools over MCP.

To add a tool, write a module under `backend/gis_tools/`, register a `ToolSpec` for it, and import that module from `registry.ensure`.

## Privacy, terms, and the license

The running site serves its privacy policy at `/privacy` and its terms at `/terms`. On the OAuth consent screen, put `https://your-host/` as the homepage, `https://your-host/privacy` as the privacy policy, and `https://your-host/terms` as the terms. Set `LEGAL_CONTACT` to an email you actually read. Those pages describe the copy that is running. They are not the license for the code.

Copying and changing the source is covered by the [MIT License](LICENSE).

## A few things that trip people up

Tailwind and Leaflet are loaded from CDNs. The browser needs a network connection for the page itself, for the OpenStreetMap basemap, and for the Earth Engine tiles. Leave LLM keys out of `.env`. They belong in Settings, in the browser.
