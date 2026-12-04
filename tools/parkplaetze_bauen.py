#!/usr/bin/env python3
"""Alle Parkplätze der Alpen (OSM amenity=parking) als Kacheln für die App.

Eingabe: geojsonseq aus `osmium export` (Punkte und Flächen). Je Parkplatz ein Punkt (Flächen: Mittelpunkt) mit
Gebühr (fee: 0 = gratis, 1 = kostenpflichtig, -1 = unbekannt), Name, Preis (charge), Plätze, Art und ein paar Zusatzangaben.
Private/gesperrte Parkplätze (access=private/no/permit) fallen weg. Ausgabe: AUSGABE/{x}_{y}.json je Kachel Zoom 10.

Aufruf: parkplaetze_bauen.py PARK.geojsonseq AUSGABE_DIR
"""
import json, math, os, sys
from collections import defaultdict

def tile(lon, lat, z=10):
    n = 2 ** z
    return int((lon + 180) / 360 * n), int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)

def centroid(g):
    t = g['type']; c = g['coordinates']
    if t == 'Point': return c
    if t == 'Polygon': ring = c[0]
    elif t == 'MultiPolygon': ring = max((p[0] for p in c), key=len)
    else: return None
    xs = [p[0] for p in ring[:-1]] or [ring[0][0]]; ys = [p[1] for p in ring[:-1]] or [ring[0][1]]
    return [sum(xs) / len(xs), sum(ys) / len(ys)]

def main():
    src, out = sys.argv[1:3]
    os.makedirs(out, exist_ok=True)
    T = defaultdict(list); n = skip = 0
    with open(src, encoding='utf-8') as f:
        for line in f:
            line = line.strip().lstrip('\x1e')
            if not line: continue
            try: ft = json.loads(line)
            except Exception: continue
            p = ft.get('properties') or {}
            if p.get('amenity') != 'parking': continue
            if p.get('access') in ('private', 'no', 'permit'): skip += 1; continue
            c = centroid(ft.get('geometry') or {})
            if not c: continue
            fv = str(p.get('fee', '')).lower()
            fee = 0 if fv in ('no', 'free') else (1 if fv and fv != 'unknown' else -1)
            cap = p.get('capacity'); cap = int(cap) if cap and str(cap).isdigit() else None
            fl = (1 if p.get('park_ride') not in (None, 'no') else 0) | (2 if p.get('access') == 'customers' else 0) | (4 if p.get('supervised') == 'yes' else 0)
            x = {}
            for k, kk in (('opening_hours', 'oh'), ('maxstay', 'ms'), ('operator', 'op'), ('fee:conditional', 'fc'), ('capacity:disabled', 'cd')):
                if p.get(k): x[kk] = str(p[k])[:80]
            e = [round(c[0], 5), round(c[1], 5), fee, (p.get('name') or '')[:60], (p.get('charge') or '')[:60], cap, p.get('parking') or '', fl]
            if x: e.append(x)
            T[tile(c[0], c[1])].append(e); n += 1
    for (tx, ty), L in T.items():
        with open(os.path.join(out, f'{tx}_{ty}.json'), 'w', encoding='utf-8') as f: json.dump(L, f, ensure_ascii=False, separators=(',', ':'))
    print('Parkplätze', n, 'in', len(T), 'Kacheln, ausgelassen (privat)', skip, flush=True)

if __name__ == '__main__':
    main()
