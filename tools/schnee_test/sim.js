// Rechnet die Schneequalität für eine Wetterreihe durch – mit genau demselben Code wie die App (sq_core.js).
// Aufruf: TZ=Europe/Zurich node sim.js <wetter.json> <zRef> <z1,z2,...>   → JSON-Zeilen auf stdout
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'sq_core.js'), 'utf8');
const { sqRun, sqScore, sunPos } = new Function(src + ';return {sqRun,sqScore,sunPos}')();
const [, , file, zRefS, zsS] = process.argv;
const W = JSON.parse(fs.readFileSync(file, 'utf8')), zRef = +zRefS, zs = zsS.split(',').map(Number);
const H = { T: W.time.map(s => s * 1000), temp: W.temperature_2m, pr: W.precipitation, sun: W.sunshine_duration, gust: W.wind_gusts_10m };
const SP = H.T.map(ms => sunPos(ms + 1800e3, W.lat, W.lon));
const out = [];
for (let t = 0; t < H.T.length; t++) {
  const d = new Date(H.T[t]), hr = d.getHours();
  if (hr !== 9 && hr !== 13) continue;
  if (t < 120) continue;                          // genug Vorlauf
  const day = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  for (const z of zs) for (const [an, a] of [['N', 0], ['E', 90], ['S', 180], ['W', 270]]) {
    const st = sqRun(H, t - 120, t, z - zRef, W.lat, W.lon, a, 25, SP), sc = sqScore(st, null);
    if (sc) out.push([day, hr, z, an, sc.k, sc.q, Math.round(st.fresh * 10) / 10, Math.round(st.wet * 100) / 100]);
  }
}
process.stdout.write(JSON.stringify(out));
