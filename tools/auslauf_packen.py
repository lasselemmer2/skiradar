"""Auslauf-Kacheln aller Blöcke zu einer PMTiles-Datei packen (+ Übersichtsstufen z7–z9) und Fallen zusammenführen.

Aufruf: python tools/auslauf_packen.py <ordner_mit_artefakten> <ziel.pmtiles> <fallen_ordner>
"""
import glob, io, json, os, sys
import numpy as np
from PIL import Image
from pmtiles.writer import Writer
from pmtiles.tile import zxy_to_tileid, TileType, Compression

PAL = {1: (120, 170, 255, 120), 2: (60, 110, 245, 165), 3: (30, 50, 190, 195)}

def png(idx):
    if not idx.any():
        return None
    im = Image.fromarray(idx, 'P')
    pal = [0, 0, 0]; trans = [0]
    for c in (1, 2, 3):
        pal += list(PAL[c][:3]); trans.append(PAL[c][3])
    im.putpalette(pal + [0] * (768 - len(pal)))
    b = io.BytesIO(); im.save(b, 'PNG', optimize=True, transparency=bytes(trans))
    return b.getvalue()

def main(src, dst, fdir):
    tiles = {}
    for f in glob.glob(src + '/**/tiles/*/*/*.png', recursive=True):
        p = f.split('/')
        z, x, y = int(p[-3]), int(p[-2]), int(p[-1][:-4])
        tiles[(z, x, y)] = f
    print('Kacheln aus Blöcken:', len(tiles))
    data = {k: open(v, 'rb').read() for k, v in tiles.items()}
    # Übersichtsstufen aus z10 (Maximum der Klassen)
    for z in (9, 8, 7):
        kids = {}
        for (zz, x, y), b in list(data.items()):
            if zz == z + 1:
                kids.setdefault((x >> 1, y >> 1), []).append((x & 1, y & 1, b))
        for (px, py), lst in kids.items():
            big = np.zeros((512, 512), np.uint8)
            for dx, dy, b in lst:
                big[dy * 256:(dy + 1) * 256, dx * 256:(dx + 1) * 256] = np.asarray(Image.open(io.BytesIO(b)))
            small = big.reshape(256, 2, 256, 2).max(axis=(1, 3))
            body = png(small)
            if body:
                data[(z, px, py)] = body
    print('Kacheln gesamt:', len(data))
    lons, lats = [], []
    import math
    for (z, x, y) in data:
        if z == 10:
            n = 2 ** z
            lons += [x / n * 360 - 180, (x + 1) / n * 360 - 180]
            for yy in (y, y + 1):
                lats.append(math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n)))))
    with open(dst, 'wb') as f:
        w = Writer(f)
        for (z, x, y) in sorted(data, key=lambda k: zxy_to_tileid(*k)):
            w.write_tile(zxy_to_tileid(z, x, y), data[(z, x, y)])
        w.finalize({'tile_type': TileType.PNG, 'tile_compression': Compression.NONE, 'min_zoom': 7, 'max_zoom': 14,
                    'min_lon_e7': int(min(lons) * 1e7), 'min_lat_e7': int(min(lats) * 1e7),
                    'max_lon_e7': int(max(lons) * 1e7), 'max_lat_e7': int(max(lats) * 1e7),
                    'center_zoom': 9, 'center_lon_e7': int((min(lons) + max(lons)) / 2 * 1e7),
                    'center_lat_e7': int((min(lats) + max(lats)) / 2 * 1e7)},
                   {'name': 'MetaSnow Lawinen-Auslauf', 'attribution': 'MetaSnow · Gelände: Mapterhorn · Wald: ESA WorldCover · Modell: AvaFrame com4FlowPy'})
    print('geschrieben', dst, os.path.getsize(dst) // 1024, 'KB')
    os.makedirs(fdir, exist_ok=True)
    n = 0
    for f in glob.glob(src + '/**/*fallen_*.json', recursive=True):
        j = json.load(open(f))
        x, y = j['z10']
        json.dump({'v': 1, 'f': j['f']}, open(f'{fdir}/{x}_{y}.json', 'w'), separators=(',', ':'))
        n += len(j['f'])
    print('Fallen:', n)

if __name__ == '__main__':
    main(*sys.argv[1:4])
