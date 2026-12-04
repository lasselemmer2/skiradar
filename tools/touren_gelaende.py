#!/usr/bin/env python3
"""Gelände jeder Skitour einmal zentral vorberechnen (für den Tourengänger-Modus der App).

Für jeden OSM-Weg (piste:type=skitour bzw. Skiroute/Freeride) werden genau die Punkte erzeugt, die auch die App
erzeugt (alle ~20 m entlang der Geometrie aus der Pistendatei), und je Punkt gespeichert:
  Höhe, Steilheit an der Spur, steilste Stelle im Umkreis von 7 m, Hangrichtung (8 Sektoren), Lawinen-Auslaufklasse.
Dazu Geländefallen (≤ 40 m vom Weg). Gleiche Formeln wie in der App (tmTerrain), nur eben einmal für alle Touren.
Die App rechnet dann nur noch den täglich wechselnden Teil (Lagebericht, Schnee) – sofort, ohne Downloads.

Gletscher: optional OSM natural=glacier (Overpass-JSON mit Geometrie) → je Punkt ein Bit „auf Gletscher“ (Bit 5 im letzten Byte),
damit die App Skihochtouren (Seil, Gurt, Spaltenbergung) erkennt – unabhängig von der Steilheit.

Aufruf: touren_gelaende.py PISTEN.json.gz AUSLAUF.pmtiles FALLEN_DIR AUSGABE.json.gz [GLETSCHER.json]
"""
import base64, concurrent.futures as cf, gzip, io, json, math, os, struct, sys, threading, time, urllib.error, urllib.request
import numpy as np
from PIL import Image
from pmtiles.reader import Reader, MmapSource

UA = 'MetaSnow-Touren/1.0 (+https://metasnow.dach-auktionen.de)'
MAP = 'https://download.mapterhorn.com/'

# ---------------------------------------------------------------- Höhenmodell (wie tools/auslauf_bauen.py)
_lock = threading.Lock(); _dirs = {}; _readers = {}
def _range(url, off, ln):
    k = (url, off, ln)
    if k in _dirs: return _dirs[k]
    for t in range(5):
        try:
            rq = urllib.request.Request(url, headers={'Range': f'bytes={off}-{off + ln - 1}', 'User-Agent': UA})
            with urllib.request.urlopen(rq, timeout=60) as r: b = r.read()
            break
        except urllib.error.HTTPError: raise
        except Exception:
            if t == 4: raise
            time.sleep(2 + 3 * t)
    if ln <= 65536:
        with _lock: _dirs[k] = b
    return b
def _reader(name):
    with _lock:
        if name not in _readers:
            url = MAP + name + '.pmtiles'
            _readers[name] = Reader(lambda off, ln, u=url: _range(u, off, ln))
        return _readers[name]
def _decode(b):
    a = np.asarray(Image.open(io.BytesIO(b)).convert('RGB')).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768   # float32: ~1900 Kacheln passen so in den Speicher
def dem_tile(x, y, z=13):
    try:
        d = _reader(f'6-{x >> (z - 6)}-{y >> (z - 6)}').get(z, x, y)
        if d: return _decode(d)
    except urllib.error.HTTPError as e:
        if e.code not in (403, 404): raise
    zp = 12
    d = _reader('planet').get(zp, x >> (z - zp), y >> (z - zp))
    if not d: return None
    e = _decode(d); k = 1 << (z - zp); n = e.shape[0] // k; ox = (x % k) * n; oy = (y % k) * n
    return np.asarray(Image.fromarray(e[oy:oy + n, ox:ox + n], mode='F').resize((512, 512), Image.BILINEAR)).astype(np.float32)

# ---------------------------------------------------------------- Formeln der App
def hv(a, b):   # rtHv
    k = math.pi / 180
    x = math.sin((b[1] - a[1]) * k / 2) ** 2 + math.cos(a[1] * k) * math.cos(b[1] * k) * math.sin((b[0] - a[0]) * k / 2) ** 2
    return 12742000 * math.asin(math.sqrt(x))
def jround(v): return math.floor(v + 0.5)   # Math.round
def xy(lon, lat, z):
    n = 2 ** z
    return ((lon + 180) / 360 * n, (1 - math.log(math.tan(lat * math.pi / 180) + 1 / math.cos(lat * math.pi / 180)) / math.pi) / 2 * n)
def samples(c):
    P = []
    for i in range(1, len(c)):
        a, b = c[i - 1], c[i]; d = hv(a, b); n = max(1, jround(d / 20))
        for k in range(0 if i == 1 else 1, n + 1):
            t = k / n; P.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return P

T = {}
def el(lon, lat):
    x, y = xy(lon, lat, 13); tx, ty = math.floor(x), math.floor(y); t = T.get((tx, ty))
    if t is None: return float('nan')
    N = t.shape[0]; u = max(0, min(N - 1.001, (x - tx) * N - .5)); v = max(0, min(N - 1.001, (y - ty) * N - .5))
    i, j = math.floor(u), math.floor(v); fu, fv = u - i, v - j
    return (float(t[j, i]) * (1 - fu) + float(t[j, i + 1]) * fu) * (1 - fv) + (float(t[j + 1, i]) * (1 - fu) + float(t[j + 1, i + 1]) * fu) * fv
H = 12
def slope(lon, lat):
    dl = H / (111320 * math.cos(lat * math.pi / 180)); dp = H / 110540
    A, B, C = el(lon - dl, lat + dp), el(lon, lat + dp), el(lon + dl, lat + dp)
    D, F = el(lon - dl, lat), el(lon + dl, lat)
    G, Hh, I = el(lon - dl, lat - dp), el(lon, lat - dp), el(lon + dl, lat - dp)
    gx = ((C + 2 * F + I) - (A + 2 * D + G)) / (8 * H); gy = ((G + 2 * Hh + I) - (A + 2 * B + C)) / (8 * H)
    if not (math.isfinite(gx) and math.isfinite(gy)): return None
    return (math.atan(math.hypot(gx, gy)) * 180 / math.pi, ((math.atan2(-gx, gy) * 180 / math.pi) + 360) % 360)
RING = [(math.sin(math.radians(d)) * 7, math.cos(math.radians(d)) * 7) for d in (0, 90, 180, 270)]

RO = {}
def ro_at(lon, lat):
    x, y = xy(lon, lat, 13); tx, ty = math.floor(x), math.floor(y); t = RO.get((tx, ty))
    if t is None: return 0
    N = t.shape[0]; i0, j0 = math.floor((x - tx) * N), math.floor((y - ty) * N); m = 0
    for j in range(max(0, j0 - 1), min(N - 1, j0 + 1) + 1):
        for i in range(max(0, i0 - 1), min(N - 1, i0 + 1) + 1):
            r, a = t[j, i, 0], t[j, i, 3]
            if a < 20: continue
            c = 3 if r <= 45 else 2 if r <= 90 else 1
            if c > m: m = c
    return m

# ---------------------------------------------------------------- Gletscher (OSM natural=glacier)
def load_glaciers(path):
    try:
        import shapely
        from shapely.geometry import Polygon, LineString
        from shapely.ops import polygonize, unary_union
        js = json.load(open(path))
    except Exception as e:
        print('Gletscher: nicht geladen', e, flush=True); return None
    polys = []
    for el_ in js.get('elements', []):
        try:
            if el_['type'] == 'way' and el_.get('geometry'):
                c = [(p['lon'], p['lat']) for p in el_['geometry']]
                if len(c) >= 4 and c[0] == c[-1]: polys.append(Polygon(c).buffer(0))
            elif el_['type'] == 'relation':
                outer, inner = [], []
                for m in el_.get('members', []):
                    if m.get('type') != 'way' or not m.get('geometry'): continue
                    ln = LineString([(p['lon'], p['lat']) for p in m['geometry']])
                    (inner if m.get('role') == 'inner' else outer).append(ln)
                if not outer: continue
                g = unary_union(list(polygonize(outer)))
                if inner: g = g.difference(unary_union(list(polygonize(inner))))
                if not g.is_empty: polys.append(g.buffer(0))
        except Exception as e:
            print('Gletscher: Form übersprungen', el_.get('id'), e, flush=True)
    polys = [g for g in polys if g is not None and not g.is_empty]
    print('Gletscherflächen', len(polys), flush=True)
    if not polys: return None
    return shapely.STRtree(polys), polys

def save_glaciers(G, path):
    """Kompakte Gletscherflächen für die App: vereinfacht (~15 m), Ringe als Differenzen in 1e-4°."""
    tree, polys = G
    out = []
    def enc(ring):
        c = list(ring.coords); r = []; px = py = 0
        for x, y in c:
            xi, yi = int(round(x * 1e4)), int(round(y * 1e4)); r += [xi - px, yi - py]; px, py = xi, yi
        return r
    for g in polys:
        try: g = g.simplify(0.00015, preserve_topology=True)
        except Exception: pass
        for pg in (list(g.geoms) if hasattr(g, 'geoms') else [g]):
            if pg.is_empty or pg.geom_type != 'Polygon' or pg.area < 2e-7: continue
            out.append([enc(pg.exterior)] + [enc(h) for h in pg.interiors])
    with gzip.open(path, 'wt', encoding='utf-8') as f: json.dump({'v': 1, 'g': out}, f, separators=(',', ':'))
    print('Gletscher für die App:', len(out), 'Flächen,', os.path.getsize(path) // 1024, 'kB', flush=True)

def on_glacier(G, P):
    import shapely
    tree, polys = G
    pts = shapely.points([(lon, lat) for lon, lat in P])
    hit = np.zeros(len(P), dtype=bool)
    idx = tree.query(pts, predicate='intersects')
    if idx.size: hit[idx[0]] = True
    return hit

# ---------------------------------------------------------------- Ablauf
def main():
    pis, aus, fdir, out = sys.argv[1:5]
    GL = load_glaciers(sys.argv[5]) if len(sys.argv) > 5 else None
    if GL and len(sys.argv) > 6: save_glaciers(GL, sys.argv[6])
    B = json.load(gzip.open(pis))
    W = {}; RAW = {}
    for k, els in B['blocks'].items():
        if isinstance(els, str): els = json.loads(els)
        for e in els:
            if not isinstance(e, list): continue
            wid, t, d = e[0], e[1], e[2]
            if t.get('aerialway'): continue
            ty = t.get('piste:type', '')
            kind = 't' if ty == 'skitour' else ('r' if ty not in ('nordic', 'hike', 'sled') and t.get('piste:difficulty') in ('freeride', 'extreme') else None)
            if not kind or wid in W or len(d) < 4: continue
            x = y = 0; g = []
            for i in range(0, len(d), 2): x += d[i]; y += d[i + 1]; g.append((x / 1e5, y / 1e5))
            W[wid] = g; RAW[wid] = (d, (t.get('piste:name') or t.get('name') or t.get('ref') or '').strip(), kind)
    print('Wege', len(W), flush=True)
    S = {wid: samples(g) for wid, g in W.items()}
    print('Punkte', sum(len(p) for p in S.values()), flush=True)
    need = set()
    for P in S.values():
        for lon, lat in P:
            x, y = xy(lon, lat, 13)
            for dx in (-.004, .004):
                for dy in (-.004, .004): need.add((math.floor(x + dx), math.floor(y + dy)))
    print('Höhenkacheln', len(need), flush=True)
    done = [0]
    def get(k):
        try: v = dem_tile(*k)
        except Exception as e: print('Kachel', k, e, flush=True); v = None
        done[0] += 1
        if done[0] % 200 == 0: print('  geladen', done[0], flush=True)
        return k, v
    with cf.ThreadPoolExecutor(24) as ex:
        for k, v in ex.map(get, sorted(need)):
            if v is not None: T[k] = v
    print('Höhenkacheln ok', len(T), flush=True)
    # Lawinen-Auslauf (Zoom 13) aus der fertigen pmtiles-Datei
    rd = Reader(MmapSource(open(aus, 'rb')))
    for k in need:
        b = rd.get(13, k[0], k[1])
        if b: RO[k] = np.asarray(Image.open(io.BytesIO(b)).convert('RGBA'))
    print('Auslaufkacheln', len(RO), flush=True)
    # Geländefallen je Block (Zoom 10)
    FA = {}
    def fallen(x10, y10):
        k = (x10, y10)
        if k not in FA:
            p = os.path.join(fdir, f'{x10}_{y10}.json')
            FA[k] = json.load(open(p)).get('f', []) if os.path.exists(p) else []
        return FA[k]
    res = {}; nt = 0
    for wid, P in S.items():
        gl = on_glacier(GL, P) if GL else None
        buf = bytearray(); lo0 = min(p[0] for p in P); lo1 = max(p[0] for p in P); la0 = min(p[1] for p in P); la1 = max(p[1] for p in P)
        for pi_, (lon, lat) in enumerate(P):
            z = el(lon, lat); s0 = slope(lon, lat); a0 = s0[0] if s0 else 0; best = s0 or (0, 0)
            dl = 1 / (111320 * math.cos(lat * math.pi / 180)); dp = 1 / 110540
            for ex_, ny in RING:
                s = slope(lon + ex_ * dl, lat + ny * dp)
                if s and s[0] > best[0]: best = s
            k8 = jround(best[1] / 45) % 8
            zi = int(round(z)) if math.isfinite(z) else -32768
            buf += struct.pack('<hBBB', max(-32768, min(32767, zi)), min(255, int(round(a0 * 2))), min(255, int(round(best[0] * 2))), k8 | (ro_at(lon, lat) << 3) | (32 if gl is not None and gl[pi_] else 0))
        tr = []
        ks = {tuple(math.floor(v) for v in xy(lon, lat, 10)) for lon, lat in P}
        for (x10, y10) in ks:
            for f in fallen(x10, y10):
                if f[0] < lo0 - .001 or f[0] > lo1 + .001 or f[1] < la0 - .001 or f[1] > la1 + .001: continue
                if min(hv((f[0], f[1]), p) for p in P) <= 40: tr.append([round(f[0], 5), round(f[1], 5), f[2]])
        nt += len(tr)
        d, nm, kind = RAW[wid]
        res[str(wid)] = [len(P), base64.b64encode(bytes(buf)).decode(), tr or 0, d, nm, kind]   # d = Geometrie wie in der Pistendatei (×1e5, Differenzen)
    o = {'v': 3, 'gl': 1 if GL else 0, 't': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'pisten': B.get('date'), 'w': res}
    with gzip.open(out, 'wt', encoding='utf-8') as f: json.dump(o, f, separators=(',', ':'))
    print('fertig', len(res), 'Wege,', nt, 'Fallen,', os.path.getsize(out) // 1024, 'kB', flush=True)

if __name__ == '__main__':
    main()
