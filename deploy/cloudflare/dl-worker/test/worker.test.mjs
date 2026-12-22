import { test } from 'node:test';
import assert from 'node:assert/strict';
import worker, { sign, verify, parseRange, contentDisposition } from '../src/index.js';

const env = (objects = {}, extra = {}) => ({
  LOCATOR_SECRET: 'l'.repeat(32), AUTH_SECRET: 'a'.repeat(32), EXPIRED_STATUS: '503', AUTH_TTL_SECONDS: '900',
  PORTAL_ORIGINS: 'https://umg.genly.pro',
  BUCKET: {
    async head(k) { const o = objects[k]; return o && { size: o.data.length, etag: o.etag, httpEtag: `"${o.etag}"`, uploaded: new Date(0), httpMetadata: { contentType: 'video/quicktime' } }; },
    async get(k, opts = {}) { const o = objects[k]; if (!o) return null; const r = opts.range; const d = r ? o.data.slice(r.offset, r.offset + r.length) : o.data; return { body: d }; },
  },
  ...extra,
});
const now = () => Math.floor(Date.now() / 1000);
const obj = { 'k/m.mov': { data: new Uint8Array(1000).map((_, i) => i % 251), etag: 'e1-2' } };

test('firma y verificación rechazan tokens alterados o de otro propósito', async () => {
  const t = await sign('s', 'auth', { p: 'chile', x: 1 });
  assert.deepEqual(await verify('s', 'auth', t), { p: 'chile', x: 1 });
  assert.equal(await verify('s', 'locator', t), null);
  assert.equal(await verify('otro', 'auth', t), null);
  assert.equal(await verify('s', 'auth', t.slice(0, -2) + 'xx'), null);
});

test('rangos de un tramo', () => {
  assert.deepEqual(parseRange('bytes=10-', 100), { offset: 10, length: 90 });
  assert.deepEqual(parseRange('bytes=0-9', 100), { offset: 0, length: 10 });
  assert.deepEqual(parseRange('bytes=-5', 100), { offset: 95, length: 5 });
  assert.equal(parseRange('bytes=100-', 100), 'unsatisfiable');
  assert.equal(parseRange('items=1-2', 100), null);
});

test('Content-Disposition con nombre ASCII y filename* UTF-8', () => {
  assert.equal(contentDisposition('Myriam_Hernández_-_Quiero_Saber.mov'),
    `attachment; filename="Myriam_Hernandez_-_Quiero_Saber.mov"; filename*=UTF-8''Myriam_Hern%C3%A1ndez_-_Quiero_Saber.mov`);
});

async function fetchFile(e, { cookie, range, ifRange, portal = 'chile', etag = 'e1-2' } = {}) {
  const loc = await sign(e.LOCATOR_SECRET, 'locator', { k: 'k/m.mov', e: etag, p: portal });
  const h = new Headers();
  if (cookie) h.set('Cookie', 'dl_auth=' + cookie);
  if (range) h.set('Range', range);
  if (ifRange) h.set('If-Range', ifRange);
  return worker.fetch(new Request(`https://dl.genly.pro/d/${loc}/x.mov`, { headers: h }), e);
}

test('sin cookie o vencida responde 503 reanudable, nunca 403', async () => {
  const e = env(obj);
  assert.equal((await fetchFile(e)).status, 503);
  const old = await sign(e.AUTH_SECRET, 'auth', { p: 'chile', x: now() - 1 });
  const r = await fetchFile(e, { cookie: old });
  assert.equal(r.status, 503);
  assert.equal(r.headers.get('Retry-After'), '30');
});

test('cookie de otro portal no autoriza', async () => {
  const e = env(obj);
  const c = await sign(e.AUTH_SECRET, 'auth', { p: 'argentina', x: now() + 60 });
  assert.equal((await fetchFile(e, { cookie: c })).status, 503);
});

test('reanudación: Range + If-Range con el ETag vigente da 206 desde el byte pedido', async () => {
  const e = env(obj);
  const c = await sign(e.AUTH_SECRET, 'auth', { p: 'chile', x: now() + 60 });
  const r = await fetchFile(e, { cookie: c, range: 'bytes=600-', ifRange: '"e1-2"' });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get('Content-Range'), 'bytes 600-999/1000');
  assert.equal(r.headers.get('Content-Length'), '400');
  assert.equal(r.headers.get('ETag'), '"e1-2"');
});

test('If-Range que no coincide entrega el archivo completo (200)', async () => {
  const e = env(obj);
  const c = await sign(e.AUTH_SECRET, 'auth', { p: 'chile', x: now() + 60 });
  const r = await fetchFile(e, { cookie: c, range: 'bytes=600-', ifRange: '"otro"' });
  assert.equal(r.status, 200);
  assert.equal(r.headers.get('Content-Length'), '1000');
});

test('si el objeto cambió, el locator viejo da 410', async () => {
  const e = env(obj);
  const c = await sign(e.AUTH_SECRET, 'auth', { p: 'chile', x: now() + 60 });
  assert.equal((await fetchFile(e, { cookie: c, etag: 'viejo' })).status, 410);
});

test('POST /auth fija la cookie sólo con un grant vigente y CORS del portal', async () => {
  const e = env(obj);
  const grant = await sign(e.AUTH_SECRET, 'grant', { p: 'chile', x: now() + 60 });
  const r = await worker.fetch(new Request('https://dl.genly.pro/auth', { method: 'POST', body: grant, headers: { Origin: 'https://umg.genly.pro' } }), e);
  assert.equal(r.status, 200);
  assert.match(r.headers.get('Set-Cookie'), /^dl_auth=[^;]+; Path=\/d\/; Max-Age=900; HttpOnly; SameSite=Lax; Secure$/);
  assert.equal(r.headers.get('Access-Control-Allow-Origin'), 'https://umg.genly.pro');
  const bad = await worker.fetch(new Request('https://dl.genly.pro/auth', { method: 'POST', body: 'x.y' }), e);
  assert.equal(bad.status, 401);
});

test('las rutas /dev no existen sin DEV_TOOLS', async () => {
  const r = await worker.fetch(new Request('https://dl.genly.pro/dev/grant?p=chile'), env(obj));
  assert.equal(r.status, 404);
});
