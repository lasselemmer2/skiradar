#!/usr/bin/env python3
"""Gemessene Schneehöhen der Alpen aus offenen Stationsnetzen – eine kleine Datei für MetaSnow.

Quellen (alle frei, ohne Schlüssel; jede Quelle für sich abgesichert – fällt eine aus, bleiben die anderen):
  SLF IMIS + Vergleichsstationen (Schweiz)        CC BY 4.0   https://measurement-api.slf.ch
  Lawinenwarndienst Tirol                         CC BY 4.0   https://avalanche.report
  Lawinenwarndienst Südtirol                      CC0         https://geoservices.buergernetz.bz.it (seit Dez. 2026 nicht mehr in der Tiroler Datei)
  Meteotrentino                                   CC BY 4.0   https://dati.meteotrentino.it
  ARPA Lombardia                                  CC0         https://www.dati.lombardia.it (eigene Liste „s2“, siehe unten)
  GeoSphere Austria TAWES (Österreich)            CC BY 4.0   https://data.hub.geosphere.at
  Météo-France Stationen (franz. Alpen, täglich)  Licence Ouverte 2.0  https://meteo.data.gouv.fr
  Deutscher Wetterdienst (bayerische Alpen)       CC BY 4.0   https://opendata.dwd.de
  GeoSphere Austria SNOWGRID (1-km-Schneeanalyse) CC BY 4.0   https://data.hub.geosphere.at
    → für jedes Skigebiet im SNOWGRID-Gebiet ein „Rasterpunkt“ am tiefsten Liftstart und am höchsten Liftende
      (Lage und Höhe aus der Pistendatei der App); Analyse von gestern, daher bis 90 h gültig

Aufruf: python3 tools/stationen_bauen.py <ausgabeordner>
Ergebnis: <ausgabeordner>/stationen.json
  {"ts": Unixzeit, "q": {quelle: anzahl}, "s": [[lon, lat, höhe_m, name, schneehöhe_cm, änderung_24h_cm|null, neuschnee_24h_cm|null, messzeit_unix, quelle, abruf], …],
   abruf = Name der Funktion hier; antwortet eine Quelle nicht, gelten ihre Werte aus der letzten Datei weiter (bis zur Altersgrenze)
   "s2": [ … ]}   gleiche Zeilen aus Quellen, die App-Versionen bis 1.0.18 noch nicht beim Namen kennen
Nicht verwendet (keine Lizenzangabe gefunden, 26.12.2026): lawinen.at/smet/* (Salzburg, Steiermark, Vorarlberg, Bayern …), ÖBB, Slowenien.
"""
import csv, gzip, html, io, json, os, re, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

UA = {'User-Agent': 'schneehoehen-abruf/1.0'}
BBOX = (4.3, 42.8, 17.8, 49.8)          # lon_min, lat_min, lon_max, lat_max
MAX_ALT_H = 36                           # ältere Messungen werden weggelassen (Stunden)
BUDGET_S = int(os.environ.get('STATIONEN_BUDGET_S', 12 * 60))   # Zeitbudget je Lauf: hängt eine Quelle, fehlt nur sie (Job-Limit 25 min)
_ENDE = [time.time() + BUDGET_S]


def get(url, timeout=90, tries=3):
    last = None
    for a in range(tries):
        rest = _ENDE[0] - time.time()
        if rest < 5:
            raise TimeoutError('Zeitbudget aufgebraucht')
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=min(timeout, rest)) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (a + 1))
    raise last


def getj(url, **kw):
    return json.loads(get(url, **kw))


def iso(s):
    s = s.strip().replace('Z', '+00:00')
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def inbox(lon, lat):
    return BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]


def num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def rnd(v):
    return None if v is None else round(v, 1)


# ---------------------------------------------------------------- SLF (Schweiz)
def slf():
    out = []
    base = 'https://measurement-api.slf.ch/public/api/'
    for kind in ('imis', 'study-plot'):
        meta = {s['code']: s for s in getj(base + kind + '/stations')}
        rows = getj(base + kind + '/measurements', timeout=180)
        by = {}
        for m in rows:
            by.setdefault(m['station_code'], []).append(m)
        for code, ms in by.items():
            st = meta.get(code)
            if not st:
                continue
            ms = [m for m in ms if num(m.get('HS')) is not None]
            if not ms:
                continue
            ms.sort(key=lambda m: m['measure_date'])
            last = ms[-1]
            t = iso(last['measure_date'])
            hs = num(last['HS'])
            d24 = None
            if kind == 'imis':
                old = [m for m in ms if iso(m['measure_date']) <= t - 23 * 3600]
                if old:
                    d24 = hs - num(old[-1]['HS'])
            hn = num(last.get('HN_1D')) if kind == 'study-plot' else None
            out.append([st['lon'], st['lat'], st.get('elevation'), st['label'], hs, rnd(d24), hn, t, 'slf'])
    return out


# ------------------------------------------- Lawinenwarndienste Tirol/Südtirol/Trentino
def euregio():
    out = []
    j = getj('https://static.avalanche.report/weather_stations/stations.geojson')
    for f in j['features']:
        p, c = f['properties'], f['geometry']['coordinates']
        hs = num(p.get('HS'))
        if hs is None or not p.get('date'):
            continue
        out.append([c[0], c[1], c[2] if len(c) > 2 else None, p.get('name') or '', hs, rnd(num(p.get('HSD24'))), None, iso(p['date']), 'euregio'])
    return out


# ------------------------------------------- Südtirol (offene Daten, CC0)
def suedtirol():
    out = []
    j = getj('https://geoservices.buergernetz.bz.it/services/meteo/v1/station/data/geojson/stations.geojson')
    for f in j['features']:
        p, c = f['properties'], f['geometry']['coordinates']
        hs, d24 = num(p.get('HS')), num(p.get('HSD_24'))          # Meter, -777 = keine Daten
        if hs is None or hs < 0 or not p.get('date'):
            continue
        d24 = None if d24 is None or abs(d24) > 3 else d24 * 100
        name = (p.get('name') or '').split(' - ')[0]
        out.append([c[0], c[1], c[2] if len(c) > 2 else num(p.get('altitude')), name, hs * 100, rnd(d24), None, iso(p['date']), 'euregio'])
    return out


# ------------------------------------------- Trentino (Meteotrentino, CC BY 4.0)
def trentino():
    base = 'https://dati.meteotrentino.it/service.asmx/'
    st = []
    for a in re.findall(r'<anagrafica>(.*?)</anagrafica>', get(base + 'listaStazioni').decode('utf-8', 'replace'), re.S):
        d = {k: html.unescape(v) for k, v in re.findall(r'<(\w+)>([^<]*)</', a)}
        if not d.get('fine') and (num(d.get('quota')) or 0) >= 700:
            st.append(d)

    def eine(d):
        try:
            x = get(base + 'getLastDataOfMeteoStation?codice=' + d['codice'], timeout=30, tries=2).decode('utf-8', 'replace')
        except Exception:  # noqa: BLE001 – eine fehlende Station stört die anderen nicht
            return None
        m = re.search(r'<snow_depth_list>(.*?)</snow_depth_list>', x, re.S)
        v = [(iso(re.sub(r'([+-]\d\d)$', r'\1:00', t)), float(h)) for t, h in re.findall(r'<date>([^<]+)</date>\s*<value>([-\d.]+)</value>', m.group(1))] if m else []
        v = sorted(x for x in v if 0 <= x[1] < 1500)
        if not v:
            return None
        t, hs = v[-1]
        old = [x for x in v if t - 30 * 3600 <= x[0] <= t - 23 * 3600]
        return [num(d['longitudine']), num(d['latitudine']), num(d['quota']), d['nome'], hs, rnd(hs - old[-1][1]) if old else None, None, t, 'euregio']
    with ThreadPoolExecutor(6) as ex:
        return [r for r in ex.map(eine, st) if r]


# ------------------------------------------- Lombardei (ARPA Lombardia, CC0)
def lombardia():
    base = 'https://www.dati.lombardia.it/resource/'
    st = {x['idsensore']: x for x in getj(base + 'nf78-nj6b.json?' + urllib.parse.urlencode({'$where': "tipologia='Altezza Neve' AND storico='N'", '$limit': 1000}))}
    ab = datetime.fromtimestamp(time.time() - 2 * 86400, timezone.utc).strftime('%Y-%m-%dT%H:00:00')
    q = {'$select': 'idsensore,data,valore', '$where': "data > '%s' AND stato='VA' AND idsensore in(%s)" % (ab, ','.join("'%s'" % k for k in st)), '$order': 'data', '$limit': 50000}
    by = {}
    for r in getj(base + '647i-nhxk.json?' + urllib.parse.urlencode(q)):
        v = num(r['valore'])
        if v is not None and 0 <= v < 1500:
            by.setdefault(r['idsensore'], []).append((iso(r['data'][:19] + '+01:00'), v))      # Zeiten in Ortszeit ohne Sommerzeit
    out = []
    for k, v in by.items():
        s, t = st[k], v[-1][0]
        med = lambda a: sorted(a)[len(a) // 2]
        hs = med([x[1] for x in v if x[0] > t - 3 * 3600])                                      # Ultraschall rauscht: Mittelwert (Median) von 3 h
        old = [x[1] for x in v if t - 27 * 3600 <= x[0] <= t - 24 * 3600]
        out.append([num(s['lng']), num(s['lat']), num(s['quota']), s['nomestazione'], hs, rnd(hs - med(old)) if old else None, None, t, 'lombardia'])
    return out


# ------------------------------------------------------------- GeoSphere (Österreich)
def geosphere():
    out = []
    base = 'https://dataset.api.hub.geosphere.at/v1/station/current/tawes-v1-10min'
    meta = getj(base + '/metadata')
    st = {s['id']: s for s in meta['stations'] if s.get('is_active') and inbox(s['lon'], s['lat'])}
    ids = sorted(st)
    for i in range(0, len(ids), 80):
        q = urllib.parse.urlencode([('parameters', 'SCHNEE')] + [('station_ids', x) for x in ids[i:i + 80]])
        j = getj(base + '?' + q)
        ts = j.get('timestamps') or []
        t = iso(ts[-1]) if ts else int(time.time())
        for f in j.get('features', []):
            sid = str(f['properties'].get('station'))
            d = f['properties'].get('parameters', {}).get('SCHNEE', {}).get('data') or []
            hs = next((num(x) for x in reversed(d) if num(x) is not None), None)
            s = st.get(sid)
            if hs is None or not s:
                continue
            out.append([s['lon'], s['lat'], s.get('altitude'), s['name'].title(), hs, None, None, t, 'geosphere'])
    return out


# --------------------------------------------------- Météo-France (franz. Alpen)
DEPTS = ('73', '74', '38', '05', '04', '06', '01')


def meteofrance():
    out = []
    urls = {}
    page = 'https://www.data.gouv.fr/api/2/datasets/donnees-climatologiques-de-base-horaires/resources/?page_size=200'
    while page:  # Liste der Dateien durchgehen, damit der Jahreswechsel im Dateinamen egal ist
        res = getj(page)
        for r in res.get('data', []):
            m = re.search(r'/H_(\d+)_latest-[\d-]+\.csv\.gz$', r.get('url', ''))
            if m and m.group(1) in DEPTS:
                urls[m.group(1)] = r['url']
        page = res.get('next_page')
    now = time.time()
    for dep, url in sorted(urls.items()):
        raw = gzip.decompress(get(url, timeout=300))
        rd = csv.reader(io.StringIO(raw.decode('utf-8', 'replace')), delimiter=';')
        head = next(rd)
        ix = {k: i for i, k in enumerate(head)}
        iS, iH, iT = ix['NUM_POSTE'], ix['NEIGETOT'], ix['AAAAMMJJHH']
        iF = ix.get('HNEIGEF')
        last = {}
        hist = {}
        for row in rd:
            if len(row) <= iH:
                continue
            hs = num(row[iH])
            if hs is None:
                continue
            try:
                t = int(datetime.strptime(row[iT], '%Y%m%d%H').replace(tzinfo=timezone.utc).timestamp())
            except ValueError:
                continue
            if t < now - 4 * 86400:
                continue
            sid = row[iS]
            hist.setdefault(sid, []).append((t, hs, num(row[iF]) if iF is not None else None))
            last[sid] = row
        for sid, h in hist.items():
            h.sort()
            t, hs, _ = h[-1]
            old = [x for x in h if x[0] <= t - 23 * 3600]
            d24 = hs - old[-1][1] if old and old[-1][0] >= t - 30 * 3600 else None
            fresh = [x[2] for x in h if x[0] > t - 24 * 3600 and x[2] is not None]
            hn = sum(fresh) if fresh else None
            r = last[sid]
            lon, lat, alt = num(r[ix['LON']]), num(r[ix['LAT']]), num(r[ix['ALTI']])
            if lon is None or not inbox(lon, lat):
                continue
            out.append([lon, lat, alt, r[ix['NOM_USUEL']].title(), hs, rnd(d24), rnd(hn), t, 'meteofrance'])
    return out


# --------------------------------------------------------- DWD (bayerische Alpen)
def dwd():
    out = []
    cat = get('https://www.dwd.de/DE/leistungen/met_verfahren_mosmix/mosmix_stationskatalog.cfg?view=nasPublication').decode('latin-1')
    st = []
    for line in cat.splitlines():
        m = re.match(r'^(\w{4,5})\s+\S+\s+(.+?)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+)\s*$', line)
        if not m:
            continue
        sid, name, lat, lon, el = m.group(1), m.group(2).strip(), float(m.group(3)), float(m.group(4)), int(m.group(5))
        if 47.2 <= lat <= 47.85 and 9.8 <= lon <= 13.1 and sid.isdigit() and sid.startswith('10'):
            st.append((sid, name, lat, lon, el))
    for sid, name, lat, lon, el in st:
        try:
            txt = get('https://opendata.dwd.de/weather/weather_reports/poi/%s-BEOB.csv' % sid, tries=1).decode('utf-8', 'replace')
        except Exception:  # noqa: BLE001 – nicht jede Station hat eine Datei
            continue
        rows = list(csv.reader(io.StringIO(txt), delimiter=';'))
        if len(rows) < 4:
            continue
        col = None
        for hr in rows[:3]:
            for i, h in enumerate(hr):
                hl = h.lower()
                if 'schneeh' in hl or ('snow' in hl and ('thick' in hl or 'height' in hl or 'depth' in hl)):
                    col = i
            if col is not None:
                break
        if col is None:
            continue
        data = []
        for r in rows[3:]:
            if len(r) <= col:
                continue
            v = num(r[col].replace(',', '.'))
            try:
                t = int(datetime.strptime(r[0] + ' ' + r[1], '%d.%m.%y %H:%M').replace(tzinfo=timezone.utc).timestamp())
            except (ValueError, IndexError):
                continue
            if v is not None:
                data.append((t, v))
        if not data:
            continue
        data.sort()
        t, hs = data[-1]
        old = [x for x in data if x[0] <= t - 23 * 3600]
        out.append([lon, lat, el, name.title(), hs, rnd(hs - old[-1][1]) if old else None, None, t, 'dwd'])
    return out


LETZTE = 'https://raw.githubusercontent.com/lasselemmer2/skiradar/stationen-daten/stationen.json'
PISTEN = 'https://github.com/lasselemmer2/skiradar/releases/latest/download/alpen-pisten.json.gz'
SG = 'https://dataset.api.hub.geosphere.at/v1/timeseries/historical/snowgrid_cl-v2-1d-1km'
SG_BOX = (9.39, 46.16, 17.38, 49.17)


def snowgrid():
    elev = json.loads(gzip.decompress(get(PISTEN, timeout=120)))['elev']
    pts = []
    for n, e in elev.items():
        if not e or len(e) < 7:
            continue
        for lon, lat, z, wo in ((e[3], e[4], e[0], 'Tal'), (e[5], e[6], e[1], 'Berg')):
            if SG_BOX[0] <= lon <= SG_BOX[2] and SG_BOX[1] <= lat <= SG_BOX[3]:
                pts.append((lon, lat, z, 'SNOWGRID %s (%s)' % (n, wo)))
    heute = datetime.now(timezone.utc).date()
    von = (datetime(heute.year, heute.month, heute.day, tzinfo=timezone.utc).timestamp() - 4 * 86400)
    start = datetime.fromtimestamp(von, timezone.utc).strftime('%Y-%m-%dT00:00')
    ende = datetime(heute.year, heute.month, heute.day, tzinfo=timezone.utc).strftime('%Y-%m-%dT00:00')
    rows = []
    for i in range(0, len(pts), 25):
        ch = pts[i:i + 25]
        u = SG + '?' + urllib.parse.urlencode([('parameters', 'snow_depth'), ('start', start), ('end', ende)] + [('lat_lon', '%.5f,%.5f' % (p[1], p[0])) for p in ch])
        d = getj(u, timeout=120)
        ts = [iso(t) for t in d.get('timestamps', [])]
        for p, f in zip(ch, d.get('features', [])):
            a = f['properties']['parameters']['snow_depth']['data']
            k = [j for j, v in enumerate(a) if v is not None]
            if not k:
                continue
            j = k[-1]
            v = a[j] * 100
            ch24 = (v - a[j - 1] * 100) if j >= 1 and a[j - 1] is not None else None
            rows.append([p[0], p[1], p[2], p[3], v, None if ch24 is None else round(ch24), None, ts[j] + 6 * 3600, 'snowgrid'])
        time.sleep(1)
    return rows


def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    now = int(time.time())
    _ENDE[0] = time.time() + BUDGET_S
    quellen = (('slf', slf), ('euregio', euregio), ('suedtirol', suedtirol), ('trentino', trentino), ('lombardia', lombardia), ('geosphere', geosphere), ('meteofrance', meteofrance), ('dwd', dwd), ('snowgrid', snowgrid))
    erg = {}

    def lauf(name, fn):
        try:
            erg[name] = fn()
        except Exception as e:  # noqa: BLE001
            erg[name] = e

    # Alle Quellen parallel; eine langsame Quelle kann die anderen nicht mehr ausbremsen
    th = [threading.Thread(target=lauf, args=q, daemon=True) for q in quellen]
    for t in th:
        t.start()
    for t in th:
        t.join(max(0, _ENDE[0] + 30 - time.time()))
    alle, zwei, q = [], [], {}
    try:
        d = json.loads(get(LETZTE, timeout=30, tries=2) if _ENDE[0] - time.time() > 40 else urllib.request.urlopen(LETZTE, timeout=30).read())
        vorher = d['s'] + d.get('s2', [])
    except Exception as e:  # noqa: BLE001
        vorher = []; print('letzte Datei nicht lesbar', repr(e)[:120], flush=True)
    orte = set()
    for name, _ in quellen:
        rows = erg.get(name)
        if not rows or isinstance(rows, Exception):
            print(name, 'FEHLER', repr(rows if rows is not None else 'keine Antwort im Zeitbudget')[:300], flush=True)
            rows = [r[:9] for r in vorher if len(r) > 9 and r[9] == name]
            print(name, 'aus der letzten Datei:', len(rows), flush=True)
        rows = [r for r in rows if r[4] is not None and 0 <= r[4] < 1500 and now - r[7] < MAX_ALT_H * 3600 * (2.5 if name == 'snowgrid' else 2 if name == 'meteofrance' else 1)
                and inbox(r[0], r[1])]
        for r in rows:
            r[0], r[1] = round(r[0], 4), round(r[1], 4)
            r[2] = None if r[2] is None else int(round(r[2]))
            r[4] = round(r[4])
        rows = [r for r in rows if (r[0], r[1], r[2]) not in orte]          # dieselbe Station aus zwei Quellen nur einmal
        orte.update((r[0], r[1], r[2]) for r in rows)
        for r in rows:
            r.append(name)
        (zwei if name == 'lombardia' else alle).extend(rows)
        q[name] = len(rows)
        print(name, len(rows), 'Stationen', flush=True)
    alt = os.path.join(outdir, 'stationen.json')
    if not alle:
        print('Keine Station erreichbar – alte Datei bleibt.')
        return 1
    with open(alt, 'w', encoding='utf-8') as f:
        json.dump({'ts': now, 'q': q, 's': alle, 's2': zwei}, f, ensure_ascii=False, separators=(',', ':'))
    print('gesamt', len(alle) + len(zwei), 'Stationen →', alt, os.path.getsize(alt), 'Bytes')
    return 0


if __name__ == '__main__':
    rc = main(sys.argv[1] if len(sys.argv) > 1 else 'stationen')
    sys.stdout.flush()
    os._exit(rc)                         # hängende Quellen-Threads nicht abwarten
