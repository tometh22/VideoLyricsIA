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

The workflow comment says three consecutive `/health` failures send mail
and fail the run. A 2026-12-07 audit reported this workflow green, and
reported other scheduled workflows (`Daily smoke check`, `golden-render`,
`Edit smoke`, `Campaign access smoke`) failing, with a hypothesis that
they still call retired `*.up.railway.app` URLs. That cause was not
confirmed from logs in the audit.

**POR VERIFICAR:**

- `PRODUCTION_API_URL` is the OVH public API, not a Railway URL.
- Which of the smoke workflows are still supposed to run, and against which host.
- The `DB backup to R2` workflow (see [BACKUPS.md](BACKUPS.md)) was reported manually disabled. It is not an alert by itself; a disabled backup is a gap.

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
