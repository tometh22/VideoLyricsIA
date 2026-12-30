# Rollback on OVH

Pushing a revert to git does not roll production back. The OVH host does
not auto-deploy. See [DEPLOY.md](DEPLOY.md).

## Routine application rollback

The 2026-12-02 production deploy kept the previous image on the host and
had a host-side rollback script next to the apply script. Neither script
is in this repository.

Until the current script is confirmed, a rollback should:

- start the retained previous image tag, not rebuild from an untested tree
- leave Postgres and Redis data in place, unless the incident is data
  corruption (then use [BACKUPS.md](BACKUPS.md), not an app rollback)
- re-check `/health/ready`, queue drain, and the public API

**POR VERIFICAR:** the current rollback command, how many previous image
tags are kept, whether rollback recreates the same container set, and
whether it can run while Postgres and Redis stay up.

Do not use `docker compose down` from `deploy/ovh/` as the production
rollback. That file does not define the API, Postgres, or Redis, and it
was not the script used on 2026-12-02.

## Database

Do not run `pg_restore --clean` against production as an application
rollback. `--clean` drops objects before restoring them.

An October 2026 Railway promotion note treated one specific set of
migrations as additive (old code ignored new columns). That note is legacy
and does not prove the current OVH rule.

**POR VERIFICAR:** whether the API on OVH runs Alembic on startup, whether
every production migration is required to be backward compatible, and
whether any OVH release has been rolled back across a migration.

## Rehearsed Railway ↔ OVH cutover (lab only)

A separate cutover draft describes moving the writer from Railway (A) to
OVH (B) and back. It was rehearsed only in a lab (a simulated Railway side,
an OVH side, local containers). The draft states that none of the steps
were run against Railway, DNS, or Cloudflare. It is background for a
future cutback to the cold backup, not the daily OVH rollback.

The draft's reference tree was staging at 2026-11-24. Re-read the code
before using it. The points below match that draft and, where noted, the
current tree.

### Controls the draft relies on

| Control | Where it lives | What it does |
| --- | --- | --- |
| Submission pause | Redis key `ops:submissions_paused`, or env `SUBMISSIONS_PAUSED=1` (`lyricgen/backend/ops_control.py`) | Draft: HTTP 503 `submissions_paused` on upload, transcribe, generate, edit/retry/enable-prores, and `/jobs/*` producers. It does **not** stop `PATCH /editor/{id}`, auth, or admin writes. There is no global read-only mode. |
| Worker suspend | `rq suspend` (Redis key `rq:suspended`). RQ is pinned at 1.16.2 in `lyricgen/backend/requirements.txt`. | Draft: workers run with the scheduler enabled. Wait until in-flight keys are empty or a timeout hits. |
| Database writer gate | `ALTER DATABASE … SET default_transaction_read_only=on`, then terminate app sessions, or scale the API to 0 | Required because the submission pause still allows editor saves. The draft says this is a write against the source database and needs explicit approval on the day. |
| Queue recovery | `job-outbox-reconciler` (unique `dedupe_key`) and `quality-pending-reconciler` | Draft: re-queue pending work from Postgres. |
| Stuck-job reaper | not started when `ENVIRONMENT=test` | Draft: lab `/health/ready` was 200 with `reaper_never_ticked`. Staging did run the reaper. |

### Order recorded in the draft (A → B, or B → A for rollback)

1. Pause submissions on the side that is currently writing.
2. `rq suspend` on that side. Wait until in-flight work is 0 or the timeout hits.
3. Set that side's database `default_transaction_read_only=on` and terminate app sessions (or scale its API to 0).
4. Final sync: `pg_dump -Fc` from the frozen side, `pg_restore --clean` into the side that will become the writer (session with `default_transaction_read_only=off`). Check per-table counts and `alembic_version`.
5. Reconcile Redis: export queued / scheduled / started ids, reconcile against Postgres, import into the destination with the same job id, skipping terminal and already-present jobs.
6. Change the route (Cloudflare/DNS in the draft). The draft says this needs explicit authorization.
7. Make the destination database writable and reconnect.
8. `rq resume` on the destination and clear `ops:submissions_paused`.
9. Check `/health/ready` 200, one coherent fleet, queues draining, a single writer.

Leave the old side frozen (read-only, workers suspended, its Redis queue
intact) for the whole rollback window. The lab left jobs on the old side
that had already been migrated. Do not resume that old queue without
reconciling against Postgres again.

### Lab measurements (not production)

The draft reports, for a lab workload: write cutoff about 1.7 seconds,
full procedure about 2 seconds, RPO 0 on the writes it accepted, and zero
writes accepted from a client aimed at the inactive side.

It also says those numbers do not extrapolate. Dump size, DNS/Cloudflare
propagation, and worker warm-up (Whisper on the order of 15 seconds)
dominate outside the lab. After containers were recreated, one scheduled
quality retry took about 8.7 minutes instead of 30 seconds. The draft's
margin is that scheduled work may take up to about 10 minutes after the
new side starts.

**POR VERIFICAR:** production and staging database sizes, current
Cloudflare TTL and who may change DNS, whether `rq suspend` and the
submission pause are still the controls used on the OVH host, and whether
the reaper runs in the production `ENVIRONMENT`. The draft's RTO is not a
production SLO.
