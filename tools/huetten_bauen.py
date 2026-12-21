#!/usr/bin/env python3
"""Ergänzt die Pistendatei um alle Hütten und Bergrestaurants in den Skigebieten der Alpen.

Quelle: OpenStreetMap. Hauptquelle ist der Alpen-Auszug von Geofabrik (vorher mit osmium gefiltert,
siehe huetten.yml); für Pistenkacheln außerhalb des Auszugs (Schwarzwald, Vogesen, Apennin …)
eine kleine Overpass-Abfrage. Danach bleibt nur, was höchstens ~250 m von einer Alpinpiste
oder einem Lift entfernt liegt.

Aufruf: huetten_bauen.py <alpen-pisten.json.gz> [<poi.geojsonseq> <alps.poly> <ort.geojsonseq>]
Restaurants & Bars in Ortschaften (landuse=residential/commercial/retail) zählen nicht – nur Hütten am Berg.
Ergebnis: Schlüssel "huts" in derselben Datei – Liste [Name, Länge, Breite, Art, Höhe|None, Webseite|None]
  Art: r Restaurant/Hütte · c Café · b Bar/Après-Ski · s Imbiss · h Alpenhütte (bewirtschaftet)
"""
import glob, gzip, json, math, os, sys, time, urllib.parse, urllib.request

SERVERS = ['https://overpass-api.de/api/interpreter',
           'https://overpass.private.coffee/api/interpreter',
           'https://maps.mail.ru/osm/tools/overpass/api/interpreter']
UA = 'MetaSnow-Datenbau (GitHub Action, woechentlich; https://github.com/lasselemmer2/skiradar)'
Q = 0.05          # Abfragekacheln
G = 0.0015        # Nähe-Raster (≈ 170 × 115 m), Nachbarn zählen mit
ENDE = time.time() + 60 * float(os.environ.get('HUTS_OVERPASS_MIN') or 12)      # so lange darf Overpass insgesamt dauern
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


def read_poly(path):
    rings, cur, hole = [], None, False
    for ln in open(path):
        t = ln.strip()
        if not t:
            continue
        if cur is None:
            if t == 'END':
                continue
            cur, hole = [], t.startswith('!')
            continue
        if t == 'END':
            rings.append((hole, cur)); cur = None
            continue
        a = t.split()
        if len(a) >= 2:
            try:
                cur.append((float(a[0]), float(a[1])))
            except ValueError:
                pass
    return rings[1:] if rings and not rings[0][1] else rings


def in_ring(x, y, r):
    c = False
    j = len(r) - 1
    for i in range(len(r)):
        xi, yi = r[i]; xj, yj = r[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi:
            c = not c
        j = i
    return c


def in_poly(x, y, rings):
    if any(h and in_ring(x, y, r) for h, r in rings):
        return False
    return any(not h and in_ring(x, y, r) for h, r in rings)


def read_seq(path):
    """osmium export (GeoJSON-Sequenz) → Elemente wie bei Overpass: tags + lon/lat (Mitte)."""
    for ln in open(path, encoding='utf-8'):
        ln = ln.strip().lstrip('\x1e')
        if not ln:
            continue
        try:
            f = json.loads(ln)
        except Exception:
            continue
        pts = []
        def walk(a):
            if a and isinstance(a[0], (int, float)):
                pts.append(a)
            else:
                for b in a or []:
                    walk(b)
        walk((f.get('geometry') or {}).get('coordinates'))
        if not pts:
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        yield {'type': 'x', 'id': f.get('id') or len(pts), 'tags': f.get('properties') or {},
               'lon': (min(xs) + max(xs)) / 2, 'lat': (min(ys) + max(ys)) / 2}


def read_land(path, cells):
    """Ortsflächen (äußere Ringe) in ein 0,01°-Raster einsortieren – nur in der Nähe von Pistenkacheln."""
    idx, n = {}, 0
    for ln in open(path, encoding='utf-8'):
        ln = ln.strip().lstrip('\x1e')
        if not ln:
            continue
        try:
            g = json.loads(ln).get('geometry') or {}
        except Exception:
            continue
        polys = [g['coordinates']] if g.get('type') == 'Polygon' else g.get('coordinates') or [] if g.get('type') == 'MultiPolygon' else []
        for pl in polys:
            if not pl or len(pl[0]) < 4:
                continue
            r = [(c[0], c[1]) for c in pl[0]]
            xs, ys = [c[0] for c in r], [c[1] for c in r]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            if not any((math.floor(y / Q), math.floor(x / Q)) in cells for x in (x0, x1) for y in (y0, y1)):
                continue
            n += 1
            for gy in range(math.floor(y0 * 100), math.floor(y1 * 100) + 1):
                for gx in range(math.floor(x0 * 100), math.floor(x1 * 100) + 1):
                    idx.setdefault((gy, gx), []).append((x0, y0, x1, y1, r))
    log(n, 'Ortsflächen an Pisten')
    return idx


def in_town(idx, lo, la):
    for x0, y0, x1, y1, r in idx.get((math.floor(la * 100), math.floor(lo * 100)), ()):
        if x0 <= lo <= x1 and y0 <= la <= y1 and in_ring(lo, la, r):
            return True
    return False


def overpass(q):
    body = urllib.parse.urlencode({'data': q}).encode()
    last = 'Zeit für Overpass aufgebraucht'
    for rnd in range(2):
        for s in SERVERS:
            if time.time() > ENDE:                 # Server überlastet: lieber die alten Hütten dieser Gegend behalten als stundenlang warten
                raise RuntimeError(last)
            try:
                t0 = time.time()
                req = urllib.request.Request(s, data=body, headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=min(400, max(20, ENDE - time.time()))) as r:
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
        if time.time() + 60 < ENDE:
            time.sleep(60)
    raise RuntimeError(last)


def fill_ele(out):
    """Fehlende Höhen aus dem Geländemodell (Terrarium, Zoom 12 ≈ 30 m) – Kachel für Kachel, damit der Speicher klein bleibt."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import hoehen_bauen as hb
    except Exception as e:
        log('Höhen: Werkzeug fehlt', e)
        return
    Z, groups = 12, {}
    n = 2 ** Z
    for h in out:
        if h[4] is not None:
            continue
        fx = (h[1] + 180) / 360 * n
        la = math.radians(h[2])
        fy = (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n
        groups.setdefault((int(fx), int(fy)), []).append((h, fx, fy))
    done = 0
    for (x, y), L in groups.items():
        tile = None
        for k in range(3):
            try:
                tile = hb.png_rgb(urllib.request.urlopen(hb.DEM.format(z=Z, x=x, y=y), timeout=30).read())
                break
            except Exception:
                time.sleep(2 * (k + 1))
        if not tile:
            continue
        w, bpp, d = tile
        for h, fx, fy in L:
            px = min(w - 1, int((fx - x) * w)); py = min(w - 1, int((fy - y) * w)); i = (py * w + px) * bpp
            h[4] = int(round(d[i] * 256 + d[i + 1] + d[i + 2] / 256 - 32768))
            done += 1
    log('Höhen aus dem Geländemodell:', done, 'Hütten,', len(groups), 'Kacheln')


def main(path, seq=None, poly=None, land=None):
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
    found, town = {}, {}
    if seq:
        for e in read_seq(seq):
            found[('x', e['id'], e['lon'], e['lat'])] = e
        log(len(found), 'Objekte aus den OSM-Auszügen')
        polys = [read_poly(p) for p in sorted(glob.glob(os.path.join(poly, '*.poly')))] if os.path.isdir(poly) else [read_poly(poly)]
        town = read_land(land, cells) if land else {}
        cells = {c for c in cells if not any(in_poly((c[1] + .5) * Q, (c[0] + .5) * Q, r) for r in polys)}
        log(len(cells), 'Pistenkacheln liegen außerhalb des Auszugs – Overpass')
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
    log(len(rects), 'Rechtecke für Overpass')
    def query(sub):
        bb = [','.join('%.2f' % v for v in b) for b in sub]
        return ('[out:json][timeout:300][maxsize:536870912];(' + ''.join(
            'nwr["amenity"~"^(restaurant|cafe|bar|pub|biergarten|fast_food)$"](%s);' % b for b in bb) + ')->.p;('
            + ''.join('way["landuse"~"^(residential|commercial|retail)$"](%s);rel["landuse"~"^(residential|commercial|retail)$"](%s);' % (b, b) for b in bb)
            + ')->.l;.l map_to_area->.o;nwr.p(area.o)->.in;((.p; - .in;);' + ''.join('nwr["tourism"="alpine_hut"](%s);' % b for b in bb) + ');out center tags;')

    failed = []

    def fetch(sub, depth=0):
        try:
            res = overpass(query(sub))
        except Exception as e:
            if len(sub) > 8 and depth < 3:
                log('  geteilt (', len(sub), 'Rechtecke ):', e)
                h = len(sub) // 2
                fetch(sub[:h], depth + 1); fetch(sub[h:], depth + 1)
                return
            log('  nicht ladbar:', len(sub), 'Rechtecke –', e)
            failed.extend(sub)
            return
        els = res.get('elements', [])
        log('  ', len(sub), 'Rechtecke:', len(els), 'Treffer')
        for e in els:
            found[(e['type'], e['id'])] = e
        time.sleep(5)

    parts = max(1, (len(rects) + 59) // 60) if rects else 0
    for k in range(parts):
        fetch(rects[k * len(rects) // parts:(k + 1) * len(rects) // parts])
    if failed and not seq:
        raise SystemExit('Overpass nicht vollständig ladbar')
    out, skip, seen, intown = [], 0, set(), 0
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
        if kd != 'h' and town and in_town(town, lo, la):
            intown += 1
            continue
        ele = t.get('ele')
        try:
            ele = int(round(float(ele.replace(',', '.').split()[0])))
        except Exception:
            ele = None
        web = t.get('website') or t.get('contact:website') or None
        dk = (name, round(lo, 3), round(la, 3))
        if dk in seen:
            continue
        seen.add(dk)
        out.append([name, round(lo, 5), round(la, 5), kd, ele, web])
    if failed:
        prev = d.get('huts') or []
        pp = os.environ.get('HUTS_PREV')
        if not prev and pp and os.path.exists(pp):
            try:
                prev = json.loads(gzip.open(pp).read()).get('huts') or []
            except Exception:
                prev = []
        add = 0
        for h in prev:
            if any(b[0] <= h[2] < b[2] and b[1] <= h[1] < b[3] for b in failed):
                dk = (h[0], round(h[1], 3), round(h[2], 3))
                if dk not in seen:
                    seen.add(dk); out.append(list(h)); add += 1
        log(len(failed), 'Rechtecke ohne neue Daten –', add, 'Hütten vom letzten Stand übernommen')
    if os.environ.get('HUTS_BEHALTEN'):         # nur Hütten-Job: fehlen in der Datei gerade Pisten, bleiben die Hütten dort trotzdem (der Pisten-Job räumt auf)
        add = 0
        for h in d.get('huts') or []:
            gy, gx, dk = math.floor(h[2] / G), math.floor(h[1] / G), (h[0], round(h[1], 3), round(h[2], 3))
            if dk not in seen and not any((gy + i, gx + j) in near for i in (-1, 0, 1) for j in (-1, 0, 1)):
                seen.add(dk); out.append(list(h)); add += 1
        log(add, 'Hütten ohne Piste in dieser Datei behalten')
    fill_ele(out)
    out.sort(key=lambda h: (h[2], h[1]))
    log(len(out), 'Hütten/Restaurants an Pisten,', intown, 'im Ort,', skip, 'weiter weg/ohne Namen')
    if len(out) < 500:
        raise SystemExit('zu wenige Treffer – Datei bleibt unverändert')
    d['huts'] = out
    d['hutsSrc'] = '© OpenStreetMap-Mitwirkende (ODbL)'
    # Stand = neuester Datenstand (Pisten oder Hütten): die App lädt eine neue Datei nur, wenn ihr Stand neuer ist
    d['date'] = max(d.get('date') or '', time.strftime('%Y-%m-%d', time.gmtime()))
    tmp = path + '.tmp'
    with gzip.open(tmp, 'wb', 9) as f:
        f.write(json.dumps(d, separators=(',', ':'), ensure_ascii=False).encode())
    os.replace(tmp, path)
    log('gespeichert,', round(os.path.getsize(path) / 1e6, 2), 'MB')


if __name__ == '__main__':
    main(*sys.argv[1:5])
