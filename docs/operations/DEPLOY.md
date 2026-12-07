# Deploy on OVH

Production API and workers run on a dedicated OVH host as of 2026-12-01.
Railway auto-deploy described in older runbooks is legacy. See [RAILWAY.md](RAILWAY.md).

A push to `staging` is not, by itself, a script in this repository that
recreates containers. The 2026-12-02 production note used a manual
`APPLY=1` on the host. As of 2026-12-07, `.github/workflows/edit-smoke.yml`
and `.github/workflows/golden-render.yml` wait up to 10 minutes for
`https://api-staging.genly.pro/health/ready` to advertise the pushed
commit. That wait only passes if something deploys the SHA.

**POR VERIFICAR:** what deploys the staging stack after a push (a hook, a
timer, or a person), and whether production is still the manual apply from
the 2026-12-02 note.

## Prerequisite: the host must be able to fetch the repo

Today the OVH host clones and fetches this repository over **anonymous HTTPS**.
That works only while the repository is public.

If the repository is made private, anonymous `git clone` / `git fetch` fails
and a deploy cannot update source until the host has a **read-only**
credential. Use one of these, and only one:

- a GitHub **deploy key** limited to read access on this repository, or
- a fine-grained read-only token, stored on the host as `OVH_GIT_READONLY_TOKEN`.

Reference the credential by that name. Do not commit the private key or the
token. Do not put the value in an image, in `lyricgen/backend/.env.example`,
or in any file in this repository. Keep it in the host secret store (SSH
`deploy` key for the deploy user, or a git credential helper that reads
`OVH_GIT_READONLY_TOKEN`).

**POR VERIFICAR:** which of the two options will be installed, the Unix user
that runs `git fetch`, and the path of the credential file on the host.
Confirm this before the repository is switched to private, or the next
deploy cannot fetch.

## What this repository actually contains

| Path | Role |
| --- | --- |
| `deploy/ovh/docker-compose.yml` | Worker services for one deployment (render, default, prores, interactive, batch-short, batch-render). The file says the API image is deployed separately and must get the same `PRORES_PORTAL_QUEUE`, `PRORES_PREWARM_QUEUE`, `PRORES_SEMAPHORE_NAME`, and `PRORES_SEMAPHORE_DIR`. |
| `deploy/ovh/start-workers.sh` | One process per role, including `quality`, which the compose file does not define. |
| `lyricgen/Dockerfile.worker` | Worker image. Build context is `lyricgen/`. |
| `docs/OVH_WORKERS.md` | Queue layout after 2026-12-01. Staging and production are two deployments on the same host (separate DB, Redis, and RQ prefixes) that share CPU and `/var/lock/genly-prores`. |

The compose file does not define Postgres, Redis, the API, or TLS. It is
not a full production stack.

### Worker roles (from `start-workers.sh` and `docs/OVH_WORKERS.md`)

| Role | `QUEUES` | Whisper at start |
| --- | --- | --- |
| render | `enterprise,canary` | no |
| default | `default` | no |
| prores | `prores_portal,prores_prewarm` | no |
| interactive | `transcription,bg_preview,audio_preview` | `WHISPER_PRELOAD=1` |
| batch-short | `campaign_control,transcription_batch` | `WHISPER_PRELOAD=1` |
| batch-render | `batch_render` | no |
| quality | `transcription_quality` | no |

Run more ProRes processes than `PRORES_MAX_CONCURRENCY`. A download must
not consume every encode slot. See `docs/OVH_WORKERS.md`.

## What the 2026-12-02 production deploy note records

That note is a point-in-time report. The scripts it names are **not** in
this repository. Treat the details below as what happened that day, not as
a command you can copy from git.

- Image name pattern: `genly-portability-lab:<short-sha>`.
- Staging and production were separate stacks on the same host. One staging
  observation used 10 containers from the same image digest.
- The production apply recreated 10 containers, did not touch Postgres or
  Redis, and kept the previous image on the host.
- Gate before apply: in-flight work 0, queue depth 0, prepare 0, and a
  backup whose age was reported in minutes (about 54 minutes that day).
- Apply was explicit: `APPLY=1` and `MAX_WAIT_MIN=30`, through host scripts.
- One window was armed with a transient systemd timer and cancelled with
  `systemctl stop` on that timer unit.
- An earlier attempt aborted because systemd ran `git` as root against a
  worktree owned by the deploy user. The recorded fix was
  `git config --system --add safe.directory <worktree>`. File contents and
  ownership were not changed.
- After apply: API healthy; a local probe and the public API host
  (`api.genly.pro`) returned HTTP 200.
- Flags observed that day (names and states only): `DELIVERY_QC_GATES_OFF=1`,
  publication notify unset (treated as off), `REQUIRE_EXTERNAL_DELIVERIES_DB`
  absent, deliveries destination mode `local` against the production
  Postgres database.

**POR VERIFICAR:**

- Whether those host scripts are still the deploy path, and their current paths.
- Worktree layout on the host (one directory per SHA, or a single checkout).
- Whether 10 containers is still the production count, and which container is the API.
- Env file names and paths for staging vs production. The note mentioned a staging env file that was easy to point at the wrong generation. Confirm the file before apply.
- Whether `safe.directory` is still required for the user that runs the deploy.
- How the API image is built. `deploy/ovh/docker-compose.yml` builds workers from `lyricgen/Dockerfile.worker`. The 2026-12-02 note does not document a separate API build command.
- The exact gate commands (what "prepare=0" checks, and how backup age is measured).

## Checklist using only confirmed constraints

1. Confirm the host can `git fetch` the target SHA (see the prerequisite above).
2. Confirm CI is green for that SHA.
3. If the 2026-12-02 gate is still in force: no in-flight work, queues empty, backup fresh. **POR VERIFICAR** the commands.
4. Keep the previous image until the new containers are healthy. The 2026-12-02 apply did this.
5. Do not recreate Postgres or Redis as part of an application deploy. The 2026-12-02 apply did not.
6. After the old containers are gone, `/health/ready` must be HTTP 200, and the public API must answer. During the rollout, a 503 from `/health/ready` with reason `worker_fleet_incoherent` means the fleet is still mixed. `/health/deploy` is the check that does not treat that mix as down. Database and Redis failures are 503 on both. See [MONITORING.md](MONITORING.md).
7. If the new release is bad, follow [ROLLBACK.md](ROLLBACK.md). Do not debug forward on production.

There is no supported `docker compose down` sequence in this repository for
the production host. `deploy/ovh/docker-compose.yml` describes worker
processes; it is not the script that recreated the 10 containers on
2026-12-02.
