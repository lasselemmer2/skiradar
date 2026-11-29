#!/usr/bin/env python3
"""Ergänzt die Pistendatei um alle Hütten und Bergrestaurants in den Skigebieten der Alpen.

Quelle: OpenStreetMap über die Overpass-API (wenige große Abfragen pro Woche, nicht pro Skigebiet).
Abgefragt wird nur in 0,05°-Kacheln, in denen es Pisten oder Lifte gibt; danach bleibt nur,
was höchstens ~250 m von einer Alpinpiste oder einem Lift entfernt liegt.

Aufruf: huetten_bauen.py <alpen-pisten.json.gz>
Ergebnis: Schlüssel "huts" in derselben Datei – Liste [Name, Länge, Breite, Art, Höhe|None, Webseite|None]
  Art: r Restaurant/Hütte · c Café · b Bar/Après-Ski · s Imbiss · h Alpenhütte (bewirtschaftet)
"""
import gzip, json, math, os, sys, time, urllib.parse, urllib.request

SERVERS = ['https://overpass-api.de/api/interpreter',
           'https://overpass.private.coffee/api/interpreter',
           'https://maps.mail.ru/osm/tools/overpass/api/interpreter']
UA = 'MetaSnow-Datenbau (GitHub Action, woechentlich; https://github.com/lasselemmer2/skiradar)'
Q = 0.05          # Abfragekacheln
G = 0.0015        # Nähe-Raster (≈ 170 × 115 m), Nachbarn zählen mit
KIND = {'restaurant': 'r', 'cafe': 'c', 'bar': 'b', 'pub': 'b', 'biergarten': 'b', 'fast_food': 's'}


def log(*a):
    print('Hütten:', *a, flush=True)


def ways(d):
    seen = set()
    for blk in d['blocks'].values():
        for wid, t, dl in json.loads(blk):
            if wid in seen:
                continue
            seen.add(wid)
            if t.get('piste:type') != 'downhill' and 'aerialway' not in t:
                continue
            x = y = 0
            pts = []
            for i in range(0, len(dl), 2):
                x += dl[i]; y += dl[i + 1]
                pts.append((x / 1e5, y / 1e5))
            yield pts


def overpass(q):
    body = urllib.parse.urlencode({'data': q}).encode()
    last = None
    for rnd in range(2):
        for s in SERVERS:
            try:
                t0 = time.time()
                req = urllib.request.Request(s, data=body, headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=400) as r:
                    res = json.loads(r.read())
                log('  ', s.split('/')[2], round(time.time() - t0), 's')
                if res.get('remark'):
                    log('   Hinweis:', res['remark'][:200])
                    if 'error' in res['remark'].lower():
                        raise RuntimeError('unvollständig: ' + res['remark'][:120])
                return res
            except Exception as e:
                last = e
                log('Server', s, 'Fehler:', e)
                time.sleep(15)
        time.sleep(60)
    raise RuntimeError(last)


def main(path):
    d = json.loads(gzip.open(path).read())
    near, cells = set(), set()
    for pts in ways(d):
        for i, (lo, la) in enumerate(pts):
            seg = [(lo, la)]
            if i:
                plo, pla = pts[i - 1]
                n = int(max(abs(lo - plo) / G, abs(la - pla) / G))
                seg = [(plo + (lo - plo) * k / (n + 1), pla + (la - pla) * k / (n + 1)) for k in range(1, n + 2)]
            for a, b in seg:
                near.add((math.floor(b / G), math.floor(a / G)))
                cells.add((math.floor(b / Q), math.floor(a / Q)))
    log(len(cells), 'Abfragekacheln,', len(near), 'Nähe-Zellen')
    # Kacheln zeilenweise zu Rechtecken zusammenfassen
    rects = []
    rows = {}
    for r, c in cells:
        rows.setdefault(r, []).append(c)
    for r, cs in rows.items():
        cs.sort()
        a = p = cs[0]
        for c in cs[1:] + [None]:
            if c is not None and c == p + 1:
                p = c
                continue
            rects.append((r * Q, a * Q, (r + 1) * Q, (p + 1) * Q))
            if c is not None:
                a = p = c
    rects.sort(key=lambda b: b[1])
    log(len(rects), 'Rechtecke')
    found = {}
    parts = 16
    for k in range(parts):
        sub = rects[k * len(rects) // parts:(k + 1) * len(rects) // parts]
        bb = [','.join('%.2f' % v for v in b) for b in sub]
        q = '[out:json][timeout:360][maxsize:536870912];(' + ''.join(
            'nwr["amenity"~"^(restaurant|cafe|bar|pub|biergarten|fast_food)$"](%s);nwr["tourism"="alpine_hut"](%s);' % (b, b) for b in bb) + ');out center tags;'
        res = overpass(q)
        els = res.get('elements', [])
        log('Teil', k + 1, 'von', parts, ':', len(els), 'Treffer')
        for e in els:
            found[(e['type'], e['id'])] = e
        time.sleep(5)
    out, skip = [], 0
    for e in found.values():
        t = e.get('tags') or {}
        name = (t.get('name') or '').strip()
        if not name or t.get('disused') == 'yes' or t.get('abandoned') == 'yes':
            skip += 1
            continue
        if t.get('tourism') == 'alpine_hut':
            kd = 'h'
        else:
            kd = KIND.get(t.get('amenity'))
        if not kd:
            continue
        lo, la = (e['lon'], e['lat']) if 'lon' in e else ((e.get('center') or {}).get('lon'), (e.get('center') or {}).get('lat'))
        if lo is None:
            continue
        gy, gx = math.floor(la / G), math.floor(lo / G)
        if not any((gy + i, gx + j) in near for i in (-1, 0, 1) for j in (-1, 0, 1)):
            skip += 1
            continue
        ele = t.get('ele')
        try:
            ele = int(round(float(ele.replace(',', '.').split()[0])))
        except Exception:
            ele = None
        web = t.get('website') or t.get('contact:website') or None
        out.append([name, round(lo, 5), round(la, 5), kd, ele, web])
    out.sort(key=lambda h: (h[2], h[1]))
    log(len(out), 'Hütten/Restaurants an Pisten,', skip, 'verworfen')
    if len(out) < 500:
        raise SystemExit('zu wenige Treffer – Datei bleibt unverändert')
    d['huts'] = out
    d['hutsSrc'] = '© OpenStreetMap-Mitwirkende (ODbL)'
    tmp = path + '.tmp'
    with gzip.open(tmp, 'wb', 9) as f:
        f.write(json.dumps(d, separators=(',', ':'), ensure_ascii=False).encode())
    os.replace(tmp, path)
    log('gespeichert,', round(os.path.getsize(path) / 1e6, 2), 'MB')


if __name__ == '__main__':
    main(sys.argv[1])
