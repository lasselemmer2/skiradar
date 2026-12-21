#!/usr/bin/env python3
"""Baut die Pistendatei der Alpen für SkiRadar (läuft beim Bauen in Xcode auf dem Mac).

Quelle: OpenSkiData (openskidata.org) – täglicher Export aller Pisten und Lifte aus OpenStreetMap.
Erlaubt: automatischer Download höchstens einmal pro Tag. Wir prüfen höchstens alle 14 Tage,
ob es einen neueren Stand gibt; sonst wird die zwischengespeicherte Datei benutzt.

Aufruf: pisten_bauen.py <Cache-Ordner> <Zielordner im App-Paket>
Ergebnis: alpen-pisten.json.gz  –  {v, date, src, cov, fail, blocks: {"46.2,10.2": "<JSON der Wege>"}}
  Weg = [OSM-Way-ID, Tags wie in OSM, Koordinaten als ganze Zahlen (1e-5 °), jeweils Differenz zum Vorgänger]
  Ein Weg steht in jedem 0,2°-Bereich, den er berührt.
"""
import gzip, json, math, os, shutil, subprocess, sys, time

BASE = 'https://tiles.openskimap.org'
COV = [43.0, 5.0, 49.0, 17.0]          # Alpen + Vorland (Süd, West, Nord, Ost)
PB = 0.2
CHECK_DAYS = 14
NAME = 'alpen-pisten.json.gz'


def log(*a):
    print('Pistendaten:', *a, flush=True)


def curl(url):
    """Download über curl (nutzt die Zertifikate des Macs; --compressed entpackt die Übertragung)."""
    return subprocess.Popen(['/usr/bin/curl', '-sSLf', '--compressed', '--retry', '3', '-A', 'SkiRadar-Datenbau (GitHub Action, woechentlich)', url],
                            stdout=subprocess.PIPE)


def get_json(url):
    p = curl(url)
    data = p.stdout.read()
    if p.wait() != 0:
        raise RuntimeError('Download fehlgeschlagen: ' + url)
    return json.loads(data)


def lines(url):
    p = curl(url)
    for ln in p.stdout:
        yield ln
    if p.wait() != 0:
        raise RuntimeError('Download fehlgeschlagen: ' + url)


def in_cov(cs):
    return any(COV[0] <= c[1] < COV[2] and COV[1] <= c[0] < COV[3] for c in cs)


def osm_id(p):
    for s in p.get('sources') or []:
        if s.get('type') == 'openstreetmap' and str(s.get('id', '')).startswith('way/'):
            return int(s['id'][4:])
    return None


def run_tags(p):
    uses = p.get('uses') or []
    ty = next((x for x in ['downhill', 'nordic', 'skitour', 'sled', 'hike'] if x in uses), None)
    if not ty or p.get('status') in ('abandoned', 'disused'):
        return None
    t = {'piste:type': ty}
    if p.get('difficulty'): t['piste:difficulty'] = p['difficulty']
    if p.get('name'): t['name'] = p['name']
    if p.get('ref'): t['piste:ref'] = p['ref']
    if p.get('grooming'): t['piste:grooming'] = p['grooming']
    if p.get('lit') is True: t['lit'] = 'yes'
    if p.get('oneway') is True: t['oneway'] = 'yes'
    elif p.get('oneway') is False: t['oneway'] = 'no'
    if p.get('snowmaking') is True: t['piste:snowmaking'] = 'yes'
    if p.get('description'): t['description'] = p['description']
    if p.get('wikidataID'): t['wikidata'] = p['wikidataID']
    if p.get('status') and p['status'] != 'operating': t['piste:status'] = p['status']
    return t


def lift_tags(p):
    lt = p.get('liftType')
    if not lt or lt == 'zip_line' or p.get('status') in ('abandoned', 'disused'):
        return None
    t = {'aerialway': lt}
    if p.get('name'): t['name'] = p['name']
    if p.get('ref'): t['ref'] = p['ref']
    if p.get('capacity'): t['aerialway:capacity'] = str(p['capacity'])
    if p.get('occupancy'): t['aerialway:occupancy'] = str(p['occupancy'])
    if p.get('duration'): t['aerialway:duration'] = str(round(p['duration'] / 60))
    if p.get('heating') is True: t['aerialway:heating'] = 'yes'
    if p.get('bubble') is True: t['aerialway:bubble'] = 'yes'
    if p.get('detachable') is True: t['aerialway:detachable'] = 'yes'
    if p.get('status') and p['status'] != 'operating': t['piste:status'] = p['status']
    return t


def bkey(la, lo):
    return '%.1f,%.1f' % (math.floor(la / PB + 1e-9) * PB, math.floor(lo / PB + 1e-9) * PB)


def _km(x):
    """Summe aller lengthInKm-Angaben in einem Statistik-Zweig."""
    if isinstance(x, dict):
        return sum((v if k == 'lengthInKm' and isinstance(v, (int, float)) else _km(v)) for k, v in x.items())
    if isinstance(x, list):
        return sum(_km(v) for v in x)
    return 0


def _center(g):
    t, c = g.get('type'), g.get('coordinates')
    if t == 'Point':
        return c
    pts = []
    def walk(a):
        if a and isinstance(a[0], (int, float)):
            pts.append(a)
        else:
            for b in a or []:
                walk(b)
    walk(c)
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2]


def build_areas():
    """Namen und Mittelpunkte aller Skigebiete (Alpinski und Langlauf) – für die Namensschilder auf der Karte."""
    out = []
    raw = b''.join(lines(f'{BASE}/geojson/ski_areas.geojson'))
    feats = []
    try:                                   # ganze Datei als eine FeatureCollection (so liefert OpenSkiData die Skigebiete)
        d = json.loads(raw)
        feats = d.get('features') or [] if isinstance(d, dict) else []
    except Exception:
        pass
    if not feats:                          # sonst: ein Feature pro Zeile (wie bei Pisten und Liften)
        for ln in raw.splitlines():
            ln = ln.strip().rstrip(b',')
            if ln.startswith(b'{'):
                try:
                    feats.append(json.loads(ln))
                except Exception:
                    pass
    log('Skigebiete in der Datei:', len(feats), '' if feats else '– Anfang: ' + raw[:200].decode('utf-8', 'replace'))
    for f in feats:
        p = f.get('properties') or {}
        name = (p.get('name') or '').strip()
        if not name or p.get('status') in ('abandoned', 'disused'):
            continue
        acts = p.get('activities') or []
        kind = 'a' if 'downhill' in acts else 'n' if 'nordic' in acts else None
        if not kind:
            continue
        c = _center(f.get('geometry') or {})
        if not c or not (COV[0] <= c[1] < COV[2] and COV[1] <= c[0] < COV[3]):
            continue
        st = ((p.get('statistics') or {}).get('runs') or {}).get('byActivity') or {}
        km = round(_km(st.get('downhill') if kind == 'a' else st.get('nordic')), 1)
        out.append([name, round(c[0], 5), round(c[1], 5), km, kind])
    if not out and feats:
        log('Beispiel-Eigenschaften:', json.dumps(feats[0].get('properties'), ensure_ascii=False)[:600])
    out.sort(key=lambda a: -a[3])
    log(len(out), 'Skigebiete mit Namen')
    return out


def features(url):
    """Alle Features einer GeoJSON-Datei – egal ob ein Feature pro Zeile (früheres OpenSkiData-Format)
    oder eine einzige FeatureCollection bzw. andere Zeilenumbrüche/Schlüsselreihenfolge."""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix='.geojson', dir=os.environ.get('RUNNER_TEMP') or None); os.close(fd)
    try:
        with open(tmp, 'wb') as out:
            for ln in lines(url):
                out.write(ln)
        size = os.path.getsize(tmp)
        n = 0
        with open(tmp, 'rb') as f:
            for ln in f:
                ln = ln.strip().rstrip(b',')
                # Nicht nach '"Feature"' am Zeilenanfang suchen: Seit 16.12.2026 stehen die Koordinaten vorn, bei langen Pisten (≥ ~100 Punkte)
                # kam das Wort erst nach 4000 Zeichen – ein Viertel der Pisten und fast die halben Loipen fehlten dadurch.
                if not ln.startswith(b'{') or b'FeatureCollection' in ln[:200]:
                    continue
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if isinstance(o, dict) and o.get('type') == 'Feature':
                    n += 1
                    yield o
        if n == 0:                          # ganze Datei als eine FeatureCollection
            with open(tmp, 'rb') as f:
                head = f.read(300)
            log(url.rsplit('/', 1)[-1], round(size / 1e6, 1), 'MB, kein Feature pro Zeile – lese als Ganzes. Anfang:', head.decode('utf-8', 'replace'))
            with open(tmp, 'rb') as f:
                d = json.load(f)
            for o in (d.get('features') or []) if isinstance(d, dict) else d if isinstance(d, list) else []:
                if isinstance(o, dict) and o.get('type') == 'Feature':
                    yield o
    finally:
        roh = os.environ.get('PISTEN_ROH')          # Rohdatei für die Gegenprobe in pisten_pruefen.py aufheben
        if roh:
            os.makedirs(roh, exist_ok=True); os.replace(tmp, os.path.join(roh, url.rsplit('/', 1)[-1]))
        else:
            os.remove(tmp)


def _m(a, b):
    return math.hypot((a[0] - b[0]) * 111320 * math.cos(math.radians(a[1])), (a[1] - b[1]) * 110540)


def _inside(x, y, c):
    r, j = False, len(c) - 1
    for i in range(len(c)):
        if (c[i][1] > y) != (c[j][1] > y) and x < (c[j][0] - c[i][0]) * (y - c[i][1]) / (c[j][1] - c[i][1]) + c[i][0]:
            r = not r
        j = i
    return r


def _resample(c, n):
    d = [0]
    for a, b in zip(c, c[1:]):
        d.append(d[-1] + _m(a, b))
    out, j = [], 0
    for k in range(n + 1):
        t = d[-1] * k / n
        while j < len(d) - 2 and d[j + 1] < t:
            j += 1
        f = (t - d[j]) / ((d[j + 1] - d[j]) or 1)
        out.append([c[j][i] + (c[j + 1][i] - c[j][i]) * f for i in (0, 1)])
    return out


def area_lines(polys, lines_dh):
    """Pisten, die es in OSM nur als Fläche gibt (keine Abfahrtslinie darin): Mittellinie vom höchsten zum tiefsten Punkt."""
    G, grid, out = 200, {}, []
    for c in lines_dh:
        for a, b in zip(c, c[1:]):
            n = max(1, int(_m(a, b) / 15))
            for k in range(n + 1):
                x, y = a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
                grid.setdefault((int(x * G), int(y * G)), []).append((x, y))
    for t, c in polys:
        if len(c) < 5 or len(c[0]) < 3 or t.get('piste:difficulty') == 'freeride':
            continue
        xs, ys = [q[0] for q in c], [q[1] for q in c]
        hit = sum(1 for i in range(int(min(xs) * G), int(max(xs) * G) + 1) for j in range(int(min(ys) * G), int(max(ys) * G) + 1)
                  for x, y in grid.get((i, j), ()) if _inside(x, y, c))
        if hit > 3:
            continue
        r = c[:-1] if c[0][:2] == c[-1][:2] else c
        hi, lo = max(range(len(r)), key=lambda i: r[i][2]), min(range(len(r)), key=lambda i: r[i][2])
        if r[hi][2] - r[lo][2] < 20:
            continue
        r = r[hi:] + r[:hi]
        k = (lo - hi) % len(r)
        side1, side2 = r[:k + 1], [r[0]] + r[:k - 1:-1]
        n = max(4, min(60, int(max(sum(_m(a, b) for a, b in zip(s, s[1:])) for s in (side1, side2)) / 40)))
        mid = [[(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] for a, b in zip(_resample(side1, n), _resample(side2, n))]
        ln = sum(_m(a, b) for a, b in zip(mid, mid[1:]))
        if ln < 120 or sum(_inside(x, y, c) for x, y in mid[1:-1]) < 0.9 * (len(mid) - 2):
            continue                                   # breites Gelände oder verwinkelte Fläche: lieber keine erfundene Linie
        out.append((t, mid))
    return out


def summe(d):
    """Länge in km je Art (Lift, downhill, nordic …) und Anzahl der Wege einer fertigen Pistendatei."""
    seen, km = set(), {}
    for v in d['blocks'].values():
        for w in json.loads(v) if isinstance(v, str) else v:
            if w[0] in seen:
                continue
            seen.add(w[0])
            x = y = 0; p = None; s = 0
            for i in range(0, len(w[2]), 2):
                x += w[2][i]; y += w[2][i + 1]
                q = (x / 1e5, y / 1e5)
                s += _m(p, q) if p else 0
                p = q
            k = w[1].get('piste:type') or 'lift'
            km[k] = km.get(k, 0) + s / 1000
    return {k: round(v) for k, v in km.items()}, len(seen)


def pruefen(neu, alt, mind=0.95):
    """Sperre: Pisten ändern sich kaum – schrumpft eine Art um mehr als 5 %, ist die Quelle/Auswertung kaputt → nicht veröffentlichen."""
    lade = lambda p: json.loads(gzip.open(p).read())
    a, na = summe(lade(alt)); b, nb = summe(lade(neu))
    log('vorher', na, 'Wege', a); log('jetzt ', nb, 'Wege', b)
    weg = [f'{k}: {a[k]} → {b.get(k, 0)} km' for k in a if a[k] > 300 and b.get(k, 0) < mind * a[k]]
    if weg:
        raise SystemExit('Pistendaten: GESPERRT, zu viel verschwunden – ' + ', '.join(weg))
    log('Vergleich mit dem letzten Stand in Ordnung')


def build(dst, date):
    ways, used, fake = [], set(), [9 * 10 ** 12]
    polys, lines_dh = [], []
    for kind in ('lifts', 'runs'):
        n = 0
        for f in features(f'{BASE}/geojson/{kind}.geojson'):
            g = f.get('geometry') or {}
            if kind == 'runs' and g.get('type') in ('Polygon', 'MultiPolygon'):
                t = run_tags(f.get('properties') or {})
                if t and t['piste:type'] == 'downhill':
                    polys += [(t, r[0]) for r in ([g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']) if r and in_cov(r[0])]
                continue
            parts = [g['coordinates']] if g.get('type') == 'LineString' else g['coordinates'] if g.get('type') == 'MultiLineString' else []
            if not parts or not any(in_cov(cs) for cs in parts):
                continue
            t = (run_tags if kind == 'runs' else lift_tags)(f.get('properties') or {})
            if not t:
                continue
            wid = osm_id(f['properties'])
            if t.get('piste:type') == 'downhill':
                lines_dh += parts
            for i, cs in enumerate(parts):
                if len(cs) < 2:
                    continue
                k = wid if (i == 0 and wid is not None and wid not in used) else None
                if k is None:
                    k = fake[0]; fake[0] += 1
                used.add(k)
                ways.append((k, t, [(round(c[0] * 1e5), round(c[1] * 1e5)) for c in cs]))
            n += 1
        log(kind, n, 'in den Alpen')
        if n == 0:
            raise RuntimeError(f'OpenSkiData: keine {kind} in den Alpen erkannt – Format geändert?')
    al = area_lines(polys, lines_dh)
    for t, cs in al:
        ways.append((fake[0], t, [(round(c[0] * 1e5), round(c[1] * 1e5)) for c in cs])); fake[0] += 1
    log(len(polys), 'Pistenflächen, davon', len(al), 'ohne eigene Linie → Mittellinie ergänzt')
    blocks = {}
    for wid, t, cs in ways:
        keys = set()
        for i, (x, y) in enumerate(cs):
            lo, la = x / 1e5, y / 1e5
            keys.add(bkey(la, lo))
            if i:
                plo, pla = cs[i - 1][0] / 1e5, cs[i - 1][1] / 1e5
                n = int(max(abs(lo - plo), abs(la - pla)) / 0.05)
                for k in range(1, n + 1):
                    f = k / (n + 1)
                    keys.add(bkey(pla + (la - pla) * f, plo + (lo - plo) * f))
        d, px, py = [], 0, 0
        for x, y in cs:
            d += [x - px, y - py]
            px, py = x, y
        rec = [wid, t, d]
        for k in keys:
            blocks.setdefault(k, []).append(rec)
    try:
        areas = build_areas()
    except Exception as e:
        log('Skigebiets-Namen nicht ladbar:', e)
        areas = []
    out = {'v': 1, 'date': date, 'src': 'OpenSkiData / OpenSkiMap.org, © OpenStreetMap-Mitwirkende (ODbL), Skimap.org',
           'cov': COV, 'fail': {}, 'areas': areas,
           'blocks': {k: json.dumps(v, separators=(',', ':'), ensure_ascii=False) for k, v in blocks.items()}}
    tmp = dst + '.tmp'
    with gzip.open(tmp, 'wb', 9) as f:
        f.write(json.dumps(out, separators=(',', ':'), ensure_ascii=False).encode())
    os.replace(tmp, dst)
    log(len(ways), 'Wege,', len(blocks), 'Bereiche,', round(os.path.getsize(dst) / 1e6, 1), 'MB, Stand', date)


RELEASE = 'https://github.com/lasselemmer2/skiradar/releases/latest/download/alpen-pisten.json.gz'


def from_release(cached):
    """Fertige Datei vom GitHub-Release (mit Höhen und Hütten) – beim Bauen der App bevorzugt."""
    tmp = cached + '.dl'
    p = curl(RELEASE)
    data = p.stdout.read()
    if p.wait() != 0 or len(data) < 1_000_000:
        raise RuntimeError('Release nicht ladbar')
    d = json.loads(gzip.decompress(data))
    if len(d.get('blocks') or {}) < 300:
        raise RuntimeError('Release-Datei ungültig')
    if os.path.exists(cached) and len(data) < 0.9 * os.path.getsize(cached):
        raise RuntimeError('Release-Datei auffällig klein (%.1f statt %.1f MB)' % (len(data) / 1e6, os.path.getsize(cached) / 1e6))
    open(tmp, 'wb').write(data)
    os.replace(tmp, cached)
    log('Release-Datei übernommen: Stand', d.get('date'), '·', len(d.get('huts') or []), 'Hütten')
    return d.get('date') or ''


def main(cache_dir, target_dir):
    os.makedirs(cache_dir, exist_ok=True)
    if os.environ.get('GITHUB_ACTIONS') != 'true':      # Mac/Xcode: zuerst die fertige Datei vom Release
        stamp = os.path.join(cache_dir, 'release.txt')
        if not os.path.exists(stamp) or time.time() - os.path.getmtime(stamp) > 86400:
            try:
                open(stamp, 'w').write(from_release(os.path.join(cache_dir, NAME)))
            except Exception as e:
                log('Release nicht ladbar:', e, '– baue/nehme vorhandene Datei')
        if os.path.exists(stamp) and os.path.exists(os.path.join(cache_dir, NAME)):
            if target_dir:
                os.makedirs(target_dir, exist_ok=True)
                shutil.copy2(os.path.join(cache_dir, NAME), os.path.join(target_dir, NAME))
                log('in die App gepackt')
            return
    cached = os.path.join(cache_dir, NAME)
    stamp = os.path.join(cache_dir, 'stand.txt')
    fresh = os.path.exists(cached) and time.time() - os.path.getmtime(stamp if os.path.exists(stamp) else cached) < CHECK_DAYS * 86400
    if not fresh:
        try:
            meta = get_json(f'{BASE}/metadata.json')
            date = meta['source']['openStreetMap']['dataTimestamp'][:10]
            old = open(stamp).read().strip() if os.path.exists(stamp) else ''
            if date != old or not os.path.exists(cached):
                log('lade neuen Stand', date, '(dauert beim ersten Mal ein paar Minuten)')
                build(cached, date)
            open(stamp, 'w').write(date)
            os.utime(stamp)
        except Exception as e:
            log('Aktualisierung nicht möglich:', e, '– nehme vorhandene Datei' if os.path.exists(cached) else '')
    if os.path.exists(cached) and target_dir:
        os.makedirs(target_dir, exist_ok=True)
        shutil.copy2(cached, os.path.join(target_dir, NAME))
        log('in die App gepackt')


if __name__ == '__main__' and sys.argv[1] == '--pruefen':
    pruefen(sys.argv[2], sys.argv[3])
elif __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else '')
