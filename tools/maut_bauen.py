# Maut, Vignetten und Autobahn-km zu allen Skiorten zentral vorberechnen.
#
# Idee: Statt dass jedes Handy pro Skiort eine Route beim öffentlichen OSRM-Server abfragt (1 Anfrage/Sekunde,
# mehrere Minuten pro Startort), wird hier einmal ein eigenes Straßennetz aus OpenStreetMap gebaut und von jedem
# Skiort aus EIN Kürzeste-Wege-Baum (Dijkstra rückwärts) gerechnet. Entlang des Baums werden Mautstellen,
# Autoverlade und Autobahn-km je Land mitgezählt. Abgelesen wird das Ergebnis an einem Raster möglicher Startorte
# (Alpenraum ~5 km, sonst ~25 km). Die App lädt nur die Kachel ihres Startorts.
#
# Regeln wie in der App (tollFor): Mautstelle, wenn die Route ≤700 m daran vorbeiführt; Autoverlad, wenn sie ≤1500 m
# an beiden Verladestationen vorbeiführt; Wintersperre ≤350 m (Tunnel ausgenommen); Autobahn-km je Land, wenn die Straße
# eine Nummer A…/S… trägt (Land über die Grenzen aus der Karte); Vignette AT ab 10 km, CH/SI ab 3 km.
#
# Aufruf: python3 maut_bauen.py <netz.osm.pbf> <konst.json> <ausgabeordner>
import sys, os, json, math, re, time, base64, array
import numpy as np
import osmium
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra, connected_components
from scipy.spatial import cKDTree
from matplotlib.path import Path

T0 = time.time()
def log(*a):
    print(f'[{time.time()-T0:7.1f}s]', *a, flush=True)

PBF, KONST, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
K = json.load(open(KONST))
RAW, TOLLPTS, CARTRAIN, CLOSED, ALPS = K['RAW'], K['TOLLPTS'], K['CARTRAIN'], K['CLOSED'], K['ALPS']

SPD = {'motorway': 90, 'motorway_link': 45, 'trunk': 85, 'trunk_link': 40, 'primary': 65, 'primary_link': 30,
       'secondary': 55, 'secondary_link': 25, 'tertiary': 40, 'tertiary_link': 20}
NOACC = {'no', 'private', 'agricultural', 'forestry', 'delivery', 'customers', 'emergency', 'psv', 'bus'}
REFRX = re.compile(r'^(A|S)\s?\d')

def dur_tag(s):
    if not s: return -1.0
    m = re.match(r'^\s*(\d+)(?::(\d+))?(?::(\d+))?\s*$', s)
    if not m: return -1.0
    a = [int(x) if x else 0 for x in m.groups()]
    if m.group(3) is not None: return a[0] * 3600 + a[1] * 60 + a[2]
    if m.group(2) is not None: return a[0] * 3600 + a[1] * 60
    return a[0] * 60.0

# ---------------- 1) Straßen einlesen ----------------
class H(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.ref = array.array('q'); self.lon = array.array('d'); self.lat = array.array('d')
        self.cnt = array.array('i')
        self.spd = array.array('f'); self.ow = array.array('b'); self.motor = array.array('b'); self.toll = array.array('b'); self.tun = array.array('b')
        self.fix = array.array('f'); self.pen = array.array('f'); self.nfr = {}
    def way(self, w):
        t = w.tags; hw = t.get('highway'); rt = t.get('route')
        mc = t.get('motorcar') or t.get('motor_vehicle')
        fix = -1.0; pen = 0.0
        if hw in SPD:
            acc = mc or t.get('vehicle') or t.get('access')
            if acc in NOACC: return
            if t.get('area') == 'yes': return
            sp = SPD[hw]
            ms = t.get('maxspeed')
            if ms:
                m = re.match(r'^\s*(\d+)', ms)
                if m:
                    v = float(m.group(1))
                    if 'mph' in ms: v *= 1.609
                    if 5 <= v < sp: sp = v
            o = t.get('oneway')
            if o in ('yes', '1', 'true'): ow = 1
            elif o == '-1': ow = -1
            elif o == 'no': ow = 0
            elif hw in ('motorway', 'motorway_link') or t.get('junction') in ('roundabout', 'circular'): ow = 1
            else: ow = 0
            refs = (t.get('ref') or '').split(';')
            motor = 1 if any(REFRX.match(x.strip()) for x in refs) else 0
            tun = 1 if t.get('tunnel') not in (None, 'no') else 0
            tl = 1 if t.get('toll') == 'yes' or t.get('toll:motorcar') == 'yes' else 0
        elif rt in ('ferry', 'shuttle_train'):
            if mc == 'no': return
            self.nfr[rt] = self.nfr.get(rt, 0) + 1
            sp = 15.0 if rt == 'ferry' else 40.0
            fix = dur_tag(t.get('duration'))
            pen = 1200.0 if rt == 'ferry' else 900.0
            ow = 0; motor = 0; tun = 1; tl = 0
        else:
            return
        n0 = len(self.ref)
        try:
            for n in w.nodes:
                loc = n.location
                if not loc.valid():
                    raise ValueError
                self.ref.append(n.ref); self.lon.append(loc.lon); self.lat.append(loc.lat)
        except Exception:
            del self.ref[n0:]; del self.lon[n0:]; del self.lat[n0:]
            return
        c = len(self.ref) - n0
        if c < 2:
            del self.ref[n0:]; del self.lon[n0:]; del self.lat[n0:]
            return
        self.cnt.append(c); self.spd.append(sp); self.ow.append(ow); self.motor.append(motor); self.toll.append(tl); self.tun.append(tun)
        self.fix.append(fix); self.pen.append(pen)

h = H()
h.apply_file(PBF, locations=True, idx='flex_mem')
ref = np.frombuffer(h.ref, dtype=np.int64); lon = np.frombuffer(h.lon, dtype=np.float64); lat = np.frombuffer(h.lat, dtype=np.float64)
cnt = np.frombuffer(h.cnt, dtype=np.int32).astype(np.int64)
W = len(cnt)
wspd = np.frombuffer(h.spd, dtype=np.float32).astype(np.float64); wow = np.frombuffer(h.ow, dtype=np.int8)
wmot = np.frombuffer(h.motor, dtype=np.int8); wtol = np.frombuffer(h.toll, dtype=np.int8); wtun = np.frombuffer(h.tun, dtype=np.int8)
wfix = np.frombuffer(h.fix, dtype=np.float32).astype(np.float64); wpen = np.frombuffer(h.pen, dtype=np.float32).astype(np.float64)
log('Wege', W, 'Punkte', len(ref), 'Fähren/Autozüge', h.nfr)

# ---------------- 2) Einzelkanten + Merkmale ----------------
off = np.zeros(W + 1, dtype=np.int64); off[1:] = np.cumsum(cnt)
valid = np.ones(len(ref) - 1, dtype=bool); valid[off[1:-1] - 1] = False
E = np.nonzero(valid)[0]
ew = np.repeat(np.arange(W), cnt - 1)                     # Weg je Einzelkante
assert len(ew) == len(E)
lo1, la1, lo2, la2 = lon[E], lat[E], lon[E + 1], lat[E + 1]
RAD = math.pi / 180
def hav(a1, b1, a2, b2):
    p1, p2 = b1 * RAD, b2 * RAD
    d = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin((a2 - a1) * RAD / 2) ** 2
    return 2 * 6371008.8 * np.arcsin(np.sqrt(np.minimum(1, d)))
elen = hav(lo1, la1, lo2, la2)
wlen = np.bincount(ew, weights=elen, minlength=W)
edur = np.where(wfix[ew] > 0, wfix[ew] * elen / np.maximum(wlen[ew], 1), elen / (wspd[ew] / 3.6))
first = np.zeros(len(E), dtype=bool); first[off[:-1] - np.arange(W)] = True   # erste Einzelkante jedes Wegs
edur = edur + np.where(first, wpen[ew], 0)
edur = np.maximum(edur, 0.05)
log('Einzelkanten', len(E), 'km', round(elen.sum() / 1000))

def near(plon, plat, m):
    """Einzelkanten, die näher als m Meter am Punkt vorbeiführen (wie nearLine in der App)."""
    kx = 111320 * math.cos(plat * RAD); ky = 110540
    dl = m / kx * 1.2; dt = m / ky * 1.2
    cand = np.nonzero(~((np.minimum(lo1, lo2) > plon + dl) | (np.maximum(lo1, lo2) < plon - dl) |
                        (np.minimum(la1, la2) > plat + dt) | (np.maximum(la1, la2) < plat - dt)))[0]
    ax = (lo1[cand] - plon) * kx; ay = (la1[cand] - plat) * ky; bx = (lo2[cand] - plon) * kx; by = (la2[cand] - plat) * ky
    dx, dy = bx - ax, by - ay; L = dx * dx + dy * dy
    tt = np.where(L > 0, -(ax * dx + ay * dy) / np.where(L > 0, L, 1), 0); tt = np.clip(tt, 0, 1)
    d = np.hypot(ax + tt * dx, ay + tt * dy)
    return cand[d < m]

NT, NTR = len(TOLLPTS), len(CARTRAIN)
B_TR = NT; B_VIG = NT + 2 * NTR; B_NONE = 31
emask = np.zeros(len(E), dtype=np.uint32)
for k, (n, la, lo, eur) in enumerate(TOLLPTS):
    ix = near(lo, la, 700); emask[ix] |= np.uint32(1 << k); log('Maut', n, len(ix))
for j, (n, a, b, eur, *_) in enumerate(CARTRAIN):
    ia = near(a[0], a[1], 1500); ib = near(b[0], b[1], 1500)
    emask[ia] |= np.uint32(1 << (B_TR + 2 * j)); emask[ib] |= np.uint32(1 << (B_TR + 2 * j + 1)); log('Autoverlad', n, len(ia), len(ib))
eclosed = np.zeros(len(E), dtype=bool)
for n, lo, la in CLOSED:
    ix = near(lo, la, 350); ix = ix[wtun[ew[ix]] == 0]; eclosed[ix] = True; log('Sperre', n, len(ix))

CC = ['AT', 'CH', 'SI', 'FR', 'IT']
ecm = np.zeros((len(E), len(CC)), dtype=np.float32)
mi = np.nonzero((wmot[ew] == 1) | (wtol[ew] == 1))[0]
mlo, mla = (lo1[mi] + lo2[mi]) / 2, (la1[mi] + la2[mi]) / 2
cntry = np.full(len(mi), -1, dtype=np.int16)
# gleiche Reihenfolge wie countryAt() in der App: erstes Land, dessen Umriss den Punkt enthält
order = list(ALPS.keys())
pts = np.column_stack([mlo, mla])
for c in order:
    hit = np.zeros(len(mi), dtype=bool)
    for ring in ALPS[c]:
        r = np.array(ring)
        bb = (mlo >= r[:, 0].min()) & (mlo <= r[:, 0].max()) & (mla >= r[:, 1].min()) & (mla <= r[:, 1].max()) & (cntry < 0)
        if bb.any():
            hit[np.nonzero(bb)[0][Path(r).contains_points(pts[bb])]] = True
    if c in CC:
        cntry[hit & (cntry < 0)] = CC.index(c)
    else:
        cntry[hit & (cntry < 0)] = 99
# AT/CH/SI: Vignettenpflicht über die Autobahnnummer (wie in der App); FR/IT: nur wirklich mautpflichtige Abschnitte (OSM toll=yes),
# sonst würden kostenlose Stadtautobahnen (z. B. A35 bei Basel) mitgezählt
isvig = (cntry >= 0) & (cntry <= 2) & (wmot[ew[mi]] == 1)
istol = (cntry >= 3) & (cntry < 99) & (wtol[ew[mi]] == 1)
sel = isvig | istol
ecm[mi[sel], cntry[sel]] = elen[mi[sel]]
log('Autobahn-km je Land', {c: round(float(ecm[:, i].sum()) / 1000) for i, c in enumerate(CC)})

# ---------------- 3) Netz verdichten (nur Kreuzungen und Wegenden als Knoten) ----------------
uref, inv, rc = np.unique(ref, return_inverse=True, return_counts=True)
keep = rc >= 2
keep[inv[off[:-1]]] = True; keep[inv[off[1:] - 1]] = True
start = first | keep[inv[E]]
seg = np.cumsum(start) - 1
S = int(seg[-1]) + 1
ss = np.nonzero(start)[0]
se = np.append(ss[1:], len(E)) - 1
su = inv[E[ss]]; sv = inv[E[se] + 1]; swy = ew[ss]
sdur = np.add.reduceat(edur, ss); slen = np.add.reduceat(elen, ss)
smask = np.bitwise_or.reduceat(emask, ss)
scl = np.maximum.reduceat(eclosed.astype(np.int8), ss) > 0
scm = np.add.reduceat(ecm, ss, axis=0)
ok = (~scl) & (su != sv)
log('Abschnitte', S, 'gesperrt', int(scl.sum()))
# gerichtete Kanten
fw = ok & (wow[swy] != -1); bw = ok & (wow[swy] != 1)
U = np.concatenate([su[fw], sv[bw]]); V = np.concatenate([sv[fw], su[bw]])
D = np.concatenate([sdur[fw], sdur[bw]]); M = np.concatenate([smask[fw], smask[bw]]); CM = np.concatenate([scm[fw], scm[bw]])
used = np.unique(np.concatenate([U, V]))
ren = np.full(len(uref), -1, dtype=np.int64); ren[used] = np.arange(len(used))
U, V = ren[U], ren[V]; N = len(used)
fi = np.zeros(len(uref), dtype=np.int64); fi[inv] = np.arange(len(ref))
nlon = lon[fi[used]]; nlat = lat[fi[used]]
# Autozüge/Fähren hängen in OSM über Verladerampen (highway=service) am Netz, die hier fehlen → Enden mit der nächsten Straße verbinden
fer = wpen > 0
road_nodes = np.unique(np.concatenate([ren[su[ok & ~fer[swy]]], ren[sv[ok & ~fer[swy]]]]))
road_nodes = road_nodes[road_nodes >= 0]
fw_ = np.nonzero(fer)[0]
ends = np.unique(ren[inv[np.concatenate([off[fw_], off[fw_ + 1] - 1])]])
ends = ends[(ends >= 0) & ~np.isin(ends, road_nodes)]
if len(ends) and len(road_nodes):
    kx0 = 111320 * math.cos(47 * RAD)
    rt_ = cKDTree(np.column_stack([nlon[road_nodes] * kx0, nlat[road_nodes] * 110540]))
    dd, ii = rt_.query(np.column_stack([nlon[ends] * kx0, nlat[ends] * 110540]))
    g = dd < 2500
    a_, b_ = ends[g], road_nodes[ii[g]]; cd_ = dd[g] / (20 / 3.6) + 1
    U = np.concatenate([U, a_, b_]); V = np.concatenate([V, b_, a_]); D = np.concatenate([D, cd_, cd_])
    M = np.concatenate([M, np.zeros(2 * len(a_), dtype=M.dtype)]); CM = np.concatenate([CM, np.zeros((2 * len(a_), CM.shape[1]), dtype=CM.dtype)])
    log('Fähr-/Autozug-Enden angebunden', int(g.sum()), 'von', len(ends))
key = U * N + V
o = np.lexsort((D, key)); key, U, V, D, M, CM = key[o], U[o], V[o], D[o], M[o], CM[o]
u1 = np.ones(len(key), dtype=bool); u1[1:] = key[1:] != key[:-1]
key, U, V, D, M, CM = key[u1], U[u1], V[u1], D[u1], M[u1], CM[u1]
log('Knoten', N, 'Kanten', len(key))
GT = csr_matrix((D, (V, U)), shape=(N, N))            # rückwärts: Dijkstra vom Skiort findet Wege ZUM Skiort
ncomp, lab = connected_components(GT, directed=True, connection='strong')
big = lab == np.bincount(lab).argmax()
log('größtes zusammenhängendes Netz', int(big.sum()), 'von', N)
del h, ref, lon, lat, E, ew, lo1, la1, lo2, la2, elen, edur, emask, eclosed, ecm

# ---------------- 4) Raster der Startorte ----------------
GF = dict(lat0=43, lat1=49, lon0=4, lon1=17, nl=20, nb=16)       # fein: 0,05° × 0,0625° (~5 km), Kachel 1°×1°
GC = dict(lat0=42, lat1=56, lon0=0, lon1=20, nl=4, nb=4, t=2)    # grob: 0,25° × 0,25° (~25 km), Kachel 2°×2°
cells = []   # (kachel, index, lat, lon, maxdist_km)
for la in range(GF['lat0'], GF['lat1']):
    for lo in range(GF['lon0'], GF['lon1']):
        for i in range(GF['nl']):
            for j in range(GF['nb']):
                cells.append((f'f{la}_{lo}', i * GF['nb'] + j, la + (i + .5) / GF['nl'], lo + (j + .5) / GF['nb'], 6.0))
for la in range(GC['lat0'], GC['lat1'], GC['t']):
    for lo in range(GC['lon0'], GC['lon1'], GC['t']):
        for i in range(GC['nl'] * GC['t']):
            for j in range(GC['nb'] * GC['t']):
                cla, clo = la + (i + .5) / GC['nl'], lo + (j + .5) / GC['nb']
                if GF['lat0'] <= cla < GF['lat1'] and GF['lon0'] <= clo < GF['lon1']: continue
                cells.append((f'c{la}_{lo}', i * GC['nb'] * GC['t'] + j, cla, clo, 25.0))
KX = 111.32 * math.cos(47 * RAD); KY = 110.57
bi = np.nonzero(big)[0]
tree = cKDTree(np.column_stack([nlon[bi] * KX, nlat[bi] * KY]))
cq = np.array([[c[3] * KX, c[2] * KY] for c in cells])
cd, ci = tree.query(cq)
cmax = np.array([c[4] for c in cells])
cok = cd <= cmax
CN = np.where(cok, bi[np.minimum(ci, len(bi) - 1)], -1)
log('Rasterzellen', len(cells), 'mit Straße', int(cok.sum()))
rq = np.array([[r[3] * KX, r[2] * KY] for r in RAW])
rd, ri = tree.query(rq)
RN = np.where(rd <= 20, bi[np.minimum(ri, len(bi) - 1)], -1)
for r, d in zip(RAW, rd):
    if d > 3: log('Skiort weit vom Netz', r[0], round(float(d), 1), 'km')

# ---------------- 5) je Skiort ein Wegebaum ----------------
NR = len(RAW)
FL = np.zeros((len(cells), NR), dtype=np.uint32)
FR = np.zeros((len(cells), NR), dtype=np.uint8); IT = np.zeros((len(cells), NR), dtype=np.uint8)
ATKM = np.zeros((len(cells), NR), dtype=np.uint16)   # nur für die Prüfung unten
idx = np.arange(N, dtype=np.int64)
cv = np.nonzero(cok)[0]; cn = CN[cv]
for r in range(NR):
    if RN[r] < 0:
        FL[:, r] = 1 << B_NONE; continue
    dist, pred = dijkstra(GT, directed=True, indices=int(RN[r]), return_predecessors=True)
    p = pred.astype(np.int64); root = p < 0; p[root] = idx[root]
    kk = idx * N + p
    pos = np.minimum(np.searchsorted(key, kk), len(key) - 1)
    hit = (~root) & (key[pos] == kk)
    m = np.where(hit, M[pos], 0).astype(np.uint32)
    c = np.where(hit[:, None], CM[pos], 0).astype(np.float32)
    J = p
    for _ in range(64):
        JJ = J[J]
        if np.array_equal(JJ, J): break
        m = m | m[J]; c = c + c[J]; J = JJ
    reach = np.isfinite(dist[cn])
    f = m[cn].astype(np.uint32)
    km = c[cn] / 1000
    f |= np.where(km[:, 0] > 10, 1 << B_VIG, 0).astype(np.uint32)
    f |= np.where(km[:, 1] > 3, 1 << (B_VIG + 1), 0).astype(np.uint32)
    f |= np.where(km[:, 2] > 3, 1 << (B_VIG + 2), 0).astype(np.uint32)
    f = np.where(reach, f, np.uint32(1 << B_NONE))
    FL[cv, r] = f
    FR[cv, r] = np.clip(np.round(km[:, 3] / 5), 0, 255).astype(np.uint8)
    IT[cv, r] = np.clip(np.round(km[:, 4] / 5), 0, 255).astype(np.uint8)
    ATKM[cv, r] = np.clip(np.round(km[:, 0]), 0, 65535).astype(np.uint16)
    if r % 10 == 0: log('Skiort', r + 1, '/', NR, RAW[r][0])

# ---------------- 6) Kacheln schreiben ----------------
os.makedirs(os.path.join(OUT, 'k'), exist_ok=True)
tiles = {}
for n, c in enumerate(cells):
    tiles.setdefault(c[0], []).append(n)
written = []
for tk, lst in tiles.items():
    sz = GF['nl'] * GF['nb'] if tk[0] == 'f' else GC['nl'] * GC['nb'] * GC['t'] ** 2
    ix = np.full(sz, 0xFFFF, dtype='<u2'); uniq = {}; blobs = []
    for n in lst:
        if not cok[n]: continue
        b = FL[n].astype('<u4').tobytes() + FR[n].tobytes() + IT[n].tobytes()
        if b not in uniq:
            uniq[b] = len(blobs); blobs.append(b)
        ix[cells[n][1]] = uniq[b]
    if not blobs: continue
    json.dump({'v': 1, 'n': NR, 'u': base64.b64encode(b''.join(blobs)).decode(), 'i': base64.b64encode(ix.tobytes()).decode()},
              open(os.path.join(OUT, 'k', tk + '.json'), 'w'), separators=(',', ':'))
    written.append(tk)
json.dump({'v': 1, 't': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'n': NR,
           'R': [[r[0], r[2], r[3], int(RN[i] >= 0)] for i, r in enumerate(RAW)],
           'tolls': [t[0] for t in TOLLPTS], 'trains': [t[0] for t in CARTRAIN],
           'bits': {'train': B_TR, 'vig': B_VIG, 'none': B_NONE},
           'gf': GF, 'gc': GC, 'tiles': sorted(written)},
          open(os.path.join(OUT, 'index.json'), 'w'), separators=(',', ':'), ensure_ascii=False)
tot = sum(os.path.getsize(os.path.join(OUT, 'k', t + '.json')) for t in written)
log('Kacheln', len(written), 'MB', round(tot / 1e6, 1))

# ---------------- 7) Stichproben ----------------
def cell_of(la, lo):
    if GF['lat0'] <= la < GF['lat1'] and GF['lon0'] <= lo < GF['lon1']:
        tk = f'f{math.floor(la)}_{math.floor(lo)}'
        i = math.floor(la * GF['nl']) - GF['nl'] * math.floor(la); j = math.floor(lo * GF['nb']) - GF['nb'] * math.floor(lo)
        return tk, i * GF['nb'] + j
    tl, tn = GC['t'] * math.floor(la / GC['t']), GC['t'] * math.floor(lo / GC['t'])
    i = math.floor((la - tl) * GC['nl']); j = math.floor((lo - tn) * GC['nb'])
    return f'c{tl}_{tn}', i * GC['nb'] * GC['t'] + j
lookup = {(c[0], c[1]): n for n, c in enumerate(cells)}
def show(home, la, lo, names):
    n = lookup.get(cell_of(la, lo))
    for nm in names:
        r = next((i for i, x in enumerate(RAW) if x[0] == nm), None)
        if r is None or n is None: continue
        f = int(FL[n, r]); s = []
        if f >> B_NONE & 1: s.append('nicht erreichbar')
        s += [t[0] for k, t in enumerate(TOLLPTS) if f >> k & 1]
        s += [t[0] for j, t in enumerate(CARTRAIN) if (f >> (B_TR + 2 * j) & 1) and (f >> (B_TR + 2 * j + 1) & 1)]
        s += [v for q, v in enumerate(['Vignette AT', 'Vignette CH', 'Vignette SI']) if f >> (B_VIG + q) & 1]
        if FR[n, r]: s.append(f'FR {FR[n, r] * 5} km')
        if IT[n, r]: s.append(f'IT {IT[n, r] * 5} km')
        print(f'  {home} → {nm}: ' + (', '.join(s) or 'keine Maut') + f'  (AT-Autobahn {ATKM[n, r]} km)', flush=True)
for home, la, lo, nm in [('München', 48.137, 11.575, ['St. Anton', 'Sölden', 'Ischgl', 'Kitzbühel', 'Gröden / Selva', 'Zermatt', 'Bad Gastein', 'Bad Kleinkirchheim']),
                         ('Zürich', 47.377, 8.540, ['Zermatt', 'Davos', 'St. Moritz', 'Ischgl', 'Chamonix', 'Livigno']),
                         ('Karlsruhe', 49.007, 8.404, ['Zermatt', 'St. Anton', 'Val Thorens', 'Cervinia', 'Laax']),
                         ('Hamburg', 53.551, 9.993, ['Sölden', 'Kronplatz', 'Saalbach']),
                         ('Innsbruck', 47.269, 11.404, ['Sölden', 'Gröden / Selva', 'Lech']),
                         ('Bludenz', 47.15, 9.82, ['St. Anton', 'Ischgl'])]:
    print(home); show(home, la, lo, nm)
