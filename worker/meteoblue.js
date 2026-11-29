// MetaSnow – Meteoblue auf Anfrage (Cloudflare Worker)
// Der Meteoblue-Schlüssel liegt nur hier als Secret (METEOBLUE_KEY), nie in der App.
// Höchstens TAGESLIMIT neue Abrufe pro Tag für alle Nutzer zusammen; jedes Ergebnis wird bis zum nächsten Tag gespeichert und allen gezeigt.
// GET /alle            → {"datum","frei","limit","r":{Skiort: Daten}}
// GET /anfordern?n=Ort → {"ok":true,"n","d":Daten,"frei"} oder {"ok":false,"grund":"limit"|"unbekannt"|"fehler","frei"}
import ORTE from './orte.js';
const TAGESLIMIT = 2;
const CORS = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET, OPTIONS', 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' };
const antw = (o, s = 200) => new Response(JSON.stringify(o), { status: s, headers: CORS });
const heute = () => new Date().toISOString().slice(0, 10);

async function liste(env, d) {
  const l = await env.MB.list({ prefix: 'r:' + d + ':' });
  const r = {};
  for (const k of l.keys) { const v = await env.MB.get(k.name, 'json'); if (v) r[k.name.slice(('r:' + d + ':').length)] = v; }
  return r;
}

async function hole(env, n) {
  const [lat, lon, asl] = ORTE[n];
  const u = 'https://my.meteoblue.com/packages/basic-1h?' + new URLSearchParams({ lat, lon, asl, tz: 'GMT', format: 'json', windspeed: 'kmh', temperature: 'C', precipitationamount: 'mm', apikey: env.METEOBLUE_KEY });
  const r = await fetch(u, { headers: { 'User-Agent': 'MetaSnow (github.com/lasselemmer2/skiradar)' } });
  if (!r.ok) throw new Error('meteoblue ' + r.status);
  const d = await r.json(), h = d.data_1h;
  return { lat, lon, asl, t: h.time.map(x => Math.round(Date.parse(x.replace(' ', 'T') + ':00Z') / 1000)), precipitation: h.precipitation, temperature: h.temperature, snowfraction: h.snowfraction, windspeed: h.windspeed, ts: Math.floor(Date.now() / 1000), quelle: 'anfrage' };
}

export default {
  async fetch(req, env) {
    if (req.method === 'OPTIONS') return new Response(null, { headers: CORS });
    const url = new URL(req.url), d = heute();
    const zaehler = parseInt(await env.MB.get('c:' + d) || '0', 10), frei = Math.max(0, TAGESLIMIT - zaehler);
    if (url.pathname === '/alle') return antw({ datum: d, frei, limit: TAGESLIMIT, r: await liste(env, d) });
    if (url.pathname === '/anfordern') {
      const n = url.searchParams.get('n') || '';
      if (!ORTE[n]) return antw({ ok: false, grund: 'unbekannt', frei }, 400);
      const schon = await env.MB.get('r:' + d + ':' + n, 'json');
      if (schon) return antw({ ok: true, n, d: schon, frei });
      if (frei <= 0) return antw({ ok: false, grund: 'limit', frei: 0 }, 429);
      await env.MB.put('c:' + d, String(zaehler + 1), { expirationTtl: 3 * 86400 });   // vorher zählen, damit gleichzeitige Anfragen das Limit nicht sprengen
      try {
        const daten = await hole(env, n);
        await env.MB.put('r:' + d + ':' + n, JSON.stringify(daten), { expirationTtl: 40 * 3600 });
        return antw({ ok: true, n, d: daten, frei: frei - 1 });
      } catch (e) {
        await env.MB.put('c:' + d, String(zaehler), { expirationTtl: 3 * 86400 });
        return antw({ ok: false, grund: 'fehler', frei }, 502);
      }
    }
    return antw({ dienst: 'MetaSnow Meteoblue', pfade: ['/alle', '/anfordern?n=Skiort'] });
  }
};
