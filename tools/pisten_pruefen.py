#!/usr/bin/env python3
"""Prüft die Pistendatei, bevor (und nachdem) sie veröffentlicht wird. Endet mit Fehler, wenn etwas nicht stimmt –
dann bleibt der letzte gute Stand online und GitHub meldet den fehlgeschlagenen Job per Mail.

  pisten_pruefen.py NEU.json.gz [--alt VORHER.json.gz] [--roh ORDNER] [--nur-vergleich]
  pisten_pruefen.py --online [--gleich LOKAL.json.gz]     lädt die Datei genau dort, wo die App sie holt

1. Datei:         lässt sich lesen, Aufbau so, wie ihn die App erwartet
2. Mindestwerte:  km je Art (Pisten, Loipen, Lifte …) – feste Untergrenzen, damit auch schleichender Schwund auffällt
3. Kontrollorte:  bekannte Skigebiete und einzelne lange Pisten müssen da sein
4. Letzter Stand: weder insgesamt noch in einzelnen Skigebieten darf plötzlich viel fehlen
5. Rohdaten:      jede Piste und jeder Lift aus OpenSkiData (= OpenStreetMap) muss auch in der Datei angekommen sein
Anlass: 16.–21.12.2026 fehlte ein Viertel der Pisten (ganz Kitzbühel, Alta Badia …), ohne dass es jemand gemerkt hat.
"""
import gzip, json, math, os, subprocess, sys, time

URL = 'https://github.com/lasselemmer2/skiradar/releases/latest/download/alpen-pisten.json.gz'
UA = 'SkiRadar-Datenbau (GitHub Action, woechentlich)'
R_KM = 4                       # Umkreis je Skigebiet
# Untergrenzen ≈ 90 % des geprüften Stands vom 21.12.2026
MIN_KM = {'downhill': 19300, 'nordic': 14800, 'lift': 7200, 'skitour': 4300, 'hike': 3300, 'sled': 1550}
MIN_WEGE, MIN_BEREICHE, MIN_HUETTEN, MIN_GEBIETE = 69000, 750, 4000, 1300
# Name, Länge, Breite, mindestens km Piste und km Lift im Umkreis (≈ 85 % vom 21.12.2026)
ORTE = [
    ('Davos/Klosters', 9.824, 46.851, 59, 21), ('Kitzbühel', 12.384, 47.379, 49, 13), ('St. Anton', 10.226, 47.129, 99, 23), ('Les Deux Alpes', 6.171, 45.009, 85, 27),
    ('Alta Badia', 11.892, 46.565, 75, 25), ('Zermatt', 7.724, 45.961, 49, 23), ('Ischgl', 10.325, 46.974, 119, 39), ('Sölden', 10.977, 46.954, 76, 23),
    ('Flachau', 13.349, 47.337, 47, 24), ('Val Thorens', 6.577, 45.284, 129, 34), ('Verbier', 7.29, 46.121, 50, 17), ('Garmisch', 11.076, 47.456, 32, 18),
    ('Livigno', 10.123, 46.528, 67, 22), ('Kronplatz', 11.952, 46.74, 58, 24), ('Saalbach', 12.646, 47.407, 59, 14), ('Kranjska Gora', 13.738, 46.471, 19, 8),
    ('Engelberg', 8.396, 46.791, 38, 20), ('Chamonix', 6.866, 45.95, 37, 13), ('Obertauern', 13.557, 47.254, 76, 15)]
# Lange Pisten, die beim Ausfall im Dezember fehlten: Name, Länge, Breite, mindestens km
PISTEN = [('Schifer - Serneus', 9.83, 46.87, 4.0), ('Kreuzweg - Gauder - Schifer', 9.83, 46.86, 4.2), ('Schwarzseealp - Klosters', 9.87, 46.85, 2.2)]
ROH_MIN = .97                  # so viel der Rohdaten-km muss in der Datei stehen (je Art)


def m(a, b):
    return math.hypot((a[0] - b[0]) * 111320 * math.cos(math.radians(a[1])), (a[1] - b[1]) * 110540)


def curl(args, zeit=120):
    p = subprocess.run(['curl', '-sSL', '--max-time', str(zeit), '-A', UA] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise RuntimeError(p.stderr.decode('utf-8', 'replace').strip()[:200])
    return p.stdout


class Datei:
    def __init__(self, roh):
        self.roh = roh
        txt = gzip.decompress(roh)
        self.kopf = txt[:400].decode('utf-8', 'replace')
        self.d = json.loads(txt)
        self.wege, seen = [], set()               # (Art, Tags, Punkte)
        for v in self.d['blocks'].values():
            for w in json.loads(v):
                if w[0] in seen:
                    continue
                seen.add(w[0])
                x = y = 0; c = []
                for i in range(0, len(w[2]), 2):
                    x += w[2][i]; y += w[2][i + 1]
                    c.append((x / 1e5, y / 1e5))
                self.wege.append((w[1].get('piste:type') or 'lift', w[1], c))
        self.km, self.G = {}, {}
        for t, _, c in self.wege:
            for a, b in zip(c, c[1:]):
                L = m(a, b) / 1000
                self.km[t] = self.km.get(t, 0) + L
                if t not in ('downhill', 'lift', 'nordic'):
                    continue
                n = max(1, int(L / .4))
                for k in range(n):
                    z = self.G.setdefault((int((a[0] + (b[0] - a[0]) * (k + .5) / n) * 100), int((a[1] + (b[1] - a[1]) * (k + .5) / n) * 100)), {})
                    z[t] = z.get(t, 0) + L / n

    def nahe(self, lo, la):
        s, dx, dy = {}, int(R_KM / .74) + 1, int(R_KM / 1.1) + 1
        for i in range(int(lo * 100) - dx, int(lo * 100) + dx + 1):
            for j in range(int(la * 100) - dy, int(la * 100) + dy + 1):
                z = self.G.get((i, j))
                if z and math.hypot((i + .5 - lo * 100) * .76, (j + .5 - la * 100) * 1.11) <= R_KM:
                    for t, v in z.items():
                        s[t] = s.get(t, 0) + v
        return s


class Bericht:
    def __init__(self):
        self.fehler, self.zeilen = [], []

    def sag(self, ok, txt):
        z = ('✅ ' if ok else '❌ ' if ok is False else '⚠️ ') + txt
        print(z, flush=True); self.zeilen.append(z)
        if ok is False:
            self.fehler.append(txt)

    def ende(self, titel):
        f = os.environ.get('GITHUB_STEP_SUMMARY')
        if f:
            open(f, 'a', encoding='utf-8').write('### ' + titel + '\n' + '\n'.join('- ' + z for z in self.zeilen) + '\n\n')
        if self.fehler:
            print('::error title=Pistendaten nicht in Ordnung::' + ' | '.join(self.fehler)[:900])
            sys.exit(1)


def form(b, D):
    d = D.d
    ok = D.kopf.startswith('{"v":') and '"date":"' in D.kopf and 1e6 < len(D.roh) < 6e7 and len(d['blocks']) >= MIN_BEREICHE
    b.sag(ok, 'Datei lesbar: Stand %s, %.1f MB, %d Bereiche' % (d.get('date'), len(D.roh) / 1e6, len(d['blocks'])))
    h, g, e = len(d.get('huts') or []), len(d.get('areas') or []), len(d.get('elev') or {})
    b.sag(h >= MIN_HUETTEN and g >= MIN_GEBIETE, f'{h} Hütten, {g} Skigebiets-Namen, Höhen für {e} Orte')
    if e < 100:
        b.sag(None, 'Höhen der Skiorte fehlen (Höhendienst nicht erreichbar?)')


def mindest(b, D):
    zu = [f'{t}: {D.km.get(t, 0):.0f} statt mindestens {v} km' for t, v in MIN_KM.items() if D.km.get(t, 0) < v]
    if len(D.wege) < MIN_WEGE:
        zu.append(f'nur {len(D.wege)} Wege')
    b.sag(not zu, 'Mindestwerte: ' + (', '.join(zu) if zu else f"{D.km['downhill']:.0f} km Pisten, {D.km['nordic']:.0f} km Loipen, {D.km['lift']:.0f} km Lifte"))


def kontrolle(b, D):
    zu = []
    for n, lo, la, p, l in ORTE:
        s = D.nahe(lo, la)
        if s.get('downhill', 0) < p or s.get('lift', 0) < l:
            zu.append(f"{n} ({s.get('downhill', 0):.0f} km Pisten, {s.get('lift', 0):.0f} km Lifte)")
    b.sag(True if not zu else None if len(zu) < 3 else False, f'Kontrollorte: {len(ORTE) - len(zu)} von {len(ORTE)} vollständig' + (', unvollständig: ' + ', '.join(zu) if zu else ''))
    weg = []
    for n, lo, la, km in PISTEN:
        L = sum(m(a, c) for t, tg, cs in D.wege if t == 'downhill' and n in (tg.get('name') or '') and abs(cs[0][0] - lo) < .1 and abs(cs[0][1] - la) < .1 for a, c in zip(cs, cs[1:])) / 1000
        if L < km:
            weg.append(f'{n} ({L:.1f} km)')
    # Eine einzelne Piste kann in OSM umbenannt werden – erst wenn mehrere fehlen, ist es ein Fehler
    b.sag(True if not weg else None if len(weg) == 1 else False, 'Lange Kontrollpisten: ' + ('alle da' if not weg else 'fehlen: ' + ', '.join(weg)))


def vergleich(b, D, A):
    zu = [f'{t}: {v:.0f} → {D.km.get(t, 0):.0f} km' for t, v in A.km.items() if v > 300 and D.km.get(t, 0) < .95 * v]
    b.sag(not zu, 'Gegenüber dem letzten Stand (%s): ' % A.d.get('date') + (', '.join(zu) if zu else f"Pisten {A.km['downhill']:.0f} → {D.km['downhill']:.0f} km, Wege {len(A.wege)} → {len(D.wege)}"))
    ha, hn = len(A.d.get('huts') or []), len(D.d.get('huts') or [])
    b.sag(hn >= .85 * ha, f'Hütten: {ha} → {hn}')
    n, weg = 0, []
    for name, lo, la, _, k in A.d.get('areas') or []:
        t = 'downhill' if k == 'a' else 'nordic'
        a = A.nahe(lo, la).get(t, 0)
        if a < 5:
            continue
        n += 1
        c = D.nahe(lo, la).get(t, 0)
        if c < .7 * a:
            weg.append((c / a, f'{name} {a:.0f} → {c:.0f} km'))
    weg.sort()
    txt = f'Skigebiete einzeln: {n - len(weg)} von {n} unverändert groß' + (', stark geschrumpft: ' + ', '.join(x for _, x in weg[:12]) if weg else '')
    b.sag(True if not weg else False if len(weg) > max(5, .01 * n) else None, txt)


def rohdaten(b, D, ordner):
    """Gegenprobe mit den Rohdaten (OpenSkiData): Jede Piste und jeder Lift, der dort steht, muss in unserer Datei sein.
    Liest bewusst anders als pisten_bauen.py (JSON-Leser über die ganze Datei statt Zeile für Zeile), damit ein Lesefehler auffällt."""
    ids = {}
    for v in D.d['blocks'].values():
        for w in json.loads(v):
            ids[w[0]] = 1
    dec, ges, da, n, fehlt = json.JSONDecoder(), {}, {}, 0, []
    for f in ('runs.geojson', 'lifts.geojson'):
        p = os.path.join(ordner, f)
        if not os.path.exists(p):
            b.sag(False, f'Rohdaten: {f} fehlt')
            return
        for o in objekte(p, dec):
            g, t = o.get('geometry') or {}, o.get('properties') or {}
            if g.get('type') != 'LineString':
                continue
            c = g['coordinates']
            if not (43 <= c[0][1] < 49 and 5 <= c[0][0] < 17) or t.get('status') not in (None, 'operating'):
                continue
            u = [x for x in ('downhill', 'nordic', 'skitour', 'sled', 'hike') if x in (t.get('uses') or [])] if f[0] == 'r' else ['lift']
            w = [int(s['id'][4:]) for s in t.get('sources') or [] if str(s.get('id', '')).startswith('way/')]
            if not u or not w:
                continue
            n += 1
            L = sum(m(x, y) for x, y in zip(c, c[1:])) / 1000
            ges[u[0]] = ges.get(u[0], 0) + L
            if any(x in ids for x in w):
                da[u[0]] = da.get(u[0], 0) + L
            else:
                fehlt.append((L, f"{t.get('name') or u[0]} {L:.1f} km"))
    if n < 60000:
        b.sag(False, f'Rohdaten: nur {n} Pisten/Lifte in den Alpen gefunden – Quelle unvollständig oder anderes Format')
        return
    fehlt.sort(reverse=True)
    q = {k: da.get(k, 0) / v for k, v in ges.items() if v > 300}
    b.sag(min(q.values()) >= ROH_MIN, f'Rohdaten: {n} Pisten/Lifte der Quelle, davon übernommen ' + ', '.join(f'{k} {100 * v:.1f} %' for k, v in q.items())
          + ('; längste fehlende: ' + ', '.join(x for _, x in fehlt[:5]) if fehlt else ''))


def objekte(pfad, dec):
    """Alle Feature-Objekte einer GeoJSON-Datei, egal wie sie umgebrochen ist (Stück für Stück, ohne sie ganz zu laden)."""
    buf, start = '', True
    with open(pfad, encoding='utf-8') as f:
        while True:
            teil = f.read(1 << 22)
            buf += teil
            i = 0
            if start:                                 # Kopf {"type":"FeatureCollection","features":[ überspringen
                k = buf.find('"features"')
                i = buf.index('[', k) + 1 if 0 <= k < 2000 and 'FeatureCollection' in buf[:2000] else 0
                start = False
            while True:
                while i < len(buf) and buf[i] in ' \r\n\t,\x1e':
                    i += 1
                if i >= len(buf) or buf[i] != '{':
                    break
                try:
                    o, i = dec.raw_decode(buf, i)
                except ValueError:
                    break
                yield o
            buf = buf[i:]
            if not teil:
                return


def main(a):
    b = Bericht()
    wert = lambda k: a[a.index(k) + 1] if k in a else None
    if '--online' in a:
        soll = open(wert('--gleich'), 'rb').read() if '--gleich' in a else None
        roh = None
        for i in range(10 if soll else 3):             # nach dem Hochladen liefert GitHub kurz noch die alte Datei
            try:
                roh = curl(['-f', URL], 180)
                if soll is None or roh == soll:
                    break
            except Exception as e:
                print('  Laden:', e, flush=True)
            time.sleep(20)
        if roh is None:
            b.sag(False, 'Datei unter der App-Adresse nicht ladbar')
            return b.ende('Online-Datei')
        if soll is not None:
            b.sag(roh == soll, 'Online liegt genau die geprüfte Datei')
        try:
            D = Datei(roh)
        except Exception as e:
            b.sag(False, f'Online-Datei nicht lesbar: {e}')
            return b.ende('Online-Datei')
        form(b, D); mindest(b, D); kontrolle(b, D)
        return b.ende('Online-Datei (so, wie die App sie lädt)')
    try:
        D = Datei(open(a[0], 'rb').read())
    except Exception as e:
        b.sag(False, f'Datei nicht lesbar: {e}')
        return b.ende('Neue Pistendatei')
    form(b, D)
    if '--nur-vergleich' not in a:
        mindest(b, D); kontrolle(b, D)
    if '--alt' in a:
        try:
            A = Datei(open(wert('--alt'), 'rb').read())
        except Exception as e:
            A = None; b.sag(None, f'Letzter Stand nicht lesbar, Vergleich ausgelassen: {e}')
        if A:
            vergleich(b, D, A)
    if '--roh' in a:
        rohdaten(b, D, wert('--roh'))
    b.ende('Neue Pistendatei')


if __name__ == '__main__':
    main(sys.argv[1:])
