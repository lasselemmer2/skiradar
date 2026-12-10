#!/usr/bin/env python3
"""Niederschlagsradar für die Karte: die letzten 2 Stunden aus dem europäischen Radarverbund EUMETNET OPERA (CC BY 4.0).

Quelle: OPERA CIRRUS „maximum reflectivity composite“ (DBZH), alle 5 Minuten, 1 km, ca. 4–5 Minuten Verzug,
anonym von s3.r1.cloud.eumetsat.int/openradar-24h/ (24 Stunden vorgehalten).
Reflektivität → Regenrate nach Marshall-Palmer (Z = 200·R^1,6). Ob Regen oder Schnee, entscheidet die App mit dem
Schneeanteil der Modelle (Niederschlag-Karte, „Empfohlen“).

Ausgabe (<ziel>/):
  radar.json   {v, t (erstellt), ts:[Unix-Sekunden je Bild, alt → neu], nx, ny, lon0, lat1, d, src}
  r.png        alle Bilder untereinander (je nx × ny, Zeile 0 = Norden), RGB:
               R = Stärke: 0 = kein Echo, sonst round(40·√(mm/h)) (1…255) · G = 255: keine Radardaten · B = 0
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling
from PIL import Image

S3 = 'https://s3.r1.cloud.eumetsat.int/openradar-24h/'
LON0, LAT1, D = 4.5, 48.5, 0.0125
NX, NY = 1040, 400
SCHRITT = 10          # Minuten zwischen den Bildern
DAUER = 120           # Minuten zurück
DBZ_MIN = 8.0         # schwächere Echos weglassen (meist Störechos / Nieseln)


def liste(tag):
    try:
        out = subprocess.check_output(['curl', '-sf', '--retry', '3', S3 + '?list-type=2&max-keys=1000&prefix=' + tag.strftime('%Y/%m/%d') + '/OPERA/COMP/']).decode()
    except Exception:
        return []
    return re.findall(r'<Key>([^<]*@0@DBZH\.tiff)</Key>', out)


def zeit(key):
    m = re.search(r'OPERA@(\d{8}T\d{4})@', key)
    return dt.datetime.strptime(m.group(1), '%Y%m%dT%H%M').replace(tzinfo=dt.timezone.utc)


def weich(grund):
    """Quelle gerade nicht da: nichts ablegen, alte Bilder bleiben – kein Fehler (sonst kommt alle 5 Minuten eine Fehler-Mail)"""
    print('::warning::' + grund + ' – altes Radar bleibt', flush=True)


def main():
    ziel = sys.argv[1] if len(sys.argv) > 1 else 'radar'
    os.makedirs(ziel, exist_ok=True)
    jetzt = dt.datetime.now(dt.timezone.utc)
    keys = liste(jetzt) + (liste(jetzt - dt.timedelta(days=1)) if jetzt.hour < 3 else [])
    alle = sorted({zeit(k): k for k in keys}.items())
    if not alle:
        return weich('keine Radarbilder')
    neu = alle[-1][0]
    if (jetzt - neu).total_seconds() > 3 * 3600:
        return weich('Radar veraltet: ' + str(neu))
    # alle 10 Minuten (zur vollen 10-Minuten-Marke) + das neueste Bild
    wahl = [(t, k) for t, k in alle if t >= neu - dt.timedelta(minutes=DAUER) and (t.minute % SCHRITT == 0 or t == neu)]
    dst_tr = from_origin(LON0, LAT1, D, D)
    bilder, ts = [], []
    for t, k in wahl:
        lok = '/tmp/' + os.path.basename(k).replace('@', '_')
        for versuch in range(3):
            r = subprocess.run(['curl', '-sf', '--retry', '2', '-o', lok, S3 + k])
            if r.returncode == 0:
                break
            time.sleep(3)
        else:
            print('::warning::nicht geladen', k)
            continue
        with rasterio.open(lok) as src:
            a = src.read(1).astype(np.float32)
            nod = a < -9000                       # außerhalb der Radarabdeckung
            a[np.isnan(a)] = -32                  # gemessen, kein Echo
            a[nod] = np.nan
            out = np.full((NY, NX), np.nan, np.float32)
            reproject(a, out, src_transform=src.transform, src_crs=src.crs, dst_transform=dst_tr, dst_crs='EPSG:4326',
                      src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.bilinear)
        os.remove(lok)
        nd = np.isnan(out)
        z = np.nan_to_num(out, nan=-32)
        mm = np.where(z >= DBZ_MIN, (10 ** (z / 10) / 200) ** (1 / 1.6), 0)
        R = np.where(mm >= .1, np.clip(np.round(40 * np.sqrt(mm)), 1, 255), 0).astype(np.uint8)
        img = np.zeros((NY, NX, 3), np.uint8)
        img[..., 0] = np.where(nd, 0, R)
        img[..., 1] = np.where(nd, 255, 0)
        bilder.append(img)
        ts.append(int(t.timestamp()))
        print(t.strftime('%H:%M'), 'Echo-Anteil %.3f' % (R > 0).mean(), 'ohne Daten %.3f' % nd.mean(), flush=True)
    if len(bilder) < 3:
        return weich('zu wenige Radarbilder')
    Image.fromarray(np.concatenate(bilder), 'RGB').save(os.path.join(ziel, 'r.png'), optimize=True)
    json.dump({'v': 1, 't': int(time.time()), 'ts': ts, 'nx': NX, 'ny': NY, 'lon0': LON0, 'lat1': LAT1, 'd': D,
               'src': 'EUMETNET OPERA (CC BY 4.0)'}, open(os.path.join(ziel, 'radar.json'), 'w'), separators=(',', ':'))
    print('fertig:', len(bilder), 'Bilder, neuestes', neu, 'Größe', os.path.getsize(os.path.join(ziel, 'r.png')) // 1024, 'KB')


if __name__ == '__main__':
    main()
