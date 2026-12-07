# Monitoring and alerts

## Health endpoints (in the API)

Defined in `lyricgen/backend/main.py`:

| Endpoint | Use |
| --- | --- |
| `GET /health/live` | Liveness only. No database, Redis, or R2. Prefer this for a high-frequency external probe. |
| `GET /health/ready` | Readiness. Same payload as `/health`. HTTP 503 when status is `down` (required dependency unreachable). HTTP 200 with `degraded` for non-critical issues (low disk, no live workers). |
| `GET /health` | Legacy full snapshot. Kept so existing monitors keep working. Same 200/503 mapping as `/health/ready`. |
| `GET /health/deploy` | Fleet check that does **not** require every worker to already be on the new release (rolling start). DB/Redis failures are still 503. |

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

1. `/health/ready` is 200 and not `down`.
2. Workers are on the SHA that was just applied (the API fleet check
   reports a mismatch as degraded when releases differ).
3. Queues are draining (`/admin/queue` as an admin). The 2026-12-02 gate
   required queue depth 0 **before** apply, not after.
4. No new 5xx burst. The deploy note recorded zero new 5xx during that
   apply. That is one observation, not a standing alert rule.
5. Sentry has no new issue tied to the release. **POR VERIFICAR** the
   project and the paging rule.

**POR VERIFICAR:** disk, CPU, and Postgres alerts on the OVH host
(provider panel, node exporter, or something else). Nothing in the repo
describes an OVH metrics agent.
