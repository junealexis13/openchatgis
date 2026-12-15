# openchatgis

openchatgis is a free, open-source map with a chat under it. You name a place in the Philippines, and it looks that place up, draws the boundary, and can pull a satellite image from Google Earth Engine.

You bring your own model key. The key goes out with the message you just sent, and the server does not keep a copy. Your Earth Engine login works the same way. The source is at [github.com/junealexis13/openchatgis](https://github.com/junealexis13/openchatgis), under the [MIT License](LICENSE).

## What you can ask

Write something like `NDVI of Barangay San Antonio, Makati`.

The assistant matches the name against the boundary files and draws the boundary. If more than one place matches, it asks which one you mean. For an index or a composite, it asks for a start and end date, then lists the satellite scenes in that range with their name, date, and cloud cover. Only scenes within the account's cloud-cover limit are listed. Pick one, and the index or composite is built from that scene. An index comes back as a mean value and a colored raster. A composite comes back as the color image.

| Ask for | What you get |
| --- | --- |
| A place | The boundary, from region down to barangay |
| An index | Vegetation: NDVI, EVI, SAVI, MVI, CMRI, MMRI, LAI. Moisture: NDMI, MSI, NMDI. Water: MNDWI, NDWI, AWEI. Built-up: NDBI, ISA |
| A composite | True color, false color, agriculture, or geology |
| Flood extent | Sentinel-1 at 10 m. You need a flood date and a dry reference date |

The default satellite depends on how big the place is. You can change it in Settings, separately for indices and composites.

- A barangay starts on Sentinel-2 at 10 m.
- A municipality starts on Landsat 8/9 at 30 m.
- A province or a region starts on MODIS at 500 m.

Settings also hold the cloud-cover limit, the cloud mask, and the flood ratio. Those stay on the account.

## Run it

You need Docker, or Python 3.12 or 3.13. Sign-in uses a Supabase project. Earth Engine is optional until you ask for an image.

```bash
cp .env.example .env
```

Fill in `.env` before you chat:

| Variable | What it is |
| --- | --- |
| `PROJECT_URL` | Supabase project URL |
| `SUPABASE_AUTH_PUBKEY` | Publishable key. The browser uses this to sign in |
| `SUPABASE_AUTH_SECRET` | Secret key. It stays on the server and creates the account with the email already confirmed, so Supabase does not send a confirmation message |
| `DJANGO_SECRET_KEY` | Any long random string |

Do not put that secret, or a visitor's model key, in the browser. The model key belongs in Settings.

### Docker

```bash
docker compose up --build
```

Open http://localhost:8012 when the container is up. The image is built on Python 3.12. A `.venv` in this folder is ignored.

### Without Docker

```bash
./init.sh
```

That makes a virtualenv with Python 3.12 or 3.13, installs the requirements, and starts the same app on port 8012. On macOS, `brew install python@3.12` if neither 3.12 nor 3.13 is on the path. If port 8012 is already taken, stop the Docker app with `docker compose stop`.

## First chat

1. Open the site and sign up, or sign in.
2. Open **Settings**. Pick a provider. The choices are OpenAI, Anthropic, xAI, Google, OpenRouter, and a custom OpenAI-compatible base URL. Type a model name if you want something other than the default, then save your API key. The key stays in this browser.
3. Ask in the chat. When a date range, a scene, or a choice is needed, the form appears in the **Inputs** panel beside the chat.
4. Results draw on the map. The opacity slider fades imagery. The map control switches basemaps. The theme toggle switches light and dark.

## Connect Earth Engine

Map images need an Earth Engine login. This is in Settings. You can sign in with a Google account, or you can paste a service account key. The credential stays in this browser and is attached to the chat request. The server does not store it.

A Google sign-in does not give you a service account. It gives this app a refresh token, and Earth Engine turns that into short-lived access tokens. The refresh token stays in the browser.

Whoever is putting the app up does this once:

1. In Google Cloud, create an OAuth client of type **Web application**.
2. Turn on the Earth Engine API for that project.
3. If the app is still in testing, add the Google account you will sign in with as a test user.
4. Register this authorized redirect URI: `http://localhost:8012/auth/gee/callback`
5. Put the client id and client secret in `.env` as `GEE_OAUTH_CLIENT_ID` and `GEE_OAUTH_CLIENT_SECRET`.

Then open Settings, choose **Google account**, enter the Cloud project id that is registered for Earth Engine, and click **Connect**.

A service account works without that OAuth client. Choose **Service account**, paste the JSON key or pick the key file, and set the Cloud project id. If you leave that field blank, the app uses the `project_id` inside the key. The service account has to be registered for Earth Engine already, and the Earth Engine API has to be on for its project.

On a public hostname, set `GEE_OAUTH_REDIRECT_URI` to `https://your-host/auth/gee/callback`, register that URI on the OAuth client, and set `CSRF_TRUSTED_ORIGINS` to `https://your-host`. If a reverse proxy is terminating TLS, set `BEHIND_PROXY=1`. On the OAuth consent screen, put `https://your-host/` as the homepage, `https://your-host/privacy` as the privacy policy, and `https://your-host/terms` as the terms. Set `LEGAL_CONTACT` to an email you actually read.

## Boundary files

GeoParquet files go in `data/boundaries/` or `resources/ph_bounds/`. Both folders are mounted into the container. `data/boundaries/` is checked first. If neither place already has a recognized boundary file, `init.sh` and `docker compose up` download the archive and unpack it into `data/boundaries/`. Set `BOUNDARY_ARCHIVE_URL` to use a different zip, or `BOUNDARY_DIR` to point at another folder.

File names and column names are in [data/boundaries/README.md](data/boundaries/README.md). If a new extract uses different column names, change the mapping in `backend/gis_tools/schema.py`.

The app still starts if the folder is empty. Lookup will tell you that no boundary file has been loaded.

## Where the code lives

- `backend/static/js/` is the page, the chat, the map, and settings.
- `backend/chat/agent.py` is the tool-calling loop.
- `backend/llm/providers.py` is the model providers.
- `backend/gis_tools/` is boundary lookup, indices, composites, Sentinel-1 flood mapping, and the registry.
- `backend/gee/` is Google sign-in and Earth Engine credentials.
- `GET /api/tools` and `POST /api/tools/<name>` are the same tools over HTTP.
- `/mcp` is the same tools over MCP.

To add a tool, write a module under `backend/gis_tools/`, register a `ToolSpec` for it, and import that module from `registry.ensure`.

## Privacy, terms, and the license

The running site serves its privacy policy at `/privacy` and its terms at `/terms`. Those pages describe the copy that is running. They are not the license for the code.

Copying and changing the source is covered by the [MIT License](LICENSE).

## A few things that trip people up

Tailwind and Leaflet are loaded from CDNs. The browser needs a network connection for the page itself, for the OpenStreetMap basemap, and for the Earth Engine tiles. A model key in `.env` is not used. Each person saves their own key in Settings.
