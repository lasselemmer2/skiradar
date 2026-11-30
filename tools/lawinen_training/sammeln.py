#!/usr/bin/env python3
"""Sammelt Trainingsdaten für das Lawinen-Modell (läuft stündlich, macht dort weiter, wo es aufgehört hat).

Ziel (Label): offizielle Lawinenstufen aller Alpen-Mikroregionen aus dem EAWS-Archiv (seit Winter 2021/22)
  https://static.avalanche.report/eaws_bulletins/<Tag>/<Tag>.ratings.json
Merkmale: tägliches Wetter je Regionspunkt aus der Open-Meteo-API für archivierte Vorhersagen
  (historical-forecast-api.open-meteo.com – dieselben Modelle wie im Betrieb, daher kein Bruch zwischen Training und Prognose).

Daten liegen im Ordner <daten> (Zweig „lawinen-training“):
  punkte.json         Region → Punkt (Mitte der Region, auf 0,25° gerundet) und Punktliste
  labels/<Saison>.csv Tag,Region,oben,unten
  wetter/<Punkt>_<Saison>.csv  Tageswerte
Aufruf: sammeln.py <daten> [<Gewichtsbudget für Open-Meteo, Standard 2500>]
"""
import csv, datetime as dt, gzip, io, json, math, os, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import lawinen_bauen as LB                     # Regionen aus den EAWS-Vektorkacheln

SEASONS = ['2021', '2022', '2023', '2024', '2025']       # Saison „2023“ = 1.10.2023 – 31.5.2024
WX = 'https://historical-forecast-api.open-meteo.com/v1/forecast?'
WX2 = 'https://archive-api.open-meteo.com/v1/archive?'          # Ersatz (ERA5), falls der erste Dienst nicht antwortet
DAILY = ['temperature_2m_max', 'temperature_2m_min', 'temperature_2m_mean', 'snowfall_sum', 'rain_sum', 'precipitation_sum',
         'wind_speed_10m_max', 'wind_gusts_10m_max', 'wind_direction_10m_dominant', 'shortwave_radiation_sum']
ELEV = 2300
UA = LB.UA
LB.TIMEOUT = 30                                  # hängende Verbindungen nicht minutenlang abwarten
T0 = time.time()
ZEIT = float(os.environ.get('ZEIT_MIN', '36')) * 60   # danach aufhören und speichern (Job-Grenze 50 min)


def zeit_um(teil=1.0):
    return time.time() - T0 > ZEIT * teil


def log(*a):
    print('Training:', *a, flush=True)


def season_days(s, today):
    a = dt.date(int(s), 10, 1); b = min(dt.date(int(s) + 1, 5, 31), today - dt.timedelta(days=2))
    return a, b


def punkte(d):
    p = os.path.join(d, 'punkte.json')
    if os.path.exists(p):
        return json.load(open(p))
    pm = os.path.join(d, 'regionen.pmtiles')
    open(pm, 'wb').write(LB.get(f'{LB.BASE}/eaws-regions.pmtiles'))
    polys = LB.regions(pm, dt.date.today().isoformat())
    os.remove(pm)
    acc = {}
    for rid, bb, rings in polys:
        r = rings[0]
        a = sum((r[i][0] * r[i - 1][1] - r[i - 1][0] * r[i][1]) for i in range(len(r))) / 2
        if abs(a) < 1e-9:
            continue
        cx = sum((r[i][0] + r[i - 1][0]) * (r[i][0] * r[i - 1][1] - r[i - 1][0] * r[i][1]) for i in range(len(r))) / (6 * a)
        cy = sum((r[i][1] + r[i - 1][1]) * (r[i][0] * r[i - 1][1] - r[i - 1][0] * r[i][1]) for i in range(len(r))) / (6 * a)
        s = acc.setdefault(rid, [0, 0, 0])
        s[0] += abs(a) * cx; s[1] += abs(a) * cy; s[2] += abs(a)
    reg, pts = {}, {}
    for rid, (x, y, w) in acc.items():
        lon, lat = x / w, y / w
        key = '%.2f_%.2f' % (round(lat * 4) / 4, round(lon * 4) / 4)
        pts[key] = [round(lat * 4) / 4, round(lon * 4) / 4]
        reg[rid] = {'p': key, 'lat': round(lat, 3), 'lon': round(lon, 3)}
    out = {'regionen': reg, 'punkte': pts}
    json.dump(out, open(p, 'w'), indent=0)
    log(len(reg), 'Regionen,', len(pts), 'Wetterpunkte')
    return out


def labels(d, P, today):
    os.makedirs(os.path.join(d, 'labels'), exist_ok=True)
    want = set(P['regionen'])
    n, fails = 0, [0]
    for s in SEASONS:
        f = os.path.join(d, 'labels', s + '.csv')
        a, b = season_days(s, today)
        have = set()
        if os.path.exists(f):
            have = {r[0] for r in csv.reader(open(f))}
            if dt.date(int(s) + 1, 5, 31) < today - dt.timedelta(days=3) and len(have) > 100:
                continue
        rows = []
        day = max(a, dt.date(int(s), 11, 1))
        while day <= b:
            ds = day.isoformat()
            if ds not in have and (n >= 300 or zeit_um()):
                break
            if ds not in have:
                try:
                    raw = LB.get(f'{LB.BASE}/eaws_bulletins/{ds}/{ds}.ratings.json')
                except Exception as e:
                    log('Archiv nicht erreichbar (', e, ') – nächster Lauf macht weiter')
                    fails[0] += 1
                    if fails[0] >= 3:
                        break
                    time.sleep(60)
                    day += dt.timedelta(days=1)
                    continue
                if raw:
                    m = json.loads(raw).get('maxDangerRatings') or {}
                    per = {}
                    for k, v in m.items():
                        parts = k.split(':')
                        rid = parts[0]
                        if rid not in want or not isinstance(v, int):
                            continue
                        e = per.setdefault(rid, [0, 0, 0])
                        band = parts[1] if len(parts) > 1 and parts[1] in ('high', 'low') else None
                        if band == 'high':
                            e[0] = max(e[0], v)
                        elif band == 'low':
                            e[1] = max(e[1], v)
                        else:
                            e[2] = max(e[2], v)
                    for rid, (hi, lo, al) in per.items():
                        hi = hi or al; lo = lo or al
                        if hi or lo:
                            rows.append([ds, rid, hi, lo])
                    n += 1
                    if n % 25 == 0:
                        log('Labels: ', n, 'Tage geholt, zuletzt', ds)
                        if rows:
                            with open(f, 'a', newline='') as fh:
                                csv.writer(fh).writerows(rows)
                            rows = []
                time.sleep(2.5)
            day += dt.timedelta(days=1)
        if rows:
            with open(f, 'a', newline='') as fh:
                csv.writer(fh).writerows(rows)
        log('Labels Saison', s, ':', len(rows), 'neue Zeilen (Rest)')
        if fails[0] >= 3 or zeit_um():
            break
    return n


def wetter(d, P, today, budget):
    os.makedirs(os.path.join(d, 'wetter'), exist_ok=True)
    used, done = 0.0, 0
    todo = []
    for key, (lat, lon) in sorted(P['punkte'].items()):
        for s in SEASONS:
            a, b = season_days(s, today)
            if b <= a:
                continue
            f = os.path.join(d, 'wetter', f'{key}_{s}.csv')
            complete = os.path.exists(f) and (dt.date(int(s) + 1, 5, 31) < today - dt.timedelta(days=3) or
                                              open(f).read().strip().split('\n')[-1].startswith((today - dt.timedelta(days=2)).isoformat()))
            if not complete:
                todo.append((key, lat, lon, s, a, b, f))
    log(len(todo), 'Wetter-Abrufe offen')
    bad = [0]
    for key, lat, lon, s, a, b, f in todo:
        w = max(1, (b - a).days / 14) * len(DAILY) / 10
        if used + w > budget or zeit_um(0.6):      # höchstens ~60 % der Laufzeit fürs Wetter, Rest für die Labels
            break
        q = {'latitude': lat, 'longitude': lon, 'elevation': ELEV, 'start_date': a.isoformat(), 'end_date': b.isoformat(),
             'daily': ','.join(DAILY), 'timezone': 'Europe/Berlin', 'models': 'best_match'}
        js = None
        for base in ([WX2] if bad[0] >= 3 else [WX, WX2]):
            qq = dict(q)
            if base == WX2:
                qq.pop('models', None)
            try:
                req = urllib.request.Request(base + urllib.parse.urlencode(qq), headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=40) as r:
                    js = json.loads(r.read())
                if base == WX:
                    bad[0] = 0
                break
            except urllib.error.HTTPError as e:
                log('Open-Meteo', e.code, e.read()[:200])
                if e.code == 429:
                    raise
            except Exception as e:
                log('Fehler', base.split('/')[2], e)
                if base == WX:
                    bad[0] += 1
        if js is None:
            continue
        dd = js.get('daily') or {}
        with open(f, 'w', newline='') as fh:
            wr = csv.writer(fh)
            wr.writerow(['date'] + DAILY)
            for i, t in enumerate(dd.get('time') or []):
                wr.writerow([t] + [dd.get(v, [None] * (i + 1))[i] for v in DAILY])
        used += w; done += 1
        time.sleep(1.2)
    log('Wetter:', done, 'Abrufe, Gewicht ca.', round(used), 'von', budget)
    return len(todo) - done


def main(d, budget=2500):
    os.makedirs(d, exist_ok=True)
    today = dt.date.today()
    P = punkte(d)
    # zuerst das Wetter (Open-Meteo antwortet zuverlässig), dann die Labels aus dem EAWS-Archiv
    if os.environ.get('NUR_LABELS') == '1':     # Open-Meteo-Tageslimit schonen: Wetter nur in jedem 6. Lauf
        left = None
    else:
        try:
            left = wetter(d, P, today, float(budget))
        except urllib.error.HTTPError:
            left = -1
    labels(d, P, today)
    if left is None:
        try:
            left = json.load(open(os.path.join(d, 'stand.json'))).get('wetter_offen', -1)
        except Exception:
            left = -1
    json.dump({'stand': dt.datetime.utcnow().isoformat(timespec='minutes'), 'wetter_offen': left}, open(os.path.join(d, 'stand.json'), 'w'))
    log('fertig – noch offen:', left)


if __name__ == '__main__':
    main(sys.argv[1], *(sys.argv[2:3]))
