"""MetaSnow – Lawinen-Auslauf und Geländefallen für einen Kartenblock (eine z10-Kachel) rechnen.

Methode (angelehnt an AutoATES v2.0, Toft et al. 2024, und SLF CAT/ATH, Harvey et al. 2018/2024):
  1. Gelände: Mapterhorn-Höhenkacheln (z13, ~6,5 m; Schweiz swissALTI3D, Österreich BEV, Frankreich IGN, Italien, Bayern …),
     auf 10 m (Fallen) und 20 m (Lawinensimulation) im UTM-Raster.
  2. Wald: ESA WorldCover 2021 (10 m, Klasse Bäume).
  3. Anrissgebiete: Hangneigung 30–60° (geglättet), nicht im geschlossenen Wald, Mindestfläche.
  4. Auslauf: com4FlowPy (AvaFrame/BFW, Flow-Py v1) – Pauschalgefälle-Stopp (Alpha-Winkel), Holmgren-Verteilung (Exponent 8),
     Fluss-Schwelle, Geschwindigkeitsgrenze; Waldreibung über die Waldschicht.
  5. Geländefallen (ATES v2: Verschüttungs- und Verletzungsfallen):
       v = Verschüttung: Graben/Mulde (TPI < −2 m) oder Hangfuß (flach unter Steilhang) im Auslauf, wo viel Schnee zusammenläuft
       a = Absturz: Felsstufe (≥ 55°, ≥ 10 m hoch) in der Lawinenbahn
       b = Bäume: Wald in der Lawinenbahn bei hoher Geschwindigkeit (Energiehöhe ≥ 10 m ≈ 50 km/h)
Ausgabe: PNG-Kacheln z10…z14 (Klassen nach Energiehöhe) + Fallen-JSON + Vorschaubild + Kennzahlen.

Aufruf: python tools/auslauf_bauen.py --z10 X Y --out ausgabe [--alpha 25]
"""
import argparse, io, json, math, os, sys, time, threading, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import Affine, from_origin
from rasterio.warp import reproject, Resampling, transform_bounds, transform as rtransform
from rasterio.vrt import WarpedVRT
from scipy import ndimage
from pmtiles.reader import Reader

UA = 'MetaSnow-Auslauf/1.0 (+https://metasnow.dach-auktionen.de)'
MAP = 'https://download.mapterhorn.com/'
WC = 'https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif'
R = 6378137.0
C = 2 * math.pi * R
G = 9.81

# Auslauf-Klassen nach Pauschalgefälle bis hierher (Flow-Py „fpTravelAngleMax“): je steiler die Linie vom Anriss bis zu einer Stelle,
# desto öfter erreichen Lawinen sie (Lied & Bakkehøi 1980). Schwellen aus kartierten Lawinen geeicht (tools/auslauf_eichen.py).
TA_HI, TA_MID = 34.0, 30.0     # ≥ 34°: oft erreicht · 30–34°: mittel · 25–30°: nur lange Lawinen (Median beob. α = 30°)
MIN_CNT = 25     # mind. 25 Anrisszellen à 20 m (1 ha) speisen eine Stelle
PAL = {1: (120, 170, 255, 120), 2: (60, 110, 245, 165), 3: (30, 50, 190, 195)}


# ---------------------------------------------------------------- Geometrie
def tile_bounds_merc(z, x, y):
    s = C / 2 ** z
    return (-C / 2 + x * s, C / 2 - (y + 1) * s, -C / 2 + (x + 1) * s, C / 2 - y * s)

def merc2ll(mx, my):
    return math.degrees(mx / R), math.degrees(2 * math.atan(math.exp(my / R)) - math.pi / 2)

def ll2tile(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


# ---------------------------------------------------------------- Höhenmodell (Mapterhorn)
_lock = threading.Lock()
_dirs = {}
def _range(url, off, ln):
    k = (url, off, ln)
    if k in _dirs:
        return _dirs[k]
    for t in range(4):
        try:
            rq = urllib.request.Request(url, headers={'Range': f'bytes={off}-{off + ln - 1}', 'User-Agent': UA})
            with urllib.request.urlopen(rq, timeout=60) as r:
                b = r.read()
            break
        except urllib.error.HTTPError:
            raise
        except Exception:
            if t == 3:
                raise
            time.sleep(2 + 3 * t)
    if ln <= 65536:
        with _lock:
            _dirs[k] = b
    return b

_readers = {}
def _reader(name):
    with _lock:
        if name not in _readers:
            url = MAP + name + '.pmtiles'
            _readers[name] = Reader(lambda off, ln, u=url: _range(u, off, ln))
        return _readers[name]

def _decode(b):
    a = np.asarray(Image.open(io.BytesIO(b)).convert('RGB')).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768

def dem_tile(z, x, y):
    try:
        d = _reader(f'6-{x >> (z - 6)}-{y >> (z - 6)}').get(z, x, y)
        if d:
            return _decode(d)
    except urllib.error.HTTPError as e:
        if e.code not in (403, 404):
            raise
    zp = 12
    d = _reader('planet').get(zp, x >> (z - zp), y >> (z - zp))
    if not d:
        return None
    e = _decode(d)
    k = 1 << (z - zp); n = e.shape[0] // k; ox = (x % k) * n; oy = (y % k) * n
    return np.asarray(Image.fromarray(e[oy:oy + n, ox:ox + n], mode='F').resize((512, 512), Image.BILINEAR))

def dem_mosaic(bounds_ll, z=13):
    """Mosaik der Höhenkacheln (EPSG:3857) für lon0,lat0,lon1,lat1."""
    lon0, lat0, lon1, lat1 = bounds_ll
    x0, y0 = ll2tile(lon0, lat1, z); x1, y1 = ll2tile(lon1, lat0, z)
    nx, ny = x1 - x0 + 1, y1 - y0 + 1
    arr = np.full((ny * 512, nx * 512), np.nan, np.float32)
    def job(xy):
        x, y = xy
        e = dem_tile(z, x, y)
        if e is not None:
            arr[(y - y0) * 512:(y - y0 + 1) * 512, (x - x0) * 512:(x - x0 + 1) * 512] = e
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(job, [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]))
    b = tile_bounds_merc(z, x0, y0)
    px = C / 2 ** z / 512
    return arr, from_origin(b[0], b[3], px, px)


# ---------------------------------------------------------------- Raster-Hilfen
def warp(src, src_tr, src_crs, dst_shape, dst_tr, dst_crs, how=Resampling.bilinear, nodata=np.nan):
    dst = np.full(dst_shape, nodata, np.float32)
    reproject(src.astype(np.float32), dst, src_transform=src_tr, src_crs=src_crs, dst_transform=dst_tr, dst_crs=dst_crs,
              resampling=how, src_nodata=nodata, dst_nodata=nodata)
    return dst

def slope_deg(z, cs):
    p = np.pad(z, 1, mode='edge')
    gx = ((p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[1:-1, :-2] + p[2:, :-2])) / (8 * cs)
    gy = ((p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[:-2, 1:-1] + p[:-2, 2:])) / (8 * cs)
    return np.degrees(np.arctan(np.hypot(gx, gy))), gx, gy

def disk(r):
    y, x = np.mgrid[-r:r + 1, -r:r + 1]
    return (x * x + y * y <= r * r).astype(np.float32)

def block_mean(a, f):
    h, w = a.shape[0] // f * f, a.shape[1] // f * f
    return a[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))

def forest_layer(dst_shape, dst_tr, dst_crs, bounds_ll):
    """ESA WorldCover 2021 → 1 = Bäume (Klasse 10), 0 sonst."""
    out = np.zeros(dst_shape, np.float32)
    lon0, lat0, lon1, lat1 = bounds_ll
    for la in range(int(math.floor(lat0 / 3) * 3), int(math.floor(lat1 / 3) * 3) + 3, 3):
        for lo in range(int(math.floor(lon0 / 3) * 3), int(math.floor(lon1 / 3) * 3) + 3, 3):
            name = f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"
            url = '/vsicurl/' + WC.format(name)
            for t in range(3):
                try:
                    with rasterio.open(url) as src, WarpedVRT(src, crs=dst_crs, transform=dst_tr, width=dst_shape[1],
                                                              height=dst_shape[0], resampling=Resampling.mode, nodata=0) as v:
                        a = v.read(1)
                    out = np.maximum(out, (a == 10).astype(np.float32))
                    break
                except rasterio.errors.RasterioIOError as e:
                    if 'not recognized' in str(e) or '404' in str(e) or t == 2:
                        print('WorldCover fehlt/Fehler', name, str(e)[:120], flush=True)
                        break
                    time.sleep(5)
    return out


# ---------------------------------------------------------------- Flow-Py
def run_flowpy(work, dem20, rel20, for20, tr20, crs, alpha, exp, fluxth, maxz):
    from avaframe.com4FlowPy import com4FlowPy
    from avaframe.in3Utils import cfgUtils
    from avaframe import runCom4FlowPy
    os.makedirs(work, exist_ok=True)
    prof = dict(driver='GTiff', height=dem20.shape[0], width=dem20.shape[1], count=1, dtype='float32', crs=crs,
                transform=tr20, nodata=-9999)
    for n, a in (('dem', dem20), ('rel', rel20), ('forest', for20)):
        with rasterio.open(f'{work}/{n}.tif', 'w', **prof) as d:
            d.write(np.nan_to_num(a, nan=-9999).astype('float32'), 1)
    cfg = cfgUtils.getModuleConfig(com4FlowPy)
    g = cfg['GENERAL']
    g['alpha'] = str(alpha); g['exp'] = str(exp); g['flux_threshold'] = str(fluxth); g['max_z'] = str(maxz)
    g['engine'] = 'numba'; g['tileSize'] = '200000'; g['tileOverlap'] = '1000'
    g['maxChunks'] = '8'; g['chunkSize'] = '1000000'   # wenige große Pakete: sonst sammeln sich Hunderte Ergebnis-Raster im Speicher
    g['forest'] = 'True'; g['forestModule'] = 'forestFriction'
    p = cfg['PATHS']
    p['useCustomPaths'] = 'True'; p['workDir'] = work + '/w'; p['demPath'] = work + '/dem.tif'
    p['releasePath'] = work + '/rel.tif'; p['forestPath'] = work + '/forest.tif'
    p['outputFiles'] = 'zDelta|cellCounts|flux|fpTravelAngleMax'; p['deleteTempFolder'] = 'True'
    runCom4FlowPy.main(cfg=cfg)
    out = {}
    for root, _, fs in os.walk(work + '/w'):
        for f in fs:
            for key, tag in (('zd', '_zdelta.tif'), ('cnt', '_cellCounts.tif'), ('flux', '_flux.tif'), ('ta', '_fpTravelAngleMax.tif')):
                if f.endswith(tag):
                    with rasterio.open(os.path.join(root, f)) as d:
                        a = d.read(1).astype(np.float32)
                    a[a < 0] = 0
                    out[key] = a
    return out


# ---------------------------------------------------------------- Fallen
def find_traps(dem10, sl10, zd10, cnt10, tree10, cs, min_cnt):
    """Geländefallen nach ATES v2 (Campbell & Gould 2013): Verschüttung und Verletzung. Gibt [(row, col, typ, stärke, größe)] zurück."""
    path = (zd10 > 0) & (cnt10 >= 4 * min_cnt)                  # unter größeren Einzugsgebieten (≥ 4 ha Anriss)
    big = (zd10 > 0) & (cnt10 >= 16 * min_cnt)                  # große Einzugsgebiete (≥ 16 ha)
    k = disk(int(round(50 / cs)))
    tpi = dem10 - ndimage.convolve(np.nan_to_num(dem10), k / k.sum(), mode='nearest')
    smax = ndimage.maximum_filter(sl10, footprint=disk(int(round(60 / cs))))
    # Verschüttung: eingetiefter Graben/Rinne (≥ 3 m unter der Umgebung) unter großem Einzugsgebiet,
    # oder abrupter Hangfuß (flach direkt unter ≥ 32°), wo sich der Schnee staut
    gully = big & (sl10 < 35) & (tpi < -3.0)
    foot = path & (sl10 < 12) & (smax >= 32)
    burial = gully | foot
    # Absturz: Felsstufe ≥ 55° und ≥ 15 m hoch, über die eine Lawinenbahn mit großem Einzugsgebiet führt
    cliff0 = (sl10 >= 55) & (zd10 > 3) & (cnt10 >= 16 * min_cnt)
    lab, n = ndimage.label(cliff0, structure=np.ones((3, 3)))
    cliff = np.zeros_like(cliff0)
    if n:
        mx = ndimage.maximum(dem10, lab, index=np.arange(1, n + 1))
        mn = ndimage.minimum(dem10, lab, index=np.arange(1, n + 1))
        cliff = np.concatenate([[False], (mx - mn) >= 15])[lab]
    # Bäume: Waldrand außerhalb der Anrisshänge, an dem eine große Lawine schnell ankommt (Energiehöhe ≥ 15 m ≈ 60 km/h)
    tr = tree10 > 0.5
    edge = tr & ndimage.binary_dilation(~tr, iterations=2)
    trees = edge & (zd10 >= 15) & (cnt10 >= 16 * min_cnt) & (sl10 < 35)
    out = []
    for typ, m, mins, rad in (('v', burial, 20, 300), ('a', cliff, 6, 300), ('b', trees, 10, 400)):
        lab, n = ndimage.label(m, structure=np.ones((3, 3)))
        if not n:
            continue
        idx = np.arange(1, n + 1)
        size = ndimage.sum(m, lab, idx)
        strength = ndimage.maximum(cnt10, lab, idx)
        cen = ndimage.center_of_mass(m, lab, idx)
        cand = [(st, r, c, int(sz)) for sz, st, (r, c) in zip(size, strength, cen) if sz >= mins]
        # Ausdünnen: im Umkreis von 300–400 m nur die stärkste Falle derselben Art
        cand.sort(reverse=True)
        keep = []
        R2 = (rad / cs) ** 2
        for st, r, c, sz in cand:
            if all((r - r2) ** 2 + (c - c2) ** 2 > R2 for _, r2, c2, _ in keep):
                keep.append((st, r, c, sz))
        for st, r, c, sz in keep:
            out.append((r, c, typ, float(st), sz))
    return out, dict(burial=burial, cliff=cliff, trees=trees)


# ---------------------------------------------------------------- Kacheln
def classes(zd, ta, cnt, sl, pra, min_cnt):
    """Nur Auslaufzonen (unter 30° bzw. außerhalb der Anrissgebiete – die zeigt die Steilheit) mit genug Schnee von oben."""
    run = (zd > 0) & (cnt >= min_cnt) & ~pra & (sl < 30)
    k = np.zeros(zd.shape, np.uint8)
    k[run] = 1
    k[run & (ta >= TA_MID)] = 2
    k[run & (ta >= TA_HI)] = 3
    # Kleinstflecken weg (Rauschen)
    lab, n = ndimage.label(k > 0, structure=np.ones((3, 3)))
    if n:
        sz = ndimage.sum(k > 0, lab, np.arange(1, n + 1))
        k[~np.concatenate([[False], sz >= 30])[lab]] = 0
    return k

def png(idx):
    if not idx.any():
        return None
    im = Image.fromarray(idx, 'P')
    pal = [0, 0, 0]
    trans = [0]
    for c in (1, 2, 3):
        pal += list(PAL[c][:3]); trans.append(PAL[c][3])
    im.putpalette(pal + [0] * (768 - len(pal)))
    b = io.BytesIO()
    im.save(b, 'PNG', optimize=True, transparency=bytes(trans))
    return b.getvalue()

def write_tiles(cls10, tr10, crs, z10x, z10y, outdir, zmax=14):
    """Klassenraster (UTM 10 m) → Mercator z14-Raster für die z10-Kachel → Kacheln z14…z10 (256 px)."""
    nz = 2 ** (zmax - 10) * 256
    b = tile_bounds_merc(10, z10x, z10y)
    px = (b[2] - b[0]) / nz
    trm = from_origin(b[0], b[3], px, px)
    m = np.zeros((nz, nz), np.uint8)
    reproject(cls10, m, src_transform=tr10, src_crs=crs, dst_transform=trm, dst_crs='EPSG:3857',
              resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
    n = 0
    a = m
    for z in range(zmax, 9, -1):
        k = 2 ** (z - 10)
        for ty in range(k):
            for tx in range(k):
                t = a[ty * 256:(ty + 1) * 256, tx * 256:(tx + 1) * 256]
                body = png(t)
                if body:
                    d = f'{outdir}/{z}/{z10x * k + tx}'
                    os.makedirs(d, exist_ok=True)
                    with open(f'{d}/{z10y * k + ty}.png', 'wb') as f:
                        f.write(body)
                    n += 1
        if z > 10:   # nächstgröbere Stufe: Maximum der Klasse im 2×2-Block (schnelle Bahnen bleiben sichtbar)
            h = a.shape[0] // 2
            a = a.reshape(h, 2, h, 2).max(axis=(1, 3))
    return n


# ---------------------------------------------------------------- Hauptablauf
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--z10', nargs=2, type=int, required=True)
    ap.add_argument('--out', default='ausgabe')
    ap.add_argument('--alpha', type=float, default=25)
    ap.add_argument('--exp', type=float, default=8)
    ap.add_argument('--flux', type=float, default=3e-4)
    ap.add_argument('--maxz', type=float, default=270)
    ap.add_argument('--margin', type=float, default=4000)
    ap.add_argument('--keep', action='store_true', help='Zwischenraster behalten (Prüfung)')
    a = ap.parse_args()
    X, Y = a.z10
    t0 = time.time()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    b = tile_bounds_merc(10, X, Y)
    lon0, lat0 = merc2ll(b[0], b[1]); lon1, lat1 = merc2ll(b[2], b[3])
    lonc, latc = (lon0 + lon1) / 2, (lat0 + lat1) / 2
    crs = f'EPSG:{32600 + int((lonc + 180) // 6) + 1}'
    # Zielraster UTM 10 m (Block + Rand)
    ux0, uy0, ux1, uy1 = transform_bounds('EPSG:4326', crs, lon0, lat0, lon1, lat1, densify_pts=21)
    ux0 = math.floor((ux0 - a.margin) / 20) * 20; uy0 = math.floor((uy0 - a.margin) / 20) * 20
    ux1 = math.ceil((ux1 + a.margin) / 20) * 20; uy1 = math.ceil((uy1 + a.margin) / 20) * 20
    W10, H10 = int((ux1 - ux0) / 10), int((uy1 - uy0) / 10)
    tr10 = from_origin(ux0, uy1, 10, 10)
    bll = transform_bounds(crs, 'EPSG:4326', ux0, uy0, ux1, uy1, densify_pts=21)
    print(f'Block z10 {X}/{Y}  {lon0:.3f},{lat0:.3f}–{lon1:.3f},{lat1:.3f}  {crs}  Raster {W10}×{H10}', flush=True)

    mos, trm = dem_mosaic(bll)
    print(f'Höhen geladen {mos.shape}  {time.time() - t0:.0f}s', flush=True)
    dem10 = warp(mos, trm, 'EPSG:3857', (H10, W10), tr10, crs)
    del mos
    if np.isnan(dem10).mean() > 0.5:
        print('zu wenig Höhendaten – übersprungen'); return
    dem10 = np.where(np.isnan(dem10), np.nanmin(dem10), dem10)
    sl10, _, _ = slope_deg(dem10, 10.0)
    if (sl10 >= 30).mean() < 0.002:
        json.dump({'z10': [X, Y], 'leer': True}, open(f'{out}/stats_{X}_{Y}.json', 'w'))
        print('kein Lawinengelände – fertig'); return
    tree10 = forest_layer((H10, W10), tr10, crs, bll)
    print(f'Wald geladen ({tree10.mean() * 100:.0f} % Bäume)  {time.time() - t0:.0f}s', flush=True)

    # Anrissgebiete (10 m): geglättete Neigung 30–60°, nicht im geschlossenen Wald, Mindestfläche 1000 m²
    sls = ndimage.uniform_filter(sl10, 3)
    treed = ndimage.uniform_filter(tree10, 5)
    pra = (sls >= 30) & (sls <= 60) & (treed < 0.5)
    pra = ndimage.binary_opening(pra, structure=np.ones((2, 2)))
    lab, n = ndimage.label(pra)
    if n:
        sz = ndimage.sum(pra, lab, np.arange(1, n + 1))
        pra = np.concatenate([[False], sz >= 25])[lab]   # ≥ 2500 m² (kleinere Flecken lösen kaum Lawinen ≥ Größe 2 aus)

    # 20 m für die Simulation
    dem20 = block_mean(dem10, 2); rel20 = (block_mean(pra.astype(np.float32), 2) >= 0.5).astype(np.float32)
    for20 = block_mean(tree10, 2)
    tr20 = from_origin(ux0, uy1, 20, 20)
    print(f'Anrisszellen (20 m): {int(rel20.sum())}  {time.time() - t0:.0f}s', flush=True)
    res = run_flowpy(f'{out}/fp_{X}_{Y}', dem20, rel20, for20, tr20, crs, a.alpha, a.exp, a.flux, a.maxz)
    print(f'Flow-Py fertig  {time.time() - t0:.0f}s', flush=True)
    zd20, cnt20, ta20 = res['zd'], res['cnt'], res.get('ta', np.zeros_like(res['zd']))

    # zurück auf 10 m (zΔ bilinear, Zählung nächster Nachbar)
    zd10 = np.kron(zd20, np.ones((2, 2), np.float32))[:H10, :W10]
    zd10 = ndimage.uniform_filter(zd10, 3) * (np.kron(zd20 > 0, np.ones((2, 2), bool))[:H10, :W10])
    cnt10 = np.kron(cnt20, np.ones((2, 2), np.float32))[:H10, :W10]
    ta10 = np.kron(ta20, np.ones((2, 2), np.float32))[:H10, :W10]
    if zd10.shape != (H10, W10):
        pad = ((0, H10 - zd10.shape[0]), (0, W10 - zd10.shape[1]))
        zd10 = np.pad(zd10, pad); cnt10 = np.pad(cnt10, pad); ta10 = np.pad(ta10, pad)

    traps, masks = find_traps(dem10, sl10, zd10, cnt10, tree10, 10.0, min_cnt=MIN_CNT)
    # nur Kern (ohne Rand) behalten
    fallen = []
    for r, c, typ, st, sz in traps:
        x, y = tr10 * (c + .5, r + .5)
        lo, la = rtransform(crs, 'EPSG:4326', [x], [y])
        lo, la = lo[0], la[0]
        if lon0 <= lo < lon1 and lat0 <= la < lat1:
            fallen.append([round(lo, 5), round(la, 5), typ, int(min(st, 99999)), sz])
    json.dump({'v': 1, 'z10': [X, Y], 'f': fallen}, open(f'{out}/fallen_{X}_{Y}.json', 'w'), separators=(',', ':'))

    cls10 = classes(zd10, ta10, cnt10, sl10, pra, MIN_CNT)
    ntiles = write_tiles(cls10, tr10, crs, X, Y, f'{out}/tiles')

    # Vorschaubild (Kern): Schummerung + Steilheit ≥30° (orange) + Auslauf (blau) + Fallen
    try:
        hs = shade(dem10)
        img = np.stack([hs] * 3, -1).astype(np.float32)
        steep = sl10 >= 30
        img[steep] = img[steep] * .5 + np.array([255, 150, 0]) * .5
        for c in (1, 2, 3):
            mm = cls10 == c
            col = np.array(PAL[c][:3]); al = PAL[c][3] / 255
            img[mm] = img[mm] * (1 - al) + col * al
        img[masks['burial']] = [255, 0, 200]; img[masks['cliff']] = [0, 0, 0]; img[masks['trees']] = [0, 140, 0]
        Image.fromarray(img.clip(0, 255).astype(np.uint8)).resize((W10 // 2, H10 // 2)).save(f'{out}/vorschau_{X}_{Y}.jpg', quality=85)
    except Exception as e:
        print('Vorschau fehlgeschlagen', e)

    if a.keep:
        prof = dict(driver='GTiff', height=H10, width=W10, count=1, dtype='float32', crs=crs, transform=tr10,
                    nodata=-9999, compress='deflate')
        for nme, arr in (('zd10', zd10), ('cnt10', cnt10), ('dem10', dem10), ('pra10', pra.astype(np.float32)), ('ta10', ta10)):
            with rasterio.open(f'{out}/{nme}_{X}_{Y}.tif', 'w', **prof) as d:
                d.write(arr.astype('float32'), 1)
    st = {'z10': [X, Y], 'alpha': a.alpha, 'anriss20': int(rel20.sum()), 'auslauf_km2': float((zd10 > 0).sum() * 1e-4),
          'fallen': {t: sum(1 for f in fallen if f[2] == t) for t in 'vab'}, 'kacheln': ntiles, 'sek': round(time.time() - t0)}
    json.dump(st, open(f'{out}/stats_{X}_{Y}.json', 'w'))
    print(json.dumps(st), flush=True)

def shade(z, az=315, alt=45):
    sl, gx, gy = slope_deg(z, 10.0)
    s = np.radians(sl); asp = np.arctan2(-gx, gy)
    a, b = np.radians(az), np.radians(alt)
    h = np.sin(b) * np.cos(s) + np.cos(b) * np.sin(s) * np.cos(a - asp)
    return (np.clip(h, 0, 1) * 200 + 40)

if __name__ == '__main__':
    main()
