"""Auslauf eichen: gerechnete Auslaufflächen (verschiedene Alpha-Winkel) gegen kartierte Lawinen prüfen.

Wahrheit: EnviDat „Satellite avalanche mapping validation data“ (Hafner et al. 2021, ODbL) – Lawinenumrisse rund um Davos
(DAvalMap, vom Boden/Flugzeug kartiert, alle Größen) und SPOT6-Umrisse.
Kennzahlen je Alpha:
  - Trefferquote Lawinenende: Anteil der Lawinen, deren tiefster Punkt in unserer Auslauffläche (oder im Anriss) liegt
  - Flächenabdeckung: Anteil der kartierten Lawinenfläche innerhalb unserer Fläche
  - gesamte Auslauffläche (km²) als Maß fürs Überzeichnen
  - beobachtete Pauschalgefälle (α) der kartierten Lawinen (Perzentile)
Aufruf: python tools/auslauf_eichen.py <ordner_mit_artefakten>
"""
import glob, io, json, math, os, re, sys, urllib.request, zipfile
import numpy as np
import rasterio
from rasterio.features import rasterize

ENVIDAT = 'https://www.envidat.ch/api/action/package_show?id=3b40a59d-3e47-4c7f-968c-9852c0c3c55c'

def load_outlines(tmp='/tmp/envidat'):
    import geopandas as gpd
    os.makedirs(tmp, exist_ok=True)
    meta = json.load(urllib.request.urlopen(urllib.request.Request(ENVIDAT, headers={'User-Agent': 'MetaSnow'}), timeout=60))
    res = meta['result']['resources']
    for r in res:
        print('Ressource:', r.get('name'), r.get('url'), r.get('format'), flush=True)
    frames = []
    for r in res:
        url = r.get('url') or ''
        if not url.lower().endswith('.zip'):
            continue
        fn = os.path.join(tmp, os.path.basename(url))
        if not os.path.exists(fn):
            urllib.request.urlretrieve(url, fn)
        with zipfile.ZipFile(fn) as z:
            z.extractall(tmp)
    # verschachtelte ZIPs auspacken
    for _ in range(3):
        for zf in glob.glob(tmp + '/**/*.zip', recursive=True):
            if zf.endswith('.done.zip'):
                continue
            try:
                with zipfile.ZipFile(zf) as z:
                    z.extractall(os.path.splitext(zf)[0])
                os.rename(zf, zf[:-4] + '.done.zip')
            except Exception as e:
                print('zip?', zf, e)
    for f in sorted(glob.glob(tmp + '/**/*', recursive=True))[:80]:
        print('  ', f[len(tmp):])
    seen = set()
    for shp in glob.glob(tmp + '/**/*.shp', recursive=True) + glob.glob(tmp + '/**/*.gpkg', recursive=True):
        name = os.path.basename(shp)
        if name in seen:
            continue
        seen.add(name)
        try:
            g = gpd.read_file(shp)
        except Exception as e:
            print('nicht lesbar', name, e); continue
        if g.geom_type.isin(['Polygon', 'MultiPolygon']).mean() < 0.9 or len(g) < 20:
            print('übersprungen', name, len(g), list(g.columns)[:12]); continue
        print('Umrisse', name, len(g), list(g.columns)[:15], flush=True)
        g['quelle'] = name
        frames.append(g)
    return frames

def main(d):
    runs = {}
    for f in glob.glob(d + '/**/*zd10_*.tif', recursive=True):
        m = re.search(r'a(\d+(?:\.\d+)?)_', f)
        alpha = m.group(1) if m else '?'
        key = re.search(r'zd10_(\d+)_(\d+)\.tif', f).groups()
        runs.setdefault(alpha, {})[key] = f
    print('Läufe:', {a: sorted(v) for a, v in runs.items()})
    frames = load_outlines()
    if not frames:
        print('keine Umrisse gefunden'); return
    out = {}
    for alpha, blocks in sorted(runs.items()):
        hit = tot = 0; cov_in = cov_all = 0.0; area = 0.0; aobs = []
        for (x, y), fz in blocks.items():
            fd = fz.replace('zd10_', 'dem10_'); fp = fz.replace('zd10_', 'pra10_')
            with rasterio.open(fz) as s:
                zd = s.read(1); tr = s.transform; crs = s.crs; sh = zd.shape
            with rasterio.open(fd) as s:
                dem = s.read(1)
            with rasterio.open(fp) as s:
                pra = s.read(1) > 0.5
            ours = (zd > 0) | pra
            area += float((zd > 0).sum()) * 1e-4
            for g in frames:
                gg = g.to_crs(crs)
                b = rasterio.transform.array_bounds(sh[0], sh[1], tr)
                gg = gg.cx[b[0] + 4000:b[2] - 4000, b[1] + 4000:b[3] - 4000]   # nur Kern des Blocks
                for geom in gg.geometry:
                    if geom is None or geom.is_empty or geom.area < 400:
                        continue
                    # nur im Fenster um die Lawine rastern (schnell)
                    gx0, gy0, gx1, gy1 = geom.bounds
                    c0_, r0_ = ~tr * (gx0, gy1); c1_, r1_ = ~tr * (gx1, gy0)
                    r0w, c0w = max(0, int(r0_) - 2), max(0, int(c0_) - 2)
                    r1w, c1w = min(sh[0], int(r1_) + 3), min(sh[1], int(c1_) + 3)
                    if r1w - r0w < 2 or c1w - c0w < 2:
                        continue
                    wtr = tr * rasterio.Affine.translation(c0w, r0w)
                    m = rasterize([(geom, 1)], out_shape=(r1w - r0w, c1w - c0w), transform=wtr, fill=0, dtype='uint8').astype(bool)
                    if m.sum() < 4:
                        continue
                    dz_ = dem[r0w:r1w, c0w:c1w]; ow = ours[r0w:r1w, c0w:c1w]
                    zz = np.where(m, dz_, np.nan)
                    i_lo = np.nanargmin(zz); i_hi = np.nanargmax(zz)
                    a0, b0 = np.unravel_index(i_hi, m.shape); a1, b1 = np.unravel_index(i_lo, m.shape)
                    L = math.hypot(a1 - a0, b1 - b0) * 10
                    dzv = float(dz_[a0, b0] - dz_[a1, b1])
                    if L > 30 and dzv > 10:
                        aobs.append(math.degrees(math.atan(dzv / L)))
                    win = ow[max(0, a1 - 1):a1 + 2, max(0, b1 - 1):b1 + 2]
                    hit += int(win.any()); tot += 1
                    cov_in += float((m & ow).sum()); cov_all += float(m.sum())
        a = np.array(aobs) if aobs else np.array([np.nan])
        out[alpha] = {'lawinen': tot, 'treffer_ende_%': round(100 * hit / max(tot, 1), 1),
                      'flaeche_abgedeckt_%': round(100 * cov_in / max(cov_all, 1), 1), 'auslauf_km2': round(area, 1),
                      'alpha_beob_p10_p50_p90': [round(float(np.nanpercentile(a, q)), 1) for q in (10, 50, 90)]}
        print(alpha, json.dumps(out[alpha]), flush=True)
    json.dump(out, open(os.path.join(d, 'eichung.json'), 'w'), indent=1)

if __name__ == '__main__':
    main(sys.argv[1])
