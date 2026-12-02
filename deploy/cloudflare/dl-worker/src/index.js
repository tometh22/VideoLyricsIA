// PoC — dl.genly.pro: descarga directa desde R2 con URL estable y autorización renovable.
//
// URL estable:  /d/<locator>/<archivo>
//   locator = b64url({k: r2Key, e: etag, p: portal}) + "." + HMAC(LOCATOR)
//   Lo emite la API al hacer click. No vence: identifica el archivo, no autoriza.
// Autorización: cookie "dl_auth" = b64url({p: portal, x: exp}) + "." + HMAC(AUTH)
//   Vida corta (p. ej. 15 min). El portal la renueva mientras está abierto
//   (POST /auth con un token que firma la API). Chrome manda la cookie al
//   reanudar (Range + If-Range) a la MISMA URL, así que una descarga cortada
//   se retoma desde el último byte aunque haya vencido la autorización anterior.
// Los bytes salen de R2 por la red de Cloudflare: no pasan por OVH.
const enc = new TextEncoder();
const b64url = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const fromB64url = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0));

async function hmac(secret, purpose, data) {
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return b64url(await crypto.subtle.sign('HMAC', key, enc.encode(purpose + '|' + data)));
}
function safeEqual(a, b) {
  if (a.length !== b.length) return false;
  let r = 0; for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}
export async function sign(secret, purpose, obj) {
  const body = b64url(enc.encode(JSON.stringify(obj)));
  return body + '.' + await hmac(secret, purpose, body);
}
export async function verify(secret, purpose, token) {
  if (!token || token.indexOf('.') < 0) return null;
  const [body, mac] = token.split('.', 2);
  if (!safeEqual(mac, await hmac(secret, purpose, body))) return null;
  try { return JSON.parse(new TextDecoder().decode(fromB64url(body))); } catch { return null; }
}
function cookie(req, name) {
  const m = (req.headers.get('Cookie') || '').match(new RegExp('(?:^|;\\s*)' + name + '=([^;]+)'));
  return m ? m[1] : null;
}
export function contentDisposition(name) {
  const ascii = name.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^\x20-\x7e]|["\\]/g, '_');
  return `attachment; filename="${ascii}"; filename*=UTF-8''${encodeURIComponent(name)}`;
}
function cors(req, env, res) {
  const origin = req.headers.get('Origin');
  const allowed = (env.PORTAL_ORIGINS || '').split(',').map(s => s.trim()).filter(Boolean);
  if (origin && allowed.includes(origin)) {
    res.headers.set('Access-Control-Allow-Origin', origin);
    res.headers.set('Access-Control-Allow-Credentials', 'true');
    res.headers.set('Access-Control-Allow-Headers', 'Content-Type');
    res.headers.set('Access-Control-Allow-Methods', 'POST, OPTIONS');
    res.headers.set('Vary', 'Origin');
  }
  return res;
}
const text = (status, msg, extra = {}) => new Response(msg + '\n', { status, headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store', ...extra } });

// Range de un solo tramo ("bytes=a-b", "bytes=a-", "bytes=-n").
export function parseRange(h, size) {
  const m = /^bytes=(\d*)-(\d*)$/.exec(h || '');
  if (!m || (m[1] === '' && m[2] === '')) return null;
  let start, end;
  if (m[1] === '') { const n = Number(m[2]); start = Math.max(0, size - n); end = size - 1; }
  else { start = Number(m[1]); end = m[2] === '' ? size - 1 : Math.min(Number(m[2]), size - 1); }
  if (start > end || start >= size) return 'unsatisfiable';
  return { offset: start, length: end - start + 1 };
}

async function serveFile(req, env, locatorToken, filename) {
  const loc = await verify(env.LOCATOR_SECRET, 'locator', locatorToken);
  if (!loc) return text(404, 'Archivo no encontrado.');
  const auth = await verify(env.AUTH_SECRET, 'auth', cookie(req, 'dl_auth'));
  const now = Math.floor(Date.now() / 1000);
  if (!auth || auth.p !== loc.p || !(auth.x > now)) {
    // 403 sin cuerpo grande: Chrome marca la descarga como "Prohibido" y la
    // deja reanudable. Al volver al portal se renueva la cookie y "Reanudar"
    // continúa desde el último byte.
    // Chrome trata 401/403 como definitivos: quita "Reanudar" y sólo ofrece
    // "Reintentar" desde cero (verificado en Chrome 156 con un enlace R2
    // vencido). Con 503 la descarga queda interrumpida pero reanudable.
    const status = Number(env.EXPIRED_STATUS || 503);
    return text(status, 'Autorización vencida. Abrí el portal y reanudá la descarga.', { 'Retry-After': '30' });
  }
  const head = await env.BUCKET.head(loc.k);
  if (!head) return text(404, 'Archivo no encontrado.');
  // El locator fija la versión: si el objeto cambió, no mezclar bytes.
  if (loc.e && head.etag !== loc.e) return text(410, 'El archivo cambió. Pedí la descarga de nuevo desde el portal.');
  const size = head.size;
  let range = null;
  const rangeHeader = req.headers.get('Range');
  if (rangeHeader) {
    const ifRange = req.headers.get('If-Range');
    const validatorOk = !ifRange || ifRange === head.httpEtag || ifRange === head.uploaded.toUTCString();
    if (validatorOk) range = parseRange(rangeHeader, size);
    if (range === 'unsatisfiable') return text(416, 'Rango inválido.', { 'Content-Range': `bytes */${size}` });
  }
  const obj = await env.BUCKET.get(loc.k, range ? { range } : {});
  if (!obj) return text(404, 'Archivo no encontrado.');
  const h = new Headers({
    'Content-Type': head.httpMetadata?.contentType || 'application/octet-stream',
    'Content-Disposition': contentDisposition(filename),
    'Accept-Ranges': 'bytes',
    'ETag': head.httpEtag,
    'Last-Modified': head.uploaded.toUTCString(),
    'Cache-Control': 'private, no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  if (range) {
    h.set('Content-Range', `bytes ${range.offset}-${range.offset + range.length - 1}/${size}`);
    h.set('Content-Length', String(range.length));
    return new Response(req.method === 'HEAD' ? null : obj.body, { status: 206, headers: h });
  }
  h.set('Content-Length', String(size));
  return new Response(req.method === 'HEAD' ? null : obj.body, { status: 200, headers: h });
}

// POST /auth  body: token de la API (firmado con AUTH_SECRET, propósito "grant").
// Responde Set-Cookie dl_auth para este host, con vida corta.
async function setAuth(req, env) {
  const grant = await verify(env.AUTH_SECRET, 'grant', (await req.text()).trim());
  const now = Math.floor(Date.now() / 1000);
  if (!grant || !(grant.x > now)) return text(401, 'Token inválido o vencido.');
  const ttl = Number(env.AUTH_TTL_SECONDS || 900);
  const value = await sign(env.AUTH_SECRET, 'auth', { p: grant.p, x: now + ttl });
  const secure = env.COOKIE_SECURE === '0' ? '' : '; Secure';
  return new Response(JSON.stringify({ ok: true, expires_in: ttl }), {
    headers: {
      'Content-Type': 'application/json', 'Cache-Control': 'no-store',
      'Set-Cookie': `dl_auth=${value}; Path=/d/; Max-Age=${ttl}; HttpOnly; SameSite=Lax${secure}`,
    },
  });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === 'OPTIONS' && url.pathname === '/auth') return cors(req, env, new Response(null, { status: 204 }));
    if (req.method === 'POST' && url.pathname === '/auth') return cors(req, env, await setAuth(req, env));
    const m = /^\/d\/([^/]+)\/([^/]+)$/.exec(url.pathname);
    if (m && (req.method === 'GET' || req.method === 'HEAD')) return serveFile(req, env, m[1], decodeURIComponent(m[2]));
    // Rutas sólo para la prueba local (DEV_TOOLS=1): emitir tokens y cargar el objeto.
    if (env.DEV_TOOLS === '1' && url.pathname.startsWith('/dev/')) return devTools(req, env, url);
    return text(404, 'No encontrado.');
  },
};

async function devTools(req, env, url) {
  const now = Math.floor(Date.now() / 1000);
  const key = url.searchParams.get('key');
  if (url.pathname === '/dev/locator') {
    const head = await env.BUCKET.head(key);
    return Response.json({ locator: await sign(env.LOCATOR_SECRET, 'locator', { k: key, e: head.etag, p: url.searchParams.get('p') }), etag: head.etag, size: head.size });
  }
  if (url.pathname === '/dev/grant') {
    return cors(req, env, Response.json({ grant: await sign(env.AUTH_SECRET, 'grant', { p: url.searchParams.get('p'), x: now + 120 }) }));
  }
  if (url.pathname === '/dev/mpu/create') { const u = await env.BUCKET.createMultipartUpload(key, { httpMetadata: { contentType: 'video/quicktime' } }); return Response.json({ uploadId: u.uploadId }); }
  if (url.pathname === '/dev/mpu/part') {
    const u = env.BUCKET.resumeMultipartUpload(key, url.searchParams.get('uploadId'));
    const p = await u.uploadPart(Number(url.searchParams.get('n')), req.body);
    return Response.json(p);
  }
  if (url.pathname === '/dev/mpu/complete') {
    const u = env.BUCKET.resumeMultipartUpload(key, url.searchParams.get('uploadId'));
    const o = await u.complete(await req.json());
    return Response.json({ etag: o.etag, size: o.size });
  }
  return text(404, 'dev: no encontrado');
}
