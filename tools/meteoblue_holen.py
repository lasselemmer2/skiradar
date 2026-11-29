#!/usr/bin/env python3
"""Meteoblue-Vorhersage für das Skigebiet mit dem meisten erwarteten Neuschnee (Dump-Radar); weitere Orte per Knopf (worker/).

Meteoblue Free Weather API: 10 Mio. Credits für ein Jahr, nicht-kommerziell.
Ein Abruf „basic-1h“ (7 Tage stündlich) kostet rund 8000 Credits → 3 Abrufe pro Tag ≈ 8,8 Mio. pro Jahr.
Deshalb: höchstens 3 Orte pro Tag, und eine Datei, die jünger als 20 Stunden ist, wird nicht neu geholt.

Aufruf:  METEOBLUE_KEY=… python3 tools/meteoblue_holen.py <paketordner> [<alte meteoblue.json>]
Liest:   <paketordner>/wetter-berg.json.gz (gerade gebautes Open-Meteo-Paket) und daten/orte.json
Schreibt:<paketordner>/meteoblue.json
  {"ts": Unixzeit, "q": "meteoblue", "r": {"<Skiort>": {"lat","lon","asl","t":[unix…],"precipitation":[…],"temperature":[…],"snowfraction":[…],"windspeed":[…]}}}
"""
import calendar, gzip, json, os, sys, time, urllib.parse, urllib.request

HIER = os.path.dirname(os.path.abspath(__file__))
ORTE = json.load(open(os.path.join(HIER, '..', 'daten', 'orte.json'), encoding='utf-8'))
ANZAHL = 1   # 1 automatisch (Top-Ort im Dump-Radar) + 2 pro Tag per Knopf über den Cloudflare-Dienst ≈ 3 Abrufe/Tag
FRISCH_H = 20


def schnee_72h(paket):
    """Erwartete Neuschnee-Summe (mm Niederschlag bei ≤ 0,5 °C) der nächsten 72 h je Skiort, Mittel der Modelle."""
    jetzt = time.time()
    score = {}
    for u, antw in paket['r'].items():
        if '&elevation=' not in u or 'precipitation' not in u or 'cloud_cover_925' in u:
            continue
        liste = antw if isinstance(antw, list) else [antw]
        q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
        lats = [float(x) for x in q['latitude'][0].split(',')]
        lons = [float(x) for x in q['longitude'][0].split(',')]
        for k, d in enumerate(liste):
            if k >= len(lats):
                break
            ort = next((o for o in ORTE if abs(o['lat'] - lats[k]) < 1e-6 and abs(o['lon'] - lons[k]) < 1e-6), None)
            H = d.get('hourly') or {}
            t = H.get('time') or []
            if not ort or not t:
                continue
            idx = [i for i, x in enumerate(t) if jetzt <= x <= jetzt + 72 * 3600]
            summen = []
            for key in H:
                if not key.startswith('precipitation'):
                    continue
                tk = key.replace('precipitation', 'temperature_2m')
                P, T = H[key], H.get(tk) or []
                s = sum((P[i] or 0) for i in idx if i < len(P) and P[i] is not None and i < len(T) and T[i] is not None and T[i] <= .5)
                summen.append(s)
            if summen:
                score[ort['n']] = sum(summen) / len(summen)
    return score


def hole(ort, key):
    u = 'https://my.meteoblue.com/packages/basic-1h?' + urllib.parse.urlencode({
        'lat': ort['lat'], 'lon': ort['lon'], 'asl': ort['el'], 'tz': 'GMT', 'format': 'json',
        'windspeed': 'kmh', 'temperature': 'C', 'precipitationamount': 'mm', 'apikey': key})
    with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'MetaSnow (github.com/lasselemmer2/skiradar)'}), timeout=60) as r:
        d = json.loads(r.read())
    h = d['data_1h']
    ts = [calendar.timegm(time.strptime(x, '%Y-%m-%d %H:%M')) for x in h['time']]
    return {'lat': ort['lat'], 'lon': ort['lon'], 'asl': ort['el'], 't': ts,
            'precipitation': h.get('precipitation'), 'temperature': h.get('temperature'),
            'snowfraction': h.get('snowfraction'), 'windspeed': h.get('windspeed')}


def main(ordner, alt=None):
    ziel = os.path.join(ordner, 'meteoblue.json')
    if alt and os.path.exists(alt):
        try:
            a = json.load(open(alt, encoding='utf-8'))
            if time.time() - a.get('ts', 0) < FRISCH_H * 3600 and a.get('r'):
                json.dump(a, open(ziel, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
                print('Meteoblue-Datei ist frisch (', round((time.time() - a['ts']) / 3600, 1), 'h) – kein neuer Abruf')
                return 0
        except Exception as e:  # noqa: BLE001
            print('alte Datei unlesbar:', e)
    key = os.environ.get('METEOBLUE_KEY', '').strip()
    if not key:
        print('Kein METEOBLUE_KEY – übersprungen')
        if alt and os.path.exists(alt):
            json.dump(json.load(open(alt, encoding='utf-8')), open(ziel, 'w', encoding='utf-8'), separators=(',', ':'))
        return 0
    paket = json.load(gzip.open(os.path.join(ordner, 'wetter-berg.json.gz')))
    score = schnee_72h(paket)
    top = sorted(score, key=lambda n: -score[n])[:ANZAHL]
    print('Top-Orte:', [(n, round(score[n], 1)) for n in top])
    r = {}
    for n in top:
        ort = next(o for o in ORTE if o['n'] == n)
        try:
            r[n] = hole(ort, key)
            print('Meteoblue', n, 'ok')
        except Exception as e:  # noqa: BLE001
            print('Meteoblue', n, 'FEHLER', repr(e)[:200])
    if not r:
        print('Kein Meteoblue-Abruf erfolgreich')
        return 0
    json.dump({'ts': int(time.time()), 'q': 'meteoblue', 'r': r}, open(ziel, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('geschrieben', ziel, os.path.getsize(ziel), 'Bytes')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'paket', sys.argv[2] if len(sys.argv) > 2 else None))
