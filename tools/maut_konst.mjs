// Holt die Maut-Tabellen (Skiorte, Mautstellen, Autoverlade, Wintersperren, Landesgrenzen) aus der Karte,
// damit die zentrale Berechnung genau dieselben Daten nutzt wie die App.
import fs from 'node:fs';
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(name) {
  const i = src.indexOf('const ' + name + '=');
  if (i < 0) throw new Error('fehlt: ' + name);
  let j = src.indexOf('=', i) + 1, d = 0, q = null;
  for (let k = j; k < src.length; k++) {
    const ch = src[k];
    if (q) { if (ch === '\\') { k++; continue } if (ch === q) q = null; continue }
    if (ch === '"' || ch === "'" || ch === '`') { q = ch; continue }
    if (ch === '[' || ch === '{' || ch === '(') d++;
    else if (ch === ']' || ch === '}' || ch === ')') { d--; if (d === 0) return src.slice(j, k + 1) }
  }
  throw new Error('kaputt: ' + name);
}
const CHF = Number(/const CHF=([\d.]+)/.exec(src)[1]);
const o = {};
for (const n of ['RAW', 'TOLLPTS', 'CARTRAIN', 'CLOSED', 'ALPS']) o[n] = new Function('CHF', 'return ' + grab(n))(CHF);
fs.writeFileSync(process.argv[3], JSON.stringify(o));
console.log('Skiorte', o.RAW.length, 'Mautstellen', o.TOLLPTS.length, 'Autoverlade', o.CARTRAIN.length, 'Sperren', o.CLOSED.length, 'Länder', Object.keys(o.ALPS).join(','));
