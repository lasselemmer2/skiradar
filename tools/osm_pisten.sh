#!/usr/bin/env bash
# Alpen-Auszug (OpenStreetMap, Geofabrik) laden und Pisten + Lifte herausfiltern – für die Gegenprobe in pisten_pruefen.py.
# Der Auszug bleibt liegen, tools/huetten_osm.sh nimmt danach denselben.   Aufruf: tools/osm_pisten.sh <ziel.geojsonseq>
set -euo pipefail
tmp="${RUNNER_TEMP:-/tmp}/huetten"; mkdir -p "$tmp"
command -v osmium >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq osmium-tool; }
curl -sSLf --retry 3 --retry-delay 60 --retry-all-errors -A 'MetaSnow-Datenbau (GitHub Action, woechentlich)' -o "$tmp/alps.osm.pbf.teil" https://download.geofabrik.de/europe/alps-latest.osm.pbf
mv "$tmp/alps.osm.pbf.teil" "$tmp/alps.osm.pbf"
osmium tags-filter --overwrite "$tmp/alps.osm.pbf" w/piste:type=downhill w/aerialway=gondola,cable_car,chair_lift,mixed_lift,t-bar,j-bar,platter,drag_lift -o "$tmp/pisten.osm.pbf"
osmium export --overwrite "$tmp/pisten.osm.pbf" -f geojsonseq --geometry-types=linestring -o "$1"
wc -l "$1"
