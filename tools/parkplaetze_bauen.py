#!/usr/bin/env python3
"""Alle Parkplätze der Alpen (OSM amenity=parking) als Kacheln für die App.

Eingabe: geojsonseq aus `osmium export` (Punkte und Flächen). Je Parkplatz ein Punkt (Flächen: Mittelpunkt) mit
Gebühr (fee: 0 = gratis, 1 = kostenpflichtig, -1 = unbekannt), Name, Preis (charge), Plätze, Art und ein paar Zusatzangaben.
Private/gesperrte Parkplätze (access=private/no/permit) fallen weg. Ausgabe: AUSGABE/{x}_{y}.json je Kachel Zoom 10.

Optional: WINTER.geojsonseq = Straßen mit Wintersperre (motor_vehicle/access/vehicle:conditional „no @ (Nov…)“,
winter_service=no, snowplowing=no, seasonal=summer). Parkplätze bis 250 m daneben bekommen Bit 8 („Zufahrt im Winter gesperrt“).

Aufruf: parkplaetze_bauen.py PARK.geojsonseq AUSGABE_DIR [WINTER.geojsonseq]
"""
import json, math, os, re, sys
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

WMON = ('nov', 'dec', 'jan', 'feb', 'mar', 'winter', 'snow')

MON = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']

def wraps_year(cond):
    # Zeitraum über den Jahreswechsel, z. B. „Oct-Jun“ oder „Oct 15-May 15“
    for m in re.finditer(r'(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*\d*\s*-\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)', cond):
        if MON.index(m.group(1)) > MON.index(m.group(2)): return True
    return False

def winter_closed(p):
    for k in ('motor_vehicle:conditional', 'access:conditional', 'vehicle:conditional', 'motorcar:conditional'):
        v = str(p.get(k) or '').lower()
        for part in v.split(';'):
            if '@' not in part: continue
            a, cond = part.split('@', 1)
            if a.strip() in ('no', 'private', 'destination') and (any(m in cond for m in WMON) or wraps_year(cond)): return True
    if str(p.get('winter_service', '')).lower() == 'no' or str(p.get('snowplowing', '')).lower() == 'no': return True
    if 'summer' in str(p.get('seasonal', '')).lower(): return True
    return False

def load_winter(path):
    # Raster ~0,002° (≈ 200 m) mit Punkten alle ~80 m entlang gesperrter Straßen
    G = set(); n = 0
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip().lstrip('\x1e')
            if not line: continue
            try: ft = json.loads(line)
            except Exception: continue
            p = ft.get('properties') or {}
            if not p.get('highway') or not winter_closed(p): continue
            g = ft.get('geometry') or {}
            lines = [g['coordinates']] if g.get('type') == 'LineString' else (g.get('coordinates') if g.get('type') == 'MultiLineString' else [])
            n += 1
            for L in lines:
                for (x0, y0), (x1, y1) in zip(L, L[1:]):
                    d = math.hypot((x1 - x0) * 77000, (y1 - y0) * 111000); k = max(1, int(d / 80))
                    for i in range(k + 1):
                        x = x0 + (x1 - x0) * i / k; y = y0 + (y1 - y0) * i / k
                        G.add((int(x / .002), int(y / .002)))
    print('Wintersperre: Straßenstücke', n, 'Rasterzellen', len(G), flush=True)
    return G

def near_winter(G, lon, lat):
    if not G: return False
    cx, cy = int(lon / .002), int(lat / .002)
    for a in (-1, 0, 1):
        for b in (-1, 0, 1):
            if (cx + a, cy + b) in G: return True
    return False

def main():
    src, out = sys.argv[1:3]
    W = load_winter(sys.argv[3]) if len(sys.argv) > 3 and os.path.exists(sys.argv[3]) else set()
    nw = 0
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
            if winter_closed(p) or near_winter(W, c[0], c[1]): fl |= 8; nw += 1
            x = {}
            for k, kk in (('opening_hours', 'oh'), ('maxstay', 'ms'), ('operator', 'op'), ('fee:conditional', 'fc'), ('capacity:disabled', 'cd')):
                if p.get(k): x[kk] = str(p[k])[:80]
            e = [round(c[0], 5), round(c[1], 5), fee, (p.get('name') or '')[:60], (p.get('charge') or '')[:60], cap, p.get('parking') or '', fl]
            if x: e.append(x)
            T[tile(c[0], c[1])].append(e); n += 1
    for (tx, ty), L in T.items():
        with open(os.path.join(out, f'{tx}_{ty}.json'), 'w', encoding='utf-8') as f: json.dump(L, f, ensure_ascii=False, separators=(',', ':'))
    print('Parkplätze', n, 'in', len(T), 'Kacheln, ausgelassen (privat)', skip, 'Wintersperre', nw, flush=True)

if __name__ == '__main__':
    main()
