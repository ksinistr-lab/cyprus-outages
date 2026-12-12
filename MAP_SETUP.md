# Cyprus Power Outages Map - Setup Instructions

## Quick Start

### 1. Extract Cyprus Basemap (One-time setup)

Run this once to create the basemap tile package:

```bash
bash scripts/extract_basemap.sh 20261210
```

This will:
- Download Protomops basemap for build date `20261210`
- Extract only Cyprus region (bbox: 32.2,34.5,34.7,35.8)
- Output: `docs/cyprus.pmtiles`

**Note:** This requires the `pmtiles` CLI tool installed:
```bash
pip install pmtiles
```

---

### 2. Enable GitHub Pages

1. Go to: **Settings → Pages**
2. Under **Build and deployment**:
   - Source: Select **GitHub Actions**
   - Branch: **main**
   - Folder: **/docs (root)**
3. Save

---

### 3. Manual Testing (Local)

To test locally before deploying:

```bash
# Start the Range-capable dev server (see note below)
python3 scripts/dev_server.py --directory docs --port 8000

# Open in browser
open http://127.0.0.1:8000/
```

> **Important:** pmtiles.js (v3) requires HTTP Byte Serving (`206 Partial Content`)
> to stream PMTiles archives. The stock `python3 -m http.server` ignores Range
> headers and always answers `200` with the full file, which makes pmtiles.js
> throw *"Server returned no content-length header or content-length exceeding
> request. Check that your storage backend supports HTTP Byte Serving."*
> `scripts/dev_server.py` is a stdlib-only static server with Range support.

You can also verify the tile pipeline headlessly:

```bash
python3 scripts/test_pmtiles_fetch.py --url http://127.0.0.1:8000/cyprus.pmtiles --tile 8/151/101
```

---

## Workflow Behavior

The `build-map.yml` workflow runs automatically when:
- Any file in `docs/`, `scripts/`, or `data/` is pushed
- Manual trigger via `workflow_dispatch`

The workflow:
1. Checks out full git history (`fetch-depth: 0`)
2. Builds `outages.db` from `git-history`
3. Exports to `docs/timeline.geojson`
4. Deploys to GitHub Pages

---

## Architecture

```
Repository Structure:
├── .github/workflows/
│   └── build-map.yml         # CI/CD for map deployment
├── data/
│   └── locations.json        # District & village coordinates
├── scripts/
│   ├── extract_basemap.sh    # Basemap extraction tool
│   └── export_geojson.py     # History to GeoJSON converter
├── docs/
│   ├── cyprus.pmtiles        # Cyprus basemap (generated)
│   └── index.html            # Interactive map viewer
├── outages.json              # Current outages (auto-generated)
├── outages.db                # Git history database (generated)
└── .gitignore                # Excludes generated files
```

---

## Technologies

- **MapLibre GL JS v4** - Open-source vector map library
- **Protomaps** - Vector tile format (PMTiles)
- **git-history** - SQLite database from git history
- **Pure JavaScript** - No build tools, no Node.js

---

## Manual Trigger

To manually run the build:

1. Go to: **Actions → Build and Deploy Outages Map**
2. Click **"Run workflow"**
3. Select branch: **main**
4. Click **"Run workflow"**

---

## Troubleshooting

### "Permission denied" for push
Enable workflow permissions in repository settings:
- **Settings → Actions → General**
- Workflow permissions: **Read and write permissions**

### No data showing on map
- Check that `outages.json` has been generated
- Run the workflow manually to regenerate `timeline.geojson`

### PMTiles not loading
- Ensure `docs/cyprus.pmtiles` exists
- Run `bash scripts/extract_basemap.sh 20261210`

---

## Deployment Status

Current deployment: Check at
[https://ksinistr-lab.github.io/cyprus-outages/](https://ksinistr-lab.github.io/cyprus-outages/)

---

## Credits

Based on **Git Scraping** methodology by **Simon Wilson**
- https://simonwillison.net/2020/Oct/9/git-scraping/

Data source: **Cyprus Electricity Authority (EAC)**
- https://www.eac.com.cy/en/distribution/faults/
