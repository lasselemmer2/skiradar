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
    for shp in glob.glob(tmp + '/**/*.shp', recursive=True) + glob.glob(tmp + '/**/*.gpkg', recursive=True):
        name = os.path.basename(shp)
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
                    m = rasterize([(geom, 1)], out_shape=sh, transform=tr, fill=0, dtype='uint8').astype(bool)
                    if m.sum() < 4:
                        continue
                    zz = np.where(m, dem, np.nan)
                    i_lo = np.nanargmin(zz); i_hi = np.nanargmax(zz)
                    r0, c0 = np.unravel_index(i_hi, sh); r1, c1 = np.unravel_index(i_lo, sh)
                    L = math.hypot(r1 - r0, c1 - c0) * 10
                    dz = float(dem[r0, c0] - dem[r1, c1])
                    if L > 30 and dz > 10:
                        aobs.append(math.degrees(math.atan(dz / L)))
                    # tiefster Punkt (± 1 Zelle) getroffen?
                    win = ours[max(0, r1 - 1):r1 + 2, max(0, c1 - 1):c1 + 2]
                    hit += int(win.any()); tot += 1
                    cov_in += float((m & ours).sum()); cov_all += float(m.sum())
        a = np.array(aobs) if aobs else np.array([np.nan])
        out[alpha] = {'lawinen': tot, 'treffer_ende_%': round(100 * hit / max(tot, 1), 1),
                      'flaeche_abgedeckt_%': round(100 * cov_in / max(cov_all, 1), 1), 'auslauf_km2': round(area, 1),
                      'alpha_beob_p10_p50_p90': [round(float(np.nanpercentile(a, q)), 1) for q in (10, 50, 90)]}
        print(alpha, json.dumps(out[alpha]), flush=True)
    json.dump(out, open(os.path.join(d, 'eichung.json'), 'w'), indent=1)

if __name__ == '__main__':
    main(sys.argv[1])
