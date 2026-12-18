import test from 'node:test';
import assert from 'node:assert/strict';
import {handle, cleanup, deviceId} from '../src/index.js';
import {fakeD1} from './fake-d1.js';

const NOW = 1_800_000_000;
const TOKEN = 'checker-token-for-tests-1234567890';
const ORIGIN = 'https://liamrock.github.io';
const FCM = 'https://fcm.googleapis.com/fcm/send/abc:APA91bExampleExampleExample';
const sub = (endpoint = FCM) => ({endpoint, expirationTime: null, keys: {p256dh: 'B' + 'x'.repeat(86), auth: 'a'.repeat(22)}});
const record = (over = {}) => ({s: sub(), p: {name: 'Edmonds', lat: 47.811, lon: -122.386, near_km: 8, watch_km: 30, approaching: true, hydrophones: true, repeat_min: 45, species: ['orca', 'gray']}, roam: null, ...over});

const makeEnv = (over = {}) => ({DB: fakeD1(), CHECKER_TOKEN: TOKEN, ALLOWED_ORIGIN: ORIGIN, MAX_DEVICES: '5000', ...over});
const call = (env, method, path, {body, headers = {}, now = NOW} = {}) => handle(
  new Request('https://whale.example' + path, {method, headers: {Origin: ORIGIN, ...(body !== undefined ? {'Content-Type': 'application/json'} : {}), ...headers}, body: body === undefined ? undefined : (typeof body === 'string' ? body : JSON.stringify(body))}),
  env, now);
const auth = {Authorization: 'Bearer ' + TOKEN};

test('registering a phone returns the same id the checker uses and shows up as registered, not dead', async () => {
  const env = makeEnv();
  const res = await call(env, 'PUT', '/api/device', {body: record()});
  assert.equal(res.status, 200);
  const {id} = await res.json();
  assert.equal(id, await deviceId(FCM));
  assert.match(id, /^[0-9a-f]{12}$/);
  const st = await (await call(env, 'GET', '/api/status/' + id)).json();
  assert.deepEqual(st, {registered: true, dead: false});
  assert.deepEqual(await (await call(env, 'GET', '/api/status/' + '0'.repeat(12))).json(), {registered: false, dead: false});
});

test('only real push services over https are accepted', async () => {
  const env = makeEnv();
  for (const endpoint of ['http://fcm.googleapis.com/x', 'https://evil.example/x', 'https://fcm.googleapis.com.evil.example/x', 'https://user:pw@fcm.googleapis.com/x', 'not a url']) {
    const res = await call(env, 'PUT', '/api/device', {body: record({s: sub(endpoint)})});
    assert.equal(res.status, 400, endpoint);
  }
  for (const endpoint of ['https://updates.push.services.mozilla.com/wpush/v2/abc', 'https://web.push.apple.com/abc', 'https://wns2-par02p.notify.windows.com/w/?token=abc']) {
    assert.equal((await call(env, 'PUT', '/api/device', {body: record({s: sub(endpoint)})})).status, 200, endpoint);
  }
});

test('bad bodies are rejected', async () => {
  const env = makeEnv();
  assert.equal((await call(env, 'PUT', '/api/device', {body: 'not json'})).status, 400);
  assert.equal((await call(env, 'PUT', '/api/device', {body: '{' + ' '.repeat(5000) + '}'})).status, 413);
  assert.equal((await call(env, 'PUT', '/api/device', {body: {p: {}}})).status, 400);
  const bad = sub(); bad.keys.auth = 'has spaces!';
  assert.equal((await call(env, 'PUT', '/api/device', {body: record({s: bad})})).status, 400);
});

test('prefs are clamped and unknown fields are dropped', async () => {
  const env = makeEnv();
  const r = record({p: {name: '<b>Edmonds</b>\u0000', lat: 999, lon: 'x', near_km: 9999, watch_km: -5, repeat_min: 1e9, approaching: false, species: ['orca', 'dragon'], evil: 'x'}});
  r.extra = 'drop me';
  const {id} = await (await call(env, 'PUT', '/api/device', {body: r})).json();
  const {devices} = await (await call(env, 'GET', '/api/devices', {headers: auth})).json();
  const d = devices.find(x => x.id === id);
  assert.deepEqual(d.p, {name: 'bEdmonds/b', lat: 90, lon: -122.386, near_km: 50, watch_km: 1, approaching: false, hydrophones: true, repeat_min: 1440, species: ['orca']});
  assert.equal(d.extra, undefined);
  assert.equal(d.s.endpoint, FCM);
});

test('a roaming spot cannot be dated in the future', async () => {
  const env = makeEnv();
  const {id} = await (await call(env, 'PUT', '/api/device', {body: record({roam: {name: 'Mukilteo', lat: 47.94, lon: -122.3, at: NOW + 999999}})})).json();
  const {devices} = await (await call(env, 'GET', '/api/devices', {headers: auth})).json();
  assert.equal(devices.find(x => x.id === id).roam.at, NOW + 300);
});

test('CORS only for the app origin', async () => {
  const env = makeEnv();
  const ok = await call(env, 'GET', '/api/health');
  assert.equal(ok.headers.get('Access-Control-Allow-Origin'), ORIGIN);
  const other = await call(env, 'GET', '/api/health', {headers: {Origin: 'https://evil.example'}});
  assert.equal(other.headers.get('Access-Control-Allow-Origin'), null);
  const pre = await call(env, 'OPTIONS', '/api/device');
  assert.equal(pre.status, 204);
  assert.match(pre.headers.get('Access-Control-Allow-Methods'), /PUT/);
});

test('the device list is for the checker only', async () => {
  const env = makeEnv();
  await call(env, 'PUT', '/api/device', {body: record()});
  assert.equal((await call(env, 'GET', '/api/devices')).status, 401);
  assert.equal((await call(env, 'GET', '/api/devices', {headers: {Authorization: 'Bearer wrong'}})).status, 401);
  assert.equal((await call(env, 'POST', '/api/dead', {body: {ids: []}})).status, 401);
  // With no token configured (or a short one), nothing gets in, not even an empty bearer.
  assert.equal((await call(makeEnv({CHECKER_TOKEN: undefined}), 'GET', '/api/devices', {headers: {Authorization: 'Bearer '}})).status, 401);
  assert.equal((await call(makeEnv({CHECKER_TOKEN: 'short'}), 'GET', '/api/devices', {headers: {Authorization: 'Bearer short'}})).status, 401);
  const ok = await call(env, 'GET', '/api/devices', {headers: auth});
  assert.equal(ok.status, 200);
  assert.equal((await ok.json()).devices.length, 1);
});

test('dead phones are flagged by the checker, stay flagged when the phone saves again, and are reported by status', async () => {
  const env = makeEnv();
  const {id} = await (await call(env, 'PUT', '/api/device', {body: record()})).json();
  assert.deepEqual(await (await call(env, 'POST', '/api/dead', {headers: auth, body: {ids: [id, 'zzzzzzzzzzzz', '0'.repeat(12)]}})).json(), {marked: 2});
  const first = (await (await call(env, 'GET', '/api/devices', {headers: auth})).json()).devices[0];
  assert.equal(first.dead_at, NOW);
  await call(env, 'POST', '/api/dead', {headers: auth, body: {ids: [id]}, now: NOW + 600});
  await call(env, 'PUT', '/api/device', {body: record({p: {near_km: 5}}), now: NOW + 900});
  const again = (await (await call(env, 'GET', '/api/devices', {headers: auth})).json()).devices[0];
  assert.equal(again.dead_at, NOW);
  assert.equal(again.p.near_km, 5);
  assert.deepEqual(await (await call(env, 'GET', '/api/status/' + id)).json(), {registered: true, dead: true});
});

test('a phone removes itself only with its own endpoint', async () => {
  const env = makeEnv();
  const {id} = await (await call(env, 'PUT', '/api/device', {body: record()})).json();
  assert.equal((await call(env, 'DELETE', '/api/device', {body: {endpoint: 'https://fcm.googleapis.com/fcm/send/other'}})).status, 204);
  assert.equal((await (await call(env, 'GET', '/api/status/' + id)).json()).registered, true);
  assert.equal((await call(env, 'DELETE', '/api/device', {body: {endpoint: FCM}})).status, 204);
  assert.equal((await (await call(env, 'GET', '/api/status/' + id)).json()).registered, false);
});

test('re-subscribing replaces the old record', async () => {
  const env = makeEnv();
  const oldId = (await (await call(env, 'PUT', '/api/device', {body: record()})).json()).id;
  const fresh = 'https://fcm.googleapis.com/fcm/send/fresh:APA91bNew';
  const newId = (await (await call(env, 'PUT', '/api/device', {body: {...record({s: sub(fresh)}), old: FCM}})).json()).id;
  assert.notEqual(oldId, newId);
  assert.equal((await (await call(env, 'GET', '/api/status/' + oldId)).json()).registered, false);
  assert.equal((await (await call(env, 'GET', '/api/status/' + newId)).json()).registered, true);
  // Naming someone else's endpoint that isn't registered, or a bad one, deletes nothing and is refused when malformed.
  assert.equal((await call(env, 'PUT', '/api/device', {body: {...record({s: sub(fresh)}), old: 'https://evil.example/x'}})).status, 400);
});

test('the phone cap stops new phones but not updates', async () => {
  const env = makeEnv({MAX_DEVICES: '1'});
  assert.equal((await call(env, 'PUT', '/api/device', {body: record()})).status, 200);
  assert.equal((await call(env, 'PUT', '/api/device', {body: record({s: sub('https://fcm.googleapis.com/fcm/send/second')})})).status, 503);
  assert.equal((await call(env, 'PUT', '/api/device', {body: record({p: {near_km: 3}})})).status, 200);
});

test('daily cleanup removes long-dead and long-silent phones only', async () => {
  const env = makeEnv();
  const ids = {};
  for (const [name, at] of [['fresh', NOW], ['stale', NOW - 401 * 86400], ['dead-old', NOW], ['dead-new', NOW]]) {
    ids[name] = (await (await call(env, 'PUT', '/api/device', {body: record({s: sub(`https://fcm.googleapis.com/fcm/send/${name}`)}), now: at})).json()).id;
  }
  await call(env, 'POST', '/api/dead', {headers: auth, body: {ids: [ids['dead-old']]}, now: NOW - 31 * 86400});
  await call(env, 'POST', '/api/dead', {headers: auth, body: {ids: [ids['dead-new']]}, now: NOW - 5 * 86400});
  await cleanup(env, NOW);
  const left = (await (await call(env, 'GET', '/api/devices', {headers: auth})).json()).devices.map(d => d.id).sort();
  assert.deepEqual(left, [ids.fresh, ids['dead-new']].sort());
});

test('the optional rate limiter answers 429', async () => {
  const env = makeEnv({LIMITER: {limit: async () => ({success: false})}});
  const res = await call(env, 'PUT', '/api/device', {body: record()});
  assert.equal(res.status, 429);
  assert.equal(res.headers.get('Retry-After'), '10');
});

test('unknown paths and methods are 404, and errors never leak details', async () => {
  const env = makeEnv();
  assert.equal((await call(env, 'GET', '/')).status, 404);
  assert.equal((await call(env, 'GET', '/api/device')).status, 404);
  const broken = makeEnv({DB: {prepare() { throw new Error('secret db detail'); }}});
  const res = await call(broken, 'GET', '/api/status/' + '0'.repeat(12));
  assert.equal(res.status, 500);
  assert.deepEqual(await res.json(), {error: 'server error'});
});
