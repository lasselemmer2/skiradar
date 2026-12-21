#!/usr/bin/env python3
"""Hütten und Bergrestaurants an den Pisten der Alpen – mit Gedächtnis je Gegend.

Hütten ändern sich selten, die öffentlichen Server sind oft überlastet. Deshalb wird nicht jedes Mal alles neu gefragt:
Eine Stand-Datei (Release „huetten“) merkt sich je Gegend, wann sie zuletzt vollständig geladen wurde und was dort steht.
Jeder Lauf nimmt sich nur vor, was älter als 14 Tage ist – das Älteste zuerst. Bricht er ab, macht der nächste dort weiter.
Was nicht klappt, kommt nach hinten und wird beim nächsten Versuch in kleinere Stücke geteilt; so blockiert keine Gegend die anderen.

  holen <pisten.gz> <stand.gz>        fällige Gegenden laden, Stand speichern (nach jedem Stück)
  einsetzen <pisten.gz> <stand.gz>    Hütten aus dem Stand in die Pistendatei schreiben (Sekunden, keine Abfrage)
       --behalten                     Hütten auch behalten, wenn in der Datei dort gerade eine Piste fehlt

Quellen: fertige Auszüge je Region/Land (OpenStreetMap Frankreich, GWDG, Geofabrik); nur ein paar Randkacheln über Overpass. Restaurants in Ortschaften zählen nicht (außer Skihütten an der Talstation, siehe skihuette).
Ergebnis: Schlüssel "huts" – Liste [Name, Länge, Breite, Art, Höhe|None, Webseite|None], höchstens ~250 m von Piste/Lift
  Art: r Restaurant/Hütte · c Café · b Bar/Après-Ski · s Imbiss · h Alpenhütte (bewirtschaftet)
"""
import bisect, datetime, gzip, json, math, os, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

SERVERS = ['https://overpass-api.de/api/interpreter',
           'https://overpass.private.coffee/api/interpreter',
           'https://maps.mail.ru/osm/tools/overpass/api/interpreter']
UA = 'MetaSnow-Datenbau (GitHub Action; https://github.com/lasselemmer2/skiradar)'
OSMFR = 'https://download.openstreetmap.fr'
REGIONEN = ['austria', 'switzerland', 'france/rhone_alpes', 'france/provence_alpes_cote_d_azur', 'france/franche_comte',
            'italy/valle_aosta', 'italy/piemonte', 'italy/lombardia', 'italy/trentino_alto_adige', 'italy/veneto',
            'italy/friuli_venezia_giulia', 'italy/liguria', 'italy/emilia_romagna', 'italy/toscana', 'italy/marche', 'italy/umbria',
            'france/alsace', 'france/lorraine', 'czech_republic', 'germany', 'slovenia', 'croatia', 'hungary']
# Was es dort nicht gibt. Geofabrik bremst GitHub stark (1–3 MB/s) oder lehnt ab – nur für kleine Länder; Deutschland vom Spiegel der GWDG Göttingen.
# Umrisse dazu liegen in tools/umrisse.
WOANDERS = {'germany': 'https://ftp5.gwdg.de/pub/misc/openstreetmap/download.geofabrik.de/germany-latest.osm.pbf',
            **{r: f'https://download.geofabrik.de/europe/{r}-latest.osm.pbf' for r in ('slovenia', 'croatia', 'hungary')}}
TAGE = 14         # so lange gilt eine Gegend als frisch
ALARM = 35        # älter darf keine Gegend werden, sonst wird der Job rot
STUECK = 48       # Kacheln je Overpass-Abfrage (höchstens); passt sich an: nicht geschafft → halb so viele, geschafft → wieder mehr
Q = 0.05          # Abfragekacheln
G = 0.0015        # Nähe-Raster (≈ 170 × 115 m), Nachbarn zählen mit
START = time.time()
ENDE_REG = START + 60 * float(os.environ.get('HUTS_REGION_MIN') or 25)
OV_MIN = float(os.environ.get('HUTS_OVERPASS_MIN') or 12)
HEUTE = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
KIND = {'restaurant': 'r', 'cafe': 'c', 'bar': 'b', 'pub': 'b', 'biergarten': 'b', 'fast_food': 's'}


SKINAME = re.compile(r"hütt|\w*alm\b|\balpe?\b|schirm|\bski|\bschi\b|schi-|apr[eè]s|stadl|rifugio|baita|malga|refuge|buvette|\bkoč", re.I)


def log(*a):
    print('Hütten:', *a, flush=True)


def alter(t):
    return (datetime.date.fromisoformat(HEUTE) - datetime.date.fromisoformat(t)).days if t else 9999


def cell(lo, la):
    return math.floor(la / Q), math.floor(lo / Q)


def lade(p):
    return json.loads(gzip.open(p).read())


def speichere(p, d):
    with gzip.GzipFile(p + '.tmp', 'wb', 9, mtime=0) as f:      # ohne Uhrzeit: gleicher Inhalt = gleiche Datei
        f.write(json.dumps(d, separators=(',', ':'), ensure_ascii=False).encode())
    os.replace(p + '.tmp', p)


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


def read_poly(text):
    rings, cur, hole = [], None, False
    for ln in text.splitlines():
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
            o = json.loads(ln)
            g = o.get('geometry') or {}
        except Exception:
            continue
        art = 'r' if (o.get('properties') or {}).get('landuse') == 'residential' else 'c'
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
                    idx.setdefault((gy, gx), []).append((x0, y0, x1, y1, r, art))
    log(n, 'Ortsflächen an Pisten')
    return idx


def in_town(idx, lo, la):
    """'r' = im Wohngebiet, 'c' = nur in einer Gewerbe-/Ladenfläche (oft auch die Talstation), '' = frei gelegen."""
    da = ''
    for x0, y0, x1, y1, r, art in idx.get((math.floor(la * 100), math.floor(lo * 100)), ()):
        if x0 <= lo <= x1 and y0 <= la <= y1 and in_ring(lo, la, r):
            if art == 'r':
                return 'r'
            da = 'c'
    return da


def fill_ele(out, merk):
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
        if h[4] is None:
            h[4] = merk.get('%.5f,%.5f' % (h[1], h[2]))      # schon einmal berechnet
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
            merk['%.5f,%.5f' % (h[1], h[2])] = h[4]
            done += 1
    log('Höhen aus dem Geländemodell:', done, 'Hütten,', len(groups), 'Kacheln')


def skihuette(h):
    """Lokale im Ort zählen nicht – außer Skihütten und Après-Ski an der Talstation: ab 700 m Höhe in einer Gewerbe-/Ladenfläche
    (z. B. Feldberg: Schirmbar, Seebuck-Hütte) oder mit eindeutigem Namen im Wohngebiet."""
    if len(h) < 7:
        return True
    return (h[4] or 0) >= 700 and (h[6] == 'c' or bool(SKINAME.search(h[0])))


def netz(d):
    """Nähe-Zellen und Abfragekacheln aller Alpinpisten und Lifte."""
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
                cells.add(cell(a, b))
    return near, cells


def eintrag(e):
    """OSM-Element → [Name, Länge, Breite, Art, Höhe, Webseite] oder None."""
    t = e.get('tags') or {}
    name = (t.get('name') or '').strip()
    kd = 'h' if t.get('tourism') == 'alpine_hut' else KIND.get(t.get('amenity'))
    lo, la = (e['lon'], e['lat']) if 'lon' in e else ((e.get('center') or {}).get('lon'), (e.get('center') or {}).get('lat'))
    if not name or not kd or lo is None or t.get('disused') == 'yes' or t.get('abandoned') == 'yes':
        return None
    try:
        ele = int(round(float(t['ele'].replace(',', '.').split()[0])))
    except Exception:
        ele = None
    return [name, round(lo, 5), round(la, 5), kd, ele, t.get('website') or t.get('contact:website') or None]


# ---- Stand ----------------------------------------------------------------------------------------------------------
# reg[Region] = {t: geladen am, k: ["r,c" Kacheln, für die gefiltert wurde], h: [Einträge, im Ort mit 7. Feld 'r'/'c']}   poly[Region] = Umriss
# ov["r,c"]   = {t: geladen am, f: letzter Fehlschlag, n: Fehlschläge in Folge, h: [Einträge]}
def neuer_stand():
    return {'v': 2, 'seit': HEUTE, 'reg': {}, 'poly': {}, 'ov': {}, 'ele': {}}


def aufteilen(st, cells):
    """Kacheln → {Region: Kacheln} und die Menge, die (auch) über Overpass laufen muss (außerhalb oder am Rand der Auszüge).
    Geprüft werden je Kachel 9 Punkte (Ecken, Kantenmitten, Mitte). Zeilenweise: Schnittpunkte des Umrisses je Zeile, dann nachschlagen."""
    P = (.001, .5, .999)
    zeilen = sorted({(r + i) * Q for r in {c[0] for c in cells} for i in P})
    je, trifft = {r: set() for r in REGIONEN}, {c: set() for c in cells}
    for r, t in st['poly'].items():
        x = {y: [] for y in zeilen}
        for _, ring in read_poly(t):                         # Löcher zählen durch die gerade/ungerade-Regel von selbst
            for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                a, b = min(y1, y2), max(y1, y2)
                for y in zeilen[bisect.bisect_right(zeilen, a):bisect.bisect_right(zeilen, b)]:
                    x[y].append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        for v in x.values():
            v.sort()
        for c in cells:
            for i in P:
                v = x[(c[0] + i) * Q]
                for j in P:
                    if v and bisect.bisect_right(v, (c[1] + j) * Q) % 2:
                        je[r].add(c); trifft[c].add((i, j))
    return je, {c for c in cells if len(trifft[c]) < 9}


def key(c):
    return '%d,%d' % c


# ---- Regionen -------------------------------------------------------------------------------------------------------
def curl(url, ziel):
    subprocess.run(['curl', '-sSLf', '--retry', '2', '--retry-delay', '20', '--connect-timeout', '20', '--speed-limit', '200000',
                    '--speed-time', '60', '-A', UA, '-o', ziel, url], check=True, timeout=900)


def lade_region(st, r, cells):
    tmp = tempfile.mkdtemp(prefix='huetten-', dir=os.environ.get('RUNNER_TEMP') or None)
    f = lambda n: os.path.join(tmp, n)
    osm = lambda *a: subprocess.run(['osmium', *a], check=True, timeout=600, stdout=subprocess.DEVNULL)
    try:
        t0 = time.time()
        curl(WOANDERS.get(r) or f'{OSMFR}/extracts/europe/{r}-latest.osm.pbf', f('x.osm.pbf'))
        t1 = time.time()
        poi, ort = ('nwr/amenity=restaurant,cafe,bar,pub,biergarten,fast_food', 'nwr/tourism=alpine_hut'), 'a/landuse=residential,commercial,retail'
        osm('tags-filter', f('x.osm.pbf'), *poi, ort, '-o', f('k.osm.pbf'))        # große Datei nur einmal lesen
        os.remove(f('x.osm.pbf'))
        osm('tags-filter', f('k.osm.pbf'), *poi, '-o', f('a.osm.pbf'))
        osm('tags-filter', f('k.osm.pbf'), ort, '-o', f('b.osm.pbf'))
        osm('export', f('a.osm.pbf'), '-f', 'geojsonseq', '--add-unique-id=type_id', '-o', f('a.seq'))
        osm('export', f('b.osm.pbf'), '-f', 'geojsonseq', '--geometry-types=polygon', '-o', f('b.seq'))
        town, out = read_land(f('b.seq'), cells), []
        for e in read_seq(f('a.seq')):
            if cell(e['lon'], e['lat']) not in cells:
                continue
            h = eintrag(e)
            if h:
                o = '' if h[3] == 'h' else in_town(town, h[1], h[2])
                out.append(h + [o] if o else h)
        alt = st['reg'].get(r)
        if alt and len(out) < .8 * len(alt['h']):
            raise RuntimeError(f"nur {len(out)} statt {len(alt['h'])} Einträge – Auszug unvollständig?")
        st['reg'][r] = {'t': HEUTE, 'k': sorted(map(key, cells)), 'h': out}
        log(f'{r}: {len(out)} Einträge, {round(time.time() - t0)} s (Download {round(t1 - t0)} s)')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- Overpass -------------------------------------------------------------------------------------------------------
class ZuSchwer(Exception):
    """Server hat gearbeitet, aber die Abfrage nicht geschafft → beim nächsten Mal kleiner."""


def frage(server, q, rest):
    req = urllib.request.Request(server, data=urllib.parse.urlencode({'data': q}).encode(), headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=max(20, min(200, rest))) as r:
            roh = r.read()
    except urllib.error.HTTPError as e:
        raise (ZuSchwer if e.code == 504 else RuntimeError)(f'HTTP {e.code}')
    except (TimeoutError, OSError) as e:
        raise (ZuSchwer if 'timed out' in str(e) else RuntimeError)(str(e))
    try:
        res = json.loads(roh)
    except ValueError:
        raise RuntimeError('keine JSON-Antwort')
    if 'error' in (res.get('remark') or '').lower():
        raise ZuSchwer(res['remark'][:100])
    return res.get('elements', [])


def abfrage(cells):
    rows, bb = {}, []
    for r, c in cells:
        rows.setdefault(r, []).append(c)
    for r, cs in rows.items():
        cs.sort()
        a = p = cs[0]
        for c in cs[1:] + [None]:
            if c is not None and c == p + 1:
                p = c
                continue
            bb.append('%.2f,%.2f,%.2f,%.2f' % (r * Q, a * Q, (r + 1) * Q, (p + 1) * Q))
            a = p = c
    return ('[out:json][timeout:180][maxsize:536870912];(' + ''.join(
        'nwr["amenity"~"^(restaurant|cafe|bar|pub|biergarten|fast_food)$"](%s);' % b for b in bb) + ')->.p;('
        + ''.join('way["landuse"~"^(residential|commercial|retail)$"](%s);rel["landuse"~"^(residential|commercial|retail)$"](%s);' % (b, b) for b in bb)
        + ')->.l;.l map_to_area->.o;nwr.p(area.o)->.in;((.p; - .in;);' + ''.join('nwr["tourism"="alpine_hut"](%s);' % b for b in bb) + ');out center tags;')


def naechstes_stueck(faellig, st, versuche):
    """Älteste Gegend zuerst; bei Gleichstand die, deren letzter Fehlschlag am längsten her ist. Dazu ihre nächsten Nachbarn."""
    o = lambda c: st['ov'].get(key(c)) or {}
    rang = lambda c: (versuche.get(c, 0), o(c).get('t') or '', o(c).get('f') or '', o(c).get('n') or 0)
    c0 = min(faellig, key=lambda c: rang(c) + (c[1], c[0]))
    n = max(4, min(st.get('stueck') or STUECK, STUECK >> min(3, o(c0).get('n') or 0)))
    gleich = [c for c in faellig if rang(c) == rang(c0)]
    return sorted(gleich, key=lambda c: (c[0] - c0[0]) ** 2 + (c[1] - c0[1]) ** 2)[:n]


def lade_overpass(st, cells, sichern, frage=frage, warte=time.sleep, uhr=time.time):
    ende = uhr() + 60 * OV_MIN
    faellig = {c for c in cells if alter((st['ov'].get(key(c)) or {}).get('t')) >= TAGE}
    versuche, pause, stoer = {}, {s: 0 for s in SERVERS}, {s: 0 for s in SERVERS}
    gesamt, i = len(faellig), 0
    while faellig:
        sub = naechstes_stueck(faellig, st, versuche)
        if versuche.get(sub[0], 0) >= 3:
            break
        i += 1
        # Server reihum, gestörte setzen aus (1, 2, 4 … min)
        srv = min(SERVERS, key=lambda s: (max(pause[s], uhr()), (SERVERS.index(s) - i) % len(SERVERS)))
        if max(pause[srv], uhr()) + 20 > ende:
            log('Zeit für heute aufgebraucht')
            break
        if pause[srv] > uhr():
            warte(pause[srv] - uhr())
        t0, host = uhr(), srv.split('/')[2]
        try:
            els = frage(srv, abfrage(sub), ende - uhr())
        except Exception as e:
            schwer = isinstance(e, ZuSchwer) and uhr() - t0 > 25      # sofort abgewiesen = Server voll, sagt nichts über die Gegend
            stoer[srv] += 1
            pause[srv] = uhr() + 60 * 2 ** min(3, stoer[srv] - 1)
            log(f'{host}: {len(sub)} Kacheln nicht geladen ({e})')
            if schwer:                              # nur dann liegt es (auch) an der Gegend: später und kleiner
                st['stueck'] = max(4, len(sub) // 2)
                for c in sub:
                    versuche[c] = versuche.get(c, 0) + 1
                    o = st['ov'].setdefault(key(c), {'t': '', 'h': []})
                    o['f'] = HEUTE; o['n'] = o.get('n', 0) + 1
                sichern()
            continue
        stoer[srv] = 0; pause[srv] = uhr() + 3
        st['stueck'] = min(STUECK, max(st.get('stueck') or STUECK, len(sub) * 3 // 2))
        je = {c: [] for c in sub}
        for e in els:
            h = eintrag(e)
            if h and cell(h[1], h[2]) in je:
                je[cell(h[1], h[2])].append(h)
        for c in sub:
            st['ov'][key(c)] = {'t': HEUTE, 'h': je[c]}
        faellig -= set(sub)
        sichern()
        log(f'{host}: {len(sub)} Kacheln, {sum(map(len, je.values()))} Einträge, {round(uhr() - t0)} s, noch {len(faellig)} offen')
    return gesamt, len(faellig)


# ---- Befehle --------------------------------------------------------------------------------------------------------
def alle_kacheln(d, st):
    """Kacheln mit Pisten/Liften, mit bisherigen Hütten und alle, die der Stand schon kennt (falls in der Datei gerade Pisten fehlen)."""
    cells = netz(d)[1] | {cell(h[1], h[2]) for h in d.get('huts') or []}
    for k in list(st['ov']) + [k for r in st['reg'].values() for k in r['k']]:
        cells.add(tuple(map(int, k.split(','))))
    return cells


def holen(path, stand):
    d = lade(path)
    st = lade(stand) if os.path.exists(stand) else neuer_stand()
    sichern = lambda: speichere(stand, st)
    if st.get('v', 1) < 2:                     # Stand ohne Ortsangabe: alle Regionen neu laden (bis dahin gilt der alte)
        for r in st['reg'].values():
            r['t'] = ''
        st['v'] = 2
    cells = alle_kacheln(d, st)
    for r in REGIONEN:
        if r not in st['poly']:
            hier = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'umrisse', r + '.poly')
            if r not in WOANDERS:
                hier = stand + '.poly'
                curl(f'{OSMFR}/polygons/europe/{r}.poly', hier)
            st['poly'][r] = open(hier, encoding='utf-8').read()
            if r not in WOANDERS:
                os.remove(hier)
    je, ov = aufteilen(st, cells)
    fehlt = lambda r: bool({key(c) for c in je[r]} - set((st['reg'].get(r) or {}).get('k') or []))
    faellig = sorted((r for r in REGIONEN if je[r] and (alter((st['reg'].get(r) or {}).get('t')) >= TAGE or fehlt(r))),
                     key=lambda r: ((st['reg'].get(r) or {}).get('t') or '', st.get('regf', {}).get(r) or ''))
    log(f'{len(cells)} Kacheln, davon {len(ov)} über Overpass · fällige Regionen: {", ".join(faellig) or "keine"}')
    for r in faellig:
        if time.time() > ENDE_REG:
            log('Zeit für Auszüge aufgebraucht, der Rest beim nächsten Lauf')
            break
        try:
            lade_region(st, r, je[r])
            st.get('regf', {}).pop(r, None)
        except Exception as e:
            st.setdefault('regf', {})[r] = HEUTE
            print(f'::warning::Hütten: Auszug {r} nicht geladen ({str(e)[:150]}) – nächster Lauf versucht es wieder', flush=True)
        sichern()
    gesamt, offen = lade_overpass(st, ov, sichern)
    sichern()
    t = [(st['reg'].get(r) or {}).get('t') or '' for r in REGIONEN if je[r]] + [(st['ov'].get(key(c)) or {}).get('t') or '' for c in ov]
    nr = sum(1 for r in REGIONEN if je[r])
    altes = lambda L: max((alter(x) if x else alter(st['seit']) for x in L), default=0)
    alt = altes(t[:nr])
    if altes(t[nr:]) > ALARM:
        print(f'::warning::Hütten: einzelne Randkacheln (Overpass) seit {altes(t[nr:])} Tagen nicht geladen – dort gelten die bisherigen Hütten', flush=True)
    log(f'Overpass: {gesamt - offen} von {gesamt} fälligen Kacheln geladen · {sum(1 for x in t if alter(x) < TAGE)} von {len(t)} Gegenden frisch, '
        f'{sum(1 for x in t if not x)} noch nie geladen (dort gelten die bisherigen Hütten)')
    if alt > ALARM:
        print(f'::error title=Hütten veraltet::Mindestens eine Region ist seit {alt} Tagen nicht mehr geladen worden', flush=True)
        return 3
    return 0


def einsetzen(path, stand, behalten=False):
    d, st = lade(path), lade(stand)
    near, cells = netz(d)
    alt = d.get('huts') or []
    je, ov = aufteilen(st, cells | {cell(h[1], h[2]) for h in alt})
    # bekannt = jede Quelle, die zu der Kachel gehört, hat sie schon geliefert
    regk = {r: set(v['k']) for r, v in st['reg'].items()}
    unbekannt = {c for c in ov if not (st['ov'].get(key(c)) or {}).get('t')}
    for r, cs in je.items():
        unbekannt |= {c for c in cs if key(c) not in regk.get(r, ())}
    nah = lambda h: any((math.floor(h[2] / G) + i, math.floor(h[1] / G) + j) in near for i in (-1, 0, 1) for j in (-1, 0, 1))
    seen, out = {}, []

    def neu(h):                                # gleicher Name im Umkreis von ~150 m = dieselbe Hütte
        x, y = math.floor(h[1] * 500), math.floor(h[2] * 500)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for a, b in seen.get((h[0], x + i, y + j), ()):
                    if abs(a - h[1]) < .0015 and abs(b - h[2]) < .001:
                        return False
        seen.setdefault((h[0], x, y), []).append((h[1], h[2]))
        return True
    kand = [h for r in st['reg'].values() for h in r['h']] + [h for o in st['ov'].values() for h in o['h']]
    an = [h for h in kand if nah(h)]
    fill_ele([h for h in an if len(h) > 6], st['ele'])
    dabei = [h for h in an if skihuette(h)]
    log(f'im Ort: {sum(len(h) > 6 for h in an)}, davon Skihütten an der Talstation: {sum(len(h) > 6 for h in dabei)}')
    fern = [h for h in kand if not nah(h) and len(h) < 7]
    for h in dabei:
        if neu(h):
            out.append(h[:6])
    frisch = len(out)
    for h in alt:                              # Gegend noch nie geladen: bisherige Hütten behalten
        if cell(h[1], h[2]) in unbekannt and (nah(h) or behalten) and neu(h):
            out.append(list(h))
    n1 = len(out)
    if behalten:                               # in der Datei fehlt dort gerade eine Piste, die Hütte gibt es aber noch
        war = {(h[0], round(h[1], 2), round(h[2], 2)) for h in alt}
        for h in fern:
            if (h[0], round(h[1], 2), round(h[2], 2)) in war and neu(h):
                out.append(list(h))
    log(f'{frisch} aus dem Stand + {n1 - frisch} bisherige aus noch nicht geladenen Gegenden + {len(out) - n1} ohne Piste in dieser Datei = {len(out)} (vorher {len(alt)})')
    if len(out) < 500 or len(out) < .93 * len(alt):
        raise SystemExit('Hütten: zu wenige – Datei bleibt unverändert')
    fill_ele(out, st['ele'])
    out.sort(key=lambda h: (h[2], h[1], h[0]))
    speichere(stand, st)                       # berechnete Höhen merken
    if out == alt:
        log('nichts geändert')
        return
    d['huts'] = out
    d['hutsSrc'] = '© OpenStreetMap-Mitwirkende (ODbL)'
    # Stand = neuester Datenstand (Pisten oder Hütten): die App lädt eine neue Datei nur, wenn ihr Stand neuer ist
    d['date'] = max(d.get('date') or '', HEUTE)
    speichere(path, d)
    log('gespeichert,', round(os.path.getsize(path) / 1e6, 2), 'MB')


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['holen']:
        sys.exit(holen(a[1], a[2]))
    elif a[:1] == ['einsetzen']:
        einsetzen(a[1], a[2], '--behalten' in a)
    else:
        sys.exit(__doc__)
