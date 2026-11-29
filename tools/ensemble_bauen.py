#!/usr/bin/env python3
"""Schnee-Wahrscheinlichkeiten für alle Skiorte aus Ensemble-Vorhersagen (Open-Meteo Ensemble API).

Ein Ensemble rechnet dasselbe Wettermodell 20–50 Mal mit leicht veränderten Startwerten. Wie viele dieser
Läufe z. B. mindestens 15 cm Neuschnee an einem Tag bringen, ist die Wahrscheinlichkeit dafür.
Hier werden die Läufe mehrerer Ensembles (DWD ICON, ECMWF, NOAA GFS, UK Met Office, Kanada GEM)
zusammengelegt – über 150 Läufe pro Tag und Ort.

Ergebnis: <ziel>/ensemble.json
  {"v":1,"ts":<Unix-Sekunden>,"d":["YYYY-MM-DD", …],"m":{"<Modell>":<Läufe>},
   "r":{"<Skiort>":[[p10,p50,p90,P5,P15,P30,P30in3Tagen,Läufe], … je Tag]}}
  p10/p50/p90 = Neuschnee (cm) an diesem Tag, den 10 % / die Hälfte / 90 % der Läufe nicht überschreiten
  P5/P15/P30  = Anteil der Läufe (in %) mit mindestens 5 / 15 / 30 cm an diesem Tag
  P30in3Tagen = Anteil der Läufe mit mindestens 30 cm in den drei Tagen ab diesem Tag
Höhe: Bergstation des Skiorts (wie in der Karte „Berg“).
Kosten: ca. 25 Abrufe à 30 Orte, gewichtet grob 1500–2500 Open-Meteo-Abrufe pro Lauf.
"""
import json, os, sys, time
from wetter_bauen import ORTE, hole, Limit, js_num

MODELLE = ['icon_seamless_eps', 'ecmwf_ifs025', 'gfs025', 'ukmo_global_ensemble_20km', 'gem_global']
BASE = 'https://ensemble-api.open-meteo.com/v1/ensemble?'
MIN_LAEUFE = 15


def url(ch, m):
    return (BASE + 'latitude=' + ','.join(js_num(p['lat']) for p in ch) + '&longitude=' + ','.join(js_num(p['lon']) for p in ch)
            + '&elevation=' + ','.join(js_num(p['el']) for p in ch)
            + '&daily=snowfall_sum&models=' + m + '&forecast_days=15&timezone=Europe%2FBerlin')


def quant(a, q):
    if not a:
        return None
    i = (len(a) - 1) * q
    lo = int(i)
    hi = min(lo + 1, len(a) - 1)
    return a[lo] + (a[hi] - a[lo]) * (i - lo)


def main():
    ziel = sys.argv[1] if len(sys.argv) > 1 else 'paket'
    os.makedirs(ziel, exist_ok=True)
    frist = time.time() + 35 * 60
    chunks = [ORTE[i:i + 30] for i in range(0, len(ORTE), 30)]
    laeufe = {}            # Ort → Datum → Liste der Tageswerte aller Läufe
    tage = set()
    anzahl = {}
    for m in MODELLE:
        for ch in chunks:
            try:
                d = hole(url(ch, m), frist)
            except Limit as e:
                print('::warning::' + str(e), flush=True)
                break
            lst = d if isinstance(d, list) else [d]
            for p, x in zip(ch, lst):
                dy = x.get('daily') or {}
                zeit = dy.get('time') or []
                keys = [k for k in dy if k.startswith('snowfall_sum')]
                anzahl[m] = max(anzahl.get(m, 0), len(keys))
                o = laeufe.setdefault(p['n'], {})
                for i, t in enumerate(zeit):
                    for k in keys:
                        v = dy[k][i] if i < len(dy[k]) else None
                        if v is not None:
                            o.setdefault(t, []).append(max(0.0, float(v)))
                            tage.add(t)
            time.sleep(2)
        print('%s: %d Läufe' % (m, anzahl.get(m, 0)), flush=True)
    if not tage:
        sys.exit('keine Ensemble-Daten')
    tage = sorted(tage)
    r = {}
    for n, o in laeufe.items():
        zeilen = []
        for j, t in enumerate(tage):
            a = sorted(o.get(t, []))
            if len(a) < MIN_LAEUFE:
                zeilen.append(None)
                continue
            # 3-Tages-Summe: nur Läufe gleicher Position vergleichbar → über Quantile annähern ist zu grob,
            # daher je Lauf-Index summieren, solange alle drei Tage gleich viele Werte haben
            P3 = None
            if j + 2 < len(tage):
                t3 = [o.get(tage[j + k], []) for k in range(3)]
                if len(t3[0]) == len(t3[1]) == len(t3[2]) and len(t3[0]) >= MIN_LAEUFE:
                    s3 = [t3[0][i] + t3[1][i] + t3[2][i] for i in range(len(t3[0]))]
                    P3 = round(100 * sum(1 for v in s3 if v >= 30) / len(s3))
            zeilen.append([round(quant(a, .1), 1), round(quant(a, .5), 1), round(quant(a, .9), 1),
                           round(100 * sum(1 for v in a if v >= 5) / len(a)), round(100 * sum(1 for v in a if v >= 15) / len(a)),
                           round(100 * sum(1 for v in a if v >= 30) / len(a)), P3, len(a)])
        r[n] = zeilen
    out = {'v': 1, 'ts': int(time.time()), 'd': tage, 'm': anzahl, 'r': r}
    pfad = os.path.join(ziel, 'ensemble.json')
    json.dump(out, open(pfad, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('%s: %d Orte, %d Tage, %.0f kB' % (pfad, len(r), len(tage), os.path.getsize(pfad) / 1e3), flush=True)


if __name__ == '__main__':
    main()
