#!/usr/bin/env python3
"""Schneehöhe genau – zentral vorberechnet (läuft als GitHub-Job, Ergebnis im Zweig „schnee-daten“).

Gleiche Rechnung wie früher in der App, nur einmal zentral für die ganzen Alpen auf ca. 200 m:
 1. Messstationen der letzten 48 h (stationen.json) = Ground Truth; je Station ein örtlicher Höhengradient
    (Regression über Nachbarstationen bis 40 km, 2–25 cm je 100 m, Standard 4 cm je 100 m).
 2. Je Rasterpunkt: bis 14 nächste Stationen (≤ 100 km), Messwert + Gradient × Höhenunterschied (±1500 m),
    Gewicht 1/(d²+0,25 km²) / (1+|Δh|/200 m) – an einer Station gilt praktisch ihr Messwert.
    Kreuzvalidierung 1.12.2026 (578 Stationen): Ø 9,0 cm daneben (nur nächste Station: Ø 20 cm).
 2b. Hintergrund SNOWGRID (1-km-Schneeanalyse der GeoSphere Austria, CC BY 4.0, Österreich + Umgebung, Stand gestern):
    erst an den Stationen geeicht (Abweichung der Nachbarn ähnlicher Höhe, gedämpft), dann mit den Stationen gemischt –
    zählt wie eine Station in 8 km Entfernung. Neben einer Station ähnlicher Höhe gilt also weiter deren Messwert,
    wo nur Tal-Stationen in der Nähe sind (Ostösterreich), die Analyse. Vorher wurde dort vom Tal hochgerechnet:
    an 138 unabhängigen Bergstationen über 1.500 m (26.12.2026) im Mittel 28 cm zu wenig, jetzt ~10 cm (Streuung 57 → 43 cm),
    in Steiermark/Ober-/Niederösterreich 53 → 16 cm zu wenig.
 2c. Ausreißer (Station weicht > Faktor 2,5–3 von dem ab, was die Nachbarn erwarten lassen – verweht, defekt) zählen nur zu 10 %.
 3. Hang & Sonne: Schmelze der letzten 5 Tage auf genau diesem Hang minus Schmelze im flachen Messfeld
    (Temperatur, Niederschlag, Sonnenscheindauer des nächsten Wetterpunkts, Sonnenstand stündlich).
 4. Sehr steil: > 38° × 0,85, > 48° × 0,5.
Ausgabe: meta.json + Kacheln je 0,5° × 0,5° als 8-Bit-Graustufen-PNG (Wert = cm/2, 255 = keine Daten).
"""
import gzip, io, json, math, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
from scipy.spatial import cKDTree
from scipy.ndimage import map_coordinates, gaussian_filter, uniform_filter
from skimage.measure import find_contours, approximate_polygon

OUT = sys.argv[1] if len(sys.argv) > 1 else 'schnee'
CACHE = os.environ.get('GELAENDE_CACHE', 'gelaende-cache')
# Je Datei mehrere unabhängige Wege: fällt raw.githubusercontent.com kurz aus (z. B. 503 „Backend.max_conn reached“
# am 26.12.2026), kommt dieselbe Datei über das Release bzw. die Contents-API (anderes Backend).
_API = 'https://api.github.com/repos/lasselemmer2/skiradar/contents/{f}?ref={b}'
STX_URL = ['https://raw.githubusercontent.com/lasselemmer2/skiradar/stationen-daten/stationen.json',
           _API.format(f='stationen.json', b='stationen-daten')]
WX_URL = ['https://raw.githubusercontent.com/lasselemmer2/skiradar/wetter-daten/wetter-berg.json.gz',
          'https://github.com/lasselemmer2/skiradar/releases/download/wetter/wetter-berg.json.gz',
          _API.format(f='wetter-berg.json.gz', b='wetter-daten')]
SG_URL = 'https://dataset.api.hub.geosphere.at/v1/grid/historical/snowgrid_cl-v2-1d-1km'
SG_BBOX = '46.161329,9.39391,49.177527,17.38218'          # ganzes Gebiet der Analyse (S, W, N, O)
SG_D = 8.0                                             # SNOWGRID zählt wie eine Station in 8 km Entfernung
SG_G = float(os.environ.get('SG_G', .1))              # cm je m Höhenunterschied innerhalb der 1-km-Zelle
DEM = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
LON0, LON1, LAT0, LAT1 = 4.5, 17.5, 43.5, 48.5        # Alpenraum (W, O, S, N)
NX, NY = 360, 540                                      # Zellen je Grad (≈ 213 m × 206 m)
CW, CH = 180, 270                                      # Kachel = 0,5° × 0,5°
W, H = int(round((LON1 - LON0) * NX)), int(round((LAT1 - LAT0) * NY))
ZD = 10                                                # Geländemodell-Zoom (≈ 105 m)
ISO = [10, 25, 50, 75, 100, 150, 200, 300]             # Schnee-Höhenlinien in cm

def get(url, tries=4):
    """Lädt eine Datei; url darf eine Liste gleichwertiger Quellen sein (je Runde alle der Reihe nach)."""
    urls = [url] if isinstance(url, str) else list(url)
    for k in range(tries):
        for i, u in enumerate(urls):
            hdr = {'User-Agent': 'schneefeld-abruf/1.0'}
            if u.startswith('https://api.github.com/'):
                hdr['Accept'] = 'application/vnd.github.raw'
                if os.environ.get('GH_TOKEN'): hdr['Authorization'] = 'Bearer ' + os.environ['GH_TOKEN']
            try:
                with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=60) as r:
                    return r.read()
            except Exception as e:
                if k == tries - 1 and i == len(urls) - 1: raise
                if len(urls) > 1: print(f'Abruf fehlgeschlagen ({e}) – {u}', flush=True)
        time.sleep(3 + 6 * k)                              # 3, 9, 15 s zwischen den Runden

# ---------- Gelände (einmal berechnet, im Job-Cache) ----------
def gelaende():
    fn = os.path.join(CACHE, f'gelaende_{NX}_{NY}_{LON0}_{LAT0}.npz')
    if os.path.exists(fn):
        d = np.load(fn); return d['z'], d['sl'], d['asp']
    os.makedirs(CACHE, exist_ok=True)
    n = 2 ** ZD
    tx = lambda lon: (lon + 180) / 360 * n
    ty = lambda lat: (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    x0, x1, y0, y1 = int(tx(LON0)), int(tx(LON1)), int(ty(LAT1)), int(ty(LAT0))
    mos = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256), np.float32)
    def lade(xy):
        x, y = xy
        im = np.asarray(Image.open(io.BytesIO(get(DEM.format(z=ZD, x=x, y=y)))).convert('RGB'), np.float32)
        mos[(y - y0) * 256:(y - y0 + 1) * 256, (x - x0) * 256:(x - x0 + 1) * 256] = im[..., 0] * 256 + im[..., 1] + im[..., 2] / 256 - 32768
    with ThreadPoolExecutor(16) as ex: list(ex.map(lade, [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]))
    lon = LON0 + (np.arange(W) + .5) / NX
    lat = LAT1 - (np.arange(H) + .5) / NY
    px = (tx(lon) - x0) * 256 - .5
    py = np.array([(ty(a) - y0) * 256 - .5 for a in lat])
    z = np.empty((H, W), np.float32)
    for j0 in range(0, H, 300):
        jj = slice(j0, min(H, j0 + 300))
        PY, PX = np.meshgrid(py[jj], px, indexing='ij')
        z[jj] = map_coordinates(mos, [PY, PX], order=1, mode='nearest')
    del mos
    dy = 111320 / NY
    dx = 111320 / NX * np.cos(np.radians(lat))[:, None]
    gy_n = -np.gradient(z, axis=0) / dy                 # Zeilen laufen nach Süden → Nordgradient mit Minus
    gx_e = np.gradient(z, axis=1) / dx
    sl = np.degrees(np.arctan(np.hypot(gx_e, gy_n))).astype(np.float32)
    asp = ((np.degrees(np.arctan2(-gx_e, -gy_n)) + 360) % 360).astype(np.float32)   # wie terSlope in der App
    np.savez_compressed(fn, z=z, sl=sl, asp=asp)
    return z, sl, asp

# ---------- Sonne (wie sunPos/sunOnSlope in der App) ----------
def sun_pos(ms, lat, lon):
    n = ms / 864e5 + 2440587.5 - 2451545
    L = (280.46 + .9856474 * n) % 360; g = math.radians(357.528 + .9856003 * n)
    lam = math.radians(L + 1.915 * math.sin(g) + .02 * math.sin(2 * g)); eps = math.radians(23.439 - 4e-7 * n)
    dec = math.asin(math.sin(eps) * math.sin(lam)); ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    gmst = (18.697374558 + 24.06570982441908 * n) % 24; ha = math.radians(gmst * 15 + lon) - ra; la = math.radians(lat)
    el = math.asin(math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha))
    az = math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(dec) * math.cos(la))
    return math.degrees(el), (math.degrees(az) + 180 + 360) % 360

# ---------- Wetterpunkte (Temperatur, Niederschlag, Sonne; Mittel der Modelle) ----------
def wetter():
    d = json.loads(gzip.decompress(get(WX_URL)))
    pts, sun = {}, {}
    mean = lambda h, var: np.nanmean(np.array([[np.nan if v is None else v for v in h[k]] for k in h if k.startswith(var + '_')], np.float64), axis=0)
    for url, resp in d['r'].items():
        if not isinstance(resp, list): continue
        for x in resp:
            h = x.get('hourly') or {}; key = (round(x['latitude'], 2), round(x['longitude'], 2))
            if 'temperature_2m_icon_seamless' in h or any(k.startswith('temperature_2m_') for k in h):
                if 'elevation=' not in url: continue
                pts[key] = dict(lat=x['latitude'], lon=x['longitude'], z=x['elevation'], t=np.array(h['time'], np.float64) * 1000,
                                T=mean(h, 'temperature_2m'), P=np.nan_to_num(mean(h, 'precipitation')))
            elif any(k.startswith('sunshine_duration_') for k in h):
                sun[key] = mean(h, 'sunshine_duration')
    out = []
    for k, p in pts.items():
        p['S'] = sun.get(k, np.full(len(p['t']), np.nan)); out.append(p)
    return out

DZ = np.arange(-3000, 2401, 60, dtype=np.float64)    # Höhenunterschied zum Wetterpunkt
AB = np.arange(16) * 22.5                             # Hangrichtung (16 Klassen)
SB = np.arange(10) * 6.0                              # Steilheit (0–54°)

def schmelz_tabelle(p, now_ms):
    """Mehrschmelze am Hang gegenüber flachem Messfeld, letzte 120 h: Tabelle [dz, asp, sl] in cm (negativ = weniger Schnee)."""
    t = p['t']; i1 = int(np.searchsorted(t, now_ms, 'right')) - 1; i0 = max(0, i1 - 120)
    if i1 < 1: return np.zeros((len(DZ), 16, 10), np.float32)
    mt_h = np.zeros((len(DZ), 16, 10)); mt_f = np.zeros(len(DZ))
    ar, sr = np.radians(AB)[:, None], np.radians(SB)[None, :]
    for i in range(i0, i1 + 1):
        T = p['T'][i]
        if not np.isfinite(T): continue
        su = p['S'][i]; su = min(1, su / 3600) if np.isfinite(su) else .3
        el, az = sun_pos(t[i] + 1800e3, p['lat'], p['lon'])
        if el > 0:
            e = math.radians(el)
            E = np.maximum(0, math.sin(e) * np.cos(sr) + math.cos(e) * np.sin(sr) * np.cos(math.radians(az) - ar)) * su   # [16,10]
            Ef = max(0, math.sin(e)) * su
        else:
            E = np.zeros((16, 10)); Ef = 0
        Tz = T - .0065 * DZ                                                            # [dz]
        m = Tz[:, None, None] + 5 * E[None] - 1; mt_h += .12 * np.maximum(0, m)
        mf = Tz + 5 * Ef - 1; mt_f += .12 * np.maximum(0, mf)
    return (-(mt_h - mt_f[:, None, None])).astype(np.float32)

# ---------- SNOWGRID (Hintergrund) ----------
SG_MERK = ['https://raw.githubusercontent.com/lasselemmer2/skiradar/schnee-daten/snowgrid.npz', _API.format(f='snowgrid.npz', b='schnee-daten')]

def snowgrid():
    """→ (Suchbaum über die Zellmitten, Schneehöhe cm je Zelle, Alter in Tagen) oder None – dann wie früher nur Stationen.
    Die Analyse kommt einmal am Tag neu, der Job läuft stündlich: letzter guter Stand liegt als snowgrid.npz beim Ergebnis,
    abgefragt wird nur, wenn es einen neueren Tag geben kann. Hängt die Schnittstelle, gilt der gemerkte Stand (bis 4 Tage)."""
    tag = lambda alt: time.strftime('%Y-%m-%d', time.gmtime(time.time() - alt * 86400))
    alter = lambda t: round((time.time() - time.mktime(time.strptime(t, '%Y-%m-%d'))) / 86400 - .5)
    merk = None
    try:
        d = np.load(io.BytesIO(get(SG_MERK, tries=1))); merk = (str(d['tag']), d['lon'], d['lat'], d['v'])
        print('SNOWGRID gemerkt:', merk[0], flush=True)
    except Exception as e:  # noqa: BLE001
        print('SNOWGRID: kein gemerkter Stand', repr(e)[:120], flush=True)
    for alt in (1, 2):
        t = tag(alt)
        if merk and merk[0] >= t: break
        try:
            import netCDF4
            u = f'{SG_URL}?parameters=snow_depth&start={t}T00:00&end={t}T00:00&bbox={SG_BBOX}&output_format=netcdf'
            with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'schneefeld-abruf/1.0'}), timeout=75) as r: raw = r.read()
            with netCDF4.Dataset('sg', memory=raw) as d:
                la, lo = np.ma.filled(d['lat'][:].astype(np.float64), np.nan), np.ma.filled(d['lon'][:].astype(np.float64), np.nan)
                v = np.ma.filled(d['snow_depth'][:].astype(np.float64), np.nan).reshape(-1, *la.shape)[-1] * 100
            ok = np.isfinite(v) & np.isfinite(la) & np.isfinite(lo) & (v >= 0) & (v < 1500)
            if ok.sum() < 50000: raise ValueError(f'nur {ok.sum()} Zellen')
            merk = (t, lo[ok].astype(np.float32), la[ok].astype(np.float32), np.round(v[ok]).astype(np.uint16)); break
        except Exception as e:  # noqa: BLE001
            print('SNOWGRID fehlt', t, repr(e)[:200], flush=True)
    if not merk: return None
    os.makedirs(OUT, exist_ok=True); np.savez_compressed(os.path.join(OUT, 'snowgrid.npz'), tag=merk[0], lon=merk[1], lat=merk[2], v=merk[3])
    if merk[0] < tag(4): print('SNOWGRID zu alt:', merk[0], flush=True); return None
    v = merk[3].astype(np.float64); print(f'SNOWGRID vom {merk[0]}: {len(v)} Zellen, Mittel {v.mean():.0f} cm', flush=True)
    return cKDTree(KM(merk[1].astype(np.float64), merk[2].astype(np.float64))), v, alter(merk[0])

def sg_wert(sg, P):
    """Analyse an Punkten (km-Koordinaten): weich aus den 4 nächsten Zellen; dazu Gewicht 0–1 (läuft zum Rand hin über ~12 km aus)."""
    tr, v, _ = sg
    dk, ix = tr.query(P, k=4, distance_upper_bound=1.5)
    ok = np.isfinite(dk); w = np.where(ok, 1 / (dk ** 2 + .05), 0); sw = w.sum(1)
    x = np.where(sw > 0, (w * v[np.where(ok, ix, 0)]).sum(1) / np.where(sw > 0, sw, 1), 0)
    return x, sw > 0

# Über 2.500 m nimmt das Gewicht ab, ab 3.000 m zählen nur Stationen: auf Gletschern enthält die Analyse alten Firn
# (26.12.2026: Sonnblick 338 statt 102 cm, Kitzsteinhorn 290 statt 195 cm).
sg_hoehe = lambda Z: np.clip((3000 - Z) / 500, 0, 1)

def rand_gewicht(sg):
    # Raster 5 km: Anteil gültiger Zellen im Umkreis ~12 km → 0 am Rand, 1 innen
    P = sg[0].data; g = 5.0; o = P.min(0) - 30; n = np.ceil((P.max(0) + 30 - o) / g).astype(int) + 1
    m = np.zeros(n, np.float32); q = ((P - o) / g).astype(int); m[q[:, 0], q[:, 1]] = 1
    f = np.clip((uniform_filter(m, 5) - .55) / .4, 0, 1)
    return lambda K: map_coordinates(f, ((K - o) / g - .5).T, order=1, mode='constant')

def stationsfeld(S, g, q, tree, P, Z, latr, k=14):
    """Schneehöhe aus den Stationen: (Wert, Summe der Gewichte)"""
    dk, ix = tree.query(P, k=k, distance_upper_bound=100)
    ok = np.isfinite(dk); ixc = np.where(ok, ix, 0); cl = np.cos(latr)[:, None]
    # echte Entfernung mit örtlichem cos (wie in der App)
    dkr = np.hypot(S[ixc, 0] * 111.3 * cl - P[:, :1] / C * cl, S[ixc, 1] * 111.3 - P[:, 1:2])
    dzs = Z[:, None] - S[ixc, 2]
    w = np.where(ok, q[ixc] / (dkr ** 2 + .25) / (1 + np.abs(dzs) / 200), 0)       # an der Station zählt deren Messwert
    v = np.maximum(0, S[ixc, 3] + g[ixc] * np.clip(dzs, -1500, 1500))
    sw = w.sum(1)
    return np.where(sw > 0, (w * v).sum(1) / np.where(sw > 0, sw, 1), np.nan), sw

def sg_abweichung(B, r, btree, P, Z, k=40):
    """Gedämpfte Abweichung Station − SNOWGRID aus Nachbarn ähnlicher Höhe"""
    dk, ix = btree.query(P, k=min(k, len(B)), distance_upper_bound=100)
    ok = np.isfinite(dk); ixc = np.where(ok, ix, 0)
    w = np.where(ok, 1 / (np.where(ok, dk, 1e3) ** 2 + 4) / (1 + ((Z[:, None] - B[ixc, 2]) / 150) ** 2), 0)
    return (w * r[ixc]).sum(1) / (w.sum(1) + 1 / 15 ** 2)

C = math.cos(math.radians(46.5))
KM = lambda lon, lat: np.c_[np.asarray(lon) * 111.3 * C, np.asarray(lat) * 111.3]

def pruefen(S, g, q, KS, sv, sok):
    """Selbstprüfung im Protokoll: jede Station im SNOWGRID-Gebiet aus den übrigen schätzen, ohne und mit Hintergrund."""
    I = np.where(sok & (q == 1))[0]; r = S[:, 3] - sv; E = []
    for i in I:
        m = q >= 0; m = m.copy(); m[i] = False
        dkm = np.hypot(*(KS - KS[i]).T); n = np.argsort(np.where(m, dkm, 1e9))[:14]; dz = S[i, 2] - S[n, 2]
        w = q[n] / (dkm[n] ** 2 + .25) / (1 + np.abs(dz) / 200); b = (w * np.maximum(0, S[n, 3] + g[n] * np.clip(dz, -1500, 1500))).sum() / w.sum()
        n2 = I[I != i]; w2 = 1 / (dkm[n2] ** 2 + 4) / (1 + ((S[i, 2] - S[n2, 2]) / 150) ** 2); w2[dkm[n2] > 100] = 0
        x = max(0, sv[i] + (w2 * r[n2]).sum() / (w2.sum() + 1 / 225)); w0 = sg_hoehe(S[i, 2]) / SG_D ** 2
        E.append((S[i, 2], b - S[i, 3], (b * w.sum() + x * w0) / (w.sum() + w0) - S[i, 3], sv[i] - S[i, 3]))
    E = np.array(E); f = lambda e: f'{e.mean():5.1f}/{np.abs(e).mean():4.1f}' if len(e) else '–'
    for a, b in ((0, 1100), (1100, 1500), (1500, 9000)):
        k = (E[:, 0] >= a) & (E[:, 0] < b); print(f'Prüfung {a}–{b} m (n {k.sum()}): nur Stationen {f(E[k, 1])}, gemischt {f(E[k, 2])}, nur SNOWGRID {f(E[k, 3])}  (Mittel/Betrag cm)', flush=True)

def main():
    t0 = time.time(); now_ms = time.time() * 1000
    z, sl, asp = gelaende(); print(f'Gelände {W}×{H} in {time.time() - t0:.0f} s', flush=True)
    sd = json.loads(get(STX_URL)); now = time.time()
    st = [(x[0], x[1], x[2], x[4]) for x in sd['s'] + sd.get('s2', []) if x[8] != 'snowgrid' and x[2] is not None and x[4] is not None and x[4] >= 0 and now - x[7] <= 48 * 3600]
    S = np.array(st, np.float64); ns = len(S); print('Stationen', ns, flush=True)
    if ns < 20: raise SystemExit('zu wenige Stationen')
    tree = cKDTree(KM(S[:, 0], S[:, 1]))
    # örtlicher Höhengradient je Station (wie sfPrep in der App)
    g = np.full(ns, .04)
    for k in range(ns):
        idx = tree.query_ball_point(KM(S[k:k + 1, 0], S[k:k + 1, 1])[0], 40)
        if len(idx) < 4: continue
        q = S[idx]; dk = np.hypot((q[:, 0] - S[k, 0]) * 111.3 * math.cos(math.radians(S[k, 1])), (q[:, 1] - S[k, 1]) * 111.3)
        w = 1 / (1 + dk / 10)
        if q[:, 2].max() - q[:, 2].min() < 400: continue
        mz, md = (w * q[:, 2]).sum() / w.sum(), (w * q[:, 3]).sum() / w.sum()
        vz = (w * (q[:, 2] - mz) ** 2).sum()
        if vz > 0: g[k] = min(.25, max(.02, (w * (q[:, 2] - mz) * (q[:, 3] - md)).sum() / vz))
    # Ausreißer: jede Station aus ihren Nachbarn schätzen (sie selbst weggelassen)
    q = np.ones(ns); KS = KM(S[:, 0], S[:, 1]); aus = 0
    def ohne_selbst(i):
        idx = [j for j in tree.query(KS[i], k=min(15, ns), distance_upper_bound=60)[1] if j != i and j < ns]
        if len(idx) < 4: return np.nan
        dkm = np.hypot(*(KS[idx] - KS[i]).T); dz = S[i, 2] - S[idx, 2]; w = 1 / (dkm ** 2 + .25) / (1 + np.abs(dz) / 200)
        return (w * np.maximum(0, S[idx, 3] + g[idx] * np.clip(dz, -1500, 1500))).sum() / w.sum()
    erw = np.array([ohne_selbst(i) for i in range(ns)])
    for i in range(ns):
        if (erw[i] > 50 and S[i, 3] < .35 * erw[i]) or (erw[i] > 25 and S[i, 3] > 60 and S[i, 3] > 2.5 * erw[i]): q[i] = .1; aus += 1
    print('Ausreißer', aus, flush=True)
    # SNOWGRID-Hintergrund, an den Stationen geeicht
    sg = snowgrid(); zs = uniform_filter(z, 5) if sg else None               # zs = mittlere Höhe auf ~1 km
    if sg:
        sgr = rand_gewicht(sg); zij = lambda lon, lat: (np.clip(((LAT1 - lat) * NY).astype(int), 0, H - 1), np.clip(((lon - LON0) * NX).astype(int), 0, W - 1))
        sv, sok = sg_wert(sg, KS); zz = zs[zij(S[:, 0], S[:, 1])]
        sv = np.maximum(0, sv + SG_G * (S[:, 2] - zz)); m = sok & (q == 1) & (S[:, 2] < 2800)
        B, r = S[m], (S[:, 3] - sv)[m]; btree = cKDTree(KS[m])
        print(f'Stationen im SNOWGRID-Gebiet {m.sum()}, Abweichung vor Eichung {r.mean():.0f} cm', flush=True)
        pruefen(S, g, q, KS, sv, sok & (S[:, 2] < 2800))
    # Wetterpunkte + Schmelztabellen
    WP = wetter(); print('Wetterpunkte', len(WP), flush=True)
    TB = np.stack([schmelz_tabelle(p, now_ms) for p in WP]) if WP else None
    wz = np.array([p['z'] for p in WP]); wtree = cKDTree(KM(np.array([p['lon'] for p in WP]), np.array([p['lat'] for p in WP]))) if WP else None
    out = np.full((H, W), 255, np.uint8); lon = LON0 + (np.arange(W) + .5) / NX
    best = (0, 0, 0, 0)
    for j0 in range(0, H, 60):
        jj = slice(j0, min(H, j0 + 60)); nr = jj.stop - jj.start
        lat = LAT1 - (np.arange(jj.start, jj.stop) + .5) / NY
        LON, LAT = np.meshgrid(lon, lat); P = KM(LON.ravel(), LAT.ravel())
        Z = z[jj].ravel().astype(np.float64)
        base, sw = stationsfeld(S, g, q, tree, P, Z, np.radians(LAT.ravel()))
        if sg:
            x, xok = sg_wert(sg, P); xok &= np.isfinite(base)
            if xok.any():
                Px, Zx = P[xok], Z[xok]
                x = np.maximum(0, x[xok] + SG_G * (Zx - zs[jj].ravel()[xok]))
                x = np.maximum(0, x + sg_abweichung(B, r, btree, Px, Zx)); w0 = sgr(Px) * sg_hoehe(Zx) / SG_D ** 2
                base[xok] = (base[xok] * sw[xok] + x * w0) / (sw[xok] + w0)
        d = base.copy()
        if WP:
            wd, wi = wtree.query(P, k=1, distance_upper_bound=50)
            has = np.isfinite(wd); wic = np.where(has, wi, 0)
            dzi = np.clip(np.round((Z - wz[wic] - DZ[0]) / 60), 0, len(DZ) - 1).astype(int)
            ai = (np.round(asp[jj].ravel() / 22.5).astype(int)) % 16
            si = np.minimum(9, np.round(sl[jj].ravel() / 6).astype(int))
            m = TB[wic, dzi, ai, si]
            d = np.where(has & np.isfinite(base), d + np.maximum(-.6 * base, m), d)
        s_ = sl[jj].ravel()
        d = np.where(s_ > 38, d * .85, d); d = np.where(s_ > 48, d * .5, d)
        d = np.maximum(0, d)
        val = np.where(np.isfinite(d), np.minimum(254, np.round(d / 2)), 255).astype(np.uint8)
        out[jj] = val.reshape(nr, W)
        k = int(np.nanargmax(np.where(np.isfinite(d), d, -1)))
        if np.isfinite(d[k]) and d[k] > best[0]: best = (float(d[k]), float(LON.ravel()[k]), float(LAT.ravel()[k]), float(Z[k]))
    print(f'Feld fertig in {time.time() - t0:.0f} s', flush=True)
    os.makedirs(OUT, exist_ok=True); keys = []
    for cj in range(0, H, CH):
        for ci in range(0, W, CW):
            blk = out[cj:cj + CH, ci:ci + CW]
            if (blk == 255).all(): continue
            k = f'{ci // CW}_{cj // CH}'; keys.append(k)
            Image.fromarray(blk, 'L').save(os.path.join(OUT, k + '.png'), optimize=True)
    # Schnee-Höhenlinien (Isolinien) für klare Grenzen zwischen den cm-Stufen – leicht geglättet, vereinfacht,
    # in Stücke ≤ 400 Punkte geteilt und der Kachel ihres Mittelpunkts zugeordnet (App lädt sichtbare Kacheln + Rand)
    valid = out != 255
    F = np.where(valid, out.astype(np.float32) * 2, 0)
    wsum = gaussian_filter(valid.astype(np.float32), 1.2); F = np.where(valid, gaussian_filter(F, 1.2) / np.maximum(wsum, 1e-3), np.nan)
    iso = {}
    for lev in ISO:
        for c in find_contours(F, lev, mask=valid):
            if len(c) < 6: continue
            c = approximate_polygon(c, tolerance=.6)
            if len(c) < 3: continue
            for s0 in range(0, len(c) - 1, 400):
                seg = c[s0:s0 + 401]
                if len(seg) < 2: continue
                mid = seg[len(seg) // 2]; k = f'{int(mid[1]) // CW}_{int(mid[0]) // CH}'
                iso.setdefault(k, []).append([lev, [[round(LON0 + (q[1] + .5) / NX, 4), round(LAT1 - (q[0] + .5) / NY, 4)] for q in seg]])
    for k, L in iso.items():
        json.dump(L, open(os.path.join(OUT, 'i' + k + '.json'), 'w'), separators=(',', ':'))
    print('Isolinien-Kacheln', len(iso), 'Linienstücke', sum(len(v) for v in iso.values()), flush=True)
    meta = dict(v=int(sd['ts']), iso=ISO, ikeys=sorted(iso.keys()), t=int(now), stations=ns, lon0=LON0, lat1=LAT1, nx=NX, ny=NY, cw=CW, ch=CH, cols=W // CW, rows=H // CH,
                keys=keys, max=dict(cm=round(best[0]), lon=round(best[1], 4), lat=round(best[2], 4), z=round(best[3])),
                sg=sg[2] if sg else None, info='Wert = cm/2, 255 = keine Daten; Messstationen + Höhengradient + SNOWGRID (GeoSphere Austria, CC BY 4.0) + Hang/Sonne')
    json.dump(meta, open(os.path.join(OUT, 'meta.json'), 'w'), separators=(',', ':'))
    print('Kacheln', len(keys), 'max', meta['max'], f'{time.time() - t0:.0f} s')

if __name__ == '__main__':
    main()
