#!/usr/bin/env bash
# Extract Cyprus basemap from Protomaps PMTiles
# Usage: bash scripts/extract_basemap.sh <BUILD_DATE>
# Example: bash scripts/extract_basemap.sh 20261210

set -euo pipefail

BUILD_DATE="${1:?Usage: bash scripts/extract_basemap.sh <BUILD_DATE>}"

# Create docs directory if it doesn't exist
mkdir -p docs

echo "Extracting Cyprus basemap from Protomaps (build: ${BUILD_DATE})..."
echo "Output: docs/cyprus.pmtiles"

pmtiles extract "https://build.protomaps.com/${BUILD_DATE}.pmtiles" docs/cyprus.pmtiles \
  --bbox=32.2,34.5,34.7,35.8 \
  --maxzoom=14

echo "Basemap extraction complete!"
echo "File size: $(du -h docs/cyprus.pmtiles | cut -f1)"
