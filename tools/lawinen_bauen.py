#!/usr/bin/env python3
"""Offizielle Lawinenlageberichte (EAWS) für die Alpen – kompakt für MetaSnow.

Quellen (alle frei, EAWS / avalanche.report):
  Regionen:   https://static.avalanche.report/eaws-regions.pmtiles   (EAWS-Mikroregionen, CC0)
  Berichte:   https://static.avalanche.report/eaws_bulletins/<Tag>/<Tag>-<Dienst>.json  (CAAMLv6, alle Warndienste)
              https://static.avalanche.report/eaws_bulletins/<Tag>/<Tag>.ratings.json    (Höchststufen je Region)

Ergebnis lawinen.json:
  grid  – Raster 0,025° über die Alpen (Lauflängen je Zeile) → Index in ids (welche Mikroregion an jedem Punkt)
  res   – Skiort-Name → Region (genauer Punkt aus tools/skiorte.json)
  days  – je Tag (heute, morgen, dazu gestern und vorgestern fürs Rückblicken): Berichte b[] und Region → Bericht
Bericht: {lv:[[Stufe, unten, oben, Zeit, Unterteilung]], pr:[[Problem, Hangrichtungen, unten, oben, Zeit, Stufe]],
          td: Tendenz, t0/t1: gültig, pub, nx: nächstes Update, by: Dienst, url}
Aufruf: lawinen_bauen.py <Zielordner>
"""
import datetime as dt, gzip, http.client, json, math, os, sys, time, urllib.parse
from zoneinfo import ZoneInfo

BASE = 'https://static.avalanche.report'
UA = 'MetaSnow-Datenbau (GitHub Action; https://github.com/lasselemmer2/skiradar)'
COV = [43.0, 5.0, 49.0, 17.0]          # Süd, West, Nord, Ost
STEP = 0.025
Z = 9
LV = {'low': 1, 'moderate': 2, 'considerable': 3, 'high': 4, 'very_high': 5, 'no_snow': 0, 'no_rating': 0}
PER = {'all_day': 0, 'earlier': 1, 'later': 2}
SUB = {'minus': -1, 'neutral': 0, 'plus': 1}


def log(*a):
    print('Lawinen:', *a, flush=True)


TIMEOUT = 30       # Sekunden je Abruf (Trainings-/Test-Skripte setzen kürzer)
START, ZEIT = time.monotonic(), 9 * 60      # nach 9 min nichts mehr abrufen, sondern mit dem Vorhandenen fertig werden (Job-Limit 20 min)
_verb = {}


def get(url, tries=4):
    """Abruf über EINE offene Verbindung je Server: static.avalanche.report lässt neue Verbindungen von GitHub oft hängen oder lehnt sie ab."""
    last, u = None, urllib.parse.urlsplit(url)
    for k in range(tries):
        if time.monotonic() - START > ZEIT:
            raise RuntimeError(f'{url}: Zeit um ({last})')
        try:
            c = _verb.get(u.netloc)
            if c is None:
                c = _verb[u.netloc] = http.client.HTTPSConnection(u.netloc, timeout=TIMEOUT)
            c.request('GET', u.path + ('?' + u.query if u.query else ''), headers={'User-Agent': UA, 'Accept-Encoding': 'gzip'})
            r = c.getresponse()
            b = r.read()
            if r.status == 404:
                return None
            if r.status != 200:
                raise RuntimeError(f'HTTP {r.status}')
            if r.headers.get('Content-Encoding') == 'gzip' or b[:2] == b'\x1f\x8b':
                b = gzip.decompress(b)
            return b
        except Exception as e:
            last = e
            c = _verb.pop(u.netloc, None)
            if c:
                c.close()
        time.sleep(k + 1)
    raise RuntimeError(f'{url}: {last}')


# ---------- Regionen aus den EAWS-Vektorkacheln ----------
def tile_xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    la = math.radians(lat)
    y = (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n
    return x, y


def regions(path, today):
    from pmtiles.reader import Reader, MmapSource
    import mapbox_vector_tile as mvt
    out = []                                   # (id, bbox, Ringe[außen, Löcher…]) in Längen/Breiten
    with open(path, 'rb') as f:
        rd = Reader(MmapSource(f))
        hdr = rd.header()
        x0, y1 = tile_xy(COV[1], COV[0], Z)
        x1, y0 = tile_xy(COV[3], COV[2], Z)
        n = 2 ** Z
        for tx in range(int(x0), int(x1) + 1):
            for ty in range(int(y0), int(y1) + 1):
                data = rd.get(Z, tx, ty)
                if not data:
                    continue
                if data[:2] == b'\x1f\x8b':
                    data = gzip.decompress(data)
                layers = mvt.decode(data, default_options={'y_coord_down': True})
                lay = layers.get('micro-regions')
                if not lay:
                    continue
                ext = lay.get('extent', 4096)
                for ft in lay['features']:
                    p = ft.get('properties') or {}
                    rid = p.get('id')
                    if not rid:
                        continue
                    if p.get('start_date') and str(p['start_date']) > today:
                        continue
                    if p.get('end_date') and str(p['end_date']) <= today:
                        continue
                    g = ft['geometry']
                    polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates'] if g['type'] == 'MultiPolygon' else []
                    for pl in polys:
                        rings = []
                        for ring in pl:
                            rr = []
                            for px, py in ring:
                                lon = (tx + px / ext) / n * 360 - 180
                                yy = (ty + py / ext) / n
                                lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy))))
                                rr.append((lon, lat))
                            rings.append(rr)
                        if rings and len(rings[0]) > 2:
                            xs = [c[0] for c in rings[0]]; ys = [c[1] for c in rings[0]]
                            out.append((rid, (min(xs), min(ys), max(xs), max(ys)), rings))
    log(len(out), 'Regionsflächen (Kachelstücke) in den Alpen, Zoom', Z, '· Kompression', hdr.get('tile_compression'))
    return out


def in_ring(x, y, r):
    c = False
    j = len(r) - 1
    for i in range(len(r)):
        xi, yi = r[i]; xj, yj = r[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi:
            c = not c
        j = i
    return c


class Finder:
    def __init__(self, polys):
        self.idx = {}
        for k, (rid, bb, rings) in enumerate(polys):
            for gy in range(math.floor(bb[1] * 10), math.floor(bb[3] * 10) + 1):
                for gx in range(math.floor(bb[0] * 10), math.floor(bb[2] * 10) + 1):
                    self.idx.setdefault((gy, gx), []).append(k)
        self.p = polys

    def at(self, lon, lat):
        for k in self.idx.get((math.floor(lat * 10), math.floor(lon * 10)), ()):
            rid, bb, rings = self.p[k]
            if bb[0] <= lon <= bb[2] and bb[1] <= lat <= bb[3] and in_ring(lon, lat, rings[0]) \
                    and not any(in_ring(lon, lat, h) for h in rings[1:]):
                return rid
        return None


# ---------- Berichte ----------
def bound(e, key):
    v = (e or {}).get(key)
    if v is None:
        return None
    if str(v).isdigit():
        return int(v)
    return 'tl' if str(v).lower() == 'treeline' else None


def services(ids):
    """Mögliche Dateinamen der Warndienste zu den Regions-IDs (längster Treffer zuerst)."""
    c = set()
    for r in ids:
        p = r.split('-')
        for k in range(len(p) - 1, 0, -1):
            c.add('-'.join(p[:k]))
    return sorted(c, key=lambda s: (-len(s), s))


def day_data(day, want):
    """Alle Berichte eines Tages für die gewünschten Regionen."""
    rated = get(f'{BASE}/eaws_bulletins/{day}/{day}.ratings.json')
    if not rated:
        return None
    rated = json.loads(rated).get('maxDangerRatings') or {}
    have = {k.split(':')[0] for k in rated}
    need = {r for r in want if r in have}
    log(day, ':', len(need), 'von', len(want), 'Alpen-Regionen haben eine Bewertung')
    bl, reg, seen, done = [], {}, {}, set()
    for svc in services(need):
        if all(r in reg for r in need if r.startswith(svc + '-') or r == svc):
            continue
        if not any(r.startswith(svc + '-') for r in need if r not in reg):
            continue
        try:
            raw = get(f'{BASE}/eaws_bulletins/{day}/{day}-{svc}.json')
        except Exception as e:       # ein einzelner Warndienst nicht erreichbar → nur diesen auslassen, nicht den ganzen Tag
            log(day, svc, 'nicht ladbar, übersprungen:', e)
            continue
        if not raw:
            continue
        js = json.loads(raw)
        n0 = len(reg)
        for b in js.get('bulletins') or []:
            ids = [x.get('regionID') for x in b.get('regions') or [] if x.get('regionID') in need]
            if not ids:
                continue
            lv = []
            for d in b.get('dangerRatings') or []:
                sub = ((d.get('customData') or {}).get('CH') or {}).get('subdivision')
                lv.append([LV.get(d.get('mainValue'), 0), bound(d.get('elevation'), 'lowerBound'), bound(d.get('elevation'), 'upperBound'),
                           PER.get(d.get('validTimePeriod'), 0), SUB.get(sub, 0) if sub else 0])
            pr = []
            for p in b.get('avalancheProblems') or []:
                pr.append([p.get('problemType'), p.get('aspects') or [],
                           bound(p.get('elevation'), 'lowerBound'), bound(p.get('elevation'), 'upperBound'),
                           PER.get(p.get('validTimePeriod'), 0), LV.get(p.get('dangerRatingValue'), 0)])
            td = None
            for t in b.get('tendency') or []:
                if t.get('tendencyType'):
                    td = t['tendencyType']
            vt = b.get('validTime') or {}
            src = (b.get('source') or {}).get('provider') or {}
            rec = {'lv': lv, 'pr': pr, 'td': td, 't0': vt.get('startTime'), 't1': vt.get('endTime'),
                   'pub': b.get('publicationTime'), 'nx': b.get('nextUpdate'), 'by': src.get('name'), 'url': src.get('website')}
            key = json.dumps(rec, sort_keys=True)
            if key not in seen:
                seen[key] = len(bl)
                bl.append(rec)
            for r in ids:
                reg.setdefault(r, seen[key])
        log('  ', svc, ':', len(reg) - n0, 'Regionen')
    # Regionen ohne Bericht, aber mit Stufe: nur die Höchststufe (oben/unten) übernehmen
    for r in need:
        if r in reg:
            continue
        hi, lo, al = rated.get(r + ':high'), rated.get(r + ':low'), rated.get(r)
        rec = {'lv': [[max(hi or 0, lo or 0, al or 0), None, None, 0, 0]], 'pr': [], 'td': None, 'hl': [hi or al or 0, lo or al or 0]}
        key = json.dumps(rec, sort_keys=True)
        if key not in seen:
            seen[key] = len(bl); bl.append(rec)
        reg[r] = seen[key]
    return bl, reg


LETZTE = 'https://raw.githubusercontent.com/lasselemmer2/skiradar/lawinen-daten/lawinen.json'


def alte_tage(iid):
    """Tage aus der zuletzt veröffentlichten Datei (gestern/vorgestern ändern sich nicht mehr → nicht neu abrufen)."""
    try:
        o = json.loads(get(LETZTE) or b'{}')
        n = o.get('ids') or []
        return {d: {'b': v['b'], 'r': {str(iid[n[int(r)]]): i for r, i in v['r'].items() if n[int(r)] in iid}}
                for d, v in (o.get('days') or {}).items() if v.get('r')}
    except Exception as e:
        log('letzte Datei nicht lesbar:', e)
        return {}


def luecken(neu, alt):
    """Regionen, für die gerade nur die Höchststufe zu bekommen war (Warndienst nicht ladbar): vollen Bericht desselben Tages aus der letzten Datei behalten."""
    n, pos = 0, {}
    for r, i in neu['r'].items():
        j = alt['r'].get(r)
        if 'hl' in neu['b'][i] and j is not None and 'hl' not in alt['b'][j]:
            if j not in pos:
                pos[j] = len(neu['b']); neu['b'].append(alt['b'][j])
            neu['r'][r] = pos[j]; n += 1
    if n:
        log(n, 'Regionen aus der letzten Datei ergänzt')


def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    now = dt.datetime.now(ZoneInfo('Europe/Berlin'))
    today = now.date().isoformat()
    pm = os.path.join(outdir, 'eaws-regions.pmtiles')
    data = get(f'{BASE}/eaws-regions.pmtiles')
    open(pm, 'wb').write(data)
    polys = regions(pm, today)
    os.remove(pm)
    F = Finder(polys)
    ids, iid, rows = [], {}, []
    ny = round((COV[2] - COV[0]) / STEP); nx = round((COV[3] - COV[1]) / STEP)
    for j in range(ny):
        lat = COV[0] + (j + .5) * STEP
        row, prev, run = [], None, 0
        for i in range(nx):
            r = F.at(COV[1] + (i + .5) * STEP, lat)
            k = -1
            if r:
                if r not in iid:
                    iid[r] = len(ids); ids.append(r)
                k = iid[r]
            if k == prev:
                run += 1
            else:
                if prev is not None:
                    row += [prev, run]
                prev, run = k, 1
        row += [prev, run]
        rows.append(row)
    log(len(ids), 'Mikroregionen im Raster')
    res = {}
    for name, lat, lon in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'skiorte.json'))):
        r = F.at(lon, lat)
        if r:
            if r not in iid:
                iid[r] = len(ids); ids.append(r)
            res[name] = iid[r]
    log(len(res), 'von 132 Skiorten einer Region zugeordnet')
    days, alt = {}, alte_tage(iid)
    for k in (0, 1, -1, -2):       # aktuelle Tage zuerst: bei überlappender Gültigkeit gewinnt der neuere Bericht
        day = (now.date() + dt.timedelta(days=k)).isoformat()
        if k < 0 and day in alt:
            days[day] = alt[day]
            continue
        try:
            got = day_data(day, set(ids))
        except Exception as e:
            log(day, 'nicht ladbar:', e)
            got = None
        if got:
            bl, reg = got
            days[day] = {'b': bl, 'r': {str(iid[r]): i for r, i in reg.items()}}
            if day in alt:
                luecken(days[day], alt[day])
        elif day in alt:
            days[day] = alt[day]
    if not any(d >= today for d in days):      # nur alte Tage da → wie „nichts da“ behandeln
        # Server ganz weg: alte Daten im Zweig stehen lassen (kein Fehler, kein Push) – der nächste Lauf holt es nach
        print('::warning::keine Lawinenberichte erreichbar – alte Daten bleiben', flush=True)
        return
    out = {'v': 1, 'gen': now.isoformat(timespec='minutes'), 'src': 'EAWS / avalanche.report (CC BY 4.0), Warndienste der Alpenländer',
           'grid': {'s': COV[0], 'w': COV[1], 'st': STEP, 'rows': rows}, 'ids': ids, 'res': res, 'days': days}
    p = os.path.join(outdir, 'lawinen.json')
    open(p, 'w').write(json.dumps(out, separators=(',', ':'), ensure_ascii=False))
    log('gespeichert', round(os.path.getsize(p) / 1e3), 'kB ·', ', '.join(f'{d}: {len(v["r"])} Regionen' for d, v in days.items()))


if __name__ == '__main__':
    main(sys.argv[1])
