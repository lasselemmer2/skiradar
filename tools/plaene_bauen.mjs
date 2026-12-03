// Pistenpläne zentral vorberechnen: für jedes zusammenhängende Skigebiet der Alpen einmal die beste Pistenplan-Perspektive
// (Blickrichtung gegen den Berg, Neigung, Ausschnitt, Umriss). Läuft die Karte in einem Browser ohne Bildschirm (Chrome),
// rechnet mit denselben Funktionen wie die App und schreibt plaene.json. Die App lädt die Datei und öffnet Pläne sofort.
// Aufruf: node tools/plaene_bauen.mjs <karte_web.html> <ausgabe.json>
import puppeteer from 'puppeteer';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';

const [, , page_, out, alt] = process.argv;   // alt: vorhandene plaene.json → nur fehlende Gebiete rechnen und ergänzen
const OLD = alt && fs.existsSync(alt) ? JSON.parse(fs.readFileSync(alt, 'utf8')) : null;
const OLDALL = OLD && OLD.v === 2 ? OLD.plans : [];
const ERG = process.env.ERGAENZEN === '1';
const OLDP = ERG ? OLDALL : [];
console.log('vorhandene Pläne:', OLDP.length);
const html = fs.readFileSync(page_);
const srv = http.createServer((q, r) => { if (q.url.split('?')[0] === '/') { r.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); r.end(html) } else { r.writeHead(404); r.end() } }).listen(8765);
const browser = await puppeteer.launch({ headless: 'new', args: ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
const pg = await browser.newPage();
await pg.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });   // Handy hochkant: darauf ist die Perspektive abgestimmt
pg.on('pageerror', e => console.log('Seitenfehler:', e.message));
await pg.goto('http://127.0.0.1:8765/', { waitUntil: 'domcontentloaded', timeout: 120000 });
await pg.waitForFunction(() => window.__me && window.__dbgMap && window.__me.bundle() && window.__me.bundle().areas, { timeout: 300000, polling: 1000 });
console.log('Karte bereit, Gebiete:', await pg.evaluate(() => window.__me.bundle().areas.length));
await pg.evaluate((OLDP) => {
  const M = window.__me, A = M.bundle().areas.slice().sort((a, b) => b[3] - a[3]);
  const P = window.__PP = { i: 0, out: [], skip: 0, to: 0, err: 0, done: false };
  const to = (p, ms) => Promise.race([p, new Promise(r => setTimeout(() => r('TO'), ms))]);
  const pct = net => { const Q = []; for (const w of net) for (let i = 0; i < w.g.length; i += Math.max(1, w.g.length >> 4)) Q.push(w.g[i]); const xs = Q.map(p => p[0]).sort((a, b) => a - b), ys = Q.map(p => p[1]).sort((a, b) => a - b), q = (a, f) => a[Math.min(a.length - 1, Math.max(0, Math.round(f * (a.length - 1))))]; return [[q(xs, .03), q(ys, .03)], [q(xs, .97), q(ys, .97)]] };
  const iou = (a, b) => { const ix = Math.max(0, Math.min(a[1][0], b[1][0]) - Math.max(a[0][0], b[0][0])), iy = Math.max(0, Math.min(a[1][1], b[1][1]) - Math.max(a[0][1], b[0][1])), I = ix * iy, ar = x => (x[1][0] - x[0][0]) * (x[1][1] - x[0][1]); return I / (ar(a) + ar(b) - I || 1) };
  const hull = Q => { Q = Q.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]); const cr = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]); const L = [], U = []; for (const p of Q) { while (L.length >= 2 && cr(L[L.length - 2], L[L.length - 1], p) <= 0) L.pop(); L.push(p) } for (let i = Q.length - 1; i >= 0; i--) { const p = Q[i]; while (U.length >= 2 && cr(U[U.length - 2], U[U.length - 1], p) <= 0) U.pop(); U.push(p) } U.pop(); L.pop(); return L.concat(U) };
  const thin = (H, n) => { if (H.length <= n) return H; const o = []; for (let i = 0; i < n; i++) o.push(H[Math.floor(i * H.length / n)]); return o };
  const inPoly = (x, y, H) => { let c = false; for (let i = 0, j = H.length - 1; i < H.length; j = i++) { const [xi, yi] = H[i], [xj, yj] = H[j]; if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) c = !c } return c };
  const covered = (x, y) => OLDP.some(e => x > e[3] && x < e[5] && y > e[4] && y < e[6] && inPoly(x, y, e.slice(7).reduce((a, v, i) => (i % 2 ? a[a.length - 1].push(v) : a.push([v]), a), [])));
  (async () => {
    const seen = new Set();
    for (; P.i < A.length; P.i++) {
      const a = A[P.i];
      if (OLDP.length && covered(a[1], a[2])) { P.skip++; continue }
      try {
        // ganzes zusammenhängendes Skigebiet (Lücken bis 200 m gelten als verbunden), nicht nur 8 km um den Punkt
        const net = await to(M.planNet([a[1], a[2]], true), 90000); if (net === 'TO') { P.to++; continue } if (!net || net.length < 3) { P.skip++; continue }
        const sig = net.length + ':' + net.map(w => w.g[0][0].toFixed(4) + ',' + w.g[0][1].toFixed(4)).sort()[0];
        if (seen.has(sig)) { P.skip++; continue } seen.add(sig);
        const cam = await to(M.planCam(net, { full: true }), 300000); if (!cam || cam === 'TO') { P.to++; continue }
        const H = thin(hull(cam.pts.map(p => [p[0], p[1]])), 24).map(p => [+p[0].toFixed(4), +p[1].toFixed(4)]);
        P.out.push({ n: a[0], b: Math.round(cam.bearing), p: cam.pitch, ex: Math.round(cam.ex * 100), fr: +cam.fr.toFixed(3), bb: cam.bb.map(q => q.map(v => +v.toFixed(4))), h: H });
      } catch (e) { P.err++ }
    }
    P.done = true;
  })();
}, OLDP);
let last = -1;
for (;;) {
  await new Promise(r => setTimeout(r, 15000));
  const s = await pg.evaluate(() => ({ i: window.__PP.i, n: window.__PP.out.length, skip: window.__PP.skip, to: window.__PP.to, err: window.__PP.err, done: window.__PP.done }));
  console.log(JSON.stringify(s));
  if (s.done) break;
  if (s.i === last) { const st = (globalThis.__st = (globalThis.__st || 0) + 1); if (st > 30) { console.log('hängt – Abbruch mit Teilergebnis'); break } } else globalThis.__st = 0;
  last = s.i;
}
const res = OLDP.concat(await pg.evaluate(() => window.__PP.out.map(e => [e.b, e.p, e.ex, e.bb[0][0], e.bb[0][1], e.bb[1][0], e.bb[1][1], ...e.h.flat()])));
// voller Lauf: frühere Pläne behalten, deren Gebiet diesmal nicht vorkommt (z. B. per Hand nachgerechnete große Gebiete)
if (!ERG && OLDALL.length) {
  const inP = (x, y, H) => { let c = false; for (let i = 0, j = H.length - 1; i < H.length; j = i++) { const [xi, yi] = H[i], [xj, yj] = H[j]; if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) c = !c } return c };
  const hullOf = e => { const H = []; for (let i = 7; i < e.length; i += 2) H.push([e[i], e[i + 1]]); return H };
  const fresh = res.slice();
  for (const o of OLDALL) { const H = hullOf(o), cx = H.reduce((a, p) => a + p[0], 0) / H.length, cy = H.reduce((a, p) => a + p[1], 0) / H.length;
    if (!fresh.some(e => cx > e[3] && cx < e[5] && cy > e[4] && cy < e[6] && inP(cx, cy, hullOf(e)))) res.push(o) }
  console.log('aus altem Stand übernommen:', res.length - fresh.length);
}
const frs = await pg.evaluate(() => window.__PP.out.map(e => e.fr).sort((a, b) => a - b));
console.log('Sichtbarkeit: Median', frs[frs.length >> 1], '10 %-Quantil', frs[Math.floor(frs.length * .1)]);
if (res.length < 200) { console.error('Zu wenige Pläne (' + res.length + ') – nichts geschrieben'); process.exit(1) }
fs.mkdirSync(path.dirname(out), { recursive: true });
fs.writeFileSync(out, JSON.stringify({ v: 2, t: new Date().toISOString(), plans: res }));
console.log('geschrieben:', res.length, 'Pläne,', fs.statSync(out).size, 'Bytes');
await browser.close(); srv.close();
