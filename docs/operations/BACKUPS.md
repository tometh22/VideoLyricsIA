# Backups and restore

The 2026-12-02 OVH deploy note treated a recent backup as a gate (age
reported in minutes before apply). It does not say which job produced that
backup. How the OVH Postgres is backed up **today is not confirmed by this
repository.**

**POR VERIFICAR:** the job that backs up the OVH production database, its
schedule, retention, where the files live, who can read them, and the last
date a restore was actually tested. Do not assume the mechanisms below are
that job.

## Mechanisms that exist in the repo

### 1. GitHub Actions: `DB backup to R2`

File: `.github/workflows/db-backup.yml`.

- Schedule in the file: every 6 hours (`0 */6 * * *`), plus `workflow_dispatch`.
- Runs `python -m scripts.preflight.db_backup` from `lyricgen/backend`.
- Source DSN: GitHub Actions secret `DATABASE_URL` (name only; the value is not in git).
- Destination: Cloudflare R2, using secrets `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT_URL`, `R2_BUCKET`.
- Format: `pg_dump -Fc` (custom format). The script refuses to upload a dump with zero `TABLE DATA` entries.
- Object prefix: `BACKUP_PREFIX` (default `db-backups`). Retention: `BACKUP_KEEP` (default 28, which is 7 days at a 6-hour cadence).
- The workflow comment describes this as an extra layer on top of the provider's native backups. The job still installs a Postgres 18 client (that pin was for Railway).
- The same file says the workflow was **paused in GitHub** (`disabled_manually`) at the 2026-12-01 cutover. The cron stays in the file so the cadence is recorded, and it does not run while GitHub has the workflow disabled. The comment says not to turn it back on until `DATABASE_URL` is confirmed to point at the OVH database and a restore test has worked. `workflow_dispatch` works only after that re-enable.

**POR VERIFICAR:** that the GitHub setting still matches that comment, whether `DATABASE_URL` points at OVH or at a retired Railway database, and the Postgres major version on OVH.

Restore steps, as written in `lyricgen/backend/scripts/preflight/db_backup.py` (variable names only):

```bash
aws s3 cp "s3://$R2_BUCKET/db-backups/<file>.dump" ./restore.dump \
  --endpoint-url "$R2_ENDPOINT_URL"
pg_restore --no-owner --no-acl --clean --if-exists \
  -d "$TARGET_DATABASE_URL" restore.dump
```

`--clean` drops existing objects. Run that against a new empty database,
or a snapshot you can throw away, until a production restore drill says
otherwise. **POR VERIFICAR** a documented drill.

### 2. Shell script: `lyricgen/scripts/backup.sh`

Local or cron `pg_dump` piped to gzip. Defaults in the script: host
`localhost`, user `genly`, database `genly`, directory `./backups`,
retention 30 days. Optional upload if `S3_BACKUP_BUCKET` is set.

Nothing in the repo says the OVH host runs this script.

### 3. Compose profile: `lyricgen/docker-compose.yml` service `backup`

A one-shot `pg_dump | gzip` into `./backups`, retention 30 days, started
only with the compose profile `backup`. It targets the Postgres service
**inside that compose file** (local/dev stack, Postgres 16 in the file).
It is not the OVH production backup.

## Redis

Redis holds queues, not the canonical job state. Canonical state is
Postgres. The cutover draft says queued work can be rebuilt from the
Postgres outbox after a move. See [ROLLBACK.md](ROLLBACK.md).

**POR VERIFICAR:** whether OVH Redis is persisted (RDB/AOF), and whether
anyone depends on that persistence for a restore.

## Object storage (R2)

Deliverable masters live in Cloudflare R2 (`R2_BUCKET` and related
variables in `lyricgen/backend/.env.example`). A database restore does not
restore object bytes.

**POR VERIFICAR:** R2 versioning or lifecycle rules, and whether a second
copy of the bucket exists. `docs/RUNBOOK.md` (legacy) asked for bucket
versioning or a monthly snapshot; that is a request in an old runbook, not
evidence it was done.

## Restore order when both the database and the app are wrong

1. Stop writers first (submission pause is not enough; editor saves still
   write). See the writer gate in [ROLLBACK.md](ROLLBACK.md). **POR VERIFICAR**
   the exact production commands.
2. Restore Postgres into a **new** database and check `alembic_version` and
   table counts before pointing `DATABASE_URL` at it.
3. Reconcile queues from Postgres. Do not resume an old Redis queue blindly.
4. Confirm `/health/ready` and a single writer before opening submissions.
