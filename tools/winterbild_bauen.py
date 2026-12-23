#!/usr/bin/env python3
"""Winterbild der Alpen, 10 m: wolkenarme Sentinel-2-Szenen (Ende Jan.–März) → Webkacheln (WebP).
Bild aus L1C (AWS `sentinel-s2-l1c`): L2A hat eine Gelände-Korrektur mit dunklen Rändern um jeden Schatten. Wolkenmaske = SCL aus L2A.
Aufruf: winterbild_bauen.py <z10-x> <z10-y> <Zielordner> [--gdal <bin-Ordner>] | winterbild_bauen.py uebersicht <Zielordner>
Job „Winterbild bauen“ (winterbild.yml im öffentlichen Repo, nur von Hand) → Zweig `winterbild-daten`; Blöcke = tools/winterbild_bloecke.txt.
Ein Block = eine z10-Kachel (4096 px in z14-Auflösung). Beste Szene zuerst, nur Wolken/Lücken aus den nächsten, weich überblendet.
Belichtung fest (nicht je Szene), damit Nachbarblöcke zusammenpassen: Schnee nicht ausgebrannt, Schatten angehoben."""
import json, math, os, re, subprocess, sys, tempfile, concurrent.futures as cf
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, binary_dilation, label
Image.MAX_IMAGE_PIXELS = None
R = 20037508.342789244
def run(a, **k): return subprocess.run(a, check=True, capture_output=True, **k)
def ll(x, y, z):
    n = 2 ** z; return x / n * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
DUNST = ("_20260304_",)   # diesige Tage: wolkenlos gemeldet, aber braun und flau

def search(bb):
    """Szenen Jan. 20–März 25 der letzten Winter, wolkenarm; je Kachelgebiet nach Wolken + fehlender Fläche − Schneefläche sortiert (lieber verschneit als ganz wolkenlos)"""
    out = []
    for y in (2026, 2025, 2024):
        q = {"collections": ["sentinel-2-l2a"], "bbox": bb, "datetime": f"{y}-01-20T00:00:00Z/{y}-03-25T00:00:00Z", "query": {"eo:cloud_cover": {"lt": 45}}, "limit": 100}
        r = run(["curl", "-sf", "-m", "60", "--retry", "4", "--retry-all-errors", "-H", "Content-Type: application/json", "-d", json.dumps(q), "https://earth-search.aws.element84.com/v1/search"]).stdout
        for f in json.loads(r)["features"]:
            p = f["properties"]
            if any(d in f["id"] for d in DUNST): continue
            out.append((p["eo:cloud_cover"] + .5 * p.get("s2:nodata_pixel_percentage", 0) + (0 if y == 2026 else 1.5) + max(0, 36 - p.get("view:sun_elevation", 30)) * 1.5 - .3 * p.get("s2:snow_ice_percentage", 0), p.get("grid:code") or f["id"].split("_")[1], f["id"], f["assets"]["red"]["href"].rsplit("/", 1)[0], p.get("earthsearch:boa_offset_applied")))
    return sorted(out)
def warp(src, te, n, res, tmp, gd):
    d = os.path.join(tmp, "w%d.tif" % abs(hash((src, n))))
    e = dict(os.environ, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="5", GDAL_HTTP_RETRY_DELAY="2", GDAL_HTTP_TIMEOUT="60", GDAL_HTTP_CONNECTTIMEOUT="15", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.jp2", GDAL_HTTP_MULTIRANGE="YES")
    run([gd + "gdalwarp", "-q", "-overwrite", "-t_srs", "EPSG:3857", "-te", *map(str, te), "-ts", str(n), str(n), "-r", res, "-ot", "Float32", "-wm", "300", "/vsicurl/" + src, d], env=e, timeout=240)
    a = np.asarray(Image.open(d)).astype("f4"); os.remove(d); return a
def band(l1, k, te, n, tmp, gd):
    for v in (0, 1):
        try: return warp(f"{l1 % v}/{k}.jp2", te, n, "cubicspline", tmp, gd)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired): pass
def tone(s):
    """Reflexion → Bild: feste Belichtung, Schatten anheben, Blaustich im Schatten dämpfen"""
    s = np.clip((s - np.array([.02, .033, .056], "f4")) / np.array([1.03, 1.0, .97], "f4") / 1.2, 0, None); l = (s @ np.array([.3, .59, .11], "f4"))[..., None]
    t = np.clip(l, 1e-3, 1.3) ** .54 * .95; b = np.clip(s / np.maximum(l, 1e-3) * t, 0, 1); g = b.mean(-1, keepdims=True)
    return np.clip(g + (b - g) * .55, 0, 1)
def soft(cloud, none, n):
    bad = binary_dilation(cloud, iterations=6) | none
    ok = gaussian_filter((~binary_dilation(bad, iterations=22)).astype("f4"), 8); ok[binary_dilation(bad, iterations=3)] = 0   # weicher Übergang ~1 km, Bildrand ganz weg
    return np.asarray(Image.fromarray(ok).resize((n, n), Image.BILINEAR)).copy()
def block(x, y, out, gd=""):
    n = 4096; m = 2 * R / 2 ** 10; te = [x * m - R, R - (y + 1) * m, (x + 1) * m - R, R - y * m]
    w, no = ll(x, y, 10); e, s = ll(x + 1, y + 1, 10); cand = search([w, s, e, no]); img = np.zeros((n, n, 3), "f4"); wt = np.zeros((n, n), "f4"); used = []; cnt = {}; first = None
    with tempfile.TemporaryDirectory() as tmp:
        for sc, grid, i, base, off in cand:
            if (wt < .9).mean() < .004 or len(used) >= 14: break      # winzige Restlücken füllt der Notnagel unten
            if cnt.get(grid, 0) >= 7: continue
            try: scl = warp(base + "/SCL.tif", te, 1024, "near", tmp, gd)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired): continue
            q = np.isin(scl, (8, 9, 10)); lb, _ = label(q); sz = np.bincount(lb.ravel()); cloud = q & (sz[lb] > 150)   # kleine „Wolken“ sind fast immer Schnee/Fels
            none = scl == 0; need = soft(cloud, none, n) * np.clip(1 - wt, 0, 1)
            if need.mean() < .004: continue
            m_ = re.match(r"S2._(\d+)([A-Z])([A-Z]+)_(\d{4})(\d\d)(\d\d)_(\d+)", i)
            l1 = "https://sentinel-s2-l1c.s3.amazonaws.com/tiles/%s/%s/%s/%s/%d/%d/%%d" % (*m_.group(1, 2, 3, 4), int(m_.group(5)), int(m_.group(6)))
            with cf.ThreadPoolExecutor(3) as ex: b = list(ex.map(lambda k: band(l1, k, te, n, tmp, gd), ("B04", "B03", "B02")))
            if any(v is None for v in b): continue
            a = np.stack(b, -1); nod = (a < 1).any(-1).reshape(1024, 4, 1024, 4).any((1, 3)); a = (a - 1000) / 1e4      # 0 = keine Daten, sonst 1000 Versatz (ab Verarbeitung 04.00)
            if (nod & ~none).any(): none = none | nod; need = soft(cloud, none, n) * np.clip(1 - wt, 0, 1)      # am Streifenrand enden die Farbkanäle versetzt → bunter Rand
            if first is None: first = [np.zeros((n, n, 3), "f4"), np.zeros((n, n), "f4")]
            edge = np.asarray(Image.fromarray(binary_dilation(none, iterations=4)).resize((n, n), Image.NEAREST))
            hole = (first[1] == 0) & (a > -.1).all(-1) & ~edge; first[0][hole] = a[hole]; first[1][hole] = 1      # Notnagel für Löcher: beste Szene ohne Wolkenmaske
            img += a * need[..., None]; wt += need; used.append(i); cnt[grid] = cnt.get(grid, 0) + 1
    if wt.max() == 0: return used, 0
    gap = np.clip(1 - wt / .5, 0, 1) * first[1]; img += first[0] * gap[..., None]; wt += gap
    im = tone(img / np.maximum(wt, 1e-3)[..., None]); al = (np.clip(wt / .05, 0, 1) * 255).astype("u1")
    A = Image.fromarray(np.dstack([(im * 255 + .5).astype("u1"), al]), "RGBA"); size = 0
    for z in (13, 12, 11, 10):                       # 512-px-Kacheln: z13 = volle Auflösung
        k = 2 ** (z - 10); B = A if z == 13 else A.resize((512 * k, 512 * k), Image.LANCZOS)
        for i in range(k):
            for j in range(k):
                t = B.crop((i * 512, j * 512, i * 512 + 512, j * 512 + 512))
                if t.getextrema()[3][1] == 0: continue
                p = f"{out}/{z}/{x * k + i}"; os.makedirs(p, exist_ok=True); f = f"{p}/{y * k + j}.webp"
                (t.convert("RGB") if t.getextrema()[3][0] == 255 else t).save(f, quality=66, method=6); size += os.path.getsize(f)
    return used, size
def overview(out):
    """z9–z6 aus den z10-Kacheln + index.json (welche z10-Blöcke es gibt)"""
    b = [f"{x}/{f[:-5]}" for x in os.listdir(f"{out}/10") for f in os.listdir(f"{out}/10/{x}")]
    # Rand in der Übersicht weich ausblenden (sonst Treppe aus Kacheln vor dem Satellitenbild): 0 am Rand, voll nach gut einem halben Block
    q = [tuple(map(int, i.split("/"))) for i in b]; X0 = min(i[0] for i in q) // 2 * 2 - 2; Y0 = min(i[1] for i in q) // 2 * 2 - 2; C = 32
    M = np.zeros(((max(i[1] for i in q) - Y0 + 4) * C, (max(i[0] for i in q) - X0 + 4) * C), "f4")
    for x, y in q: M[(y - Y0) * C:(y - Y0 + 1) * C, (x - X0) * C:(x - X0 + 1) * C] = 1
    M = np.clip(gaussian_filter(M, C * .3) * 2 - 1.05, 0, .9) / .9
    for z in (9, 8, 7, 6):
        P = {}
        for x in os.listdir(f"{out}/{z + 1}"):
            for f in os.listdir(f"{out}/{z + 1}/{x}"): P.setdefault((int(x) // 2, int(f[:-5]) // 2), []).append((int(x), int(f[:-5])))
        for (x, y), l in P.items():
            t = Image.new("RGBA", (1024, 1024))
            for u, v in l: t.paste(Image.open(f"{out}/{z + 1}/{u}/{v}.webp").convert("RGBA"), ((u % 2) * 512, (v % 2) * 512))
            t = t.resize((512, 512), Image.LANCZOS)
            if z == 9:                               # die gröberen Stufen erben die Maske
                i, j = (x * 2 - X0) * C, (y * 2 - Y0) * C; a = np.asarray(t).copy(); m = Image.fromarray(M[j:j + 2 * C, i:i + 2 * C]).resize((512, 512), Image.BILINEAR)
                a[..., 3] = (a[..., 3] * np.asarray(m)).astype("u1"); t = Image.fromarray(a, "RGBA")
            os.makedirs(f"{out}/{z}/{x}", exist_ok=True); t.save(f"{out}/{z}/{x}/{y}.webp", quality=72, method=6)
    json.dump({"b": sorted(b)}, open(f"{out}/index.json", "w")); print(len(b), "Blöcke")
if __name__ == "__main__":
    gd = sys.argv[sys.argv.index("--gdal") + 1].rstrip("/") + "/" if "--gdal" in sys.argv else ""
    if sys.argv[1] == "uebersicht": overview(sys.argv[2]); sys.exit()
    for k in (1, 2, 3):
        try: u, s = block(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], gd); break
        except Exception as e:
            print("Versuch", k, sys.argv[1:3], repr(e)[:300], (getattr(e, "stderr", b"") or b"")[-300:], flush=True)
            if k == 3: sys.exit(1)
    print(json.dumps({"x": sys.argv[1], "y": sys.argv[2], "szenen": u, "MB": round(s / 1e6, 2)}), flush=True)
