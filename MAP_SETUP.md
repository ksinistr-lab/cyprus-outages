# Cyprus Power Outages Map - Setup Instructions

## Quick Start

### 1. Extract Cyprus Basemap and Gazetteer (One-time setup)

Run this once to refresh the basemap tile package:

```bash
bash scripts/extract_basemap.sh 20261210
```

This will:
- Download the Protomaps basemap for build date `20261210`
- Extract only the Cyprus region (`--bbox=32.2,34.5,34.7,35.8`, `--maxzoom=14`)
- Output `docs/cyprus.pmtiles`

**Note:** `scripts/extract_basemap.sh` requires the official Go `pmtiles` CLI binary from
[protomaps/go-pmtiles Releases](https://github.com/protomaps/go-pmtiles/releases) (not `pip`).

After updating `docs/cyprus.pmtiles`, regenerate the Cyprus settlement gazetteer (`data/locations.json`):

```bash
python3 scripts/extract_locations.py
```

---

### 2. Enable GitHub Pages

1. Go to **Settings → Pages**
2. Under **Build and deployment**, set **Source** to **GitHub Actions**
3. Save (deployment is handled by `.github/workflows/build-map.yml`)

---

### 3. Manual Testing (Local)

Generate `docs/timeline.geojson` from git history and start the local dev server:

```bash
# Build timeline.geojson directly from git history
python3 scripts/export_geojson.py

# Start the Range-capable dev server
python3 scripts/dev_server.py --directory docs --port 8000

# Open in browser
open http://127.0.0.1:8000/
```

> **Important:** `pmtiles.js` (v3) requires HTTP Byte Serving (`206 Partial Content`)
> to stream PMTiles archives. The stock `python3 -m http.server` ignores `Range`
> headers and always answers `200` with the full file, which makes `pmtiles.js`
> throw *"Server returned no content-length header or content-length exceeding
> request. Check that your storage backend supports HTTP Byte Serving."*
> `scripts/dev_server.py` is a stdlib-only static server with `Range` support.

Verify the tile pipeline and unit tests headlessly:

```bash
python3 scripts/test_pmtiles_fetch.py --url http://127.0.0.1:8000/cyprus.pmtiles --tile 8/151/101
python3 -m unittest discover -s tests -v
```

---

## Workflow Behavior

The `build-map.yml` workflow runs automatically:
- When called from `scrape.yml` (`workflow_call`) immediately after `outages.json` changes and weather data is archived
- On push to `main` touching `docs/**`, `scripts/**`, `data/locations.json`, `data/weather/**`, or `.github/workflows/build-map.yml`
- On manual trigger via `workflow_dispatch`

The workflow:
1. Checks out full git history (`fetch-depth: 0`, targeting the newly pushed commit SHA when called by `scrape.yml`)
2. Runs the stdlib `unittest` suite (`tests/`)
3. Runs `python3 scripts/export_geojson.py` to compile `outages.json` git history + `data/weather/` into `docs/timeline.geojson` (gitignored)
4. Uploads `docs/` as a Pages artifact and deploys to GitHub Pages

---

## Architecture

```text
Repository Structure:
├── .github/workflows/
│   ├── build-map.yml         # CI/CD for map export & GitHub Pages deployment
│   ├── scrape.yml            # Scheduled EAC scraper + weather fetch + publish trigger
│   └── test.yml              # Unit tests on push/PR
├── data/
│   ├── locations.json        # OSM Cyprus district & settlement coordinates
│   └── weather/              # Yearly-sharded hourly °C archives (e.g. 2026.json)
├── scripts/
│   ├── extract_basemap.sh    # Protomaps PMTiles extractor (go-pmtiles CLI)
│   ├── extract_locations.py  # Extracts data/locations.json from cyprus.pmtiles
│   ├── fetch_weather.py      # Incremental Open-Meteo hourly temperature fetcher
│   ├── export_geojson.py     # Git history + weather -> docs/timeline.geojson converter
│   ├── scrape.py             # Strict EAC HTML parser & validator
│   ├── dev_server.py         # Local HTTP Range (206) dev server
│   └── test_pmtiles_fetch.py # Headless PMTiles Range request verifier
├── tests/                    # Python stdlib unittest suite
├── docs/
│   ├── cyprus.pmtiles        # Cyprus basemap (Protomaps)
│   ├── timeline.geojson      # Generated outage timeline (gitignored)
│   └── index.html            # Interactive MapLibre GL JS viewer
├── outages.json              # Current outages (auto-updated)
└── .gitignore                # Excludes generated files
```

---

## Technologies

- **MapLibre GL JS v4** - Open-source vector map library
- **Protomaps** - Single-file vector tile archive (`PMTiles`) and basemap style
- **Python 3.11+ stdlib** - Direct `git cat-file --batch` history export, `zoneinfo` (`Asia/Nicosia`), and `unittest`
- **Vanilla JavaScript** - No build tools, no Node.js runtime required

---

## Manual Trigger

To manually trigger a map rebuild and deploy:

1. Go to **Actions → Build and Deploy Outages Map**
2. Click **Run workflow**
3. Select branch **main**
4. Click **Run workflow**

---

## Troubleshooting

### "Permission denied" on GitHub Pages or scrape commits
Check repository settings under **Settings → Actions → General**:
- Workflow permissions: **Read and write permissions** (each workflow also declares explicit minimal `permissions:` blocks)

### No data showing on map
- Check that `outages.json` has commit history
- Locally run `python3 scripts/export_geojson.py` to generate `docs/timeline.geojson`
- In GitHub Actions, run **Build and Deploy Outages Map** manually

### PMTiles not loading
- Ensure `docs/cyprus.pmtiles` exists
- Use `scripts/dev_server.py` (not `python3 -m http.server`) for local testing
- To regenerate the archive, install `go-pmtiles` and run `bash scripts/extract_basemap.sh 20261210`

---

## Deployment Status

Live map: [https://ksinistr-lab.github.io/cyprus-outages/](https://ksinistr-lab.github.io/cyprus-outages/)

---

## Credits

Based on **Git Scraping** methodology by **Simon Willison**
- https://simonwillison.net/2020/Oct/9/git-scraping/

Data source: **Cyprus Electricity Authority (EAC)**
- https://www.eac.com.cy/en/distribution/faults/
