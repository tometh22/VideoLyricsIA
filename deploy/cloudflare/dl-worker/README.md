# Descarga de ProRes reanudable con autorización renovable (parte 2, t177u)

Objetivo: que el portal pueda renovar la autorización del MISMO archivo y que
Chrome retome desde el último byte aunque haya vencido la autorización
anterior, con los bytes saliendo directo de R2 (nunca por OVH).

## Lo que se midió en Chrome 156 (headless, Linux)

| Prueba | Resultado |
|---|---|
| Enlace R2 firmado de 6 h, corte a ~1,21 GB, "Reanudar" | `Range: bytes=1211760640-` + `If-Range: "<etag>"` → 206 desde ese byte; ETag multipart del archivo final = el de R2 |
| Enlace R2 de 120 s, corte, reanudar después del vencimiento | R2 responde 403 → "Failed - Forbidden"; Chrome **quita "Reanudar"** y sólo ofrece "Reintentar" (desde cero) |
| PoC Worker (wrangler local, archivo de 4,83 GB), corte a 1,28 GB, cookie vencida | Reanudar sin cookie → 503; Chrome mantiene "Reanudar" y el parcial |
| Mismo PoC tras renovar la cookie desde el portal | `Range: bytes=1282379776-` + `If-Range` + cookie → 206 `bytes 1282379776-4831838207/4831838208`; sha256 final = origen |

Conclusión clave: Chrome reanuda siempre contra la **misma URL** con
`Range` + `If-Range`. Si la autorización viaja en la URL (firma S3), vencida la
firma no hay forma de "renovar" ese pedido. Y un 401/403 convierte la
descarga en no reanudable.

## Opciones evaluadas

### (a) Gestor de descargas en el portal (fetch + Range por tramos + File System Access API)
- Chrome/Edge en Windows soportan `showSaveFilePicker` y `FileSystemWritableFileStream`
  (con `seek`/`write` en posición). Memoria baja (tramos de 64 MiB).
- Requiere CORS en el bucket R2 para GET con `Range` desde umg.genly.pro /
  umgchile.genly.pro (cambio de configuración de R2).
- Reanudar entre sesiones: hay que guardar el `FileSystemFileHandle` en IndexedDB
  y pedir permiso otra vez; con `keepExistingData` Chrome copia el archivo
  parcial a un `.crswap` (para 9 GB es lento y duplica disco temporalmente).
- Si se cierra la pestaña, la descarga se detiene (no la gestiona Chrome).
- No funciona en Firefox/Safari (sin File System Access de escritura).
- Riesgo medio; mucho código de cliente propio.

### (b) Service Worker que intercepta la descarga y re-firma al recibir 403
- Las reanudaciones del gestor de descargas de Chrome no pasan por el Service
  Worker de la página de forma confiable, y el SW puede terminarse en streams
  largos (límite de vida de eventos). StreamSaver usa trucos de keep-alive.
- Un archivo de 4–9 GB "servido" por el SW hace que la descarga dependa de
  que la pestaña siga abierta. Frágil. **Descartada.**

### (c) Dominio propio de R2 + Worker con token renovable  ← **recomendada**
- URL estable por archivo: `https://dl.genly.pro/d/<locator>/<nombre>`.
  `locator` = {clave R2, etag, portal} firmado (HMAC) por la API. Identifica el
  archivo y su versión; no autoriza por sí solo y no vence.
- Autorización: cookie `dl_auth` (HttpOnly, Secure, SameSite=Lax, Path=/d/,
  host dl.genly.pro) con vencimiento corto (p. ej. 15 min). El portal la
  renueva mientras está abierto (POST `https://dl.genly.pro/auth` con un grant
  de 2 min que firma la API, CORS con credenciales sólo para los dos dominios
  del portal). umg.genly.pro y dl.genly.pro son mismo sitio: la cookie es de
  primera parte (no la afecta el bloqueo de cookies de terceros).
- El Worker valida locator + cookie, hace `head` del objeto, respeta `Range` e
  `If-Range` (ETag/Last-Modified) y responde 206 con `Content-Range`, ETag
  fuerte y `Content-Disposition` con `filename` ASCII + `filename*` UTF-8.
- Autorización vencida → **503 + Retry-After**, no 403: así Chrome mantiene la
  descarga como reanudable. Al volver al portal (cookie renovada) "Reanudar"
  sigue desde el último byte, sobre la misma URL.
- Si el objeto cambió (otra corrección publicada), el locator no coincide con
  el etag → 410; el portal pide la descarga de nuevo.
- Bytes: R2 → Worker (borde de Cloudflare) → navegador. OVH sólo firma el
  locator y el grant (dos respuestas JSON pequeñas).
- Costo: 1 invocación de Worker por pedido/reanudación (centavos por millón);
  egreso de R2 sigue siendo gratis; el Worker sólo pasa el stream (CPU mínima).
- ¿Reanuda Chrome si la URL es la misma y el token va en cookie? Sí: la
  reanudación manda las cookies vigentes del perfil en ese momento (probado en
  el PoC: la renovación posterior al corte fue la que habilitó el 206).

## Riesgos de (c)
- Nuevo componente (Worker + DNS dl.genly.pro + secreto compartido con la API).
  Rotación de secretos: aceptar dos claves durante el cambio.
- Cookie de mismo sitio: si un subdominio de genly.pro fuera comprometido,
  podría intentar fijar cookies; mitigación: cookie host-only en dl.genly.pro,
  HMAC por portal, vida corta.
- 503 durante la ventana vencida: Chrome puede autorreintentar unas veces y
  después queda en "Reanudar"; el portal debe avisar "Volvé a abrir el portal
  para reanudar".
- Antivirus corporativos que reescriben `Range`: igual que con R2 directo.
- No cubre a quien comparte el enlace fuera del portal (sin cookie → 503).

## Despliegue propuesto (requiere OK; nada de esto se aplicó)
1. Crear el Worker `genly-dl` con binding R2 `genly-deliverables` (sólo lectura
   en el código) y secretos `LOCATOR_SECRET`, `AUTH_SECRET`; `DEV_TOOLS` sin definir.
2. Ruta/dominio `dl.genly.pro` → Worker (Custom Domain de Workers).
3. API: endpoint de grant (`POST /api/deliveries/grant`) y, en
   `/api/deliveries/{id}/download/{ft}`, devolver `url = https://dl.genly.pro/d/<locator>/<nombre>`
   para ProRes detrás de un flag (`PORTAL_DL_WORKER=1`), con fallback a la URL
   firmada de R2 de 6 h (parte 1).
4. Portal: renovar la cookie al cargar y cada 5 min; aviso de reanudar.
5. Probar en staging con un ProRes real (corte, vencimiento, renovación) antes
   de activar el flag en prod.

## Reproducir el PoC (local, sin Cloudflare)
1. `npx wrangler dev --env dev --port 8787` (R2 local) y `.dev.vars` con `LOCATOR_SECRET`/`AUTH_SECRET` aleatorios.
2. Cargar un archivo grande: `python3 poc/upload-local-r2.py` (partes de 64 MiB).
3. Servir `poc/portal.html` en `http://umg.genly.test:8788` y obtener un locator con `/dev/locator`.
4. `node poc/chrome-test.js <salida> <locator.json> 1200000000 75` (Chrome + proxy con corte).
Tests: `node --test test/worker.test.mjs`.
