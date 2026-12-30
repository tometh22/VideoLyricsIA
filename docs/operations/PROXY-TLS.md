# Proxy and TLS

What terminates TLS in front of the OVH API, and which proxy is on the
public path, is **not defined in this repository.**

**POR VERIFICAR:**

- The component that terminates TLS for `api.genly.pro` (Cloudflare, a
  reverse proxy on the OVH host, or an OVH load balancer).
- Where the certificate and private key live. Names only if they are
  files on the host; do not copy key material into git.
- The origin address and port the proxy uses to reach the API container.
  Do not publish IP addresses in this doc; keep them in the host config.
- HTTP to HTTPS redirects, HSTS, and which headers the app trusts
  (`X-Forwarded-Proto`, `X-Forwarded-For`).
- Whether staging has a separate hostname and certificate.

## What the sources do say

### Public names already used in the repo

- `api.genly.pro` is the public API host checked in the 2026-12-02 deploy
  note (HTTP 200 after apply) and in older promotion notes.
- `genly.pro` is the public product site. Older docs say the web UI is
  hosted on Vercel. **POR VERIFICAR** that Vercel is still the frontend
  host after the API moved to OVH.

### Cutover draft (lab only, not executed against DNS)

The Railway→OVH cutover draft says the route change is a Cloudflare/DNS
change and requires explicit authorization. It also says to lower the DNS
TTL 24 hours before the change. The draft states that step was not run
against Cloudflare. It does not document the current record set.

### Application behavior that assumes a proxy

- Upload code comments mention a Cloudflare proxy timeout and a
  direct-to-R2 PUT so large bodies do not pass through the proxy
  (`lyricgen/backend/main.py`). That is evidence the app was written to
  sit behind Cloudflare. It is not a diagram of the current edge.
- `/health/live` is the cheap liveness probe (no DB or Redis).
  `/health/ready` is strict readiness: HTTP 503 when status is `down`,
  which in staging and production includes an incoherent fleet, not only
  a dead database or Redis. `/health/deploy` keeps that fleet mismatch
  at `degraded` (HTTP 200). See [MONITORING.md](MONITORING.md).

### Nginx in the repo (not confirmed as the OVH edge)

`lyricgen/nginx/nginx.conf` is the nginx config mounted by
`lyricgen/docker-compose.yml`:

- Listens on port 80 only (`server_name _`). The compose file also
  publishes 443 and mounts `lyricgen/nginx/ssl`, but this config has no
  `listen 443` server block.
- Proxies API paths to `upstream app` at `app:8000`.
- Sets `X-Forwarded-For` and `X-Forwarded-Proto`.
- `client_max_body_size 200M`. The comment says production uploads go
  direct-to-R2 and nginx does not see the audio.
- Rate-limit zones for general API, auth, and upload.

`lyricgen/nginx/ssl/` is only a `.gitkeep`. No certificate is in git.
That is correct; do not add one.

**POR VERIFICAR:** whether the OVH host runs this nginx, a different
nginx, Caddy, or no local proxy at all. `docs/RUNBOOK.md` (legacy) draws
"Caddy / nginx" in front of the API. There is no Caddyfile in the repo.
The only Caddy mention found is that diagram.

## What not to do

- Do not commit private keys, origin certificates, or Cloudflare API tokens.
- Do not change DNS or Cloudflare from a documentation change.
- Do not assume the compose nginx is what clients hit in production.
