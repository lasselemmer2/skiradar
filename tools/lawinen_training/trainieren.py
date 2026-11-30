#!/usr/bin/env python3
"""Trainiert das Lawinen-Modell: Wetter (archivierte Vorhersagen) → offizielle Stufe (oben/unten) je Mikroregion.

Prüfung ehrlich: jeder Winter wird einmal weggelassen, das Modell lernt mit den anderen und rät den weggelassenen.
Ergebnis im Datenordner: modell.pkl (für den Betrieb), bericht.json (Trefferquoten).
Aufruf: trainieren.py <daten>
"""
import csv, datetime as dt, json, os, pickle, sys, time
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import merkmale as M


def log(*a):
    print('Training:', *a, flush=True)


def dienst(rid):
    p = rid.split('-')
    if p[0] in ('CH', 'FR', 'SI') or p[0].startswith('SI'):
        return p[0][:2]
    if p[0] == 'IT' and len(p) > 2 and p[1] == '32':
        return 'IT-32-' + p[2]
    return '-'.join(p[:2])


def season_of(ds):
    y, m = int(ds[:4]), int(ds[5:7])
    return str(y if m >= 10 else y - 1)


def lade(d):
    P = json.load(open(os.path.join(d, 'punkte.json')))
    feats = {}
    wd = os.path.join(d, 'wetter')
    for fn in os.listdir(wd):
        key, s = fn[:-4].rsplit('_', 1)
        rows = list(csv.DictReader(open(os.path.join(wd, fn))))
        if not rows:
            continue
        F = M.reihe([{**r, 'date': r['date']} for r in rows])
        feats[(key, s)] = {r['date']: f for r, f in zip(rows, F)}
    dienste = sorted({dienst(r) for r in P['regionen']})
    X, Yh, Yl, S, D = [], [], [], [], []
    for fn in sorted(os.listdir(os.path.join(d, 'labels'))):
        for ds, rid, hi, lo in csv.reader(open(os.path.join(d, 'labels', fn))):
            R = P['regionen'].get(rid)
            if not R:
                continue
            s = season_of(ds)
            f = feats.get((R['p'], s), {}).get(ds)
            if f is None:
                continue
            oh = [1.0 if dienst(rid) == x else 0.0 for x in dienste]
            X.append(f + [R['lat'], R['lon']] + oh)
            Yh.append(int(hi)); Yl.append(int(lo)); S.append(s); D.append(dienst(rid))
    log(len(X), 'Beispiele,', len(feats), 'Wetterreihen,', len(dienste), 'Warndienste')
    return np.array(X, dtype=np.float32), np.array(Yh), np.array(Yl), np.array(S), np.array(D), dienste


def modell():
    return HistGradientBoostingClassifier(max_iter=500, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=80,
                                          l2_regularization=1.0, early_stopping=True, validation_fraction=0.1, random_state=1)


def main(d):
    t0 = time.time()
    X, Yh, Yl, S, D, dienste = lade(d)
    ok = (Yh >= 1) & (Yh <= 5)
    X, Yh, Yl, S, D = X[ok], Yh[ok], np.where((Yl >= 1) & (Yl <= 5), Yl, Yh)[ok], S[ok], D[ok]
    bericht = {'beispiele': int(len(X)), 'winter': {}, 'stand': dt.datetime.utcnow().isoformat(timespec='minutes'), 'merkmale': M.NAMEN + ['lat', 'lon'] + dienste}
    allp, ally = [], []
    for s in sorted(set(S)):
        tr, te = S != s, S == s
        if te.sum() < 500 or tr.sum() < 5000:
            continue
        m = modell().fit(X[tr], Yh[tr])
        p = m.predict(X[te])
        acc = float((p == Yh[te]).mean()); w1 = float((abs(p - Yh[te]) <= 1).mean())
        # Vergleich: immer die häufigste Stufe dieses Winters im Training
        base = float((Yh[te] == np.bincount(Yh[tr]).argmax()).mean())
        bericht['winter'][s] = {'n': int(te.sum()), 'treffer': round(acc, 3), 'hoechstens_1_daneben': round(w1, 3), 'immer_haeufigste': round(base, 3),
                                'zu_tief': round(float((p < Yh[te]).mean()), 3), 'zu_hoch': round(float((p > Yh[te]).mean()), 3)}
        allp.append(p); ally.append(Yh[te])
        log('Winter', s, bericht['winter'][s])
    if allp:
        p, y = np.concatenate(allp), np.concatenate(ally)
        bericht['gesamt'] = {'treffer': round(float((p == y).mean()), 3), 'hoechstens_1_daneben': round(float((abs(p - y) <= 1).mean()), 3),
                             'je_stufe': {int(k): round(float((p[y == k] == k).mean()), 3) for k in sorted(set(y))},
                             'je_dienst': {}}
        log('Gesamt', bericht['gesamt'])
    mh = modell().fit(X, Yh)
    ml = modell().fit(X, Yl)
    pickle.dump({'oben': mh, 'unten': ml, 'dienste': dienste, 'namen': bericht['merkmale'], 'stand': bericht['stand']},
                open(os.path.join(d, 'modell.pkl'), 'wb'))
    json.dump(bericht, open(os.path.join(d, 'bericht.json'), 'w'), indent=1, ensure_ascii=False)
    log('fertig in', round(time.time() - t0), 's')


if __name__ == '__main__':
    main(sys.argv[1])
