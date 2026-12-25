#!/usr/bin/env python3
"""Echte, gegrabene Schneeprofile der laufenden Saison – eine kleine Datei für MetaSnow.

Quelle: Profil-Datenbank der Lawinenwarndienste (https://avalanche.report, Eingabe über „profea“), CC BY 4.0.
Übernommen werden nur Profile ab 1.10.2026, die über die neue Eingabe kamen (<application>profea-app</application>); aus LAWIS übernommene (id endet auf -L<Nummer>)
und solche aus anderen Programmen (Lizenz unklar) bleiben weg. Namen der Beobachter und Kommentare werden NICHT übernommen.

Aufruf: python3 tools/schneeprofile_bauen.py <ausgabeordner> [bisherige profile.json]
Ergebnis: <ausgabeordner>/profile.json
  {"ts": Unixzeit, "von": "JJJJ-MM-TT", "p": [{i: id, e: letzte Änderung, t: Unixzeit, ll: [lon, lat], z: Höhe, as: Exposition, sl: Hangneigung°, n: Ort, r: Region, hs: Schneehöhe cm,
   st: Stabilität vp|p|f|g|null, w: [Himmel, Luft °C, Wind, Windrichtung], L: [[Tiefe oben cm, Dicke cm, Korn 1, Korn 2, Größe mm, Größe max, Handhärte 1–6, Feuchte]] von oben nach unten,
   T: [[Tiefe cm, °C]], S: [[Test, Ergebnis, Tiefe cm|null]]}]}
Fällt die Quelle aus, bleibt der bisherige Stand (Rückgabe 0, keine neue Datei) – wie bei den anderen Daten-Jobs.
"""
import json, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, date

API = 'https://avalanche.report/profiles-app/api/profiles'
UA = {'User-Agent': 'schneeprofil-abruf/1.0'}   # bewusst neutral, ohne Namen oder Repo
REG = 'AT-02,AT-03,AT-04,AT-05,AT-06,AT-07,AT-08,DE-BY,IT-32-BZ,IT-32-TN,IT-21,IT-23,IT-25,IT-34,IT-36,CH,SI,FR'
VERSION = 1
KORN = {'PP', 'DF', 'RG', 'FC', 'DH', 'SH', 'MF', 'IF', 'MM', 'FCxr', 'MFcr', 'PPgp', 'RGwp', 'RGxf', 'FCso', 'FCsf', 'DHcp', 'DHch', 'DHla', 'MFcl', 'MFpc', 'MFsl', 'PPrm', 'IFil', 'IFrc', 'IFbi', 'IFsc', 'DFdc', 'DFbk'}
HH = {'F': 1, '4F': 2, '1F': 3, 'P': 4, 'K': 5, 'I': 6}
ST = {'very-poor': 'vp', 'poor': 'p', 'fair': 'f', 'good': 'g'}
UNSINN = re.compile(r'\b(asdf|test\w*|schneetest|qwer|dummy|probe(profil)?)\b', re.I)


def hol(u, n=3):
    for i in range(n):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=40) as r:
                return r.read()
        except Exception as e:
            if i == n - 1: raise
            time.sleep(2 + 4 * i)


def saison():
    h = datetime.now(timezone.utc).date()
    return max(date(2026, 10, 1), date(h.year if h.month >= 10 else h.year - 1, 10, 1))


def ohne_ns(b):
    b = re.sub(rb'\sxmlns(:\w+)?="[^"]*"', b'', b); b = re.sub(rb'(</?)\w+:', rb'\1', b); return ET.fromstring(re.sub(rb'\s\w+:(\w+=)', rb' \1', b))


def zahl(x, lo=None, hi=None):
    try: v = float(str(x).replace(',', '.').strip())
    except (TypeError, ValueError): return None
    return None if v != v or (lo is not None and v < lo) or (hi is not None and v > hi) else (int(v) if v == int(v) else round(v, 1))


def haerte(t):
    w = [HH[x] for x in re.split(r'[-+/ ]+', (t or '').strip()) if x in HH]
    return round(sum(w) / len(w), 1) if w else None


def lies(b, m):
    """Ein CAAML-Profil → kompakter Eintrag oder None (unbrauchbar / nicht frei)."""
    x = ohne_ns(b); T = lambda e, p: (e.findtext(p) or '').strip() or None
    if T(x, 'application') != 'profea-app': return None
    mes = x.find('.//SnowProfileMeasurements')
    if mes is None: return None
    L = []
    for l in mes.findall('stratProfile/Layer'):
        a, d = zahl(T(l, 'depthTop'), 0, 1500), zahl(T(l, 'thickness'), 0, 1000)
        g1, g2 = T(l, 'grainFormPrimary'), T(l, 'grainFormSecondary')
        if a is None or d is None: continue
        L.append([a, d, g1 if g1 in KORN else None, g2 if g2 in KORN and g2 != g1 else None, zahl(T(l, 'grainSize/Components/avg'), 0, 60), zahl(T(l, 'grainSize/Components/avgMax'), 0, 90), haerte(T(l, 'hardness')), T(l, 'wetness')])
    L.sort(key=lambda l: l[0])
    # Plausibel: Schichten lückenlos (±3 cm) von oben; sonst Profil weglassen
    if len(L) < 2 or any(abs(L[i][0] + L[i][1] - L[i + 1][0]) > 3 for i in range(len(L) - 1)): return None
    Tm = []
    for o in mes.findall('tempProfile/Obs'):
        d, t = zahl(T(o, 'depth'), 0, 1500), zahl(T(o, 'snowTemp'), -45, 0.5)
        if d is not None and t is not None: Tm.append([d, min(0, t)])
    S = []
    for k, n in (('ExtColumnTest', 'ECT'), ('ComprTest', 'CT'), ('RBlockTest', 'RB'), ('PropSawTest', 'PST'), ('ShearFrameTest', 'SF')):
        for e in mes.findall('stbTests/' + k):
            for f in e.findall('failedOn'):
                r = f.find('Results'); sc = r is not None and (T(r, 'testScore') or T(r, 'fractureChar'))
                if n == 'RB' and sc and T(r, 'releaseType'): sc += ' ' + T(r, 'releaseType')
                if sc: S.append([n, str(sc)[:12], zahl(T(f, 'Layer/depthTop'), 0, 1500)])
            nf = e.find('noFailure')
            if nf is not None: S.append([n, 'ECTX' if n == 'ECT' else 'RB7' if n == 'RB' else 'CTN' if n == 'CT' else 'X', None])
    w = mes.find('weatherCond'); W = [None] * 4
    if w is not None: W = [T(w, 'skyCond'), zahl(T(w, 'airTempPres'), -45, 30), T(w, 'windSpd'), T(w, 'windDir/AspectPosition/position')]
    tief = L[-1][0] + L[-1][1]
    try: t = int(datetime.fromisoformat(m['dateTime'].replace('Z', '+00:00')).timestamp())
    except Exception: return None
    if t > time.time() + 86400: return None
    return {'t': t, 'll': [round(float(m['longitude']), 5), round(float(m['latitude']), 5)], 'z': zahl(m.get('elevation'), 200, 4810), 'as': m.get('aspect') or None, 'sl': zahl(m.get('slopeAngleDeg'), 0, 75),
            'n': (m.get('location') or '')[:60], 'r': m.get('regionId') or '', 'hs': zahl(m.get('snowHeight'), 1, 1500) or tief, 'st': ST.get(m.get('stability')), 'w': W, 'L': L, 'T': Tm, 'S': S}


def main():
    out = sys.argv[1]; alt = {}; os.makedirs(out, exist_ok=True); von = saison()
    if len(sys.argv) > 2 and os.path.exists(sys.argv[2]):
        try:
            d = json.load(open(sys.argv[2])); alt = {p['i']: p for p in d['p']} if d.get('v') == VERSION and d.get('von') == str(von) else {}; aus = d.get('aus', {}) if alt else {}
        except Exception as e: print('alter Stand unlesbar:', e); aus = {}
    else: aus = {}
    try:
        q = urllib.parse.urlencode({'format': 'json', 'regions': REG, 'dateFrom': str(von), 'dateTo': str(date.today())})
        L = json.loads(hol(API + '/export?' + q)); L = L if isinstance(L, list) else L.get('profiles', [])
    except Exception as e:
        print('::warning::Profil-Liste nicht erreichbar, bisheriger Stand bleibt:', e); return
    if len(L) < 0.7 * len(alt): print(f'::warning::Nur {len(L)} Profile in der Liste (bisher {len(alt)}) – bisheriger Stand bleibt'); return
    L = [m for m in L if not re.search(r'-L\d+$', m['id']) and not UNSINN.search(m.get('location') or '') and m.get('latitude') and m.get('longitude')
         and 5 < float(m['longitude']) < 17.5 and 43 < float(m['latitude']) < 48.7]
    ein = lambda m: str(m.get('lastEdit') or m.get('dateTime'))
    neu, P = [], []
    for m in L:
        a = alt.get(m['id'])
        if a and a['e'] == ein(m): P.append(a)
        elif aus.get(m['id']) == ein(m): pass
        else: neu.append(m)
    weg = {k: v for k, v in aus.items() if any(m['id'] == k for m in L)}; fehl = 0
    def eins(m):
        try: b = hol(API + '/' + urllib.parse.quote(m['id'])); time.sleep(.15)
        except Exception as e: return m, None, str(e)
        try: return m, lies(b, m), None
        except Exception as e: return m, None, None
    ende = time.time() + 8 * 60
    with ThreadPoolExecutor(3) as ex:
        for i in range(0, len(neu), 30):
            if time.time() > ende: print('Zeit um, Rest beim nächsten Lauf'); break
            for m, p, f in ex.map(eins, neu[i:i + 30]):
                if p: P.append({'i': m['id'], 'e': ein(m), **p})
                elif f: fehl += 1
                else: weg[m['id']] = ein(m)
    P.sort(key=lambda p: -p['t'])
    if not P and alt: print('::warning::keine Profile lesbar, bisheriger Stand bleibt'); return
    json.dump({'v': VERSION, 'ts': int(time.time()), 'von': str(von), 'aus': weg, 'p': P}, open(os.path.join(out, 'profile.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    print(len(L), 'in der Liste,', len(neu), 'neu geholt,', len(P), 'übernommen,', len(weg), 'nicht verwendbar/nicht frei,', fehl, 'nicht erreichbar')


if __name__ == '__main__': main()
