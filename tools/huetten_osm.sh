#!/usr/bin/env bash
# Hütten aus OpenStreetMap-Auszügen filtern und in die Pistendatei schreiben.
# Quelle: OpenStreetMap Frankreich, Auszüge je Region (Geofabrik nimmt von GitHub-Servern keine Verbindungen an, der Job hing dort nur).
# Gegenden ohne Auszug (Bayern, Slowenien …) fragt huetten_bauen.py bei Overpass ab; klappt das nicht, bleiben dort die Hütten vom letzten Stand.
# Aufruf: tools/huetten_osm.sh <alpen-pisten.json.gz>
set -euo pipefail
ziel="$1"; tmp="${RUNNER_TEMP:-/tmp}/huetten"; rm -rf "$tmp"; mkdir -p "$tmp/poly"
command -v osmium >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq osmium-tool; }
B=https://download.openstreetmap.fr; UA='MetaSnow-Datenbau (GitHub Action, woechentlich)'
hol(){ curl -sSLf --retry 2 --retry-delay 20 --retry-all-errors --connect-timeout 20 --speed-limit 200000 --speed-time 60 -A "$UA" -o "$2" "$1"; }
: > "$tmp/poi.geojsonseq"; : > "$tmp/ort.geojsonseq"; ok=0
for r in austria switzerland france/rhone_alpes france/provence_alpes_cote_d_azur france/franche_comte \
         italy/valle_aosta italy/piemonte italy/lombardia italy/trentino_alto_adige italy/veneto italy/friuli_venezia_giulia italy/liguria italy/emilia_romagna italy/toscana; do
  n="${r##*/}"; f="$tmp/$n.osm.pbf"; t0=$SECONDS
  if hol "$B/polygons/europe/$r.poly" "$tmp/$n.poly" && hol "$B/extracts/europe/$r-latest.osm.pbf" "$f" \
     && osmium tags-filter --overwrite "$f" nwr/amenity=restaurant,cafe,bar,pub,biergarten,fast_food nwr/tourism=alpine_hut -o "$tmp/a.osm.pbf" \
     && osmium tags-filter --overwrite "$f" a/landuse=residential,commercial,retail -o "$tmp/b.osm.pbf" \
     && osmium export --overwrite "$tmp/a.osm.pbf" -f geojsonseq --add-unique-id=type_id -o "$tmp/a.seq" \
     && osmium export --overwrite "$tmp/b.osm.pbf" -f geojsonseq --geometry-types=polygon -o "$tmp/b.seq"; then
    cat "$tmp/a.seq" >> "$tmp/poi.geojsonseq"; cat "$tmp/b.seq" >> "$tmp/ort.geojsonseq"; mv "$tmp/$n.poly" "$tmp/poly/"; ok=$((ok+1))
    echo "$r: $(du -m "$f" | cut -f1) MB, $((SECONDS-t0)) s"
  else echo "::warning::Hütten: Auszug $r nicht ladbar – dort Overpass bzw. letzter Stand"; fi
  rm -f "$f"
done
[ $ok -gt 0 ] || { echo '::error::Hütten: kein einziger Auszug ladbar'; exit 1; }
python3 "$(dirname "$0")/huetten_bauen.py" "$ziel" "$tmp/poi.geojsonseq" "$tmp/poly" "$tmp/ort.geojsonseq"
