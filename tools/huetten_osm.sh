#!/usr/bin/env bash
# Hütten aus dem Geofabrik-Alpen-Auszug (OpenStreetMap) filtern und in die Pistendatei schreiben.
# Aufruf: tools/huetten_osm.sh <alpen-pisten.json.gz>
set -euo pipefail
ziel="$1"; tmp="${RUNNER_TEMP:-/tmp}/huetten"; mkdir -p "$tmp"
command -v osmium >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq osmium-tool; }
[ -s "$tmp/alps.osm.pbf" ] || curl -sSLf --retry 6 --retry-delay 120 --retry-all-errors -A 'MetaSnow-Datenbau (GitHub Action, woechentlich)' -o "$tmp/alps.osm.pbf" https://download.geofabrik.de/europe/alps-latest.osm.pbf
curl -sSLf --retry 6 --retry-delay 120 --retry-all-errors -o "$tmp/alps.poly" https://download.geofabrik.de/europe/alps.poly
ls -la "$tmp"
osmium tags-filter --overwrite "$tmp/alps.osm.pbf" nwr/amenity=restaurant,cafe,bar,pub,biergarten,fast_food nwr/tourism=alpine_hut -o "$tmp/poi.osm.pbf"
osmium export --overwrite "$tmp/poi.osm.pbf" -f geojsonseq --add-unique-id=type_id -o "$tmp/poi.geojsonseq"
osmium tags-filter --overwrite "$tmp/alps.osm.pbf" a/landuse=residential,commercial,retail -o "$tmp/ort.osm.pbf"
osmium export --overwrite "$tmp/ort.osm.pbf" -f geojsonseq --geometry-types=polygon -o "$tmp/ort.geojsonseq"
rm -f "$tmp/alps.osm.pbf"
ls -la "$tmp"
python3 "$(dirname "$0")/huetten_bauen.py" "$ziel" "$tmp/poi.geojsonseq" "$tmp/alps.poly" "$tmp/ort.geojsonseq"
