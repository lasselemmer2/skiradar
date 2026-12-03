"""Welche z10-Kacheln der Alpen enthalten Lawinengelände? → Liste (gruppiert für den Matrix-Job).

Grob-Prüfung mit Mapterhorn z10 (≈ 50 m): Anteil der Fläche ≥ 25° (auf 50 m entspricht das grob ≥ 30° im Feinraster).
Aufruf: python tools/auslauf_plan.py <gruppen> > plan.json
"""
import json, math, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
sys.path.insert(0, 'tools')
from auslauf_bauen import _reader, _decode, slope_deg, ll2tile

LON0, LAT0, LON1, LAT1 = 4.6, 43.6, 16.9, 48.4   # Alpen (mit Jura, Voralpen, Ligurische Alpen)

def frac(xy):
    x, y = xy
    try:
        d = _reader('planet').get(10, x, y)
    except Exception:
        return xy, 0.0
    if not d:
        return xy, 0.0
    e = _decode(d)
    n = 2 ** 10
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + .5) / n))))
    cs = 40075016.7 * math.cos(math.radians(lat)) / (n * e.shape[0])
    sl, _, _ = slope_deg(e, cs)
    return xy, float((sl >= 25).mean())

def main(groups=60):
    x0, y0 = ll2tile(LON0, LAT1, 10); x1, y1 = ll2tile(LON1, LAT0, 10)
    xs = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(frac, xs))
    keep = [xy for xy, f in res if f >= 0.02]
    print(f'{len(keep)} von {len(xs)} Kacheln mit Lawinengelände', file=sys.stderr)
    # nach Steilheitsanteil sortiert reihum verteilen → ähnliche Laufzeit je Gruppe
    keep.sort(key=lambda xy: -dict(res)[xy])
    g = [[] for _ in range(min(groups, len(keep)))]
    for i, xy in enumerate(keep):
        g[i % len(g)].append(f'{xy[0]},{xy[1]}')
    print(json.dumps({'include': [{'xy': ' '.join(b), 'alpha': '25', 'n': i} for i, b in enumerate(g)]}))

if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
