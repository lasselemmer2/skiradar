// MetaSnow – Freunde-Dienst (Konten, Einladungen, Live-Standort, Skitage, Posts)
// Läuft ohne Fremdpakete: Node ≥ 22 (http, crypto, node:sqlite). Daten: /data/metasnow.db
//
// Anmeldung: nur „Mit Apple anmelden“ (das identityToken wird mit Apples öffentlichen Schlüsseln geprüft) → eigenes Sitzungs-Token.
// Datenschutz: Live-Positionen werden nach 24 h gelöscht; ein Konto lässt sich jederzeit komplett löschen (DELETE /v1/me).
import http from 'node:http';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import http2 from 'node:http2';
import https from 'node:https';
import zlib from 'node:zlib';

const PORT = +process.env.PORT || 8787;
const DATA = process.env.DATA_DIR || '/data';
const AUD = (process.env.APPLE_AUD || 'de.lasselemmer.skiradar').split(',');
const DEV_KEY = process.env.DEV_KEY || '';           // nur für Tests: Konten ohne Apple anlegen (leer = aus)
const PUBLIC_URL = process.env.PUBLIC_URL || 'https://lasselemmer2.github.io/skiradar/freunde/';

fs.mkdirSync(path.join(DATA, 'img'), { recursive: true });
const db = new DatabaseSync(path.join(DATA, 'metasnow.db'));
db.exec(`
PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS _v(x);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, apple_sub TEXT UNIQUE, name TEXT, emoji TEXT, avatar TEXT, created INTEGER,
  share_mode TEXT DEFAULT 'off', share_until INTEGER DEFAULT 0, share_to TEXT DEFAULT 'all');
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, created INTEGER, seen INTEGER);
CREATE TABLE IF NOT EXISTS friends(a TEXT REFERENCES users(id) ON DELETE CASCADE, b TEXT REFERENCES users(id) ON DELETE CASCADE, created INTEGER, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS blocks(a TEXT REFERENCES users(id) ON DELETE CASCADE, b TEXT, created INTEGER, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS invites(code TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, created INTEGER, expires INTEGER);
CREATE TABLE IF NOT EXISTS live(user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, t INTEGER, lat REAL, lon REAL, alt REAL, spd REAL, acc REAL, state TEXT, resort TEXT);
CREATE TABLE IF NOT EXISTS days(user_id TEXT REFERENCES users(id) ON DELETE CASCADE, date TEXT, stats TEXT, track TEXT, resort TEXT, shared INTEGER DEFAULT 0, updated INTEGER, PRIMARY KEY(user_id,date));
CREATE TABLE IF NOT EXISTS posts(id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, t INTEGER, text TEXT, date TEXT, img TEXT, resort TEXT);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY AUTOINCREMENT, by_user TEXT, about_user TEXT, post_id TEXT, reason TEXT, t INTEGER);
CREATE INDEX IF NOT EXISTS posts_user ON posts(user_id, t);
CREATE TABLE IF NOT EXISTS groups(id TEXT PRIMARY KEY, owner TEXT REFERENCES users(id) ON DELETE CASCADE, name TEXT, emoji TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS group_members(group_id TEXT REFERENCES groups(id) ON DELETE CASCADE, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, PRIMARY KEY(group_id,user_id));
CREATE TABLE IF NOT EXISTS dests(user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, t INTEGER, lat REAL, lon REAL, name TEXT, sec INTEGER, route TEXT);
CREATE TABLE IF NOT EXISTS devices(token TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, env TEXT, lang TEXT, updated INTEGER);
CREATE TABLE IF NOT EXISTS pushlog(user_id TEXT, kind TEXT, day TEXT, PRIMARY KEY(user_id,kind,day));
`);

try { db.exec('ALTER TABLE users ADD COLUMN avatar TEXT'); } catch {}
try { db.exec('ALTER TABLE live ADD COLUMN stats TEXT'); } catch {}   // Live-Kennzahlen des Tages (Abfahrten, km, Hm, Top-Speed)
const now = () => Date.now();
const rid = (n = 12) => crypto.randomBytes(n).toString('base64url');
const sha = s => crypto.createHash('sha256').update(s).digest('hex');
const q = (sql) => db.prepare(sql);

// ---------- Apple-Anmeldung ----------
let JWKS = { t: 0, keys: [] };
async function appleKeys() {
  if (now() - JWKS.t < 6 * 3600e3 && JWKS.keys.length) return JWKS.keys;
  const r = await fetch('https://appleid.apple.com/auth/keys');
  if (!r.ok) throw new Error('apple keys ' + r.status);
  JWKS = { t: now(), keys: (await r.json()).keys };
  return JWKS.keys;
}
async function verifyApple(token) {
  const [h, p, s] = String(token).split('.');
  if (!s) throw new Error('token');
  const head = JSON.parse(Buffer.from(h, 'base64url')), pl = JSON.parse(Buffer.from(p, 'base64url'));
  const jwk = (await appleKeys()).find(k => k.kid === head.kid);
  if (!jwk || head.alg !== 'RS256') throw new Error('kid');
  const ok = crypto.verify('RSA-SHA256', Buffer.from(h + '.' + p), crypto.createPublicKey({ key: jwk, format: 'jwk' }), Buffer.from(s, 'base64url'));
  if (!ok) throw new Error('signature');
  if (pl.iss !== 'https://appleid.apple.com' || !AUD.includes(pl.aud) || pl.exp * 1000 < now()) throw new Error('claims');
  return pl.sub;
}

// ---------- Hilfen ----------
const LIM = new Map();   // einfache Bremse je IP
function limited(ip, n = 240) {
  const k = ip + ':' + Math.floor(now() / 60e3), c = (LIM.get(k) || 0) + 1;
  LIM.set(k, c); if (LIM.size > 5000) LIM.clear();
  return c > n;
}
function send(res, code, obj, req) {
  const h = { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', 'Access-Control-Allow-Origin': '*' };
  res.writeHead(code, h); res.end(obj === undefined ? '' : JSON.stringify(obj));
}
async function body(req, max = 600e3) {
  let n = 0; const ch = [];
  for await (const c of req) { n += c.length; if (n > max) throw Object.assign(new Error('zu groß'), { code: 413 }); ch.push(c); }
  if (!n) return {};
  try { return JSON.parse(Buffer.concat(ch)); } catch { throw Object.assign(new Error('JSON'), { code: 400 }); }
}
function auth(req) {
  const m = /^Bearer (.+)$/.exec(req.headers.authorization || '');
  if (!m) return null;
  const s = q('SELECT user_id FROM sessions WHERE hash=?').get(sha(m[1]));
  if (!s) return null;
  q('UPDATE sessions SET seen=? WHERE hash=?').run(now(), sha(m[1]));
  return q('SELECT * FROM users WHERE id=?').get(s.user_id);
}
const clean = (s, n) => String(s ?? '').replace(/[\u0000-\u001f]/g, ' ').trim().slice(0, n);
const num = (x, lo, hi) => { const v = +x; return Number.isFinite(v) && v >= lo && v <= hi ? v : null; };
const isFriend = (a, b) => !!q('SELECT 1 FROM friends WHERE a=? AND b=?').get(a, b);
function friendIds(u) { return q('SELECT b FROM friends WHERE a=?').all(u).map(r => r.b); }
const av = u => u.avatar ? '/v1/avatar/' + u.avatar : null;
const toOf = u => { try { return JSON.parse(u.share_to); } catch { return 'all'; } };
function me(u) { return { id: u.id, name: u.name, emoji: u.emoji, avatar: av(u), share: { mode: u.share_mode, until: u.share_until, to: toOf(u) } }; }
// darf u seinen Live-Standort gerade an viewer zeigen?
function liveVisible(u, viewer) {
  const m = u.share_mode, to = toOf(u);
  if (!(m === 'always' || (m === 'today' && u.share_until > now()))) return false;
  if (to === 'all') return true;
  if (!Array.isArray(to)) return false;
  if (to.includes(viewer)) return true;
  // Freigabe an eine Gruppe: Betrachter muss in dieser Gruppe sein (und Gruppe muss dem Teilenden noch gehören oder er Mitglied sein)
  return to.some(x => typeof x === 'string' && x.startsWith('g:') && q('SELECT 1 FROM group_members a JOIN group_members b ON a.group_id=b.group_id WHERE a.group_id=? AND a.user_id=? AND b.user_id=?').get(x.slice(2), viewer, u.id));
}
function newSession(uid) { const tok = rid(32); q('INSERT INTO sessions VALUES(?,?,?,?)').run(sha(tok), uid, now(), now()); return tok; }
function createUser(sub, name) {
  const id = rid(9);
  q('INSERT INTO users(id,apple_sub,name,emoji,created) VALUES(?,?,?,?,?)').run(id, sub, clean(name || 'Skifahrer', 40), '⛷️', now());
  return id;
}

// ---------- Routen ----------
const R = [];
const route = (m, re, f, open) => R.push({ m, re: new RegExp('^' + re + '$'), f, open });

// ---------- Push-Nachrichten (Apple Push Notification service) ----------
// Schlüssel: /data/apns.p8 (aus dem Apple-Developer-Konto, „Keys“ → APNs) + APNS_KEY_ID; Team-ID fest. Ohne Schlüssel: Push aus, alles andere läuft.
const APNS = { team: process.env.APNS_TEAM || 'B46S6G6CSV', kid: process.env.APNS_KEY_ID || '', file: path.join(DATA, 'apns.p8'), jwt: null, jt: 0, conn: {} };
try { APNS.kid = APNS.kid || JSON.parse(fs.readFileSync(path.join(DATA, 'apns.json'), 'utf8')).kid || ''; } catch {}
const pushOn = () => !!APNS.kid && fs.existsSync(APNS.file);
function apnsJwt() {
  if (APNS.jwt && now() - APNS.jt < 40 * 60e3) return APNS.jwt;
  const h = Buffer.from(JSON.stringify({ alg: 'ES256', kid: APNS.kid })).toString('base64url');
  const p = Buffer.from(JSON.stringify({ iss: APNS.team, iat: Math.floor(now() / 1000) })).toString('base64url');
  const sig = crypto.sign('sha256', Buffer.from(h + '.' + p), { key: fs.readFileSync(APNS.file), dsaEncoding: 'ieee-p1363' }).toString('base64url');
  APNS.jwt = h + '.' + p + '.' + sig; APNS.jt = now(); return APNS.jwt;
}
function apnsConn(env) {
  const host = env === 'sandbox' ? 'https://api.sandbox.push.apple.com' : 'https://api.push.apple.com';
  let c = APNS.conn[env];
  if (!c || c.closed || c.destroyed) { c = http2.connect(host); c.on('error', () => {}); c.setTimeout(10 * 60e3, () => c.close()); APNS.conn[env] = c; }
  return c;
}
function apnsSend(dev, payload) {
  return new Promise(res => {
    try {
      const st = apnsConn(dev.env).request({ ':method': 'POST', ':path': '/3/device/' + dev.token, authorization: 'bearer ' + apnsJwt(),
        'apns-topic': AUD[0], 'apns-push-type': 'alert', 'apns-priority': '10', 'content-type': 'application/json' });
      let code = 0, out = '';
      st.on('response', h => { code = h[':status']; }); st.on('data', d => out += d);
      st.on('end', () => { if (code === 410 || /BadDeviceToken|Unregistered/.test(out)) q('DELETE FROM devices WHERE token=?').run(dev.token); res(code); });
      st.on('error', () => res(0)); st.end(JSON.stringify(payload));
    } catch (e) { res(0); }
  });
}
// Mitteilungs-Arten, die ein Gerät abbestellt hat (Einstellungen → Mitteilungen von Freunden)
try { db.exec('ALTER TABLE devices ADD COLUMN off TEXT'); } catch {}
const KIND_CAT = { live: 'live', slopes: 'slopes', slopesR: 'slopes', fast: 'fast', day: 'day', post: 'post', group: 'group', accepted: 'accepted', dest: 'dest', pb: 'pb' };
const wants = (d, kind) => { const c = KIND_CAT[kind.split(':')[0]]; return !c || !(d.off || '').split(',').includes(c); };
const PT = {
  accepted: { de: '{n} ist jetzt dein Freund in MetaSnow 🤝', en: '{n} is now your friend on MetaSnow 🤝', fr: '{n} est maintenant ton ami sur MetaSnow 🤝', it: '{n} ora è tuo amico su MetaSnow 🤝' },
  live: { de: '📡 {n} teilt gerade live – schau, wo {n} fährt', en: '📡 {n} is sharing live – see where they ski', fr: '📡 {n} partage sa position en direct', it: '📡 {n} condivide la posizione dal vivo' },
  day: { de: '⛷ {n}: {s} – vergleich dich!', en: '⛷ {n}: {s} – compare your day!', fr: '⛷ {n} : {s} – compare ta journée !', it: '⛷ {n}: {s} – confronta la tua giornata!' },
  post: { de: '{n}: {t}', en: '{n}: {t}', fr: '{n} : {t}', it: '{n}: {t}' },
  group: { de: '{n} hat dich zur Gruppe „{g}“ hinzugefügt 👥', en: '{n} added you to the group “{g}” 👥', fr: '{n} t’a ajouté au groupe « {g} » 👥', it: '{n} ti ha aggiunto al gruppo “{g}” 👥' },
  slopes: { de: '⛷ {n} ist gerade auf der Piste – neidisch? 😎', en: '⛷ {n} is hitting the slopes right now – jealous? 😎', fr: '⛷ {n} est sur les pistes en ce moment – jaloux ? 😎', it: '⛷ {n} è sulle piste proprio ora – invidioso? 😎' },
  slopesR: { de: '⛷ {n} ist gerade auf der Piste in {r} – neidisch? 😎', en: '⛷ {n} is hitting the slopes in {r} right now – jealous? 😎', fr: '⛷ {n} est sur les pistes à {r} en ce moment – jaloux ? 😎', it: '⛷ {n} è sulle piste a {r} proprio ora – invidioso? 😎' },
  dest: { de: '🎯 {n} fährt jetzt zu {d} – Ankunft ca. {t}', en: '🎯 {n} is heading to {d} – arriving around {t}', fr: '🎯 {n} part vers {d} – arrivée vers {t}', it: '🎯 {n} sta andando a {d} – arrivo verso le {t}' },
  fast: { de: '⚡ {n} ist heute am schnellsten: {v} km/h – wer toppt das?', en: '⚡ {n} is fastest today: {v} km/h – who can beat it?', fr: '⚡ {n} est le plus rapide aujourd’hui : {v} km/h – qui fait mieux ?', it: '⚡ {n} è il più veloce oggi: {v} km/h – chi fa meglio?' },
  pb: { de: '🏆 Neuer Rekord von {n}: {s}', en: '🏆 New record for {n}: {s}', fr: '🏆 Nouveau record pour {n} : {s}', it: '🏆 Nuovo record per {n}: {s}' },
  pbMe: { de: '🏆 Neuer persönlicher Rekord: {s}', en: '🏆 New personal best: {s}', fr: '🏆 Nouveau record personnel : {s}', it: '🏆 Nuovo record personale: {s}' },
};
// an alle Freunde von uid (höchstens einmal je Art und Tag, außer Posts)
async function pushFriends(uid, kind, vars, once = true, link = 'friends') {
  if (!pushOn()) return;
  const day = new Date().toISOString().slice(0, 10);
  if (once) { try { q('INSERT INTO pushlog VALUES(?,?,?)').run(uid, kind, day); } catch { return; } }
  let devs = q('SELECT d.* FROM devices d JOIN friends f ON f.b=d.user_id WHERE f.a=?').all(uid);
  // Live-bezogene Nachrichten nur an die, die den Standort auch sehen dürfen (Freigabe an alle oder an eine Gruppe)
  if (/^(live|slopes|fast)/.test(kind)) { const su = q('SELECT * FROM users WHERE id=?').get(uid); devs = devs.filter(d => su && liveVisible(su, d.user_id)); }
  devs = devs.filter(d => wants(d, kind));
  for (const d of devs) {
    const P = PT[kind.split(':')[0]], tpl = (P[d.lang] || P.de);
    const body = tpl.replace(/\{(\w)\}/g, (_, k) => vars[k] ?? '');
    await apnsSend(d, { aps: { alert: { body }, sound: 'default', 'thread-id': 'friends' }, link });
  }
}
async function pushUser(uid, kind, vars) {
  if (!pushOn()) return;
  for (const d of q('SELECT * FROM devices WHERE user_id=?').all(uid).filter(d => wants(d, kind)))
    await apnsSend(d, { aps: { alert: { body: (PT[kind][d.lang] || PT[kind].de).replace(/\{(\w)\}/g, (_, k) => vars[k] ?? '') }, sound: 'default', 'thread-id': 'friends' }, link: 'friends' });
}
route('PUT', '/v1/devices', async (req, u) => {
  const b = await body(req);
  if (!/^[0-9a-f]{32,200}$/i.test(String(b.token || ''))) throw Object.assign(new Error('token'), { code: 400 });
  const off = (Array.isArray(b.off) ? b.off : []).map(x => String(x).replace(/[^a-z]/g, '').slice(0, 12)).filter(Boolean).slice(0, 20).join(',');
  q('INSERT OR REPLACE INTO devices(token,user_id,env,lang,updated,off) VALUES(?,?,?,?,?,?)').run(b.token, u.id, b.env === 'sandbox' ? 'sandbox' : 'prod', clean(b.lang, 2) || 'de', now(), off);
  return { ok: true, push: pushOn() };
});
route('DELETE', '/v1/devices/([0-9a-fA-F]+)', async (req, u, m) => { q('DELETE FROM devices WHERE token=? AND user_id=?').run(m[1], u.id); return { ok: true }; });

route('GET', '/v1/health', async () => ({ ok: true, push: pushOn(), backup: bkCfg() ? { last: BK.last, ok: !BK.err } : false, t: now() }), true);

// ---------- Nächtliches Backup in den Hetzner Object Storage ----------
// Einrichtung einmalig über /setup/backup (Zugangsschlüssel tippt der Betreiber selbst ein; gespeichert in /data/backup.json, nur für root lesbar).
// Ablage im Bucket unter metasnow-backup/:
//   db/tag-<Mo..So>.db.gz   – Datenbank, 7 Tage rollierend
//   db/monat-<01..12>.db.gz – Datenbank, 12 Monate rollierend
//   img/<Datei>             – Profil- und Post-Bilder (neue werden ergänzt, gelöschte auch im Backup entfernt)
// Wiederherstellen: Datei laden, entpacken (gunzip) und als /srv/metasnow/data/metasnow.db einsetzen, Bilder nach data/img.
const BKF = path.join(DATA, 'backup.json');
const bkCfg = () => { try { return JSON.parse(fs.readFileSync(BKF, 'utf8')); } catch { return null; } };
const BK = { last: 0, err: '', running: false };
try { Object.assign(BK, JSON.parse(fs.readFileSync(path.join(DATA, 'backup-state.json'), 'utf8'))); BK.running = false; } catch {}
const shaHex = b => crypto.createHash('sha256').update(b).digest('hex');
const hmac = (k, m) => crypto.createHmac('sha256', k).update(m).digest();
function s3(cfg, method, key, buf) {
  return new Promise((res, rej) => {
    const host = cfg.bucket + '.' + cfg.endpoint, p = '/' + key.split('/').map(encodeURIComponent).join('/');
    const amz = new Date().toISOString().replace(/[:-]|\.\d{3}/g, ''), day = amz.slice(0, 8), ph = shaHex(buf || '');
    const h = { host, 'x-amz-content-sha256': ph, 'x-amz-date': amz }, sh = Object.keys(h).sort();
    const canon = [method, p, '', ...sh.map(k => k + ':' + h[k]), '', sh.join(';'), ph].join('\n');
    const scope = `${day}/${cfg.region}/s3/aws4_request`;
    let k = hmac('AWS4' + cfg.sk, day); k = hmac(k, cfg.region); k = hmac(k, 's3'); k = hmac(k, 'aws4_request');
    h.authorization = `AWS4-HMAC-SHA256 Credential=${cfg.ak}/${scope}, SignedHeaders=${sh.join(';')}, Signature=${hmac(k, ['AWS4-HMAC-SHA256', amz, scope, shaHex(canon)].join('\n')).toString('hex')}`;
    const rq = https.request({ host, path: p, method, headers: { ...h, 'content-length': buf ? buf.length : 0 }, timeout: 120e3 }, r => {
      let out = ''; r.on('data', d => out += d); r.on('end', () => r.statusCode < 300 ? res(r.statusCode) : rej(new Error('Object Storage ' + r.statusCode + ' ' + out.slice(0, 200))));
    });
    rq.on('error', rej); rq.on('timeout', () => rq.destroy(new Error('Zeitüberschreitung'))); rq.end(buf || undefined);
  });
}
async function backupNow() {
  const cfg = bkCfg(); if (!cfg || BK.running) return;
  BK.running = true;
  const tmp = path.join(DATA, 'backup-tmp.db');
  try {
    fs.rmSync(tmp, { force: true });
    db.exec(`VACUUM INTO '${tmp.replace(/'/g, "''")}'`);                 // konsistente Kopie im laufenden Betrieb
    const gz = zlib.gzipSync(fs.readFileSync(tmp), { level: 9 }); fs.rmSync(tmp, { force: true });
    const d = new Date(), wd = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'][d.getUTCDay()], mo = String(d.getUTCMonth() + 1).padStart(2, '0');
    await s3(cfg, 'PUT', 'metasnow-backup/db/tag-' + wd + '.db.gz', gz);
    if (BK.month !== mo + d.getUTCFullYear()) { await s3(cfg, 'PUT', 'metasnow-backup/db/monat-' + mo + '.db.gz', gz); BK.month = mo + d.getUTCFullYear(); }
    // Bilder: neue hochladen, gelöschte entfernen
    const manF = path.join(DATA, 'backup-img.json'); let man = []; try { man = JSON.parse(fs.readFileSync(manF, 'utf8')); } catch {}
    const have = new Set(fs.readdirSync(path.join(DATA, 'img')).filter(f => /^[\w-]+\.jpg$/.test(f))), had = new Set(man);
    for (const f of have) if (!had.has(f)) { await s3(cfg, 'PUT', 'metasnow-backup/img/' + f, fs.readFileSync(path.join(DATA, 'img', f))); man.push(f); }
    for (const f of had) if (!have.has(f)) { await s3(cfg, 'DELETE', 'metasnow-backup/img/' + f).catch(() => {}); man = man.filter(x => x !== f); }
    fs.writeFileSync(manF, JSON.stringify(man));
    BK.last = Date.now(); BK.err = ''; BK.size = gz.length;
  } catch (e) { BK.err = String(e.message || e).slice(0, 300); console.error('Backup', BK.err); }
  finally { BK.running = false; fs.rmSync(tmp, { force: true }); fs.writeFileSync(path.join(DATA, 'backup-state.json'), JSON.stringify({ last: BK.last, err: BK.err, month: BK.month, size: BK.size })); }
}
// jede Nacht gegen 3 Uhr (UTC) – und gleich nach dem Start, falls das letzte Backup älter als 26 h ist
setInterval(() => { if (bkCfg() && new Date().getUTCHours() === 2 && Date.now() - BK.last > 20 * 3600e3) backupNow(); }, 10 * 60e3);
setTimeout(() => { if (bkCfg() && Date.now() - BK.last > 26 * 3600e3) backupNow(); }, 60e3);

const BK_HTML = `<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MetaSnow – Backup einrichten</title>
<style>body{margin:0;background:#0b1726;color:#eaf3ff;font:16px/1.5 -apple-system,system-ui,sans-serif}main{max-width:480px;margin:0 auto;padding:36px 20px}
h1{font-size:24px}label{display:block;margin:14px 0 6px;color:#9fb3c8}input,select{width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:1px solid #2c4560;background:#10223a;color:#eaf3ff;font-size:16px}
button{margin-top:20px;width:100%;padding:14px;border:0;border-radius:12px;background:#7cc4ff;color:#06121f;font-weight:700;font-size:17px}#m{margin-top:16px}small{color:#9fb3c8}</style></head>
<body><main><h1>💾 Backup einrichten</h1><p>Jede Nacht sichert MetaSnow die Freunde-Datenbank und die Bilder in deinen Hetzner Object Storage. Die Daten aus der Hetzner Console (Object Storage → Bucket bzw. „Zugangsdaten“).</p>
<label>Standort</label><select id="r"><option value="fsn1">Falkenstein (fsn1)</option><option value="nbg1">Nürnberg (nbg1)</option><option value="hel1">Helsinki (hel1)</option></select>
<label>Bucket-Name</label><input id="b" autocapitalize="off" autocomplete="off">
<label>Access Key</label><input id="a" autocapitalize="off" autocomplete="off">
<label>Secret Key</label><input id="s" type="password" autocomplete="off">
<button id="go">Speichern &amp; Test-Backup machen</button><div id="m"></div><p><small>Tipp: in der Hetzner Console neue Zugangsdaten nur für dieses Backup anlegen.</small></p></main><script>
const $=i=>document.getElementById(i);$('go').onclick=async()=>{$('m').textContent='Teste Zugang …';
const r=await fetch('/v1/setup/backup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({region:$('r').value,bucket:$('b').value.trim(),ak:$('a').value.trim(),sk:$('s').value.trim()})});
const j=await r.json().catch(()=>({}));$('m').innerHTML=r.ok?'✅ Fertig – erstes Backup läuft, danach jede Nacht. Diese Seite ist jetzt geschlossen.':'⚠ '+(j.error||r.status)};</script></body></html>`;
route('GET', '/setup/backup', async (req, u, m, res) => {
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(bkCfg() ? '<p style="font:16px system-ui">✅ Backup ist eingerichtet' + (BK.last ? ' – letztes: ' + new Date(BK.last).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : '') + (BK.err ? ' – Fehler: ' + BK.err.replace(/</g, '') : '') + '</p>' : BK_HTML);
}, true);
route('POST', '/v1/setup/backup', async (req) => {
  if (bkCfg()) throw Object.assign(new Error('schon eingerichtet'), { code: 409 });
  const b = await body(req, 5e3);
  const cfg = { region: ['fsn1', 'nbg1', 'hel1'].includes(b.region) ? b.region : 'fsn1', bucket: String(b.bucket || '').trim(), ak: String(b.ak || '').trim(), sk: String(b.sk || '').trim() };
  if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(cfg.bucket)) throw Object.assign(new Error('Bucket-Name ungültig'), { code: 400 });
  if (!/^[A-Za-z0-9]{10,64}$/.test(cfg.ak) || cfg.sk.length < 16 || cfg.sk.length > 128) throw Object.assign(new Error('Zugangsschlüssel unvollständig'), { code: 400 });
  cfg.endpoint = cfg.region + '.your-objectstorage.com';
  try { await s3(cfg, 'PUT', 'metasnow-backup/test.txt', Buffer.from('MetaSnow Backup-Test ' + new Date().toISOString())); }
  catch (e) { throw Object.assign(new Error('Zugang klappt nicht: ' + e.message), { code: 400 }); }
  await s3(cfg, 'DELETE', 'metasnow-backup/test.txt').catch(() => {});
  fs.writeFileSync(BKF, JSON.stringify(cfg), { mode: 0o600 });
  backupNow();
  return { ok: true };
}, true);


// ---------- Einmalige Einrichtung des Push-Schlüssels ----------
// Seite /setup/apns: Schlüssel-Datei (.p8) aus dem Apple-Developer-Konto hochladen. Funktioniert nur, solange noch kein Schlüssel
// hinterlegt ist, und nur mit einem Schlüssel, den Apple für dieses Team (B46S6G6CSV) annimmt – danach ist die Seite zu.
const SETUP_HTML = `<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MetaSnow – Push einrichten</title>
<style>body{margin:0;background:#0b1726;color:#eaf3ff;font:16px/1.5 -apple-system,system-ui,sans-serif}main{max-width:460px;margin:0 auto;padding:36px 20px}
h1{font-size:24px}label{display:block;margin:16px 0 6px;color:#9fb3c8}input{width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:1px solid #2c4560;background:#10223a;color:#eaf3ff;font-size:16px}
button{margin-top:20px;width:100%;padding:14px;border:0;border-radius:12px;background:#7cc4ff;color:#06121f;font-weight:700;font-size:17px}#m{margin-top:16px}</style></head>
<body><main><h1>🔔 Push-Nachrichten einrichten</h1><p>Schlüssel-Datei <b>AuthKey_XXXXXXXXXX.p8</b> aus dem Apple-Developer-Konto wählen. Die Schlüssel-ID steht im Dateinamen und wird automatisch übernommen.</p>
<label>Schlüssel-Datei (.p8)</label><input type="file" id="f" accept=".p8"><label>Schlüssel-ID (10 Zeichen)</label><input id="k" maxlength="10" autocapitalize="characters">
<button id="b">Speichern &amp; bei Apple prüfen</button><div id="m"></div></main><script>
const $=i=>document.getElementById(i);$('f').onchange=()=>{const n=($('f').files[0]||{}).name||'';const m=n.match(/AuthKey_([A-Z0-9]{10})/);if(m)$('k').value=m[1]};
$('b').onclick=async()=>{const f=$('f').files[0];if(!f){$('m').textContent='Bitte Datei wählen.';return}$('m').textContent='Prüfe bei Apple …';
const r=await fetch('/v1/setup/apns',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kid:$('k').value.trim(),p8:await f.text()})});
const j=await r.json().catch(()=>({}));$('m').innerHTML=r.ok?'✅ Fertig – Push-Nachrichten sind aktiv. Diese Seite ist jetzt geschlossen.':'⚠ '+(j.error||r.status)};</script></body></html>`;
route('GET', '/setup/apns', async (req, u, m, res) => {
  if (pushOn()) { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end('<p style="font:16px system-ui">✅ Push-Schlüssel ist schon eingerichtet.</p>'); }
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' }); res.end(SETUP_HTML);
}, true);
route('POST', '/v1/setup/apns', async (req) => {
  if (pushOn()) throw Object.assign(new Error('schon eingerichtet'), { code: 409 });
  const b = await body(req, 20e3);
  const kid = String(b.kid || '').trim().toUpperCase(), p8 = String(b.p8 || '');
  if (!/^[A-Z0-9]{10}$/.test(kid)) throw Object.assign(new Error('Schlüssel-ID: 10 Zeichen'), { code: 400 });
  if (!/-----BEGIN PRIVATE KEY-----[\s\S]+-----END PRIVATE KEY-----/.test(p8) || p8.length > 2000) throw Object.assign(new Error('keine .p8-Schlüsseldatei'), { code: 400 });
  try { crypto.createPrivateKey(p8); } catch { throw Object.assign(new Error('Schlüssel nicht lesbar'), { code: 400 }); }
  // bei Apple prüfen: mit einer Fantasie-Gerätekennung antwortet Apple „BadDeviceToken“, wenn der Schlüssel stimmt
  const tmp = path.join(DATA, 'apns.p8.neu'); fs.writeFileSync(tmp, p8, { mode: 0o600 });
  const old = { kid: APNS.kid, file: APNS.file }; APNS.kid = kid; APNS.file = tmp; APNS.jwt = null;
  const reason = await new Promise(resv => {
    try {
      const st = apnsConn('sandbox').request({ ':method': 'POST', ':path': '/3/device/' + '0'.repeat(64), authorization: 'bearer ' + apnsJwt(),
        'apns-topic': AUD[0], 'apns-push-type': 'alert', 'content-type': 'application/json' });
      let out = ''; st.on('data', d => out += d); st.on('end', () => { try { resv(JSON.parse(out).reason || 'ok'); } catch { resv('?'); } });
      st.on('error', e => resv('Netz: ' + e.message)); st.end(JSON.stringify({ aps: { alert: 'test' } }));
    } catch (e) { resv('Fehler: ' + e.message); }
  });
  if (reason !== 'BadDeviceToken') {
    fs.rmSync(tmp, { force: true }); APNS.kid = old.kid; APNS.file = old.file; APNS.jwt = null;
    throw Object.assign(new Error('Apple lehnt den Schlüssel ab (' + reason + '). Richtige Datei und Schlüssel-ID?'), { code: 400 });
  }
  fs.renameSync(tmp, old.file); APNS.file = old.file; APNS.jwt = null;
  fs.writeFileSync(path.join(DATA, 'apns.json'), JSON.stringify({ kid }));
  return { ok: true };
}, true);


route('POST', '/v1/auth/apple', async (req) => {
  const b = await body(req);
  const sub = await verifyApple(b.identityToken).catch(e => { throw Object.assign(new Error('Anmeldung ungültig (' + e.message + ')'), { code: 401 }); });
  let u = q('SELECT * FROM users WHERE apple_sub=?').get(sub);
  if (!u) u = q('SELECT * FROM users WHERE id=?').get(createUser(sub, b.name));
  return { token: newSession(u.id), me: me(u) };
}, true);

route('POST', '/v1/auth/dev', async (req) => {   // nur zum Testen, wenn DEV_KEY gesetzt ist
  const b = await body(req);
  if (!DEV_KEY || b.key !== DEV_KEY) throw Object.assign(new Error('aus'), { code: 404 });
  const sub = 'dev:' + clean(b.sub, 40);
  let u = q('SELECT * FROM users WHERE apple_sub=?').get(sub);
  if (!u) u = q('SELECT * FROM users WHERE id=?').get(createUser(sub, b.name));
  return { token: newSession(u.id), me: me(u) };
}, true);

route('GET', '/v1/me', async (req, u) => me(u));
route('PATCH', '/v1/me', async (req, u) => {
  const b = await body(req);
  if (b.name != null) q('UPDATE users SET name=? WHERE id=?').run(clean(b.name, 40) || 'Skifahrer', u.id);
  if (b.emoji != null) q('UPDATE users SET emoji=? WHERE id=?').run(clean(b.emoji, 8) || '⛷️', u.id);
  return me(q('SELECT * FROM users WHERE id=?').get(u.id));
});
// Profilbild (JPEG, quadratisch, bis 300 kB) – sehen nur Freunde
route('PUT', '/v1/me/avatar', async (req, u) => {
  const b = await body(req, 500e3);
  const buf = Buffer.from(String(b.image || '').replace(/^data:image\/jpeg;base64,/, ''), 'base64');
  if (buf.length > 300e3 || buf[0] !== 0xff || buf[1] !== 0xd8) throw Object.assign(new Error('Bild: nur JPEG bis 300 kB'), { code: 400 });
  if (u.avatar) fs.rmSync(path.join(DATA, 'img', u.avatar), { force: true });
  const f = 'a' + rid(10) + '.jpg'; fs.writeFileSync(path.join(DATA, 'img', f), buf);
  q('UPDATE users SET avatar=? WHERE id=?').run(f, u.id);
  return me(q('SELECT * FROM users WHERE id=?').get(u.id));
});
route('DELETE', '/v1/me/avatar', async (req, u) => {
  if (u.avatar) fs.rmSync(path.join(DATA, 'img', u.avatar), { force: true });
  q('UPDATE users SET avatar=NULL WHERE id=?').run(u.id);
  return me(q('SELECT * FROM users WHERE id=?').get(u.id));
});
route('GET', '/v1/avatar/(a[A-Za-z0-9_-]+\\.jpg)', async (req, u, m, res) => {
  const o = q('SELECT id FROM users WHERE avatar=?').get(m[1]);
  if (!o || (o.id !== u.id && !isFriend(u.id, o.id))) throw Object.assign(new Error('nicht gefunden'), { code: 404 });
  res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': 'private, max-age=604800', 'Access-Control-Allow-Origin': '*' });
  res.end(fs.readFileSync(path.join(DATA, 'img', m[1])));
  return undefined;
});

// Konto vollständig löschen (Apple-Vorgabe): alle Daten, Bilder, Sitzungen
route('DELETE', '/v1/me', async (req, u) => {
  for (const p of q('SELECT img FROM posts WHERE user_id=? AND img IS NOT NULL').all(u.id)) fs.rmSync(path.join(DATA, 'img', p.img), { force: true });
  if (u.avatar) fs.rmSync(path.join(DATA, 'img', u.avatar), { force: true });
  q('DELETE FROM friends WHERE b=?').run(u.id);
  q('DELETE FROM users WHERE id=?').run(u.id);
  return { deleted: true };
});
route('POST', '/v1/logout', async (req, u) => { q('DELETE FROM sessions WHERE hash=?').run(sha(req.headers.authorization.slice(7))); return { ok: true }; });

// Freigabe: off | today (bis Mitternacht, Gerät schickt Ende mit) | always (dauerhaft, ausdrücklich zugestimmt) | after (nur fertige Skitage)
route('PUT', '/v1/share', async (req, u) => {
  const b = await body(req);
  if (!['off', 'today', 'always', 'after'].includes(b.mode)) throw Object.assign(new Error('mode'), { code: 400 });
  const until = b.mode === 'today' ? Math.min(now() + 26 * 3600e3, num(b.until, now(), now() + 26 * 3600e3) ?? now() + 12 * 3600e3) : 0;
  const to = Array.isArray(b.to) ? b.to.filter(x => typeof x === 'string' && (x.startsWith('g:') ? q('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?').get(x.slice(2), u.id) : isFriend(u.id, x))).slice(0, 200) : 'all';
  q('UPDATE users SET share_mode=?, share_until=?, share_to=? WHERE id=?').run(b.mode, until, JSON.stringify(to), u.id);
  if (b.mode === 'off' || b.mode === 'after') { q('DELETE FROM live WHERE user_id=?').run(u.id); q('DELETE FROM dests WHERE user_id=?').run(u.id); }
  if ((b.mode === 'today' || b.mode === 'always') && u.share_mode !== b.mode) pushFriends(u.id, 'live', { n: u.name }).catch(() => {});
  return me(q('SELECT * FROM users WHERE id=?').get(u.id));
});

// Einladungen
route('POST', '/v1/invites', async (req, u) => {
  const code = rid(6).replace(/[-_]/g, 'x');
  q('INSERT INTO invites VALUES(?,?,?,?)').run(code, u.id, now(), now() + 7 * 864e5);
  return { code, url: PUBLIC_URL + '?c=' + code, expires: now() + 7 * 864e5 };
});
route('GET', '/v1/invites/([A-Za-z0-9]+)', async (req, u, m) => {
  const i = q('SELECT i.*, u.name, u.emoji FROM invites i JOIN users u ON u.id=i.user_id WHERE code=? AND expires>?').get(m[1], now());
  if (!i) throw Object.assign(new Error('Einladung abgelaufen oder unbekannt'), { code: 404 });
  return { from: { name: i.name, emoji: i.emoji } };
}, true);
route('POST', '/v1/invites/([A-Za-z0-9]+)/accept', async (req, u, m) => {
  const i = q('SELECT * FROM invites WHERE code=? AND expires>?').get(m[1], now());
  if (!i) throw Object.assign(new Error('Einladung abgelaufen oder unbekannt'), { code: 404 });
  if (i.user_id === u.id) throw Object.assign(new Error('Das ist deine eigene Einladung'), { code: 400 });
  if (q('SELECT 1 FROM blocks WHERE (a=? AND b=?) OR (a=? AND b=?)').get(i.user_id, u.id, u.id, i.user_id)) throw Object.assign(new Error('nicht möglich'), { code: 403 });
  const t = now();
  q('INSERT OR IGNORE INTO friends VALUES(?,?,?)').run(u.id, i.user_id, t);
  q('INSERT OR IGNORE INTO friends VALUES(?,?,?)').run(i.user_id, u.id, t);
  const f = q('SELECT id,name,emoji FROM users WHERE id=?').get(i.user_id);
  pushUser(i.user_id, 'accepted', { n: u.name }).catch(() => {});
  return { friend: f };
});


// ---------- Gruppen (z. B. „Familie“, „Freunde 1“) ----------
// Eine Gruppe legt man aus seinen Freunden an; alle Mitglieder sehen die Gruppe (Filter für Karte, Rangliste, Vergleich)
// und man kann den Standort nur mit einer Gruppe teilen. Live sieht man weiterhin nur Freunde bzw. wer mit einem teilt.
function groupOut(g, uid) {
  const mem = q('SELECT u.id,u.name,u.emoji,u.avatar FROM group_members m JOIN users u ON u.id=m.user_id WHERE m.group_id=? ORDER BY u.name').all(g.id);
  return { id: g.id, name: g.name, emoji: g.emoji, owner: g.owner, mine: g.owner === uid, members: mem.map(x => ({ id: x.id, name: x.name, emoji: x.emoji, avatar: av(x), friend: x.id === uid || isFriend(uid, x.id), me: x.id === uid })) };
}
route('GET', '/v1/groups', async (req, u) => q('SELECT g.* FROM groups g JOIN group_members m ON m.group_id=g.id WHERE m.user_id=? ORDER BY g.created').all(u.id).map(g => groupOut(g, u.id)));
route('POST', '/v1/groups', async (req, u) => {
  const b = await body(req);
  const name = clean(b.name, 40); if (!name) throw Object.assign(new Error('Name fehlt'), { code: 400 });
  if (q('SELECT COUNT(*) n FROM groups WHERE owner=?').get(u.id).n >= 20) throw Object.assign(new Error('höchstens 20 Gruppen'), { code: 400 });
  const id = rid(10);
  q('INSERT INTO groups VALUES(?,?,?,?,?)').run(id, u.id, name, clean(b.emoji, 8) || '👥', now());
  q('INSERT INTO group_members VALUES(?,?)').run(id, u.id);
  for (const m of (Array.isArray(b.members) ? b.members : []).slice(0, 100)) if (isFriend(u.id, m)) { q('INSERT OR IGNORE INTO group_members VALUES(?,?)').run(id, m); pushUser(m, 'group', { n: u.name, g: name }).catch(() => {}); }
  return groupOut(q('SELECT * FROM groups WHERE id=?').get(id), u.id);
});
route('PATCH', '/v1/groups/([A-Za-z0-9_-]+)', async (req, u, m) => {
  const g = q('SELECT * FROM groups WHERE id=?').get(m[1]);
  if (!g || g.owner !== u.id) throw Object.assign(new Error('nur der Ersteller kann die Gruppe ändern'), { code: 403 });
  const b = await body(req);
  if (b.name) q('UPDATE groups SET name=? WHERE id=?').run(clean(b.name, 40), g.id);
  if (b.emoji) q('UPDATE groups SET emoji=? WHERE id=?').run(clean(b.emoji, 8), g.id);
  if (Array.isArray(b.members)) {
    const want = new Set(b.members.filter(x => isFriend(u.id, x)).slice(0, 100)); want.add(u.id);
    const have = new Set(q('SELECT user_id FROM group_members WHERE group_id=?').all(g.id).map(x => x.user_id));
    for (const x of have) if (!want.has(x)) q('DELETE FROM group_members WHERE group_id=? AND user_id=?').run(g.id, x);
    for (const x of want) if (!have.has(x)) { q('INSERT OR IGNORE INTO group_members VALUES(?,?)').run(g.id, x); pushUser(x, 'group', { n: u.name, g: clean(b.name, 40) || g.name }).catch(() => {}); }
  }
  return groupOut(q('SELECT * FROM groups WHERE id=?').get(g.id), u.id);
});
// Ersteller löscht die Gruppe, Mitglieder verlassen sie
route('DELETE', '/v1/groups/([A-Za-z0-9_-]+)', async (req, u, m) => {
  const g = q('SELECT * FROM groups WHERE id=?').get(m[1]);
  if (!g) return { ok: true };
  if (g.owner === u.id) q('DELETE FROM groups WHERE id=?').run(g.id); else q('DELETE FROM group_members WHERE group_id=? AND user_id=?').run(g.id, u.id);
  return { ok: true };
});
route('GET', '/v1/friends', async (req, u) => {
  const rows = q(`SELECT u.id,u.name,u.emoji,u.avatar,u.share_mode,u.share_until,u.share_to,f.created FROM friends f JOIN users u ON u.id=f.b WHERE f.a=? ORDER BY u.name`).all(u.id);
  return rows.map(r => ({ id: r.id, name: r.name, emoji: r.emoji, avatar: av(r), since: r.created, sharesLive: liveVisible(r, u.id), shareMode: r.share_mode }));
});
route('DELETE', '/v1/friends/([A-Za-z0-9_-]+)', async (req, u, m) => {
  q('DELETE FROM friends WHERE (a=? AND b=?) OR (a=? AND b=?)').run(u.id, m[1], m[1], u.id);
  return { ok: true };
});
route('POST', '/v1/block/([A-Za-z0-9_-]+)', async (req, u, m) => {
  q('DELETE FROM friends WHERE (a=? AND b=?) OR (a=? AND b=?)').run(u.id, m[1], m[1], u.id);
  q('INSERT OR IGNORE INTO blocks VALUES(?,?,?)').run(u.id, m[1], now());
  return { ok: true };
});
route('POST', '/v1/report', async (req, u) => {
  const b = await body(req);
  q('INSERT INTO reports(by_user,about_user,post_id,reason,t) VALUES(?,?,?,?,?)').run(u.id, clean(b.user, 20), clean(b.post, 20), clean(b.reason, 500), now());
  return { ok: true };
});

// Live-Standort (nur während einer Freigabe „heute“/„dauerhaft“)
route('POST', '/v1/live', async (req, u) => {
  if (!(u.share_mode === 'always' || (u.share_mode === 'today' && u.share_until > now()))) return { stored: false, reason: 'Freigabe aus' };
  const b = await body(req);
  const lat = num(b.lat, -90, 90), lon = num(b.lon, -180, 180);
  if (lat == null || lon == null) throw Object.assign(new Error('Position'), { code: 400 });
  // Kennzahlen des laufenden Tages – Freunde sehen sie live (wer war heute am schnellsten …)
  let st = null;
  if (b.stats && typeof b.stats === 'object') {
    const x = b.stats; st = { runs: num(x.runs, 0, 999), km: num(x.km, 0, 999), vert: num(x.vert, 0, 99999), vmax: num(x.vmax, 0, 250), lastV: num(x.lastV, 0, 250), lifts: num(x.lifts, 0, 999), date: clean(x.date, 10) };
  }
  const prev = q('SELECT stats FROM live WHERE user_id=?').get(u.id);
  q('INSERT OR REPLACE INTO live(user_id,t,lat,lon,alt,spd,acc,state,resort,stats) VALUES(?,?,?,?,?,?,?,?,?,?)').run(u.id, now(), lat, lon, num(b.alt, -500, 9000), num(b.spd, 0, 100), num(b.acc, 0, 5000), clean(b.state, 10), clean(b.resort, 60), st ? JSON.stringify(st) : (prev && prev.stats) || null);
  // Erste Liftfahrt oder Abfahrt des Tages → „… ist gerade auf der Piste – neidisch?“ (einmal pro Tag; pushlog verhindert Wiederholung)
  if (b.state === 'lift' || b.state === 'run') {
    let first = false; try { q('INSERT INTO pushlog VALUES(?,?,?)').run(u.id, 'slopes', new Date().toISOString().slice(0, 10)); first = true; } catch {}
    const rs = clean(b.resort, 60);
    if (first) pushFriends(u.id, rs ? 'slopesR' : 'slopes', { n: u.name, r: rs }, false, 'friends').catch(() => {});
  }
  // Neue Tagesbestzeit in der Freundesgruppe → kurze Mitteilung an die Freunde (höchstens alle 2 h je Person)
  if (st && st.vmax >= 40) {
    let pv = 0; try { pv = JSON.parse((prev && prev.stats) || '{}').vmax || 0; } catch {}
    if (st.vmax > pv) {
      let best = 0;
      for (const id of friendIds(u.id)) {
        const l = q('SELECT stats,t FROM live WHERE user_id=?').get(id);
        if (!l || !l.stats || now() - l.t > 14 * 3600e3) continue;
        try { const o = JSON.parse(l.stats); if (o.date === st.date) best = Math.max(best, o.vmax || 0); } catch {}
      }
      if (best > 0 && st.vmax > best && pv <= best) pushFriends(u.id, 'fast:' + Math.floor(now() / 7200e3), { n: u.name, v: Math.round(st.vmax) }).catch(() => {});
    }
  }
  return { stored: true };
});

// ---------- Ziel teilen: „Ben fährt jetzt zur Ulmer Hütte – Ankunft ca. 12:40“ ----------
// Nur mit Live-Freigabe sichtbar; die Ankunftszeit rechnen die Geräte der Freunde laufend aus dem echten Tempo neu.
route('PUT', '/v1/dest', async (req, u) => {
  if (!(u.share_mode === 'always' || (u.share_mode === 'today' && u.share_until > now()))) throw Object.assign(new Error('Erst den Standort teilen'), { code: 400 });
  const b = await body(req, 200e3);
  const lat = num(b.lat, -90, 90), lon = num(b.lon, -180, 180); if (lat == null || lon == null) throw Object.assign(new Error('Ziel'), { code: 400 });
  const sec = Math.round(num(b.sec, 0, 6 * 3600) || 0), name = clean(b.name, 60), route = typeof b.route === 'string' ? b.route.slice(0, 150e3) : null;
  q('INSERT OR REPLACE INTO dests VALUES(?,?,?,?,?,?,?)').run(u.id, now(), lat, lon, name, sec, route);
  // Freunde, die gerade in der Nähe des Ziels unterwegs sind (≤ 15 km, Position der letzten 30 min), bekommen eine Mitteilung
  const near = [];
  for (const id of friendIds(u.id)) {
    if (!liveVisible(u, id)) continue;
    const l = q('SELECT lat,lon,t FROM live WHERE user_id=?').get(id);
    if (!l || now() - l.t > 30 * 60e3) continue;
    const k = Math.PI / 180, dx = (l.lon - lon) * Math.cos(lat * k) * 111.32, dy = (l.lat - lat) * 110.57;
    if (Math.hypot(dx, dy) <= 15) near.push(id);
  }
  if (near.length && pushOn()) {
    const at = new Date(now() + sec * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Berlin' });
    for (const d of q(`SELECT * FROM devices WHERE user_id IN (${near.map(() => '?').join(',')})`).all(...near).filter(d => wants(d, 'dest'))) {
      const body = (PT.dest[d.lang] || PT.dest.de).replace(/\{(\w)\}/g, (_, k) => ({ n: u.name, d: name || '📍', t: at })[k] ?? '');
      apnsSend(d, { aps: { alert: { body }, sound: 'default', 'thread-id': 'friends' }, link: 'friends' }).catch(() => {});
    }
  }
  return { lat, lon, name, sec, start: now(), notified: near.length };
});
route('DELETE', '/v1/dest', async (req, u) => { q('DELETE FROM dests WHERE user_id=?').run(u.id); return { ok: true }; });
// Tracker aus → Position sofort weg (nur wer den Tracker an hat, ist für Freunde sichtbar); Tageskennzahlen bleiben für die Rangliste
route('POST', '/v1/live/stop', async (req, u) => { q("UPDATE live SET lat=NULL, lon=NULL, state='off' WHERE user_id=?").run(u.id); q('DELETE FROM dests WHERE user_id=?').run(u.id); return { ok: true }; });
route('GET', '/v1/live', async (req, u) => {
  const out = [];
  for (const id of friendIds(u.id)) {
    const f = q('SELECT * FROM users WHERE id=?').get(id), l = q('SELECT * FROM live WHERE user_id=?').get(id);
    if (!f || !l || !liveVisible(f, u.id) || now() - l.t > 14 * 3600e3) continue;
    let stats = null; try { stats = l.stats ? JSON.parse(l.stats) : null; } catch {}
    const fresh = now() - l.t <= 30 * 60e3 && l.lat != null;  // Position nur 30 min zeigen (und nur solange der Tracker läuft), Tageskennzahlen den ganzen Tag
    if (!fresh && !stats) continue;
    const ds = fresh ? q('SELECT * FROM dests WHERE user_id=?').get(id) : null;
    const dest = ds && now() - ds.t < Math.max(3 * 3600e3, ds.sec * 3000) ? { lat: ds.lat, lon: ds.lon, name: ds.name, sec: ds.sec, start: ds.t, route: ds.route } : null;
    out.push({ id, name: f.name, emoji: f.emoji, avatar: av(f), t: l.t, lat: fresh ? l.lat : null, lon: fresh ? l.lon : null, alt: l.alt, spd: l.spd, state: fresh ? l.state : null, resort: l.resort, stats, dest });
  }
  // eigene Tageskennzahlen (für die Live-Rangliste), nur auf Wunsch
  if (new URL(req.url, 'http://x').searchParams.get('me') === '1') {
    const l = q('SELECT stats,t,resort FROM live WHERE user_id=?').get(u.id);
    let stats = null; try { stats = l && l.stats ? JSON.parse(l.stats) : null; } catch {}
    if (stats && now() - l.t <= 14 * 3600e3) out.push({ id: u.id, me: true, name: u.name, emoji: u.emoji, avatar: av(u), t: l.t, lat: null, lon: null, resort: l.resort, stats });
  }
  return out;
});

// ---------- Treffen in der Mitte: „Lasse will sich mit dir treffen – an der Gampen-Hütte“ ----------
// Vorschlag an einen Freund (Punkt + Name + geschätzte Minuten beider), Push an ihn; er nimmt an oder lehnt ab → Push zurück.
// Offene Treffen gelten 3 h. Beide sehen sich nur, wenn sie ihren Standort teilen (wie sonst auch).
db.exec(`CREATE TABLE IF NOT EXISTS meets(id TEXT PRIMARY KEY, a TEXT REFERENCES users(id) ON DELETE CASCADE, b TEXT REFERENCES users(id) ON DELETE CASCADE,
  t INTEGER, lat REAL, lon REAL, name TEXT, ta INTEGER, tb INTEGER, st TEXT DEFAULT 'ask', rt INTEGER)`);
Object.assign(PT, {
  meet: { de: '🤝 {n} will sich mit dir treffen: {d} – für dich ca. {m} min. Antippen zum Ansehen', en: '🤝 {n} wants to meet you: {d} – about {m} min for you. Tap to view', fr: '🤝 {n} veut te retrouver : {d} – env. {m} min pour toi. Touche pour voir', it: '🤝 {n} vuole incontrarti: {d} – circa {m} min per te. Tocca per vedere' },
  meetOk: { de: '✅ {n} kommt zum Treffpunkt {d}', en: '✅ {n} is on the way to {d}', fr: '✅ {n} arrive au point de rendez-vous {d}', it: '✅ {n} sta arrivando a {d}' },
  meetNo: { de: '{n} schafft es gerade nicht zum Treffpunkt {d}', en: '{n} can’t make it to {d} right now', fr: '{n} ne peut pas venir à {d} pour l’instant', it: '{n} non riesce ad arrivare a {d} ora' },
});
async function pushMeet(uid, kind, vars, link) {
  if (!pushOn()) return;
  for (const d of q('SELECT * FROM devices WHERE user_id=?').all(uid)) {
    const body = (PT[kind][d.lang] || PT[kind].de).replace(/\{(\w)\}/g, (_, k) => vars[k] ?? '');
    apnsSend(d, { aps: { alert: { body }, sound: 'default', 'thread-id': 'meet' }, link }).catch(() => {});
  }
}
const meetOut = (x, uid) => { const other = q('SELECT * FROM users WHERE id=?').get(x.a === uid ? x.b : x.a);
  return { id: x.id, mine: x.a === uid, other: other ? { id: other.id, name: other.name, emoji: other.emoji, avatar: av(other) } : null, t: x.t, lat: x.lat, lon: x.lon, name: x.name, ta: x.ta, tb: x.tb, st: x.st, rt: x.rt }; };
route('POST', '/v1/meet', async (req, u) => {
  const b = await body(req, 20e3), to = clean(b.to, 40);
  if (!isFriend(u.id, to)) throw Object.assign(new Error('kein Freund'), { code: 403 });
  const lat = num(b.lat, -90, 90), lon = num(b.lon, -180, 180); if (lat == null || lon == null) throw Object.assign(new Error('Treffpunkt'), { code: 400 });
  if (q('SELECT COUNT(*) n FROM meets WHERE a=? AND t>?').get(u.id, now() - 3600e3).n > 20) throw Object.assign(new Error('zu viele Treffen'), { code: 429 });
  q("UPDATE meets SET st='off' WHERE a=? AND b=? AND st IN ('ask','ok')").run(u.id, to);   // altes Treffen mit derselben Person ersetzen
  const id = rid(9), name = clean(b.name, 60), ta = Math.round(num(b.ta, 0, 6 * 3600) || 0), tb = Math.round(num(b.tb, 0, 6 * 3600) || 0);
  q('INSERT INTO meets(id,a,b,t,lat,lon,name,ta,tb,st) VALUES(?,?,?,?,?,?,?,?,?,?)').run(id, u.id, to, now(), lat, lon, name, ta, tb, 'ask');
  pushMeet(to, 'meet', { n: u.name, d: name || '📍', m: Math.max(1, Math.round(tb / 60)) }, 'meet:' + id).catch(() => {});
  return meetOut(q('SELECT * FROM meets WHERE id=?').get(id), u.id);
});
route('GET', '/v1/meet', async (req, u) => q("SELECT * FROM meets WHERE (a=? OR b=?) AND t>? AND st!='off' ORDER BY t DESC LIMIT 10").all(u.id, u.id, now() - 3 * 3600e3).map(x => meetOut(x, u.id)));
route('GET', '/v1/meet/([A-Za-z0-9_-]+)', async (req, u, m) => {
  const x = q('SELECT * FROM meets WHERE id=? AND (a=? OR b=?)').get(m[1], u.id, u.id);
  if (!x) throw Object.assign(new Error('Treffen nicht gefunden'), { code: 404 });
  return meetOut(x, u.id);
});
route('POST', '/v1/meet/([A-Za-z0-9_-]+)', async (req, u, m) => {
  const x = q('SELECT * FROM meets WHERE id=? AND (a=? OR b=?)').get(m[1], u.id, u.id);
  if (!x) throw Object.assign(new Error('Treffen nicht gefunden'), { code: 404 });
  const b = await body(req, 5e3), st = b.st === 'ok' ? 'ok' : b.st === 'no' ? 'no' : 'off';
  if (x.b !== u.id && st !== 'off') throw Object.assign(new Error('nur der Eingeladene'), { code: 403 });
  q('UPDATE meets SET st=?, rt=? WHERE id=?').run(st, now(), x.id);
  if (st === 'ok' || st === 'no') pushMeet(x.a, st === 'ok' ? 'meetOk' : 'meetNo', { n: u.name, d: x.name || '📍' }, 'meet:' + x.id).catch(() => {});
  return meetOut(q('SELECT * FROM meets WHERE id=?').get(x.id), u.id);
});

// Skitage: Statistik + Spur; „shared“ = für Freunde sichtbar (bei „after“ erst nach Tagesende hochgeladen)
route('PUT', '/v1/days/(\\d{4}-\\d{2}-\\d{2})', async (req, u, m) => {
  const b = await body(req, 900e3);
  const had = q('SELECT shared, track FROM days WHERE user_id=? AND date=?').get(u.id, m[1]);
  // ohne Strecke (z. B. alte Skitage nur für die Rangliste) bleibt eine schon gespeicherte Strecke erhalten
  const stats = JSON.stringify(b.stats || {}).slice(0, 4000), track = typeof b.track === 'string' ? b.track.slice(0, 800e3) : (had ? had.track : null);
  q('INSERT OR REPLACE INTO days VALUES(?,?,?,?,?,?,?)').run(u.id, m[1], stats, track, clean(b.resort, 60), b.shared ? 1 : 0, now());
  if (b.shared && b.final !== false) {   // App lädt tagsüber Zwischenstände (final:false) – Push erst beim Tagesabschluss, einmal je Tag
    const st = b.stats || {}, parts = [];
    if (st.runs) parts.push(st.runs + ' ⛷'); if (st.vert) parts.push(Math.round(st.vert) + ' Hm'); if (st.vmax) parts.push(Math.round(st.vmax) + ' km/h');
    pushFriends(u.id, 'day:' + m[1], { n: u.name, s: parts.join(' · ') + (b.resort ? ' · ' + clean(b.resort, 40) : '') }, true, 'day:' + m[1]).catch(() => {});
  }
  if (b.final !== false) pbCheck(u, m[1], b.stats || {}, !!b.shared).catch(() => {});
  return { ok: true };
});
// ---------- Persönliche Rekorde ----------
// je Skitag: Top-Speed, Pisten-km, Höhenmeter, Abfahrten, längste Abfahrt, Netto-Abfahrtzeit, Tag am Berg, Aufstieg, höchster Punkt
const PB = [['vmax', 'km/h', 'Top-Speed', 0], ['km', 'km', 'Pisten-km an einem Tag', 1], ['vert', 'Hm', 'Höhenmeter an einem Tag', 0], ['runs', '', 'Abfahrten an einem Tag', 0],
  ['longRun', 'km', 'längste Abfahrt', 1], ['tNet', 'min', 'Netto-Abfahrtzeit an einem Tag', 0], ['tDay', 'min', 'längster Skitag', 0], ['climb', 'Hm', 'Aufstieg an einem Tag', 0], ['maxAlt', 'm', 'höchster Punkt', 0]];
const PB_I18N = { 'Top-Speed': ['Top speed', 'Vitesse max', 'Velocità max'], 'Pisten-km an einem Tag': ['slope km in one day', 'km de pistes en un jour', 'km di piste in un giorno'],
  'Höhenmeter an einem Tag': ['vertical in one day', 'dénivelé en un jour', 'dislivello in un giorno'], 'Abfahrten an einem Tag': ['runs in one day', 'descentes en un jour', 'discese in un giorno'],
  'längste Abfahrt': ['longest run', 'plus longue descente', 'discesa più lunga'], 'Netto-Abfahrtzeit an einem Tag': ['net run time in one day', 'temps de descente net en un jour', 'tempo netto in discesa in un giorno'],
  'längster Skitag': ['longest ski day', 'plus longue journée', 'giornata più lunga'], 'Aufstieg an einem Tag': ['ascent in one day', 'montée en un jour', 'salita in un giorno'], 'höchster Punkt': ['highest point', 'point le plus haut', 'punto più alto'] };
function pbOf(uid, onlyShared, exceptDate) {
  const rows = q('SELECT date, stats, resort FROM days WHERE user_id=?' + (onlyShared ? ' AND shared=1' : '')).all(uid);
  const best = {}, tot = { days: 0, km: 0, vert: 0, runs: 0, tNet: 0, climb: 0, resorts: new Set(), seasons: new Set() };
  for (const r of rows) {
    if (r.date === exceptDate) continue;
    let st = {}; try { st = JSON.parse(r.stats || '{}'); } catch {}
    if (!(+st.runs > 0) && !(+st.climb > 0)) continue;
    tot.days++; tot.km += +st.km || 0; tot.vert += +st.vert || 0; tot.runs += +st.runs || 0; tot.tNet += +st.tNet || 0; tot.climb += +st.climb || 0;
    if (r.resort) tot.resorts.add(r.resort); const y = +r.date.slice(0, 4), mo = +r.date.slice(5, 7); tot.seasons.add(mo >= 10 ? y : y - 1);
    for (const [k] of PB) { const v = +st[k] || 0; if (v > 0 && (!best[k] || v > best[k].v)) best[k] = { v, date: r.date, resort: r.resort || null }; }
  }
  return { best, total: { ...tot, km: Math.round(tot.km * 10) / 10, vert: Math.round(tot.vert), resorts: tot.resorts.size, seasons: tot.seasons.size } };
}
async function pbCheck(u, date, st, shared) {
  const prev = pbOf(u.id, false, date);
  if (prev.total.days < 2) return;                         // erst ab dem 3. Skitag – sonst wäre jeder Tag ein Rekord
  const news = [];
  for (const [k, unit, label, dec] of PB) {
    if (['tDay', 'maxAlt', 'tNet'].includes(k)) continue;   // nur die spannenden als Mitteilung
    const v = +st[k] || 0, old = prev.best[k] ? prev.best[k].v : 0;
    if (v > 0 && v > old * 1.001 && v - old >= (k === 'vmax' ? 1 : k === 'runs' ? 1 : k === 'vert' ? 50 : 0.5)) news.push([k, v, unit, label, dec]);
  }
  if (!news.length) return;
  const day = new Date().toISOString().slice(0, 10);
  try { q('INSERT INTO pushlog VALUES(?,?,?)').run(u.id, 'pb:' + date, day); } catch { return; }
  const txt = lang => news.slice(0, 2).map(([k, v, unit, label, dec]) => {
    const L = lang === 'de' ? label : (PB_I18N[label] || [label])[['en', 'fr', 'it'].indexOf(lang)] || label;
    return (dec ? (Math.round(v * 10) / 10).toLocaleString('de-DE') : Math.round(v).toLocaleString('de-DE')) + (unit ? ' ' + unit : '') + ' ' + L;
  }).join(' · ');
  if (pushOn()) for (const d of q('SELECT * FROM devices WHERE user_id=?').all(u.id).filter(d => wants(d, 'pbMe')))
    apnsSend(d, { aps: { alert: { body: (PT.pbMe[d.lang] || PT.pbMe.de).replace('{s}', txt(d.lang)) }, sound: 'default', 'thread-id': 'friends' }, link: 'pb:me' }).catch(() => {});
  if (!shared || !pushOn()) return;
  for (const d of q('SELECT d.* FROM devices d JOIN friends f ON f.b=d.user_id WHERE f.a=?').all(u.id).filter(d => wants(d, 'pb')))
    apnsSend(d, { aps: { alert: { body: (PT.pb[d.lang] || PT.pb.de).replace('{n}', u.name).replace('{s}', txt(d.lang)) }, sound: 'default', 'thread-id': 'friends' }, link: 'pb:' + u.id }).catch(() => {});
}
// Rekorde von mir oder einem Freund (bei Freunden nur geteilte Skitage)
route('GET', '/v1/pb', async (req, u) => {
  const id = new URL(req.url, 'http://x').searchParams.get('user') || u.id;
  if (id !== u.id && !friendIds(u.id).includes(id)) throw Object.assign(new Error('kein Freund'), { code: 403 });
  const usr = q('SELECT id,name,emoji,avatar FROM users WHERE id=?').get(id);
  return { user: { id, name: usr.name, emoji: usr.emoji, avatar: av(usr), me: id === u.id }, ...pbOf(id, id !== u.id) };
});
route('DELETE', '/v1/days/(\\d{4}-\\d{2}-\\d{2})', async (req, u, m) => { q('DELETE FROM days WHERE user_id=? AND date=?').run(u.id, m[1]); return { ok: true }; });
// Vergleich: alle Freunde (und ich) an einem Tag
route('GET', '/v1/days/(\\d{4}-\\d{2}-\\d{2})', async (req, u, m) => {
  const ids = [u.id, ...friendIds(u.id)], withTrack = new URL(req.url, 'http://x').searchParams.get('track') === '1';
  const out = [];
  for (const id of ids) {
    const d = q('SELECT d.*, u.name, u.emoji, u.avatar FROM days d JOIN users u ON u.id=d.user_id WHERE d.user_id=? AND d.date=?').get(id, m[1]);
    if (!d || (id !== u.id && !d.shared)) continue;
    out.push({ id, name: d.name, emoji: d.emoji, avatar: av(d), me: id === u.id, stats: JSON.parse(d.stats || '{}'), resort: d.resort, track: withTrack ? d.track : undefined });
  }
  return out;
});


// ---------- Rangliste: Saison / gesamt – ich + Freunde, die ihre Skitage teilen ----------
// Kennzahlen je Skitag (von der App): runs, km, vert, vmax (km/h), kmN/kmB/kmR/kmS/kmF (grün/blau/rot/schwarz/Skiroute), lifts
const RK_SUM = ['runs', 'km', 'vert', 'lifts', 'kmN', 'kmB', 'kmR', 'kmS', 'kmF', 'tNet', 'tRun', 'tLift', 'tQueue', 'tPause', 'climb', 'tClimb'];
function seasonStart(d = new Date()) { const y = d.getUTCMonth() >= 9 ? d.getUTCFullYear() : d.getUTCFullYear() - 1; return y + '-10-01'; }   // Saison ab 1. Oktober (wie in der App)
route('GET', '/v1/ranking', async (req, u) => {
  const sp = new URL(req.url, 'http://x').searchParams, scope = sp.get('scope') === 'all' ? 'all' : 'season', from = scope === 'all' ? '0000' : seasonStart();
  const out = [];
  for (const id of [u.id, ...friendIds(u.id)]) {
    const usr = q('SELECT id,name,emoji,avatar FROM users WHERE id=?').get(id); if (!usr) continue;
    const rows = q('SELECT date, stats, resort FROM days WHERE user_id=? AND date>=?' + (id === u.id ? '' : ' AND shared=1')).all(id, from);
    if (!rows.length && id !== u.id) continue;
    const t = { days: 0, vmax: 0, resorts: new Set() }; for (const k of RK_SUM) t[k] = 0;
    for (const r of rows) {
      let st = {}; try { st = JSON.parse(r.stats || '{}'); } catch {}
      if (!(+st.runs > 0)) continue;
      t.days++; for (const k of RK_SUM) t[k] += +st[k] || 0; t.vmax = Math.max(t.vmax, +st.vmax || 0); if (r.resort) t.resorts.add(r.resort);
    }
    for (const k of ['km', 'kmN', 'kmB', 'kmR', 'kmS', 'kmF']) t[k] = Math.round(t[k] * 10) / 10;
    out.push({ id, name: usr.name, emoji: usr.emoji, avatar: av(usr), me: id === u.id, ...t, resorts: t.resorts.size });
  }
  return { scope, from: scope === 'all' ? null : from, rows: out };
});

// Posts (nur für Freunde sichtbar)
route('POST', '/v1/posts', async (req, u) => {
  const b = await body(req, 700e3);
  const text = clean(b.text, 500);
  let img = null;
  if (b.image) {
    const buf = Buffer.from(String(b.image).replace(/^data:image\/jpeg;base64,/, ''), 'base64');
    if (buf.length > 500e3 || buf[0] !== 0xff || buf[1] !== 0xd8) throw Object.assign(new Error('Bild: nur JPEG bis 500 kB'), { code: 400 });
    img = rid(12) + '.jpg'; fs.writeFileSync(path.join(DATA, 'img', img), buf);
  }
  if (!text && !img) throw Object.assign(new Error('leer'), { code: 400 });
  const id = rid(9);
  q('INSERT INTO posts VALUES(?,?,?,?,?,?,?)').run(id, u.id, now(), text, b.date ? clean(b.date, 10) : null, img, clean(b.resort, 60));
  pushFriends(u.id, 'post', { n: u.name, t: (text || '📷').slice(0, 120) }, false, 'feed').catch(() => {});
  return { id };
});
route('DELETE', '/v1/posts/([A-Za-z0-9_-]+)', async (req, u, m) => {
  const p = q('SELECT * FROM posts WHERE id=? AND user_id=?').get(m[1], u.id);
  if (p && p.img) fs.rmSync(path.join(DATA, 'img', p.img), { force: true });
  q('DELETE FROM posts WHERE id=? AND user_id=?').run(m[1], u.id);
  return { ok: true };
});
route('GET', '/v1/feed', async (req, u) => {
  const ids = [u.id, ...friendIds(u.id)];
  const ph = ids.map(() => '?').join(',');
  const posts = q(`SELECT p.*, u.name, u.emoji, u.avatar FROM posts p JOIN users u ON u.id=p.user_id WHERE p.user_id IN (${ph}) ORDER BY p.t DESC LIMIT 100`).all(...ids);
  const days = q(`SELECT d.user_id,d.date,d.stats,d.resort,d.updated,u.name,u.emoji,u.avatar FROM days d JOIN users u ON u.id=d.user_id WHERE d.user_id IN (${ph}) AND (d.shared=1 OR d.user_id=?) ORDER BY d.date DESC LIMIT 60`).all(...ids, u.id);
  return {
    posts: posts.map(p => ({ id: p.id, user: { id: p.user_id, name: p.name, emoji: p.emoji, avatar: av(p) }, t: p.t, text: p.text, date: p.date, resort: p.resort, img: p.img ? '/v1/img/' + p.img : null, mine: p.user_id === u.id })),
    days: days.map(d => ({ user: { id: d.user_id, name: d.name, emoji: d.emoji, avatar: av(d) }, date: d.date, stats: JSON.parse(d.stats || '{}'), resort: d.resort, mine: d.user_id === u.id }))
  };
});
// Bilder: nur für Freunde des Erstellers
route('GET', '/v1/img/([A-Za-z0-9_-]+\\.jpg)', async (req, u, m, res) => {
  const p = q('SELECT user_id FROM posts WHERE img=?').get(m[1]);
  if (!p || (p.user_id !== u.id && !isFriend(u.id, p.user_id))) throw Object.assign(new Error('nicht gefunden'), { code: 404 });
  res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': 'private, max-age=86400', 'Access-Control-Allow-Origin': '*' });
  res.end(fs.readFileSync(path.join(DATA, 'img', m[1])));
  return undefined;
});

// ---------- Server ----------
const srv = http.createServer(async (req, res) => {
  const ip = String(req.headers['x-forwarded-for'] || req.socket.remoteAddress).split(',')[0].trim();
  if (req.method === 'OPTIONS') {
    res.writeHead(204, { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET,POST,PUT,PATCH,DELETE', 'Access-Control-Allow-Headers': 'Authorization,Content-Type', 'Access-Control-Max-Age': '86400' });
    return res.end();
  }
  // Steilheits-Kacheln: an den Kachel-Dienst weiterreichen (eigener Container, rechnet jede Kachel einmal und speichert sie)
  if (req.method === 'GET' && /^\/v1\/(neig|auslauf)\/\d+\/\d+\/\d+\.png$/.test(req.url.split('?')[0])) {
    try {
      const r = await fetch('http://neig:8790' + req.url.split('?')[0].replace('/v1', ''), { signal: AbortSignal.timeout(30000) });   // /neig/… und /auslauf/…
      const b = Buffer.from(await r.arrayBuffer());
      res.writeHead(r.status, { 'Content-Type': r.headers.get('content-type') || 'image/png', 'Cache-Control': r.headers.get('cache-control') || 'no-store', 'Access-Control-Allow-Origin': '*', 'Content-Length': b.length });
      return res.end(b);
    } catch (e) { res.writeHead(502, { 'Access-Control-Allow-Origin': '*' }); return res.end(); }
  }
  if (limited(ip)) return send(res, 429, { error: 'zu viele Anfragen' }, req);
  const url = new URL(req.url, 'http://x');
  for (const r of R) {
    const m = r.re.exec(url.pathname);
    if (!m || r.m !== req.method) continue;
    try {
      let u = null;
      if (!r.open) { u = auth(req); if (!u) return send(res, 401, { error: 'nicht angemeldet' }, req); }
      const out = await r.f(req, u, m, res);
      if (out !== undefined) send(res, 200, out, req);
    } catch (e) {
      send(res, e.code && e.code >= 400 && e.code < 600 ? e.code : 500, { error: e.message }, req);
      if (!e.code) console.error(new Date().toISOString(), req.method, url.pathname, e);
    }
    return;
  }
  send(res, 404, { error: 'unbekannt' }, req);
});
srv.listen(PORT, '0.0.0.0', () => console.log('MetaSnow-Freunde läuft auf Port', PORT));

// Aufräumen: Live-Positionen älter als 24 h, abgelaufene Einladungen, alte Sitzungen (180 Tage ungenutzt)
setInterval(() => {
  q('DELETE FROM live WHERE t<?').run(now() - 24 * 3600e3);
  q('DELETE FROM dests WHERE t<?').run(now() - 12 * 3600e3);
  q('DELETE FROM meets WHERE t<?').run(now() - 24 * 3600e3);
  q('DELETE FROM invites WHERE expires<?').run(now());
  q('DELETE FROM sessions WHERE seen<?').run(now() - 180 * 864e5);
  q("UPDATE users SET share_mode='off' WHERE share_mode='today' AND share_until<?").run(now());
}, 10 * 60e3).unref();
process.on('SIGTERM', () => { srv.close(); db.close(); process.exit(0); });
