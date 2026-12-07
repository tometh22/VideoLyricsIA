> **LEGACY — Railway era.** Production moved to a dedicated OVH host on 2026-12-01. Railway is a cold backup only. Current runbooks: [docs/operations](operations/README.md). This file is kept for history and is not the operating procedure for the OVH host.

# Release runbook — shipping to prod without breaking it

The repeatable process for every backend change. Core principle: **separate
deploy from release** — ship small, reversible steps, **one at a time**, soak in
staging, observe, and have the rollback written *before* you push.

Topology: feature branch → CI (`backend` + `frontend` required) → PR → **staging**
(soak) → promote to **main** (prod). `main` and `staging` are protected (PR only).
Railway deploys `staging` on push (~2 min) and `main` after CI; Railway build is
slow (~20–30 min).

---

## The path every change takes

```
branch (ONE focused change) → CI green + `make check` → PR review
   → merge to STAGING → soak + observe → (perf changes: load-test)
   → promote STAGING → main (PROD) → watch 30–60 min → OK / rollback
```

One change per PR. One deploy at a time — **never a burst** (a 2nd SIGTERM mid-drain
can kill an in-flight render). Never ship two risky changes together.

---

## CI execution

Backend tests run in four file-based partitions on separate runners, each with
its own PostgreSQL service. The required `backend` check verifies that every
partition succeeded and that their manifests cover the exact collected test
inventory once, with no missing, duplicated or foreign tests. Existing marker
exclusions and the infrastructure-skip audit remain in force. Real MoviePy/libass
and the dependency vulnerability gate run on partition 0 and remain blocking.

Docker image builds run alongside the test jobs. `ci-gate` still requires the
backend, frontend, real editor collaboration, Sentinel and both image builds.
Parallel execution does not change the release or staging verification gates.
Shard inventories and test output are retained as CI artifacts for seven days.
Compare workflow job timings to measure the critical path and diagnose failures.

## Pre-deploy checklist

- [ ] CI green; `make check` passes locally (pre-push hook enforces it)
- [ ] PR reviewed (second pair of eyes, or adversarial review for risky diffs)
- [ ] **Rollback written**: the exact command — `git revert <sha>` / flip env flag / scale service to 0
- [ ] Diff is logic-identical OR behind a default-safe flag (see risk classes below)
- [ ] **Idle window confirmed**: no UMG/enterprise render in flight (check `/admin/queue`)
- [ ] DB migrations (if any) are backward-compatible (expand-contract; never drop-then-add)

## During deploy

- [ ] Deploy ONE change; wait for it to reach "healthy" before anything else
- [ ] Watch the deploy logs through rollout completion

## Post-deploy — watch for 30–60 min

- [ ] **Error rate** in Sentry — any new spike tied to the deploy?
- [ ] **Latency** p95/p99 on the API
- [ ] **DB pool utilization** (exposed by `/health`) — the signal for event-loop/pool changes
- [ ] **Queue depth** (`/admin/queue`) — the signal for worker changes
- [ ] One real end-to-end render as a smoke test

If any red → execute the written rollback immediately. Don't debug forward in prod.

---

## Risk classes — how each kind of change ships

| Class | Example | Release mechanism | Rollback |
|---|---|---|---|
| **Flag-gated** | new behavior behind `ENV_FLAG` defaulted to current | flip on in staging → soak → flip on in prod | flip flag off (no redeploy) |
| **Logic-identical** | `async def`→`def` (Tier 2) — can't be flagged | tests + staging soak + load-test + low-traffic window | `git revert` (rehearsed) |
| **Additive infra** | new worker service alongside existing (Tier 3) | deploy new service at low scale → ramp | scale new service → 0 |
| **Migration** | schema change | expand → deploy → backfill → contract (separate PRs) | the expand step is reversible; never contract before prod is fully on the new shape |

Prefer flag-gated. Where impossible (logic-identical), the safety net is coverage +
soak + fast revert, so those go out in a **low-traffic window** with eyes on the
dashboards.

---

## Railway-specific gotchas

- **No burst deploys** — kills in-flight renders. One at a time, wait for healthy.
- **Build ~20–30 min** — plan around it; not instant.
- **`RAILWAY_SHUTDOWN_TIMEOUT_SECONDS=1200`** on Worker — leave it; it's what lets a render finish across a deploy. Verify it's still set after any service recreation.
- **One runtime deployment cohort** — API and all five worker services share watch patterns. Frontend-only releases must deploy the workers too; the quality CAS token includes the Git SHA.
- **No native canary / percentage rollout** — staging soak is the substitute. For true canary/blue-green/SLO-driven auto-rollback you'd need a traffic proxy or a flag service (LaunchDarkly/Flagsmith); that's a separate investment, relevant around the ~50-user scale inflection.

### SHA-bound runtime and watch-pattern contract

`queue_jobs._transcription_quality_runtime_token()` binds quality work to the
release SHA, policy, pipeline configuration and calibration. A worker with a
different token discards the work before taking its snapshot. Equal backend code
fingerprints alone therefore do not make different release SHAs compatible.

The API, Worker, ShortWorker, BatchWorker, BatchShortWorker and quality-worker
share the same watch paths. They cover root `/VERSION`, frontend, backend,
assets, both Dockerfiles and the six runtime-service TOML files. This makes a
frontend-only release select the complete cohort. Frontend tests or package
changes without a version bump also select everyone: they used to deploy only
the API. A version-only release or a change to one cohort config also selects all
six. Normal application releases still update VERSION/package/changelog together.

Paths are relative to the repository root even though the build root is
`/lyricgen`; see [Railway watch-path semantics](https://docs.railway.com/builds/build-configuration#configure-watch-paths).
Docs, CI-only files, and independent cost-collector/R2 service configs remain
outside these triggers. Do not replace this list with `railway/**` or a global
wildcard that restarts the runtime fleet for unrelated maintenance.

The contract runs in the existing fast CI check:

```sh
python3.11 -m unittest discover -s ci/tests -p test_release_watch_contract.py -v
```

Tests parse the real TOML and use Git's gitignore matcher against changed-path
scenarios; no deployment, database, provider or queue access is involved. The
six lists must remain identical, so adding a new API trigger cannot silently
leave workers behind.

Staging activation has two sources. API, Worker, ShortWorker and quality-worker
read their existing `/railway/<service>.toml` files. BatchWorker and
BatchShortWorker have `railwayConfigFile=null` and use persisted service watch
settings. A new TOML binding was rejected by Railway with `BAD_USER_INPUT`
(Config as Code deprecated); do not retry the legacy mutation or claim those
services read the TOML. [Railway's documented restriction](https://docs.railway.com/config-as-code)
was checked on 2026-11-20.

On 2026-11-20 the release owner authorized a staging-only watch-pattern change.
An `environmentPatchCommit` with `skipDeploys=true` set only the two batch
`build.watchPatterns` arrays to the same 12 entries as this repository. Direct
`ServiceInstance.watchPatterns` reads confirmed persistence. The complete staging
configuration differed only in those arrays; production configuration, all six
active/latest deployment IDs and SHAs (`979b2c44`), regional capacity (6/8 batch
replicas) and health/runtime identity were unchanged. Before/after, the exact
request and guarded rollback are retained in the release workspace receipt
`release-watch-patterns979/after.json` (patch
`38ad8e50-896a-4ce1-b802-52a6da4b1563`). This is an effective trigger-setting
change, not a new deployment or server-side file binding.

Before every publication that changes cohort patterns, synchronize the two batch
settings from the reviewed TOML arrays using a separately reviewed staging patch.
Use only those two `build.watchPatterns` keys, explicit staging environment ID,
and `skipDeploys=true`; capture old arrays for rollback and verify the complete
before/after config has no other delta. Do not change `configFile`, environment
variables, source, capacity, queues, or production. Pattern drift must fail the
read-only gate, even when the last deployment's manifest looks correct:

```sh
python3.11 ci/verify_staging_runtime_watches.py --phase before
# After the authorized automatic staging rollout (substitute its exact merge SHA):
python3.11 ci/verify_staging_runtime_watches.py --phase after --release-sha "$MERGE_SHA"
```

The pre-merge gate checks persisted batch triggers and the other four bindings.
The post-rollout gate additionally checks all six successful deployments, exact
release SHA and effective watch lists. Neither replaces the full health/runtime,
queue coverage and authenticated smoke checks below. CLI credentials stay outside
source; CI tests use synthetic provider records and make no live calls. No new
live credential or privileged workflow is introduced.

This explicit synchronization is transitional. The supported permanent successor
is one staging IaC authoring file: import the environment with variables preserved,
translate the six cohort filters/build/deploy settings, and preview a reviewed
plan before cutover. Pin project/environment to staging, preserve every imported
resource and current regional capacity, and reject any delete or unrelated delta.
Four existing file bindings require coordinated staging-only cutover; the two
unbound batch services do not. Use the installed CLI's supported import/plan
commands and the [official migration procedure](https://docs.railway.com/infrastructure-as-code#migrating-from-config-as-code).
Do not run a whole-project apply containing only six services: omitted resources
can be deleted. This PR does not perform IaC adoption or production changes.

This intentionally increases worker rollouts for frontend-only changes. Preserve
all existing queues, replicas and 1200-second draining settings, schedule one
publication at a time, and let in-flight work finish. Watch-pattern selection is
not proof of a completed rollout: before releasing the turn, verify every
service's actual commit, healthy queue/service coverage, config/protocol parity
and `quality_gates.fleet_runtime_token_match=true`. Do not accept a partial
`SKIPPED` rollout on backend fingerprint equality alone. Stop and coordinate
recovery if source identity or runtime tokens disagree; never hide the guard,
change flags to equalize tokens, or publish a feature checkout manually.

Railway's [Config-as-Code reference](https://docs.railway.com/config-as-code/reference)
(checked 2026-11-20) announces legacy TOML support through 2026-12-01. This patch repairs the existing
files; migrating the same contract to Infrastructure as Code is separate,
coordinated work before that deadline, not an infrastructure action in this PR.

### Veo cost-control rollout (schema + locking protocol)

The per-song ceiling changes both the database schema and the delete/submit
locking protocol. It must not ship as one ordinary rolling deploy:

1. Merge/deploy the additive schema release first (#1084). Wait until its API
   migration logs show Alembic at head and `/health/ready` reports one coherent
   release. Do not start #1085 while #1084 is still rolling.
2. Keep `VEO_MAX_CALLS_PER_SONG=0` and `VEO_BUDGET_TENANTS=` while deploying
   #1085. At those values the new ceiling/reservation protocol is not entered.
3. Before enabling the control, pause submissions through
   `PUT /admin/ops/submissions`, wait for `/admin/queue` to be empty, and do not
   delete jobs. Restart API, Worker and ShortWorker with the same variables;
   wait for `/health/ready` to confirm that no old replica remains.
4. Enable one tenant only, for example:

   ```env
   VEO_MAX_CALLS_PER_SONG=10
   VEO_BUDGET_TENANTS=universal_argentina
   ```

   Audit the previous 30 days of incomplete/legacy provenance before this
   flip. Keep submissions paused until every service has the same effective
   configuration, then reopen and run one canary render.
5. Widen `VEO_BUDGET_TENANTS` only after the canary. `*` means all tenants;
   an empty value is the fail-safe rollback and the cap remains zero by
   default in code.

---

## Sequencing the stability tiers

Ship in risk order, **soak between each**, never two at once:

1. **Tier 1** (timeouts, flag-gated) → flip flags in staging → prod. Lowest risk.
2. **Tier 2** (async→def, logic-identical) → soak + **load-test** (`/health/live` latency must stay flat under concurrent DB-touching load) → low-traffic prod window.
3. **Tier 3** (worker segmentation, additive infra) → new short-queue worker service at low scale → ramp.

Each tier = its own branch off clean `origin/staging` → draft PR → soak → promote.
