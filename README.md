# Cyprus Power Outages Monitor

> Real-time and historical monitoring of power outages in Cyprus using the Git Scraping methodology

[![Scrape Power Outages](https://github.com/ksinistr-lab/cyprus-outages/actions/workflows/scrape.yml/badge.svg)](https://github.com/ksinistr-lab/cyprus-outages/actions/workflows/scrape.yml)
[![Build and Deploy Outages Map](https://github.com/ksinistr-lab/cyprus-outages/actions/workflows/build-map.yml/badge.svg)](https://github.com/ksinistr-lab/cyprus-outages/actions/workflows/build-map.yml)

## Overview

This project automatically monitors, archives, and visualizes power outages across Cyprus by scraping public data from the [Cyprus Electricity Authority (EAC)](https://www.eac.com.cy/en/distribution/faults/) website. It uses the **Git Scraping** technique pioneered by [Simon Willison](https://simonwillison.net/2020/Oct/9/git-scraping/), paired with a static interactive timeline map published on GitHub Pages.

## How It Works

1. **Every 30 minutes (`:13` and `:43`)**, GitHub Actions fetches the latest EAC faults page and validates it strictly via `scripts/scrape.py`
2. **Saves the snapshot** as `outages.json` (only if the page parsed cleanly and data changed)
3. **If `outages.json` changed**, `scripts/fetch_weather.py --best-effort --skip-if-current` incrementally updates `data/weather/<YYYY>.json` from Open-Meteo (skipping the API call if the current UTC hour is already stored), commits both snapshots to Git history, and immediately triggers `build-map.yml` via `workflow_call`
4. **`build-map.yml` compiles** the full git history and temperature archives via `scripts/export_geojson.py` into `docs/timeline.geojson` and deploys the interactive map to GitHub Pages (also runs on code/map pushes or manual dispatch)

### Why Git Scraping?

- **Free** - GitHub Actions minutes are unlimited for public repositories
- **Simple** - Standard-library Python scripts and declarative workflows
- **Historical** - Every commit is an immutable snapshot in time
- **Queryable** - Inspect any historical state via `git show`
- **Transparent** - All scraped snapshots and map sources are publicly available

## Interactive Outages Map

Live map: [https://ksinistr-lab.github.io/cyprus-outages/](https://ksinistr-lab.github.io/cyprus-outages/)

- Built with **MapLibre GL JS v4** and a self-hosted **Protomaps (`docs/cyprus.pmtiles`)** vector basemap
- Collapsible sidebar with **Cities** and **Villages** breakdown, stacked Fault/Scheduled bars, clickable category filters, and click-to-focus district navigation
- **Timeline** & **Heatmap** modes with an interactive **activity sparkline histogram** + toggleable **air temperature curve (`°C`)** over the time slider, per-city `°C` badges, window presets (`All`, `24h`, `7d`, `30d`), playback speed controls (`10m`–`6h`), and multi-outage popups in `Asia/Nicosia` time
- Geocodes both Greek and English EAC location names against an OSM-derived Cyprus gazetteer (`data/locations.json`)

See [MAP_SETUP.md](MAP_SETUP.md) for basemap extraction, GitHub Pages setup, and deployment details.

## Data Source

**Website**: [EAC Outages Page](https://www.eac.com.cy/en/distribution/faults/)

**Organization**: Cyprus Electricity Authority (EAC)

**Coverage**: All 5 districts of the Republic of Cyprus
- Lefkosia (Nicosia)
- Lemesos (Limassol)
- Larnaka (Larnaca)
- Pafos (Paphos)
- Ammochostos (Famagusta)

## Repository Structure

```text
.
├── .github/
│   └── workflows/
│       ├── scrape.yml           # Scheduled EAC scraper (:13, :43) + weather & deploy trigger
│       ├── build-map.yml        # GeoJSON export & GitHub Pages deploy (push / workflow_call)
│       └── test.yml             # Unit tests on push & pull requests
├── data/
│   ├── locations.json           # Cyprus OSM gazetteer (districts & 880+ places)
│   └── weather/                 # Yearly-sharded hourly °C archives (e.g. 2026.json)
├── docs/
│   ├── cyprus.pmtiles           # Cyprus vector basemap (Protomaps)
│   └── index.html               # Interactive MapLibre GL JS timeline viewer
├── scripts/
│   ├── scrape.py                # Strict EAC HTML parser & validator
│   ├── fetch_weather.py         # Incremental Open-Meteo hourly temperature fetcher
│   ├── export_geojson.py        # Git history + weather -> docs/timeline.geojson
│   ├── extract_locations.py     # Gazetteer extractor from cyprus.pmtiles
│   ├── extract_basemap.sh       # Protomaps regional PMTiles extractor
│   ├── dev_server.py            # Local static server with HTTP Range (206) support
│   └── test_pmtiles_fetch.py    # Headless PMTiles Range-request verifier
├── tests/                       # Python stdlib unittest suite
├── analyze.py                   # CLI snapshot & commit-history analyzer
├── outages.json                 # Current outage snapshot (auto-updated)
├── MAP_SETUP.md                 # Map setup and deployment guide
├── README.md                    # This file
└── LICENSE                      # MIT License
```

## Usage

### View Current Outages

```bash
git clone https://github.com/ksinistr-lab/cyprus-outages.git
cd cyprus-outages

cat outages.json | jq '.'
```

### Analyze Outages

```bash
# Summary of current outages
python3 analyze.py

# Summary + git history report saved to report_<timestamp>.md
python3 analyze.py --report
```

### Preview the Interactive Map Locally

```bash
# 1. Build docs/timeline.geojson from git history
python3 scripts/export_geojson.py

# 2. Start the Range-capable local dev server
python3 scripts/dev_server.py --directory docs --port 8000

# 3. Open http://127.0.0.1:8000/ in your browser
```

### Run Tests

```bash
python3 -m unittest discover -s tests -v
```

### Query Git History

```bash
# View commits touching outages.json
git log --oneline outages.json

# See outage count from a specific commit
git show <commit-hash>:outages.json | jq length
```

## Data Format

Each record in `outages.json` preserves EAC's bilingual metadata and normalized timestamps:

| Field | Description |
|-------|-------------|
| `status` | Status (typically `"Active"`) |
| `category` | `"Fault"` or `"Scheduled Interruption"` |
| `provinceEn` / `provinceEl` | District name in English / Greek |
| `villageEn` / `villageEl` | Municipality or village name in English / Greek |
| `areaEn` / `areaEl` | Sub-area (or `"-"`) |
| `sectionEn` / `sectionEl` | Street/locality section (or `"-"`) |
| `startingDateTime` | Start timestamp (local `DD/MM/YYYY h:mm am/pm`) |
| `startingDateTimeRaw` | ISO-like local timestamp (`YYYY-MM-DD HH:MM:SS`, `Asia/Nicosia`) |
| `expectedRecoveryTime` | Expected restoration time or `"Under assessment"` |
| `expectedRecoveryTimeDisplay` | Display restoration string |
| `recoveryHours` | Estimated duration in hours (string) |
| `locationCombinedText` / `locationDisplayText` | Combined location label |

Example:
```json
{
  "areaEl": "-",
  "areaEn": "-",
  "category": "Scheduled Interruption",
  "expectedRecoveryTime": "12/12/2026 5:00 pm",
  "expectedRecoveryTimeDisplay": "12/12/2026 5:00 pm",
  "locationCombinedText": "Larnaka, Leivadia, Village center",
  "locationDisplayText": "Larnaka, Leivadia, Village center",
  "provinceEl": "Λάρνακα",
  "provinceEn": "Larnaka",
  "recoveryHours": "10",
  "sectionEl": "Κεντρο του χωριου",
  "sectionEn": "Village center",
  "startingDateTime": "12/12/2026 7:00 am",
  "startingDateTimeRaw": "2026-12-12 07:00:00",
  "status": "Active",
  "villageEl": "Λιβάδια Λάρνακας",
  "villageEn": "Leivadia"
}
```

## Workflow Schedule

- **Scrape & Publish (`scrape.yml`)**: Every 30 minutes off the hour (`:13`, `:43` UTC) following polite scraping etiquette, with sparse checkout and fail-closed validation. Whenever `outages.json` changes, it also runs `fetch_weather.py --best-effort --skip-if-current`, commits `outages.json` and `data/weather/<YYYY>.json` together, and triggers `build-map.yml` via `workflow_call`
- **Map Build & Deploy (`build-map.yml`)**: Runs via `workflow_call` from `scrape.yml` on outage updates, automatically on pushes touching `docs/**`, `scripts/**`, `data/locations.json`, `data/weather/**`, or `.github/workflows/build-map.yml`, and via manual `workflow_dispatch`
- **Tests (`test.yml`)**: Runs the stdlib `unittest` suite on pushes and pull requests
- **Quota**: Public repositories receive unlimited GitHub Actions minutes

## Important Notes

1. **Ethics**: Follow scraping etiquette — avoid hitting endpoints on the hour, identify with a User-Agent, and respect timeouts
2. **Legality**: All data is public, no authentication required
3. **Reliability**: Parsing is fail-closed so an upstream outage/HTML error page never overwrites `outages.json` with an empty array
4. **License**: EAC data belongs to EAC; repository code is MIT licensed

## Related Resources

- [Git Scraping Method by Simon Willison](https://simonwillison.net/2020/Oct/9/git-scraping/)
- [EAC Outages Page](https://www.eac.com.cy/en/distribution/faults/)
- [MapLibre GL JS](https://maplibre.org/)
- [Protomaps / PMTiles](https://docs.protomaps.com/)
- [Open-Meteo Weather API](https://open-meteo.com/)

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.

**Note**: The data collected belongs to the Cyprus Electricity Authority (EAC). This project is for educational and informational purposes only.

## Acknowledgments

- [Simon Willison](https://simonwillison.net/) for the Git Scraping methodology
- [Cyprus Electricity Authority](https://www.eac.com.cy/) for providing public outage data
- [OpenStreetMap](https://www.openstreetmap.org/) & [Protomaps](https://protomaps.com/) for basemap and settlement data
- [Open-Meteo](https://open-meteo.com/) for free historical and hourly weather data
