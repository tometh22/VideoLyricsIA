# Monitoring and alerts

## Health endpoints (in the API)

Defined in `lyricgen/backend/main.py`:

| Endpoint | Use |
| --- | --- |
| `GET /health/live` | Liveness only. No database, Redis, or R2. Prefer this for a high-frequency external probe. |
| `GET /health/ready` | Strict readiness. Same payload as `/health`. HTTP 503 when status is `down`. |
| `GET /health` | Legacy full snapshot. Same 200/503 mapping as `/health/ready`. |
| `GET /health/deploy` | Same snapshot with fleet enforcement off (`enforce_fleet_readiness=False` in `main.py`). A release mismatch stays `degraded` (HTTP 200). Database and Redis failures are still HTTP 503. |

HTTP mapping for all four except `/health/live`: `ok`, `degraded`, and `starting` are 200. `down` is 503.

`/health` and `/health/ready` call `health_snapshot()` with fleet enforcement **on**. In `staging` and `production`, `FLEET_READINESS_STRICT` defaults to on (`observability._fleet_readiness_config`). An incoherent fleet is then status `down`, reason `worker_fleet_incoherent`, not `degraded`. Incoherent means any of: backend code fingerprint (or git release, if a side has no fingerprint) does not match, RQ payload protocol differs, a required queue has no consumer, or a service has fewer live replicas than `EXPECTED_WORKER_REPLICAS` / `EXPECTED_SHORT_WORKER_REPLICAS` (and the batch/quality equivalents when those queues are enabled). A timing-config mismatch is also `down` on these two endpoints (`timing_config_mismatch` or `timing_config_unreported`), including when strict fleet mode is off.

`/health/deploy` is the rollout-safe check. Use it while the API is already on the new release and workers are still on the old one. A 503 there is a dependency failure. A 503 on `/health/ready` during that window is the expected strict fleet result, not by itself a Postgres or Redis outage. Read `reasons` in the JSON body.

`disk_low` and `workers_alive == 0` (`no_workers`) are `degraded` (HTTP 200) on every health endpoint. A short fleet against the expected replica counts is the strict 503 path above, not `no_workers`.

The 2026-12-02 deploy note checked that the API was healthy and that
`api.genly.pro` returned HTTP 200. It does not say which path was probed.

**POR VERIFICAR:** the URL and path the host's own process manager probes,
and whether `/health/ready` is the post-deploy gate in the current script.

## Sentry

`SENTRY_DSN` (see `lyricgen/backend/.env.example`) turns on error reporting.
Empty means Sentry is off. The legacy runbooks say to watch Sentry for 30–60
minutes after a deploy. That habit still applies; the Railway dashboard
steps in those runbooks do not.

**POR VERIFICAR:** which Sentry project receives OVH production events, and
which alert rules page a person. Do not paste a DSN into this doc.

## In-app status page

`docs/STATUS_PAGE_SETUP.md` describes the product status page (`/status` on
the frontend, `/service-status` on the API) and an admin screen to publish
incidents. The hosting assumptions in that doc that name Railway are legacy;
the application endpoints are in the tree.

The status page cannot report a total outage of the frontend and the API
together. An external probe has to do that.

## GitHub Actions uptime workflow

`.github/workflows/uptime.yml` runs every 5 minutes on GitHub-hosted
runners. It calls `python -m scripts.preflight.uptime_ping` with:

| Secret name | Role |
| --- | --- |
| `PRODUCTION_API_URL` | Base URL to probe |
| `RESEND_API_KEY` | Send the alert mail |
| `RESEND_FROM` | From address |
| `ALERT_EMAIL` | Recipient |

`uptime_ping.py` probes `PRODUCTION_API_URL` plus `/health/deploy`, not
strict `/health`. The default base URL in that script is
`https://api.genly.pro`. Three consecutive failures send mail and fail
the run. An empty secret uses the default. A secret that still holds a
Railway URL would override it.

**POR VERIFICAR:** the value of the `PRODUCTION_API_URL` secret (name
only). The code default is the public API host.

## Smoke workflows (as of the 2026-12-07 staging CI change)

These files name the host. They do not prove the host is healthy.

| Workflow | When it runs | Host in the file |
| --- | --- | --- |
| `edit-smoke.yml` | Push to `staging` that touches deployable backend, or manual dispatch | Staging defaults to `https://api-staging.genly.pro` when `STAGING_API_URL` is empty or still a `*.up.railway.app` URL. Production dispatch uses `PRODUCTION_API_URL`. On push it waits for `/health/ready` to show that commit. |
| `golden-render.yml` | Nightly cron, push to `staging` that touches the render pipeline, or manual dispatch | On push, waits on `https://api-staging.genly.pro/health/ready`. |
| `campaign-access-smoke.yml` | Push to `staging` that touches campaign-access paths | `https://api-staging.genly.pro` in `campaign_access_smoke.py`. |
| `daily-smoke.yml` | Daily cron and manual dispatch | `PRODUCTION_API_URL`, default `https://api.genly.pro` in `daily_smoke.py`. |
| `ops-daily-report.yml` | Manual dispatch only | Cron removed in the workflow file on 2026-12-07. The comment says the mail send was failing and the workflow had been disabled in GitHub. |

`DB backup to R2` is not an alert. See [BACKUPS.md](BACKUPS.md).

This document does not change those workflows.

## Sentinel

`sentinel/` is a Telegram bot that receives Sentry webhooks, investigates,
and can open a pull request to `staging`. Its setup notes still say to
deploy it as a Railway service and to attach Railway logs. 

**POR VERIFICAR:** whether Sentinel is running after the move to OVH, and
where. Do not treat `sentinel/railway_logs.py` as a view of the OVH host.

## What a human checks after a deploy

From the deploy note and the health endpoints, not from an unconfirmed
dashboard:

1. After the old containers are gone, `/health/ready` is HTTP 200. While
   API and workers still differ, `/health/ready` returns 503 with
   `worker_fleet_incoherent` in staging and production (strict default).
   That is not a dependency outage. `/health/deploy` stays HTTP 200 for
   that mismatch and still returns 503 if the database or Redis is down.
2. The coherent fleet matches on backend code fingerprint when both sides
   publish one, not on git SHA alone. A frontend-only SHA change must not
   be read as a broken fleet. See `worker_fleet_coherence` in
   `lyricgen/backend/observability.py`.
3. Queues are draining (`/admin/queue` as an admin). The 2026-12-02 gate
   required queue depth 0 **before** apply, not after.
4. No new 5xx burst. The deploy note recorded zero new 5xx during that
   apply. That is one observation, not a standing alert rule.
5. Sentry has no new issue tied to the release. **POR VERIFICAR** the
   project and the paging rule.

**POR VERIFICAR:** disk, CPU, and Postgres alerts on the OVH host
(provider panel, node exporter, or something else). Nothing in the repo
describes an OVH metrics agent.
