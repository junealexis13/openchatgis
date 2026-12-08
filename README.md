# openchatgis

The present repository contains openchatgis, a chat window placed beneath a map canvas. The language model is not hosted with the application. An API key is supplied by the user and is applied only to the request on which it is transmitted; the server does not retain a copy of the same. Boundary lookup is carried out against a GeoParquet of Philippine administrative units. Spectral indices and color composites are obtained from Google Earth Engine, subject to prior authentication through a Google account or through a service account. The sensor is selected according to the administrative level of the unit being requested, wherein a barangay is taken from Sentinel-2, a municipality from Landsat 8/9, and a province or a region from MODIS.

The public source is published at [https://github.com/junealexis13/openchatgis](https://github.com/junealexis13/openchatgis).

The supported means of running the application is Docker. The image is built on Python 3.12. The `.venv` present in this repository belongs to an earlier interpreter and is not the environment utilized by the container.

## 1. Manner of running the application

```bash
cp .env.example .env
docker compose up --build
```

Once the container is up, the application is opened at http://localhost:8012.

A provider is then selected under Settings. A model name is entered in the event that a model other than the default is required, after which the API key is saved. The key remains in this browser.

## 2. Earth Engine authentication

Under **Settings**, either **Google account** or **Service account** is selected. The credential remains in this browser and is attached to the chat request. The server does not store the same.

It should be noted that a Google sign-in does not provision a service account. What it provides is a refresh token for this application, from which Earth Engine subsequently issues short-lived access tokens. The refresh token remains in the browser.

The following is performed once, by whoever is deploying the application:

1. In Google Cloud, an OAuth client of type **Web application** is created.
2. The Earth Engine API is enabled on that project.
3. On the OAuth consent screen, the Google account that will be used to sign in is added as a test user, in the event that the application is still under testing.
4. The following authorized redirect URI is registered: `http://localhost:8012/auth/gee/callback`
5. The client id and the client secret are placed in `.env` as `GEE_OAUTH_CLIENT_ID` and `GEE_OAUTH_CLIENT_SECRET`.

With the foregoing in place, **Settings** is opened in the application, **Google account** is selected, the Cloud project id registered for Earth Engine is entered, and **Connect** is clicked.

Where a service account is preferred instead, **Service account** is selected, the JSON key is pasted or the key file is chosen, and the Cloud project id is set. In the event that the said field is left blank, the `project_id` carried inside the key is the one utilized. The service account must already be registered for Earth Engine, and the Earth Engine API must be enabled on its corresponding project. Google sign-in is not required under this option.

For a hostname that is publicly reachable, `GEE_OAUTH_REDIRECT_URI` is set to `https://your-host/auth/gee/callback`, that URI is registered on the OAuth client, and `CSRF_TRUSTED_ORIGINS` is set to `https://your-host`. `BEHIND_PROXY=1` is set in the case where a reverse proxy is the component terminating TLS.

## 3. Requesting an index or a composite

A request may be phrased in the following manner: `NDVI of Barangay San Antonio, Makati`

The indices presently supported are NDVI, EVI, SAVI, and NDMI. The composites are true color, false color, agriculture, and geology. The assistant resolves the place name against the boundary files and draws the corresponding boundary on the canvas. Should more than one unit match the name given, it asks which of them is intended. Should no date be supplied, it asks for one. A reply written as a day, for instance `2024-03-15`, is sufficient. Imagery is then requested for a window around that day. An index returns the mean value and places a colored raster on the canvas. A composite places the color image.

At barangay level the source is Sentinel-2 at 10 m. At municipality level the source is Landsat 8/9 at 30 m. At province or region level the source is MODIS at 500 m. Flood extent uses Sentinel-1 at 10 m for every administrative level and requires a flood date together with a dry reference date.

## 4. Boundary files

GeoParquet files are placed in `data/boundaries/` or in `resources/ph_bounds/`. Both directories are mounted into the container. `data/boundaries/` is the one inspected first. Where no recognized boundary file is already present, `init.sh` and `docker compose up` download the archive and extract it into `data/boundaries/`. Column names and file names are documented in [data/boundaries/README.md](data/boundaries/README.md). Where a new extract carries column names other than those already known, the mapping for the same is adjusted in `backend/gis_tools/schema.py`.

The application will still start in the event that the folder contains no files. Lookup will then report that no boundary file has been loaded.

## 5. Organization of the source

- `backend/static/js/` — the page, the chat, the map, and settings
- `backend/chat/agent.py` — the tool-calling loop
- `backend/llm/providers.py` — OpenAI, Anthropic, xAI, Google, OpenRouter, and a custom OpenAI-compatible base URL
- `backend/gis_tools/` — boundary lookup, the grouped index and composite tools, Sentinel-1 flood mapping, and the registry
- `backend/gee/` — Google sign-in and Earth Engine credentials
- `GET /api/tools` and `POST /api/tools/<name>` — the same tools exposed over HTTP
- `/mcp` — the same tools exposed over MCP

A tool is added by writing a module under `backend/gis_tools/`, registering a `ToolSpec` for it, and importing that module from `registry.ensure`.

## 6. Privacy, terms, and the public repository

The privacy policy and the terms of use are served by the application at `/privacy` and `/terms`. On the OAuth consent screen, `https://your-host/` is entered as the homepage, `https://your-host/privacy` as the privacy policy, and `https://your-host/terms` as the terms. `LEGAL_CONTACT` is set to an email that is actually read. The said pages describe the running copy. They are separate from the license that governs the copying of the source, which, once it is added, is a file of its own.

The source itself is the public repository at [https://github.com/junealexis13/openchatgis](https://github.com/junealexis13/openchatgis).

## 7. Notes

Tailwind and Leaflet are loaded from CDNs. The browser therefore requires a network connection for the interface itself, for the OpenStreetMap basemap, and for the Earth Engine tiles. LLM keys are not kept in `.env`.
