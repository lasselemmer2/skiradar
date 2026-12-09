#!/usr/bin/env python3
"""Kleine Datei für das iOS-Widget „Neuschnee“: je Skiort Neuschnee der nächsten 7 Tage (Berg) und Schneehöhe.

Rechnet aus dem fertigen Wetterpaket (wetter-berg.json.gz) – kein zusätzlicher Abruf beim Wetterdienst.
Neuschnee wie in der Karte: Niederschlag × Schneeanteil(T) × Schnee-Wasser-Verhältnis(T), je Modell als Tagessumme,
dann der Median der Modelle (sagt die Mehrheit trocken, bleibt es trocken).
Ausgabe widget.json: {"ts":…, "tage":["2026-12-01",…], "r":[{"n":"Ischgl","lat":…,"lon":…,"el":…,"d":[cm,…],"hs":cm}]}
Aufruf: widget_bauen.py <wetter-berg.json.gz> <widget.json> [altes widget.json]
Verlauf: je Ort der Neuschnee der vergangenen Tage („hist“, aus den früheren Läufen fortgeschrieben) → „p“ = Summe der letzten 6 Tage vor heute.
"""
import datetime as dt, gzip, json, os, statistics, sys, time, urllib.request
from zoneinfo import ZoneInfo

HIER = os.path.dirname(os.path.abspath(__file__))
ORTE = json.load(open(os.path.join(HIER, '..', 'daten', 'orte.json'), encoding='utf-8'))
MODELS = ['icon_seamless', 'ecmwf_ifs025', 'gfs_seamless', 'meteofrance_seamless']
TZ = ZoneInfo('Europe/Zurich')


def snow_frac(t):
    return 0 if t is None else 1 if t <= 0 else 0 if t >= 2 else 1 - t / 2


def snow_ratio(t):
    return 1 if t is None or t >= 0 else min(2, 1 + (-t) / 15)


def med(a):
    a = [x for x in a if x is not None]
    return statistics.median(a) if a else None


def tag_cm(t, pr, tp, tage):
    """Neuschnee je Tag aus Stundenwerten eines Modells (nur volle Tage)."""
    s = {d: 0.0 for d in tage}
    n = {d: 0 for d in tage}
    for k, ts in enumerate(t):
        d = dt.datetime.fromtimestamp(ts, TZ).date().isoformat()
        if d not in s or pr[k] is None:
            continue
        s[d] += pr[k] * snow_frac(tp[k]) * snow_ratio(tp[k])
        n[d] += 1
    return {d: s[d] for d in tage if n[d] >= 18}


def vergangen(tage_v):
    """Neuschnee der letzten Tage je Ort (eigener kleiner Abruf mit past_days, gleiche Rechnung wie vorne)."""
    out = {}
    fehl = 0
    for i in range(0, len(ORTE), 30):
        if fehl >= 2:          # Wetterdienst nicht erreichbar: nicht ewig warten, Verlauf kommt dann aus den früheren Läufen
            break
        ch = ORTE[i:i + 30]
        u = ('https://api.open-meteo.com/v1/forecast?latitude=' + ','.join(str(o['lat']) for o in ch) + '&longitude=' + ','.join(str(o['lon']) for o in ch)
             + '&elevation=' + ','.join(str(o['el']) for o in ch) + '&hourly=precipitation,temperature_2m&models=' + ','.join(MODELS)
             + '&past_days=%d&forecast_days=1&timeformat=unixtime&timezone=GMT' % (len(tage_v) + 1))
        js = None
        for versuch in range(2):
            try:
                js = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'MetaSnow-Widget'}), timeout=25))
                break
            except Exception as e:
                print('Verlauf-Abruf:', e)
                time.sleep(4)
        if js is None:
            fehl += 1
            continue
        for o, x in zip(ch, js if isinstance(js, list) else [js]):
            h = x.get('hourly') or {}
            t = h.get('time') or []
            per = {d: [] for d in tage_v}
            for m in MODELS:
                pr, tp = h.get('precipitation_' + m), h.get('temperature_2m_' + m)
                if not pr or not tp or all(p is None for p in pr):
                    continue
                for d, v in tag_cm(t, pr, tp, tage_v).items():
                    per[d].append(v)
            out[o['n']] = {d: round(med(per[d])) for d in tage_v if per[d]}
    return out


def main(src, ziel, alt=None):
    P = json.load(gzip.open(src))
    hist = {}
    try:
        hist = json.load(open(alt, encoding='utf-8')).get('hist', {}) if alt else {}
    except Exception:
        hist = {}
    # Antworten mit precipitation_<Modell> und temperature_2m (Berg) einsammeln, in Ortsreihenfolge
    rows = []
    sunr = {}   # Sonnenscheindauer je Ort (eigene Antwort im Paket, gleiche 30er-Blöcke)
    for u, v in P['r'].items():
        if 'sunshine_duration' in u and 'latitude=' in u:
            lst = v if isinstance(v, list) else [v]
            sunr.setdefault(round(float(u.split('latitude=')[1].split(',')[0].split('&')[0]), 3), lst)
        if 'precipitation' not in u or 'elevation=' not in u or 'temperature_2m' not in u:
            continue
        lst = v if isinstance(v, list) else [v]
        lat0 = float(u.split('latitude=')[1].split(',')[0].split('&')[0])
        rows.append((lat0, lst))
    # Orte den Antworten zuordnen (30er-Blöcke in Reihenfolge von orte.json)
    bylat = {}
    for lat0, lst in rows:
        bylat.setdefault(round(lat0, 3), lst)
    today = dt.datetime.now(TZ).date()
    tage = [(today + dt.timedelta(days=k)).isoformat() for k in range(7)]
    out = []
    for i in range(0, len(ORTE), 30):
        ch = ORTE[i:i + 30]
        lst = bylat.get(round(ch[0]['lat'], 3))
        if not lst:
            continue
        slst = sunr.get(round(ch[0]['lat'], 3)) or []
        for oi, (o, x) in enumerate(zip(ch, lst)):
            h = x.get('hourly') or {}
            t = h.get('time') or []
            # Sonnenstunden je Tag – für „Sonne & guter Schnee“ im Widget (Mehrheitsregel unten, wie App/Karte)
            sun_m = {}
            if oi < len(slst):
                hs_ = slst[oi].get('hourly') or {}
                ts_ = hs_.get('time') or []
                for m in MODELS:
                    a = hs_.get('sunshine_duration_' + m)
                    if not a or all(v is None for v in a):
                        continue
                    sm = {d: 0.0 for d in tage}
                    nn = {d: 0 for d in tage}
                    for k, tsv in enumerate(ts_):
                        d = dt.datetime.fromtimestamp(tsv, TZ).date().isoformat()
                        if d in sm and a[k] is not None:
                            sm[d] += a[k] / 3600
                            nn[d] += 1
                    for d in tage:
                        if nn[d] >= 18:
                            sun_m.setdefault(m, {})[d] = sm[d]
            days = {d: [] for d in tage}
            snow_m = {}
            for m in MODELS:
                pr, tp = h.get('precipitation_' + m), h.get('temperature_2m_' + m)
                if not pr or not tp or all(p is None for p in pr):
                    continue
                s = {d: 0.0 for d in tage}
                n = {d: 0 for d in tage}
                for k, ts in enumerate(t):
                    d = dt.datetime.fromtimestamp(ts, TZ).date().isoformat()
                    if d not in s or pr[k] is None:
                        continue
                    s[d] += pr[k] * snow_frac(tp[k]) * snow_ratio(tp[k])
                    n[d] += 1
                for d in tage:
                    if n[d] >= 18 or (d == tage[0] and n[d] > 0):
                        days[d].append(s[d])
                        snow_m.setdefault(m, {})[d] = s[d]
            # Mehrheitsentscheid: schneit es laut mind. der Hälfte der Modelle (>= 1 cm), zählen nur deren Sonnenstunden
            # (ein trockenes Modell macht den Schneetag nicht sonnig), sonst Median aller Modelle
            sh = []
            for d in tage:
                al = [sun_m[m][d] for m in sun_m if d in sun_m[m]]
                both = [m for m in sun_m if d in sun_m[m] and d in snow_m.get(m, {})]
                wet = [sun_m[m][d] for m in both if snow_m[m][d] >= 1]
                v = med(wet) if len(al) >= 3 and len(both) >= 2 and 2 * len(wet) >= len(both) and wet else med(al)
                sh.append(round(v, 1) if v is not None else None)
            hs = []
            nowi = min(range(len(t)), key=lambda k: abs(t[k] - dt.datetime.now().timestamp())) if t else None
            for m in ('icon_seamless', 'meteofrance_seamless'):
                a = h.get('snow_depth_' + m)
                if a and nowi is not None and a[nowi] is not None:
                    hs.append(a[nowi] * 100)
            d = [round(med(days[k]), 0) if days[k] else None for k in tage]
            out.append({'n': o['n'], 'lat': o['lat'], 'lon': o['lon'], 'el': o['el'], 'd': d, 'hs': round(med(hs)) if hs else None, 'sh': sh})
    # Verlauf fortschreiben: heutiger Tageswert (vergangene + kommende Stunden von heute) überschreibt den Eintrag von heute
    hist[tage[0]] = {o['n']: o['d'][0] for o in out if o['d'] and o['d'][0] is not None}
    keep = sorted(hist)[-8:]
    hist = {k: hist[k] for k in keep}
    vor = [k for k in keep if k < tage[0]][-6:]
    for o in out:
        werte = [hist[k].get(o['n']) for k in vor]
        werte = [w for w in werte if w is not None]
        o['p'] = round(sum(werte)) if werte else None
        o['pn'] = len(werte)
    # vergangene 3 Tage je Ort (für das Widget: heute in der Mitte, davor und danach je ein paar Tage)
    vt = [(today - dt.timedelta(days=k)).isoformat() for k in (3, 2, 1)]
    try:
        vg = vergangen(vt)
    except Exception as e:
        print('Verlauf übersprungen:', e)
        vg = {}
    for o in out:
        o['dp'] = [vg.get(o['n'], {}).get(d, hist.get(d, {}).get(o['n'])) for d in vt]
    js = {'ts': P['ts'], 'quelle': 'Open-Meteo.com (CC BY 4.0)', 'tage': tage, 'vt': vt, 'r': out, 'hist': hist}
    json.dump(js, open(ziel, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('Widget:', len(out), 'Orte,', os.path.getsize(ziel), 'Bytes')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
