# MetaSnow – Steilheits-Kacheln (Hangneigung) zentral rechnen und zwischenspeichern.
# Quelle: Mapterhorn (offene Geländekacheln, Terrarium/WebP, 512 px): Schweiz swissALTI3D, Österreich BEV, Italien, Frankreich,
# Deutschland … hochaufgelöst; sonst Copernicus GLO-30. Jede Kachel wird genau einmal gerechnet und dann für alle ausgeliefert.
import io, os, math, threading, urllib.request, urllib.error, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from functools import lru_cache
import numpy as np
from PIL import Image
from pmtiles.reader import Reader

DATA = os.environ.get('NEIG_DIR', '/data/neig/v2')   # v2: Palettenbilder
BASE = 'https://download.mapterhorn.com/'
UA = 'MetaSnow-Neig/1.0 (+https://metasnow.dach-auktionen.de)'
# Klassen wie CalTopo/onX, fein im Lawinenbereich: ab Grad → RGBA
CLS = [(27, (255, 230, 0, 150)), (30, (255, 190, 0, 165)), (32, (255, 128, 0, 175)), (35, (235, 30, 30, 180)),
       (40, (190, 0, 95, 185)), (45, (130, 40, 205, 185)), (51, (40, 70, 210, 175))]

_lock = threading.Lock()
_missing = {}   # Dateien, die es (noch) nicht gibt → 6 h nicht erneut fragen

_dirs = {}   # kleine Bereiche (Kopf, Verzeichnisse) merken – Kacheldaten nicht (Speicher)
def _range(url, off, ln):
    k = (url, off, ln)
    if k in _dirs:
        return _dirs[k]
    rq = urllib.request.Request(url, headers={'Range': f'bytes={off}-{off + ln - 1}', 'User-Agent': UA})
    with urllib.request.urlopen(rq, timeout=20) as r:
        b = r.read()
    if ln <= 65536:
        with _lock:
            if len(_dirs) > 3000:
                _dirs.clear()
            _dirs[k] = b
    return b

@lru_cache(maxsize=64)
def _reader(name):
    url = BASE + name + '.pmtiles'
    return Reader(lambda off, ln: _range(url, off, ln))

def dem(z, x, y):
    """Höhen (m) als N×N-Feld für Kachel z/x/y – hochaufgelöst, sonst aus der Planeten-Kachel hochgerechnet."""
    if z >= 13:
        name = f'6-{x >> (z - 6)}-{y >> (z - 6)}'
        if _missing.get(name, 0) < time.time():
            try:
                d = _reader(name).get(z, x, y)
                if d:
                    return _decode(d)
            except urllib.error.HTTPError as e:
                if e.code in (403, 404):
                    _missing[name] = time.time() + 6 * 3600
            except Exception:
                pass
    zp = min(z, 12)
    d = _reader('planet').get(zp, x >> (z - zp), y >> (z - zp))
    if not d:
        return None
    e = _decode(d)
    if z > zp:   # Ausschnitt der Elternkachel vergrößern
        k = 1 << (z - zp); n = e.shape[0] // k; ox = (x % k) * n; oy = (y % k) * n
        sub = e[oy:oy + n, ox:ox + n]
        e = np.asarray(Image.fromarray(sub, mode='F').resize((512, 512), Image.BILINEAR))
    return e

def _decode(b):
    a = np.asarray(Image.open(io.BytesIO(b)).convert('RGB')).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768

def render(z, x, y):
    e = dem(z, x, y)
    if e is None:
        return None
    N = e.shape[0]
    n = 2 ** z
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + .5) / n))))
    m = 40075016.7 * math.cos(math.radians(lat)) / (N * n)
    p = np.pad(e, 1, mode='edge')   # Horn-Verfahren (3×3)
    gx = ((p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[1:-1, :-2] + p[2:, :-2])) / (8 * m)
    gy = ((p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[:-2, 1:-1] + p[:-2, 2:])) / (8 * m)
    a = np.degrees(np.arctan(np.hypot(gx, gy)))
    # Palettenbild (8 Farben inkl. durchsichtig) statt RGBA → Kacheln etwa 4× kleiner
    idx = np.zeros((N, N), np.uint8)
    for k, (lo, _) in enumerate(CLS):
        idx[a >= lo] = k + 1
    im = Image.fromarray(idx, 'P')
    pal = [0, 0, 0] + [v for _, c in CLS for v in c[:3]]
    im.putpalette(pal + [0] * (768 - len(pal)))
    bio = io.BytesIO()
    im.save(bio, 'PNG', optimize=True, transparency=bytes([0] + [c[3] for _, c in CLS]))
    return bio.getvalue()

EMPTY = None
def empty():
    global EMPTY
    if EMPTY is None:
        bio = io.BytesIO(); Image.new('RGBA', (1, 1), (0, 0, 0, 0)).save(bio, 'PNG'); EMPTY = bio.getvalue()
    return EMPTY

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        try:
            parts = self.path.split('?')[0].strip('/').split('/')   # neig/z/x/y.png
            z, x, y = int(parts[-3]), int(parts[-2]), int(parts[-1].split('.')[0])
            if not (8 <= z <= 16) or not (0 <= x < 2 ** z) or not (0 <= y < 2 ** z):
                raise ValueError
        except Exception:
            self.send_response(400); self.end_headers(); return
        f = os.path.join(DATA, str(z), str(x), f'{y}.png')
        body = None
        if os.path.exists(f):
            with open(f, 'rb') as fh: body = fh.read()
        else:
            try:
                body = render(z, x, y)
            except Exception as ex:
                print('Fehler', z, x, y, ex, flush=True)
            if body is None:
                self.send_response(502); self.send_header('Access-Control-Allow-Origin', '*'); self.end_headers(); return
            os.makedirs(os.path.dirname(f), exist_ok=True)
            tmp = f + '.tmp'
            with open(tmp, 'wb') as fh: fh.write(body)
            os.replace(tmp, f)
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Cache-Control', 'public, max-age=2592000, immutable')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__ == '__main__':
    try:
        os.makedirs(DATA, exist_ok=True); open(os.path.join(DATA, '.w'), 'w').close()
    except Exception:
        DATA = '/tmp/neig'; os.makedirs(DATA, exist_ok=True); print('Datenordner nicht beschreibbar – nur /tmp', flush=True)
    print('Steilheits-Kacheln auf Port 8790', flush=True)
    ThreadingHTTPServer(('0.0.0.0', 8790), H).serve_forever()
