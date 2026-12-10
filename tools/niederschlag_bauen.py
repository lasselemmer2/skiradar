#!/usr/bin/env python3
"""Niederschlags-Animation für die Karte: Regen, Schnee und Gewitter als Fläche über die ganzen Alpen, Stunde für Stunde.

Quelle: Open-Meteo Open Data auf AWS (s3://openmeteo/data_spatial/…, CC BY 4.0). Dort liegt jedes Wettermodell als ganzes
Kartenfeld je Stunde. Gelesen wird nur der Alpenausschnitt (die .om-Dateien lassen sich stückweise lesen).

Je Modell (wie in der App) ein Satz Bilder, dazu „med“ = Empfohlen: Mehrheitsentscheid aus ICON, ECMWF, GFS und Météo-France
(gleiche Regel wie Karte und Wetter-Tab): Niederschlag nur dort, wo mindestens die Hälfte der Modelle in der Nähe (±5 km)
Niederschlag hat; Stärke = Median dieser Modelle, Schneeanteil = Mittel, Gewitter, wenn die Hälfte ein Gewitter rechnet.

Ausgabe (<ziel>/):
  meta.json            {v, t, t0, n, ch, nx, ny, lon0, lat1, d, m:{key:{n, runs}}, med:[…]}
  <key>/<k>.png        6 Stunden untereinander (je nx × ny Pixel, Zeile 0 = Norden), RGB:
                       R = Stärke: 0 = trocken, sonst round(40·√(mm/h)) (1…255)
                       G = Schneeanteil 0…250 (trocken: aus der Temperatur), 255 = keine Daten
                       B = Bit 7: Gewitter · Bit 0–6: Anteil der Modelle mit Niederschlag in % (Einzelmodell: 100)
"""
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial import cKDTree

import fsspec
import omfiles

S3 = 'openmeteo/data_spatial/'
HTTP = 'https://openmeteo.s3.amazonaws.com/'

# Zielraster: wie das Schneefeld (4,5–17,5° O, 43,5–48,5° N), 0,025° ≈ 2–2,8 km
LON0, LON1, LAT0, LAT1, D = 4.5, 17.5, 43.5, 48.5, 0.025
NX, NY = round((LON1 - LON0) / D), round((LAT1 - LAT0) / D)
GLON = LON0 + D / 2 + np.arange(NX) * D
GLAT = LAT1 - D / 2 - np.arange(NY) * D          # Zeile 0 = Norden
STUNDEN = int(os.environ.get('NS_STUNDEN', 120))                                    # 5 Tage
VOR = 2                                           # Stunden vor jetzt
CH = 6                                            # Stunden je Bilddatei

# App-Modell → Open-Meteo-Gebiete, feinstes zuerst (Lücken füllt das nächste)
MODELLE = {
    'icon_seamless': ['dwd_icon_d2_native', 'dwd_icon_eu_native'],
    'ecmwf_ifs025': ['ecmwf_ifs025'],
    'gfs_seamless': ['ncep_gfs013'],
    'meteofrance_seamless': ['meteofrance_arome_france0025', 'meteofrance_arpege_europe'],
    'ukmo_seamless': ['ukmo_global_deterministic_10km'],
    'ecmwf_aifs025_single': ['ecmwf_aifs025_single'],
    'italia_meteo_arpae_icon_2i': ['italia_meteo_arpae_icon_2i'],
    'geosphere_claef_austria': ['geosphere_claef_austria'],
    'icon_d2': ['dwd_icon_d2_native'],
    'meteofrance_arome_france_hd': ['meteofrance_arome_france0025'],
}
MED = ['icon_seamless', 'ecmwf_ifs025', 'gfs_seamless', 'meteofrance_seamless']

_FS = {}


def fs():
    """eigene S3-Verbindung je Prozess (gelesen wird in vielen Prozessen gleichzeitig)"""
    pid = os.getpid()
    if pid not in _FS:
        _FS[pid] = fsspec.filesystem('s3', anon=True, skip_instance_cache=True)
    return _FS[pid]


def curl_json(url):
    return json.loads(subprocess.check_output(['curl', '-sf', '--retry', '3', url]))


def ls(prefix):
    out = subprocess.check_output(['curl', '-sf', '--retry', '3', HTTP + '?list-type=2&delimiter=/&prefix=' + prefix]).decode()
    return re.findall(r'<Prefix>([^<]+)</Prefix>', out)


def iso(s):
    return dt.datetime.strptime(s[:16], '%Y-%m-%dT%H:%M').replace(tzinfo=dt.timezone.utc)


# ---------- Gitter je Gebiet: Index-Tabellen vom Zielraster in das Modellraster ----------
class Gitter:
    def __init__(self, dom, wkt, shape):
        self.dom = dom
        self.native = 'ICON Native' in wkt
        if self.native:
            lok = '/tmp/' + dom + '_coordinates.om'
            if not os.path.exists(lok):
                subprocess.check_call(['curl', '-sf', '--retry', '3', '-o', lok, HTTP + 'data/' + dom + '/static/coordinates.om'])
            r = omfiles.OmFileReader(lok)
            lat = np.ravel(r.get_child_by_name('lat')[...]).astype(np.float64)
            lon = np.ravel(r.get_child_by_name('lon')[...]).astype(np.float64)
            sel = np.where((lat > LAT0 - .5) & (lat < LAT1 + .5) & (lon > LON0 - .5) & (lon < LON1 + .5))[0]
            gx, gy = np.meshgrid(GLON, GLAT)
            cl = math.cos(math.radians(46))
            tr = cKDTree(np.c_[lon[sel] * cl, lat[sel]])
            dd, ii = tr.query(np.c_[gx.ravel() * cl, gy.ravel()])
            idx = sel[ii]
            self.i0, self.i1 = int(idx.min()), int(idx.max()) + 1
            self.idx = (idx - self.i0).reshape(NY, NX)
            self.ok = (dd < .06).reshape(NY, NX)
            return
        m = re.search(r'BBOX\[([-\d.]+),([-\d.]+),([-\d.]+),([-\d.]+)\]', wkt)
        la0, lo0, la1, lo1 = map(float, m.groups())
        ny, nx = shape
        dla, dlo = (la1 - la0) / (ny - 1), (lo1 - lo0) / (nx - 1)
        gy = (GLAT - la0) / dla
        gx = (GLON - lo0) / dlo
        self.y0 = max(0, int(math.floor(gy.min())) - 1)
        self.y1 = min(ny, int(math.ceil(gy.max())) + 2)
        self.x0 = max(0, int(math.floor(gx.min())) - 1)
        self.x1 = min(nx, int(math.ceil(gx.max())) + 2)
        yy, xx = np.meshgrid(gy - self.y0, gx - self.x0, indexing='ij')
        self.coords = np.array([yy, xx])
        self.ok = (yy >= 0) & (xx >= 0) & (yy <= self.y1 - self.y0 - 1) & (xx <= self.x1 - self.x0 - 1)

    def lies(self, var):
        """liest eine Größe und gibt sie auf dem Zielraster zurück (NaN = keine Daten)"""
        if self.native:
            a = np.asarray(var[0, self.i0:self.i1], dtype=np.float32)
            out = a[self.idx]
        else:
            a = np.asarray(var[self.y0:self.y1, self.x0:self.x1], dtype=np.float32)
            # NaN-sicher bilinear: Gewichte mitschleppen
            m = np.isfinite(a)
            v = ndimage.map_coordinates(np.where(m, a, 0), self.coords, order=1, mode='nearest')
            w = ndimage.map_coordinates(m.astype(np.float32), self.coords, order=1, mode='nearest')
            out = np.where(w > .5, v / np.maximum(w, 1e-6), np.nan)
        out = out.astype(np.float32)
        out[~self.ok] = np.nan
        return out


GITTER = {}


def gitter(dom, wkt, shape):
    if dom not in GITTER:
        GITTER[dom] = Gitter(dom, wkt, shape)
    return GITTER[dom]


# ---------- Läufe finden: je Stunde der neueste fertige Lauf, der sie enthält ----------
def laeufe(dom, jetzt):
    out = []
    for tag in range(0, 3):
        d = (jetzt - dt.timedelta(days=tag)).strftime('%Y/%m/%d/')
        for p in ls(S3.replace('openmeteo/', '') + dom + '/' + d):
            try:
                m = curl_json(HTTP + p + 'meta.json')
            except Exception:
                continue
            if not m.get('completed'):
                continue
            out.append((iso(m['reference_time']), p, m))
        if len(out) >= 3:
            break
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def plan(dom, t0, jetzt):
    """→ {Stunde (Index): (Lauf-Pfad, gültige Zeit, Länge des Intervalls in h)}, Lauf-Zeit"""
    L = laeufe(dom, jetzt)
    if not L:
        return {}, None, None
    plan = {}
    for ref, p, m in L:
        vt = [iso(x) for x in m['valid_times']]
        for k, t in enumerate(vt):
            if k == 0:
                continue                       # Startzeitpunkt hat keinen Niederschlag des Intervalls davor
            step = round((t - vt[k - 1]).total_seconds() / 3600)
            for h in range(step):              # Intervall gleichmäßig auf die Stunden verteilen
                tt = t - dt.timedelta(hours=h)
                i = round((tt - t0).total_seconds() / 3600)
                if 0 <= i < STUNDEN + VOR and i not in plan:
                    plan[i] = (p, t, step)
    return plan, L[0][0], L[0][2]


def lies_datei(dom, p, t, wkt):
    """liest Niederschlag, Schneeanteil und Gewitter-Hinweis einer Datei → (mm, Schneeanteil 0..1, Gewitter bool)"""
    pfad = 'openmeteo/' + p + t.strftime('%Y-%m-%dT%H%M') + '.om'
    for versuch in range(3):
        try:
            r = omfiles.OmFileReader.from_fsspec(fs(), pfad)
            pv = r.get_child_by_name('precipitation')
            g = gitter(dom, wkt, pv.shape)
            pr = g.lies(pv)
            sn = None
            try:
                sn = g.lies(r.get_child_by_name('snowfall_water_equivalent'))
            except Exception:
                try:
                    sn = pr - g.lies(r.get_child_by_name('rain'))
                except Exception:
                    sn = None
            th = None
            try:
                wc = g.lies(r.get_child_by_name('weather_code'))
                th = wc >= 95
            except Exception:
                try:
                    cp = g.lies(r.get_child_by_name('cape'))
                    th = (cp >= 800) & (pr >= 1)
                except Exception:
                    th = None
            # Schneeanteil: wo es niederschlägt, aus dem Modell; sonst aus der Temperatur (wie die Karte: ≤ 0 °C Schnee, ≥ 2 °C Regen) –
            # damit kann die App auch das Radar richtig als Regen oder Schnee färben
            try:
                t2 = g.lies(r.get_child_by_name('temperature_2m'))
                ph = np.clip(1 - t2 / 2, 0, 1)
            except Exception:
                ph = np.full(pr.shape, np.nan, np.float32)
            if sn is None:
                fr = ph.astype(np.float32)
            else:
                fr = np.where(pr > .05, np.clip(sn / np.maximum(pr, 1e-6), 0, 1), ph).astype(np.float32)
            if th is None:
                th = np.zeros(pr.shape, bool)
            return pr, fr, th
        except Exception as e:
            err = e
            time.sleep(2 + versuch * 3)
    print('::warning::' + pfad + ': ' + str(err)[:200], flush=True)
    return None


def main():
    ziel = sys.argv[1] if len(sys.argv) > 1 else 'niederschlag'
    os.makedirs(ziel, exist_ok=True)
    jetzt = dt.datetime.now(dt.timezone.utc)
    t0 = jetzt.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=VOR)
    N = STUNDEN + VOR
    doms = sorted({d for v in MODELLE.values() for d in v})

    # 1) Pläne je Gebiet
    plaene, runs = {}, {}
    for dom in doms:
        try:
            pl, ref, lm = plan(dom, t0, jetzt)
        except Exception as e:
            print('::warning::' + dom + ': ' + str(e)[:200], flush=True)
            pl, ref, lm = {}, None, None
        if pl:
            lj = curl_json(HTTP + S3.replace('openmeteo/', '') + dom + '/latest.json')
            plaene[dom] = (pl, lj['crs_wkt'])
            runs[dom] = ref.strftime('%Y-%m-%dT%HZ')
        print(dom, 'Lauf', runs.get(dom), 'Stunden', len(pl), flush=True)

    # 2) Gitter vorab (einmal je Gebiet, nicht parallel)
    for dom, (pl, wkt) in plaene.items():
        p, t, _ = next(iter(pl.values()))
        r = omfiles.OmFileReader.from_fsspec(fs(), 'openmeteo/' + p + t.strftime('%Y-%m-%dT%H%M') + '.om')
        gitter(dom, wkt, r.get_child_by_name('precipitation').shape)

    # 3) alle Dateien parallel lesen
    jobs = {}
    for dom, (pl, wkt) in plaene.items():
        for i, (p, t, step) in pl.items():
            jobs.setdefault((dom, p, t), (wkt, []))[1].append((i, step))
    print(len(jobs), 'Dateien', flush=True)
    F = {dom: [None] * N for dom in plaene}
    t1 = time.time()
    # viele Prozesse (nicht Threads: die Leseroutine gibt den Python-Lock kaum frei); höchstens 18 Minuten, danach mit dem Vorhandenen weiter
    import multiprocessing as mp
    ex = cf.ProcessPoolExecutor(int(os.environ.get('NS_PROZESSE', 24)), mp_context=mp.get_context('fork'))
    fut = {ex.submit(lies_datei, dom, p, t, wkt): (dom, lst) for (dom, p, t), (wkt, lst) in jobs.items()}
    try:
        for k, f in enumerate(cf.as_completed(fut, timeout=18 * 60)):
            dom, lst = fut[f]
            try:
                r = f.result()
            except Exception as e:
                print('::warning::' + dom + ': ' + str(e)[:200], flush=True)
                r = None
            if r is None:
                continue
            pr, fr, th = r
            for i, step in lst:
                F[dom][i] = (pr / step, fr, th)
            if k % 100 == 0:
                print(k, 'gelesen', round(time.time() - t1), 's', flush=True)
    except cf.TimeoutError:
        print('::warning::Zeit um – rechne mit den bisher gelesenen Dateien weiter', flush=True)
    ex.shutdown(wait=False, cancel_futures=True)
    print('gelesen in', round(time.time() - t1), 's', flush=True)

    # 4) Modelle zusammensetzen (feinstes Gebiet zuerst, Lücken aus dem nächsten)
    leer = (np.full((NY, NX), np.nan, np.float32),) * 2 + (np.zeros((NY, NX), bool),)
    MF = {}
    for key, ds in MODELLE.items():
        fr_ = []
        for i in range(N):
            pr = np.full((NY, NX), np.nan, np.float32)
            sf = np.full((NY, NX), np.nan, np.float32)
            th = np.zeros((NY, NX), bool)
            for dom in ds:
                x = F.get(dom, [None] * N)[i]
                if x is None:
                    continue
                m = np.isnan(pr) & np.isfinite(x[0])
                pr[m] = x[0][m]
                sf[m] = x[1][m]
                th[m] = x[2][m]
            fr_.append((pr, sf, th))
        MF[key] = fr_

    # 5) Empfohlen = Mehrheitsentscheid
    fp = np.ones((5, 5), bool)
    med = []
    for i in range(N):
        P = np.stack([MF[k][i][0] for k in MED])
        Sn = np.stack([MF[k][i][1] for k in MED])
        Th = np.stack([MF[k][i][2] for k in MED])
        av = np.isfinite(P)
        wet = np.stack([ndimage.maximum_filter(np.nan_to_num(p, nan=0), footprint=fp) >= .2 for p in P]) & av
        thn = np.stack([ndimage.maximum_filter(t.astype(np.uint8), footprint=fp) > 0 for t in Th]) & av
        na = av.sum(0)
        nw = wet.sum(0)
        frac = np.where(na > 0, nw / np.maximum(na, 1), 0)
        ok = (na > 0) & (frac >= .5)
        Pw = np.where(wet, np.nan_to_num(P, nan=0), np.nan)
        with np.errstate(all='ignore'):
            inten = np.nanmedian(Pw, axis=0)
            snow = np.where(ok, np.nanmean(np.where(wet, Sn, np.nan), axis=0), np.nanmean(Sn, axis=0))
        inten = np.where(ok, np.maximum(np.nan_to_num(inten, nan=0), .1), 0)
        pr = np.where(na > 0, inten, np.nan).astype(np.float32)
        thunder = ok & (thn.sum(0) * 2 >= np.maximum(na, 1))
        med.append((pr, snow.astype(np.float32), thunder, frac))
    MF['med'] = med

    # 6) Bilder schreiben
    meta = {'v': 1, 't': int(time.time()), 't0': int(t0.timestamp()), 'n': N, 'ch': CH, 'nx': NX, 'ny': NY,
            'lon0': LON0, 'lat1': LAT1, 'd': D, 'med': MED, 'm': {}, 'runs': runs,
            'src': 'Open-Meteo Open Data (CC BY 4.0): DWD, ECMWF, NOAA, Météo-France, Met Office, ItaliaMeteo, GeoSphere Austria'}
    for key, fr_ in MF.items():
        last = -1
        os.makedirs(os.path.join(ziel, key), exist_ok=True)
        files = []
        for c in range(0, N, CH):
            img = np.zeros((NY * CH, NX, 3), np.uint8)
            any_ = False
            for h in range(CH):
                i = c + h
                rows = slice(h * NY, (h + 1) * NY)
                if i >= N:
                    img[rows, :, 1] = 255
                    continue
                x = fr_[i]
                pr, sf, th = x[0], x[1], x[2]
                nod = ~np.isfinite(pr)
                if nod.all():
                    img[rows, :, 1] = 255
                    continue
                any_ = True
                last = max(last, i)
                p = np.nan_to_num(pr, nan=0)
                R = np.where(p >= .1, np.clip(np.round(40 * np.sqrt(p)), 1, 255), 0)
                G = np.where(nod, 255, np.round(np.clip(np.nan_to_num(sf, nan=0), 0, 1) * 250))
                ag = (np.round(x[3] * 100) if len(x) > 3 else np.where(p >= .1, 100, 0))
                B = np.clip(ag, 0, 100) + np.where(th & (p >= .1), 128, 0)
                img[rows, :, 0] = R
                img[rows, :, 1] = G
                img[rows, :, 2] = np.where(nod, 0, B)
            if any_:
                Image.fromarray(img, 'RGB').save(os.path.join(ziel, key, '%d.png' % (c // CH)), optimize=True)
                files.append(c // CH)
        if last >= 0:
            meta['m'][key] = {'n': last + 1, 'f': files, 'runs': {d: runs.get(d) for d in MODELLE.get(key, MED) if runs.get(d)}}
        print(key, 'bis Stunde', last, 'Dateien', len(files), flush=True)
    if 'med' not in meta['m'] or meta['m']['med']['n'] < min(48, N - 4):
        # zu wenig Modelle erreichbar: nichts ablegen, die alten Bilder bleiben (kein Fehler)
        print('::warning::zu wenig Modelldaten – alte Niederschlag-Karte bleibt', flush=True)
        import shutil
        shutil.rmtree(ziel, ignore_errors=True)
        return
    json.dump(meta, open(os.path.join(ziel, 'meta.json'), 'w'), separators=(',', ':'))


if __name__ == '__main__':
    main()
