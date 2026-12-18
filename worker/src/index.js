// Whale Watch alert registry: a Cloudflare Worker with a D1 database.
//
// Phones register their push subscription and alert settings here. The GitHub Action checker reads
// the list (with a bearer token) every few minutes and sends the pushes. Nothing in this Worker sends one.
//
//   PUT    /api/device          phone saves {s: subscription, p: prefs, roam, old?}; the endpoint is its proof of ownership
//   DELETE /api/device          phone removes itself: {endpoint}
//   GET    /api/status/:id      {registered, dead}: the phone checks that its alerts still work
//   GET    /api/devices         checker only (Bearer CHECKER_TOKEN): every phone, with `dead` set when push was rejected
//   POST   /api/dead            checker only: {ids: [...]} marks phones whose push got 404/410
//   GET    /api/health          {ok: true}

const HOSTS = [
  /^fcm\.googleapis\.com$/, // Chrome, Edge and Samsung Internet on Android
  /(^|\.)push\.services\.mozilla\.com$/, // Firefox
  /(^|\.)push\.apple\.com$/, // Safari and iPhone home screen apps
  /(^|\.)notify\.windows\.com$/, // Edge on Windows
];
const SPECIES = ['orca', 'humpback', 'gray', 'minke', 'other'];
const MAX_BODY = 4096;
const B64URL = /^[A-Za-z0-9_-]+$/;
const DAY = 86400;

class HttpError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

const num = (v, lo, hi, dflt) => {
  const n = typeof v === 'number' ? v : NaN;
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
};

function cleanEndpoint(endpoint) {
  if (typeof endpoint !== 'string' || endpoint.length > 600) throw new HttpError(400, 'bad endpoint');
  let u;
  try { u = new URL(endpoint); } catch { throw new HttpError(400, 'bad endpoint'); }
  if (u.protocol !== 'https:' || u.username || u.password || !HOSTS.some(h => h.test(u.hostname))) throw new HttpError(400, 'unsupported push service');
  return endpoint;
}

export async function deviceId(endpoint) {
  const h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint));
  return [...new Uint8Array(h)].slice(0, 6).map(b => b.toString(16).padStart(2, '0')).join('');
}

// Keep only fields the checker understands, with sane ranges. Anything else a client sends is dropped.
export function cleanRecord(body, nowSec) {
  if (!body || typeof body !== 'object') throw new HttpError(400, 'bad body');
  const s = body.s;
  if (!s || typeof s !== 'object') throw new HttpError(400, 'missing subscription');
  const keys = s.keys || {};
  if (typeof keys.p256dh !== 'string' || typeof keys.auth !== 'string' || !B64URL.test(keys.p256dh) || !B64URL.test(keys.auth)
    || keys.p256dh.length > 100 || keys.auth.length > 40) throw new HttpError(400, 'bad subscription keys');
  const sub = {endpoint: cleanEndpoint(s.endpoint), keys: {p256dh: keys.p256dh, auth: keys.auth}};
  if (typeof s.expirationTime === 'number') sub.expirationTime = s.expirationTime;

  const p = body.p && typeof body.p === 'object' ? body.p : {};
  const prefs = {
    name: typeof p.name === 'string' ? p.name.replace(/[\u0000-\u001f<>]/g, '').slice(0, 60) || 'Home' : 'Home',
    lat: num(p.lat, -90, 90, 47.811),
    lon: num(p.lon, -180, 180, -122.386),
    near_km: num(p.near_km, 0.5, 50, 8),
    watch_km: num(p.watch_km, 1, 150, 30),
    approaching: p.approaching !== false,
    hydrophones: p.hydrophones !== false,
    repeat_min: num(p.repeat_min, 0, 1440, 45),
    species: Array.isArray(p.species) ? SPECIES.filter(k => p.species.includes(k)) : SPECIES,
  };

  let roam = null;
  const r = body.roam;
  if (r && typeof r === 'object' && Number.isFinite(r.lat) && Number.isFinite(r.lon) && Number.isFinite(r.at)) {
    roam = {
      name: typeof r.name === 'string' ? r.name.replace(/[\u0000-\u001f<>]/g, '').slice(0, 60) : 'your spot',
      lat: num(r.lat, -90, 90, 0), lon: num(r.lon, -180, 180, 0),
      at: Math.min(Math.floor(r.at), nowSec + 300), // a clock set in the future can't keep a roaming spot alive
    };
  }
  return {sub, record: {s: sub, p: prefs, roam}};
}

function timingSafeEqual(a, b) {
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  let diff = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) diff |= (x[i] || 0) ^ (y[i] || 0);
  return diff === 0;
}

function isChecker(request, env) {
  const given = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '');
  return !!env.CHECKER_TOKEN && env.CHECKER_TOKEN.length >= 16 && timingSafeEqual(given, env.CHECKER_TOKEN);
}

function corsHeaders(request, env) {
  const origin = request.headers.get('Origin');
  const allowed = String(env.ALLOWED_ORIGIN || '').split(',').map(s => s.trim()).filter(Boolean);
  const h = {'Vary': 'Origin'};
  if (origin && allowed.includes(origin)) {
    h['Access-Control-Allow-Origin'] = origin;
    h['Access-Control-Allow-Methods'] = 'GET, PUT, DELETE, OPTIONS';
    h['Access-Control-Allow-Headers'] = 'Content-Type';
    h['Access-Control-Max-Age'] = '86400';
  }
  return h;
}

const json = (data, status = 200, extra = {}) => new Response(JSON.stringify(data), {
  status, headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...extra},
});

async function readJson(request) {
  const text = await request.text();
  if (text.length > MAX_BODY) throw new HttpError(413, 'too big');
  try { return JSON.parse(text); } catch { throw new HttpError(400, 'bad json'); }
}

async function limited(env, request) {
  if (!env.LIMITER) return false;
  const key = request.headers.get('CF-Connecting-IP') || 'unknown';
  const {success} = await env.LIMITER.limit({key});
  return !success;
}

async function putDevice(request, env, now) {
  if (await limited(env, request)) throw new HttpError(429, 'slow down');
  const body = await readJson(request);
  const {sub, record} = cleanRecord(body, now);
  const id = await deviceId(sub.endpoint);
  const existing = await env.DB.prepare('SELECT id FROM devices WHERE id = ?').bind(id).first();
  if (!existing) {
    const max = parseInt(env.MAX_DEVICES || '5000', 10);
    const {n} = await env.DB.prepare('SELECT COUNT(*) AS n FROM devices').first();
    if (n >= max) throw new HttpError(503, 'full');
  }
  await env.DB.prepare(
    `INSERT INTO devices (id, endpoint, record, created_at, updated_at, dead_at) VALUES (?, ?, ?, ?, ?, NULL)
     ON CONFLICT (id) DO UPDATE SET record = excluded.record, updated_at = excluded.updated_at`,
  ).bind(id, sub.endpoint, JSON.stringify(record), now, now).run();
  // A phone that re-subscribed names its old endpoint so the dead record goes away with the swap.
  if (typeof body.old === 'string') {
    const oldId = await deviceId(cleanEndpoint(body.old));
    if (oldId !== id) await env.DB.prepare('DELETE FROM devices WHERE id = ? AND endpoint = ?').bind(oldId, body.old).run();
  }
  return json({id});
}

async function deleteDevice(request, env) {
  if (await limited(env, request)) throw new HttpError(429, 'slow down');
  const body = await readJson(request);
  const endpoint = cleanEndpoint(body && body.endpoint);
  await env.DB.prepare('DELETE FROM devices WHERE id = ? AND endpoint = ?').bind(await deviceId(endpoint), endpoint).run();
  return new Response(null, {status: 204});
}

async function status(env, id) {
  if (!/^[0-9a-f]{12}$/.test(id)) throw new HttpError(400, 'bad id');
  const row = await env.DB.prepare('SELECT dead_at FROM devices WHERE id = ?').bind(id).first();
  return json({registered: !!row, dead: !!(row && row.dead_at)});
}

async function listDevices(env) {
  const {results} = await env.DB.prepare('SELECT id, record, dead_at FROM devices ORDER BY id').all();
  const devices = results.map(r => ({id: r.id, dead_at: r.dead_at || null, ...JSON.parse(r.record)}));
  return json({devices});
}

async function markDead(request, env, now) {
  const body = await readJson(request);
  const ids = Array.isArray(body && body.ids) ? body.ids.filter(i => typeof i === 'string' && /^[0-9a-f]{12}$/.test(i)).slice(0, 500) : [];
  for (const id of ids) {
    await env.DB.prepare('UPDATE devices SET dead_at = COALESCE(dead_at, ?) WHERE id = ?').bind(now, id).run();
  }
  return json({marked: ids.length});
}

export async function cleanup(env, now) {
  await env.DB.prepare('DELETE FROM devices WHERE (dead_at IS NOT NULL AND dead_at < ?) OR updated_at < ?')
    .bind(now - 30 * DAY, now - 400 * DAY).run();
}

export async function handle(request, env, now = Math.floor(Date.now() / 1000)) {
  const cors = corsHeaders(request, env);
  if (request.method === 'OPTIONS') return new Response(null, {status: 204, headers: cors});
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, '');
  try {
    let res;
    if (path === '/api/health' && request.method === 'GET') res = json({ok: true});
    else if (path === '/api/device' && request.method === 'PUT') res = await putDevice(request, env, now);
    else if (path === '/api/device' && request.method === 'DELETE') res = await deleteDevice(request, env);
    else if (path.startsWith('/api/status/') && request.method === 'GET') res = await status(env, path.slice('/api/status/'.length));
    else if (path === '/api/devices' && request.method === 'GET') {
      if (!isChecker(request, env)) throw new HttpError(401, 'unauthorized');
      res = await listDevices(env);
    } else if (path === '/api/dead' && request.method === 'POST') {
      if (!isChecker(request, env)) throw new HttpError(401, 'unauthorized');
      res = await markDead(request, env, now);
    } else throw new HttpError(404, 'not found');
    for (const [k, v] of Object.entries(cors)) res.headers.set(k, v);
    return res;
  } catch (e) {
    if (!(e instanceof HttpError)) console.error('unhandled', e && e.stack || e);
    const status = e instanceof HttpError ? e.status : 500;
    return json({error: e instanceof HttpError ? e.message : 'server error'}, status, {...cors, ...(status === 429 ? {'Retry-After': '10'} : {})});
  }
}

export default {
  fetch: (request, env) => handle(request, env),
  scheduled: (event, env, ctx) => ctx.waitUntil(cleanup(env, Math.floor(Date.now() / 1000))),
};
