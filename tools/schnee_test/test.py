#!/usr/bin/env python3
"""Rückblick-Test der Schneequalität (MetaSnow) gegen unabhängige Beobachtungen.

Idee: Die App schätzt die Pistenoberfläche aus dem Wetter (sq_core.js). Ob das Sinn ergibt, prüfen wir an drei vergangenen Wintern
gegen die offiziellen Lawinenlageberichte (EAWS-Archiv), die von Fachleuten mit Beobachtern im Gelände geschrieben werden:
  - „Nassschnee“-Problem (wet_snow) für eine Hangrichtung/Höhe  ↔  Modell sagt mittags dort „Firn / weich / nass / sulzig“
  - „Neuschnee“-Problem (new_snow)                               ↔  Modell sagt morgens „Pulver / Neuschnee“
  - „Triebschnee“-Problem (wind_slab)                            ↔  Modell sagt „windgepresst“ (schwach, nur als Hinweis)
Die Lageberichte beschreiben das freie Gelände, nicht präparierte Pisten – sie sind trotzdem die einzige flächendeckende,
unabhängige und archivierte Beobachtung, ob Schnee nass wird bzw. ob es nennenswert geschneit hat.

Wetter: Open-Meteo historical-forecast (stündlich, gleiche Größen wie in der App), Fallback ERA5-Archiv.
Läuft in Etappen (Cache im Zweig „schnee-test“), am Ende entsteht bericht.md + bericht.json.
Aufruf: test.py <daten> [<max. Berichtstage pro Lauf>]
"""
import datetime as dt, json, os, subprocess, sys, time, urllib.parse, urllib.request
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import lawinen_bauen as LB
LB.TIMEOUT = 30
T0 = time.time()
ZEIT = float(os.environ.get('ZEIT_MIN', '34')) * 60


def zeit_um():
    return time.time() - T0 > ZEIT

SEASONS = [('2023', '2023-12-01', '2024-04-15'), ('2024', '2024-12-01', '2025-04-15'), ('2025', '2025-12-01', '2026-04-15')]
WX = ['https://historical-forecast-api.open-meteo.com/v1/forecast?', 'https://archive-api.open-meteo.com/v1/archive?']
VARS = 'temperature_2m,precipitation,sunshine_duration,wind_gusts_10m'
WET = {'firn', 'soft', 'wet', 'slush', 'rain'}
NEW = {'pow', 'fresh', 'heavy', 'wind'}
TL = 2000   # „Waldgrenze“ in den Berichten


def log(*a):
    print('Schnee-Test:', *a, flush=True)


def get_json(url, tries=4):
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': LB.UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            time.sleep(10 * (k + 1))
    raise RuntimeError(f'{url[:90]}: {last}')


def wetter(d, o, s, a, b):
    p = os.path.join(d, 'wetter', f"{o['n'].replace('/', '-').replace(' ', '_')}_{s}.json")
    if os.path.exists(p):
        return p
    mid = round((o['bot'] + o['top']) / 2)
    q = dict(latitude=o['lat'], longitude=o['lon'], elevation=mid, start_date=a, end_date=b, hourly=VARS, timeformat='unixtime')
    for base in WX:
        try:
            js = get_json(base + urllib.parse.urlencode(q))
            h = js['hourly']
            if not h.get('time') or all(x is None for x in h['temperature_2m']):
                continue
            if all(x is None for x in h.get('sunshine_duration') or [None]):
                continue
            h.update(lat=o['lat'], lon=o['lon'], zref=mid, quelle=base.split('//')[1].split('.')[0])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            json.dump(h, open(p, 'w'))
            log('Wetter', o['n'], s, 'von', h['quelle'])
            time.sleep(4)
            return p
        except Exception as e:
            log('Wetter-Fehler', o['n'], s, e)
    return None


def berichte(d, regs, limit):
    """Lawinenprobleme je Tag und Region (aus dem EAWS-Archiv), Cache je Saison."""
    done = 0
    for s, a, b in SEASONS:
        p = os.path.join(d, 'berichte', s + '.json')
        cur = json.load(open(p)) if os.path.exists(p) else {}
        day = dt.date.fromisoformat(a)
        end = min(dt.date.fromisoformat(b), dt.date.today() - dt.timedelta(days=2))
        while day <= end and done < limit and not zeit_um():
            k = day.isoformat()
            if k not in cur:
                try:
                    r = LB.day_data(k, set(regs))
                except Exception as e:
                    log('Bericht-Fehler', k, e)
                    r = None
                if r is None:
                    cur[k] = None
                else:
                    bl, reg = r
                    cur[k] = {rid: [[p_[0], p_[1], p_[2], p_[3], p_[4]] for p_ in bl[i]['pr']] if bl[i].get('pr') is not None else [] for rid, i in reg.items()}
                done += 1
                time.sleep(.8)
                if done % 20 == 0:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    json.dump(cur, open(p, 'w'))
            day += dt.timedelta(days=1)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        json.dump(cur, open(p, 'w'))
    offen = 0
    for s, a, b in SEASONS:
        p = os.path.join(d, 'berichte', s + '.json')
        cur = json.load(open(p)) if os.path.exists(p) else {}
        day, end = dt.date.fromisoformat(a), min(dt.date.fromisoformat(b), dt.date.today() - dt.timedelta(days=2))
        while day <= end:
            offen += day.isoformat() not in cur
            day += dt.timedelta(days=1)
    return offen


def bound(v, default):
    if v is None:
        return default
    return TL if v == 'tl' else v


def applies(problems, typ, an, z, period=None):
    for t, asp, lo, hi, per in problems:
        if t != typ:
            continue
        if asp and an not in asp:
            continue
        if not (bound(lo, -1) <= z <= bound(hi, 9999)):
            continue
        return True
    return False


def score(tab):
    """tab: Zähler mit (Modell ja/nein, Bericht ja/nein) → Kennzahlen."""
    a, b, c, dd = tab[(1, 1)], tab[(1, 0)], tab[(0, 1)], tab[(0, 0)]
    n = a + b + c + dd
    if not n:
        return {}
    pod = a / (a + c) if a + c else None             # Trefferquote: Bericht ja → Modell ja
    far = b / (a + b) if a + b else None             # Fehlalarme: Modell ja, Bericht nein
    pm1 = a / (a + c) if a + c else None
    pm0 = b / (b + dd) if b + dd else None
    exp = ((a + b) * (a + c) + (c + dd) * (b + dd)) / n
    hss = (a + dd - exp) / (n - exp) if n != exp else None
    return {'n': n, 'bericht_ja': a + c, 'modell_ja': a + b, 'treffer': a, 'POD': pod, 'FAR': far,
            'P_modell_ja_wenn_bericht_ja': pm1, 'P_modell_ja_wenn_bericht_nein': pm0, 'HSS': hss}


def auswerten(d, orte):
    rows = []
    for s, a, b in SEASONS:
        pb = os.path.join(d, 'berichte', s + '.json')
        B = json.load(open(pb)) if os.path.exists(pb) else {}
        for o in orte:
            p = os.path.join(d, 'wetter', f"{o['n'].replace('/', '-').replace(' ', '_')}_{s}.json")
            if not os.path.exists(p):
                continue
            W = json.load(open(p))
            zs = [round((o['bot'] + o['top']) / 2), o['top'] - 150]
            out = subprocess.run(['node', os.path.join(HERE, 'sim.js'), p, str(W['zref']), ','.join(map(str, zs))],
                                 capture_output=True, text=True, env={**os.environ, 'TZ': 'Europe/Zurich'}, check=True).stdout
            for day, hr, z, an, k, q, fresh, wet in json.loads(out):
                rep = (B.get(day) or {}).get(o['reg'])
                rows.append((s, o['n'], day, hr, z, an, k, q, fresh, wet, rep))
    log(len(rows), 'Modellwerte')
    T = {k: Counter() for k in ('nass_mittags', 'nass_mittags_S', 'neuschnee_morgens', 'trieb_morgens')}
    mon = defaultdict(Counter)
    qmon = defaultdict(list)
    for s, n, day, hr, z, an, k, q, fresh, wet, rep in rows:
        m = day[5:7]
        mon[(m, hr)][k] += 1
        qmon[(m, hr, an)].append(q)
        if rep is None:
            continue
        if hr == 13:
            y = applies(rep, 'wet_snow', an, z)
            T['nass_mittags'][(int(k in WET), int(y))] += 1
            if an == 'S':
                T['nass_mittags_S'][(int(k in WET), int(y))] += 1
        if hr == 9:
            T['neuschnee_morgens'][(int(k in NEW), int(applies(rep, 'new_snow', an, z)))] += 1
            T['trieb_morgens'][(int(k == 'wind'), int(applies(rep, 'wind_slab', an, z)))] += 1
    res = {k: score(v) for k, v in T.items()}
    res['labels_je_monat'] = {f'{m} {hr}h': dict(c.most_common()) for (m, hr), c in sorted(mon.items())}
    res['qualitaet_je_monat'] = {f'{m} {hr}h {an}': round(sum(v) / len(v)) for (m, hr, an), v in sorted(qmon.items())}
    res['zeilen'] = len(rows)
    res['mit_bericht'] = sum(1 for r in rows if r[-1] is not None)
    json.dump(res, open(os.path.join(d, 'bericht.json'), 'w'), indent=1, ensure_ascii=False)
    f = lambda x: '–' if x is None else f'{x:.2f}'
    L = ['# Rückblick-Test Schneequalität', '', f"Stand {dt.date.today()} · {res['zeilen']} Modellwerte, davon {res['mit_bericht']} mit Lagebericht", '',
         '| Vergleich | Fälle | Bericht ja | Trefferquote | Fehlalarme | Modell ja wenn Bericht ja | … wenn Bericht nein | HSS |', '|---|---|---|---|---|---|---|---|']
    for k in ('nass_mittags', 'nass_mittags_S', 'neuschnee_morgens', 'trieb_morgens'):
        r = res[k]
        if r:
            L.append(f"| {k} | {r['n']} | {r['bericht_ja']} | {f(r['POD'])} | {f(r['FAR'])} | {f(r['P_modell_ja_wenn_bericht_ja'])} | {f(r['P_modell_ja_wenn_bericht_nein'])} | {f(r['HSS'])} |")
    L += ['', '## Häufigste Zustände je Monat', '']
    for k, v in res['labels_je_monat'].items():
        L.append(f'- {k}: ' + ', '.join(f'{a} {b}' for a, b in list(v.items())[:5]))
    open(os.path.join(d, 'bericht.md'), 'w').write('\n'.join(L) + '\n')
    log('\n'.join(L[:12]))


def main(d, limit):
    orte = json.load(open(os.path.join(HERE, 'orte.json')))
    for s, a, b in SEASONS:
        for o in orte:
            if not zeit_um():
                wetter(d, o, s, a, b)
    offen = berichte(d, sorted({o['reg'] for o in orte}), limit)
    log('Berichtstage offen:', offen)
    json.dump({'berichte_offen': offen, 'zeit': dt.datetime.utcnow().isoformat()}, open(os.path.join(d, 'stand.json'), 'w'))
    auswerten(d, orte)      # auch mit Teildaten schon auswerten


if __name__ == '__main__':
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 140)
